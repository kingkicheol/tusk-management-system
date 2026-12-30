import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock

from task_control import TaskControl, CancelError, task_indicator, pickup_phase
from app import create_app
from unittest.mock import patch


class Rejected(ValueError):
    pass


class TaskControlTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.cfg = dict(host='server-a', port=7777, scheme='http')
        self.row = dict(taskId='T1', status='CREATED', agvExc='R1')
        self.robot = dict(id='R1', taskId='T1', load=False, offline=False, agvStat=2)
        self.details = [dict(action='PICK', status='CREATED')]
        self.rpc = Mock(side_effect=self.query)
        self.control = TaskControl(lambda: self.cfg, self.rpc, Path(self.tmp.name)/'test.db', Rejected)

    def query(self, path, body, cfg):
        if path == '/rpc/task/info':
            return [dict(self.row)]
        if path == '/rpc/robot/status':
            return [dict(self.robot)]
        if path == '/task/taskLothar/getTaskDetail':
            return self.details
        if path == '/task/taskLothar/data':
            raise Rejected('Not Login')
        if path == '/rpc/task/cancel':
            return None
        raise AssertionError(path)

    def sends(self):
        return [call for call in self.rpc.call_args_list if call.args[0] == '/rpc/task/cancel']

    def test_overview_cancellation_flags_are_local_batched_and_do_not_mutate_cache(self):
        packet=dict(running=[dict(taskId='R1',status='EXECUTING')],queued=[dict(taskId='T1',status='CREATED'),dict(taskId='Q2',status='CREATED')],errors={})
        self.control.save_state(self.cfg,'T1','uncertain')
        decorated=self.control.overview(packet)
        self.assertTrue(decorated['running'][0]['canCancel'])
        self.assertFalse(decorated['queued'][0]['canCancel'])
        self.assertTrue(decorated['queued'][1]['canCancel'])
        self.assertEqual(decorated['next']['taskId'],'T1')
        self.assertNotIn('canCancel',packet['running'][0])
        self.rpc.assert_not_called()
        packet['errors']={'next':'offline'}
        self.assertFalse(any(task['canCancel'] for task in self.control.overview(packet)['queued']))
        self.cfg['host']='other-server'
        packet['errors']={}
        self.assertTrue(self.control.overview(packet)['queued'][0]['canCancel'])

    def test_waiting_cancel_fresh_checks_exact_id_and_duplicate_block(self):
        self.control.cancel('T1')
        self.assertEqual(len(self.sends()), 1)
        self.assertEqual(self.sends()[0].args[1], {'taskId': 'T1'})
        with self.assertRaises(CancelError):
            self.control.cancel('T1')
        self.assertEqual(len(self.sends()), 1)

    def test_running_cancel_does_not_require_pickup_history(self):
        self.row['status'] = 'EXECUTING'
        self.details = None
        self.control.cancel('T1')
        self.assertEqual(len(self.sends()), 1)

    def test_real_lowercase_pickup_history_remains_visible_and_does_not_block_cancel(self):
        self.row['status'] = 'EXECUTING'
        self.details = [dict(taskId='T1', actionList=['move', 'pick'], status='CREATED')]
        packet = self.control.decorate(dict(tasks=[dict(taskId='T1', robotId='R1', status='EXECUTING')], page=1))
        self.assertEqual(packet['tasks'][0]['pickupLabel'], '픽업 전')
        self.assertTrue(packet['tasks'][0]['canCancel'])
        for state, phase in [('EXECUTING', 'picking'), ('COMPLETED', 'picked')]:
            self.details[0]['status'] = state
            self.assertEqual(pickup_phase(self.details, 'T1'), phase)
            self.assertEqual(self.control.reason(dict(taskId='T1', status='EXECUTING'), self.cfg), '')
        self.control.cancel('T1')
        self.assertEqual(len(self.sends()), 1)
        self.assertEqual(pickup_phase([dict(taskId='OTHER', actionList=['pick'], status='CREATED')], 'T1'), 'unknown')

    def test_loaded_and_unknown_pickup_status_are_visible_and_cancellable(self):
        task = dict(taskId='T1', robotId='R1', status='EXECUTING')
        self.details = [dict(actionList=['CUSTOM'], status='CREATED')]
        row = self.control.decorate(dict(tasks=[task], page=1))['tasks'][0]
        self.assertEqual(row['pickupLabel'], '확인 불가')
        self.assertTrue(row['canCancel'])
        self.robot['load'] = True
        row = self.control.decorate(dict(tasks=[task], page=1))['tasks'][0]
        self.assertEqual(row['pickupLabel'], '적재 중')
        self.assertTrue(row['canCancel'])

    def test_loaded_pick_started_finished_unknown_and_offline_are_not_local_blocks(self):
        task = dict(taskId='T1', robotId='R1', status='EXECUTING')
        for robot, details in [
            ({**self.robot, 'load': True}, self.details),
            ({**self.robot, 'load': None}, self.details),
            ({**self.robot, 'offline': True}, self.details),
            ({**self.robot, 'agvStat': 11}, self.details),
            (self.robot, [dict(action='PICK', status='COMPLETED')]),
            (self.robot, [dict(action='PICK', status='EXECUTING')]),
            (self.robot, [dict(action='CUSTOM', status='CREATED')]),
            (self.robot, []),
        ]:
            with self.subTest(robot=robot, details=details):
                self.assertEqual(self.control.reason(task, self.cfg, [robot], details), '')

    def test_terminal_and_unknown_tasks_never_send(self):
        for status in ('COMPLETED', 'CANCELED', 'UNKNOWN'):
            self.row['status'] = status
            self.details = None
            with self.assertRaises(CancelError):
                self.control.cancel('T1')
        self.assertEqual(self.sends(), [])

    def test_created_to_loaded_execution_transition_is_still_cancellable(self):
        calls = 0
        original = self.query
        def query(path, body, cfg):
            nonlocal calls
            if path == '/rpc/task/info':
                calls += 1
                if calls == 2:
                    self.row['status'] = 'EXECUTING'
                    self.robot['load'] = True
            return original(path, body, cfg)
        self.rpc.side_effect = query
        self.control.cancel('T1')
        self.assertEqual(len(self.sends()), 1)

    def test_uncertain_send_stays_blocked_after_service_restart(self):
        original = self.query
        def query(path, body, cfg):
            if path == '/rpc/task/cancel':
                raise TimeoutError('lost reply')
            return original(path, body, cfg)
        self.rpc.side_effect = query
        with self.assertRaises(CancelError) as raised:
            self.control.cancel('T1')
        self.assertTrue(raised.exception.submitted)
        restored = TaskControl(lambda: self.cfg, self.rpc, self.control.db_path, Rejected)
        with self.assertRaises(CancelError):
            restored.cancel('T1')
        self.assertEqual(len(self.sends()), 1)

    def test_confirmed_rejection_does_not_claim_success(self):
        original = self.query
        def query(path, body, cfg):
            if path == '/rpc/task/cancel':
                raise Rejected('not in move phase')
            return original(path, body, cfg)
        self.rpc.side_effect = query
        with self.assertRaises(CancelError) as raised:
            self.control.cancel('T1')
        self.assertFalse(raised.exception.submitted)
        self.assertEqual(self.control.state(self.cfg, 'T1'), 'rejected')

    def test_colors_and_metadata_permission_warning(self):
        for status, marks, color in [('CREATED', None, 'yellow'), ('EXECUTING', None, 'blue'), ('COMPLETED', None, 'green'), ('COMPLETED', '["F"]', 'red'), ('COMPLETED', '["C"]', 'red'), ('CANCELED', None, 'red')]:
            self.assertEqual(task_indicator(dict(status=status, additionalFlag=marks))[0], color)
        task = dict(taskId='T1', status='COMPLETED', robotId='R1')
        packet = self.control.decorate(dict(tasks=[task], page=1))
        self.assertFalse(packet['tasks'][0]['canCancel'])
        self.assertIn('권한', packet['warning'])

    def test_http_cancel_validation_and_uncertain_error(self):
        client = create_app(Path(self.tmp.name)/'app').test_client()
        for body in (None, {}, {'taskId': ''}, {'taskId': 1}, {'taskId': 'X'*201}):
            self.assertEqual(client.post('/api/task-cancel', json=body).status_code, 400)
        with patch.object(TaskControl, 'cancel', side_effect=CancelError('확인 필요', submitted=True)) as cancel:
            reply = client.post('/api/task-cancel', json={'taskId': 'T1'})
            self.assertEqual(reply.status_code, 409)
            self.assertTrue(reply.json['submitted'])
            cancel.assert_called_once_with('T1')

    def test_http_cancel_calls_control_with_one_id(self):
        client = create_app(Path(self.tmp.name)/'app').test_client()
        with patch.object(TaskControl, 'cancel', return_value={'taskId': 'T1'}) as cancel:
            reply = client.post('/api/task-cancel', json={'taskId': 'T1'})
            self.assertEqual(reply.status_code, 200)
            cancel.assert_called_once_with('T1')
