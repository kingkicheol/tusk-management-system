import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

from app import create_app
from task_edit import TaskEdit, EditError


class Rejected(ValueError):
    pass


class TaskEditTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.cfg = dict(host='server', port=7777, scheme='http')
        self.row = dict(taskId='T1', status='EXECUTING', priority=10, oriText='a1', destText='b1')
        self.steps = [dict(taskId='T1', taskDetailId=101, actionList=['pick'], status='COMPLETED', destText='a1'),
                      dict(taskId='T1', taskDetailId=102, actionList=['drop'], status='EXECUTING', destText='b1')]
        self.error = None
        self.rpc = Mock(side_effect=self.query)
        self.service = TaskEdit(lambda: self.cfg, self.rpc, Path(self.tmp.name)/'edit.db', Rejected)

    def query(self, path, body, cfg):
        if path == '/rpc/task/info':
            return [dict(self.row)]
        if path.endswith('/getTaskDetail'):
            return self.steps
        if path.endswith(('/modify', '/modifyDetail')):
            if self.error:
                raise self.error
            return None
        raise AssertionError(path)

    def payload(self, **change):
        return dict(sample=False, requestId='EDIT-1', taskId='T1', revision=self.service.editor('T1')['revision'], kind='target', taskDetailId=102, destText='b2') | change

    def writes(self):
        return [c for c in self.rpc.call_args_list if c.args[0].endswith(('/modify', '/modifyDetail'))]

    def test_lists_only_unfinished_steps_and_edits_loaded_drop_after_pick(self):
        packet = self.service.editor('T1')
        self.assertEqual([s['taskDetailId'] for s in packet['steps']], [102])
        body = self.payload()
        self.assertTrue(self.service.send(body)['ok'])
        self.assertEqual(self.writes()[0].args[0], '/task/taskLothar/modifyDetail')
        self.assertEqual(self.writes()[0].args[1], dict(taskId='T1', taskDetailId=102, destText='b2'))
        self.service.send(body)
        self.assertEqual(len(self.writes()), 1, 'Repeated request IDs must never send twice')

    def test_priority_uses_task_endpoint_and_zero_is_valid(self):
        body = self.payload(kind='priority', priority=0)
        self.service.send(body)
        self.assertEqual(self.writes()[0].args[0], '/task/taskLothar/modify')
        self.assertEqual(self.writes()[0].args[1], dict(taskId='T1', priority=0))

    def test_completed_cancelled_wrong_step_and_stale_revision_never_send(self):
        body = self.payload()
        for status in ('COMPLETED', 'CANCELED', 'UNKNOWN'):
            self.row['status'] = status
            with self.assertRaises(EditError):
                self.service.send(body)
        self.row['status'] = 'EXECUTING'
        for changes in [dict(taskDetailId=101), dict(taskDetailId='OTHER'), dict(destText=''), dict(destText='b1'), dict(sample=True), dict(kind='invalid')]:
            with self.assertRaises(EditError):
                self.service.send(body | changes)
        self.steps[1]['status'] = 'CREATED'
        with self.assertRaisesRegex(EditError, '진행 상태'):
            self.service.send(body)
        self.assertEqual(self.writes(), [])

    def test_invalid_priority_and_cross_task_details_are_blocked(self):
        for priority in (None, True, -1, 101, 1.5, '10', 10):
            with self.assertRaises(EditError):
                self.service.send(self.payload(kind='priority', priority=priority))
        self.steps[1]['taskId'] = 'OTHER'
        with self.assertRaises(EditError):
            self.service.editor('T1')
        self.assertEqual(self.writes(), [])

    def test_uncertain_reply_persists_and_new_request_cannot_resend_after_restart(self):
        body = self.payload()
        self.error = TimeoutError()
        with self.assertRaises(EditError) as raised:
            self.service.send(body)
        self.assertTrue(raised.exception.submitted)
        self.assertFalse(raised.exception.retryable)
        restored = TaskEdit(lambda: self.cfg, self.rpc, self.service.db_path, Rejected)
        with self.assertRaises(EditError):
            restored.send(body | {'requestId':'EDIT-2'})
        self.assertEqual(len(self.writes()), 1)

    def test_explicit_rejection_allows_fresh_request_not_automatic_retry(self):
        body = self.payload()
        self.error = Rejected('permission denied')
        with self.assertRaises(EditError) as raised:
            self.service.send(body)
        self.assertFalse(raised.exception.submitted)
        self.error = None
        self.service.send(body | {'requestId':'EDIT-2'})
        self.assertEqual(len(self.writes()), 2)

    def test_routes_require_login_same_origin_and_return_uncertainty_flags(self):
        client = create_app(Path(self.tmp.name)/'app').test_client()
        with patch('lothar_auth.LotharAuth.status', return_value={'loggedIn':False}):
            self.assertEqual(client.get('/api/task-edit?taskId=T1').status_code, 401)
            self.assertEqual(client.post('/api/task-edit', json={}).status_code, 401)
        with patch('lothar_auth.LotharAuth.status', return_value={'loggedIn':True}), patch.object(TaskEdit, 'send', side_effect=EditError('unknown', submitted=True, retryable=False)) as send:
            self.assertEqual(client.post('/api/task-edit', json={}, headers={'Origin':'https://other.example'}).status_code, 403)
            result = client.post('/api/task-edit', json={'taskId':'T1'})
            self.assertEqual(result.status_code, 409)
            self.assertTrue(result.json['submitted'])
            self.assertFalse(result.json['retryable'])
            send.assert_called_once()

    def test_target_catalog_uses_server_maps_and_caches_names_without_affecting_revision(self):
        original = self.query
        def query(path, body, cfg):
            if path == '/rpc/map/name':
                return ['M1','M2']
            if path == '/rpc/map/info':
                return dict(mapDataList=[dict(dataType=40, storageList=[dict(name='a1'),dict(name='b1')])],
                            mapAreaList=[dict(areaName='area_a'),dict(areaName='door',isDoor=True)])
            return original(path, body, cfg)
        self.rpc.side_effect = query
        first = self.service.editor('T1')
        second = self.service.editor('T1')
        self.assertEqual(first['revision'], second['revision'])
        self.assertEqual(first['targetWarning'], '')
        self.assertEqual({r['value'] for r in first['targets']}, {'a1','b1','area_a'})
        self.assertTrue(all(r['maps'] == ['M1','M2'] for r in first['targets']))
        self.assertEqual(sum(c.args[0] == '/rpc/map/name' for c in self.rpc.call_args_list), 1)

    def test_target_catalog_failure_keeps_manual_editing_available(self):
        packet = self.service.editor('T1')
        self.assertEqual(packet['targets'], [])
        self.assertTrue(packet['targetWarning'])
        self.assertTrue(packet['steps'])
