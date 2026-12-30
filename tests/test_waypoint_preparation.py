import copy
import tempfile
import threading
import unittest
from pathlib import Path
from unittest.mock import Mock
from urllib.error import HTTPError

from waypoint_flow import WaypointFlow, RouteError


class Rejected(ValueError):
    pass


class PreparationTests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory();self.addCleanup(self.tmp.cleanup)
        self.cfg=dict(host='server',port=7777,scheme='http')
        self.plan=[dict(target='a1',action='pick',wait=False),dict(target='P1',action='move',wait=True),dict(target='b1',action='drop',wait=False)]
        self.detail=dict(taskId='T1',taskDetailId='DTL1',destText='a1',actionList=['pick'],status='EXECUTING')
        self.hooks=[dict(name='pickup',hookType='robot',robotAction='pick',status='COMPLETED'),
                    dict(name='append',hookType='continueTask',taskType='append',status='CALLBACK')]
        self.elapsed=0;self.reads=0;self.delay=0;self.error=None;self.write_error=None;self.stage='EXECUTING';self.wait_callback=None
        self.rpc=Mock(side_effect=self.query)
        self.flow=WaypointFlow(lambda:self.cfg,self.rpc,Path(self.tmp.name)/'tasks.db',rejected_type=Rejected,clock=lambda:self.elapsed,sleep=self.advance,preparation_timeout=5)

    def advance(self, seconds):
        self.elapsed+=seconds
        if self.wait_callback:self.wait_callback()

    def query(self,path,body,cfg):
        if path=='/rpc/task/info':return [dict(taskId='T1',status=self.stage)]
        if path.endswith('/getTaskDetail'):
            self.reads+=1
            if self.error:raise self.error
            return [] if self.reads<=self.delay else [copy.deepcopy(self.detail)]
        if path=='/rpc/task/append':
            if self.write_error:raise self.write_error
            return None
        if '/getHookByDetail/' in path:return copy.deepcopy(self.hooks)
        raise AssertionError(path)

    def writes(self):
        return [call for call in self.rpc.call_args_list if call.args[0]=='/rpc/task/append']

    def test_empty_initial_details_are_polled_and_append_is_sent_once_after_ready(self):
        self.delay=3
        self.flow.append('T1',self.cfg,self.plan)
        self.assertEqual(self.reads,5)  # Includes a fresh read at the append boundary.
        self.assertEqual(self.elapsed,3)
        self.assertEqual(len(self.writes()),1)
        self.assertEqual(self.flow.row('T1')['state'],'armed')
        self.assertEqual(self.writes()[0].args[1]['taskTargets'],self.plan[1:])

    def test_partially_initialized_detail_is_waited_for(self):
        self.detail.pop('taskDetailId')
        self.wait_callback=lambda:self.detail.update(taskDetailId='DTL1')
        self.flow.append('T1',self.cfg,self.plan)
        self.assertEqual(self.elapsed,1)
        self.assertEqual(len(self.writes()),1)

    def test_timeout_distinguishes_not_sent_append_from_unknown_result(self):
        self.delay=100
        with self.assertRaises(RouteError) as raised:self.flow.append('T1',self.cfg,self.plan)
        self.assertEqual(raised.exception.stage,'hook_timeout')
        self.assertFalse(raised.exception.append_sent)
        self.assertEqual(raised.exception.outcome,'not_sent')
        self.assertEqual(self.elapsed,5)
        self.assertEqual(self.writes(),[])
        self.assertIn('append는 전송하지 않았습니다',self.flow.row('T1')['message'])

    def test_permission_failure_is_immediate_and_never_sends_append(self):
        self.error=Rejected('Not Login')
        with self.assertRaises(RouteError) as raised:self.flow.append('T1',self.cfg,self.plan)
        self.assertEqual(raised.exception.stage,'details_lookup')
        self.assertIn('조회 거부',str(raised.exception))
        self.assertEqual(self.elapsed,0)
        self.assertEqual(self.writes(),[])

    def test_transient_read_timeout_is_retried_without_repeating_a_write(self):
        self.error=TimeoutError()
        self.wait_callback=lambda:setattr(self,'error',None)
        self.flow.append('T1',self.cfg,self.plan)
        self.assertEqual(self.elapsed,1)
        self.assertEqual(len(self.writes()),1)

    def test_explicit_append_rejection_exposes_the_lothar_reason(self):
        self.write_error=Rejected('TARGET NOT EXIST')
        with self.assertRaises(RouteError) as raised:self.flow.append('T1',self.cfg,self.plan)
        self.assertEqual(raised.exception.stage,'append_rejected')
        self.assertEqual(raised.exception.outcome,'rejected')
        self.assertTrue(raised.exception.append_sent)
        self.assertIn('TARGET NOT EXIST',self.flow.row('T1')['message'])
        self.assertEqual(len(self.writes()),1)

    def test_lost_append_reply_is_unknown_and_never_retried_after_restart(self):
        self.write_error=TimeoutError()
        with self.assertRaises(RouteError) as raised:self.flow.append('T1',self.cfg,self.plan)
        self.assertEqual(raised.exception.stage,'append_uncertain')
        self.assertTrue(raised.exception.append_sent)
        restored=WaypointFlow(lambda:self.cfg,self.rpc,self.flow.db_path)
        restored.tick('T1')
        self.assertEqual(restored.row('T1')['state'],'blocked')
        self.assertEqual(len(self.writes()),1)

    def test_completed_pick_and_wrong_initial_target_never_append(self):
        self.detail['status']='COMPLETED'
        with self.assertRaises(RouteError) as raised:self.flow.append('T1',self.cfg,self.plan)
        self.assertEqual(raised.exception.stage,'details_validation')
        self.assertEqual(self.writes(),[])

    def test_cancel_while_waiting_stops_append_and_does_not_hold_the_flow_lock(self):
        self.delay=100
        def cancel_in_other_thread():
            thread=threading.Thread(target=lambda:self.flow.cancel_guard('T1',lambda:None))
            thread.start();thread.join(1)
            self.assertFalse(thread.is_alive(),'Preparation must not hold the lock while waiting')
        self.wait_callback=cancel_in_other_thread
        with self.assertRaises(RouteError):self.flow.append('T1',self.cfg,self.plan)
        self.assertEqual(self.writes(),[])
        self.assertIn('취소 요청',self.flow.row('T1')['message'])

    def test_host_change_while_waiting_stops_append_and_preserves_failure_on_old_scope(self):
        original=dict(self.cfg);self.delay=100
        self.wait_callback=lambda:setattr(self,'cfg',self.cfg|{'host':'other'})
        with self.assertRaises(RouteError):self.flow.append('T1',original,self.plan)
        self.assertEqual(self.writes(),[])
        self.assertEqual(self.flow.row('T1',original)['state'],'blocked')
        self.assertIn('서버 연결',self.flow.row('T1',original)['message'])

    def test_restart_during_preparation_does_not_auto_append(self):
        self.delay=100
        def unknown_restart():
            self.flow.save('T1','preparing',{},'')
            WaypointFlow(lambda:self.cfg,self.rpc,self.flow.db_path)
        self.wait_callback=unknown_restart
        with self.assertRaises(RouteError):self.flow.append('T1',self.cfg,self.plan)
        self.assertEqual(self.writes(),[])
        self.assertIn('이전 대기 기록',self.flow.row('T1')['message'])

    def test_detail_ready_and_pick_completed_do_not_append_before_hook_waits(self):
        self.flow.enqueue('T1',self.cfg,self.plan)
        self.hooks[1]['status']='CREATED'
        self.flow.tick('T1')
        self.assertEqual(self.writes(),[])
        self.assertEqual(self.flow.row('T1')['state'],'preparing')
        self.hooks[1]['status']='CALLBACK'
        self.flow.tick('T1')
        self.assertEqual(len(self.writes()),1)
        self.assertEqual(self.elapsed,0,'Pick has no ten-second dwell')
        self.assertEqual(self.flow.row('T1')['state'],'armed')

    def test_append_hook_callback_requires_completed_pick_action(self):
        self.flow.enqueue('T1',self.cfg,self.plan)
        self.hooks[0]['status']='EXECUTING'
        self.flow.tick('T1')
        self.assertEqual(self.writes(),[])
        self.hooks[0]['robotAction']='move';self.hooks[0]['status']='COMPLETED'
        self.flow.tick('T1')
        self.assertEqual(self.writes(),[],'Completed travel is not completed Pick')

    def test_created_detail_never_appends_even_with_stale_executing_hook(self):
        self.flow.enqueue('T1',self.cfg,self.plan)
        self.detail['status']='CREATED'
        self.flow.tick('T1')
        self.assertEqual(self.writes(),[])

    def test_ordinary_continue_or_missing_hook_type_is_rejected_without_continue(self):
        self.flow.enqueue('T1',self.cfg,self.plan)
        self.hooks[1]['taskType']='continue'
        self.flow.tick('T1')
        row=self.flow.row('T1')
        self.assertEqual(row['state'],'blocked')
        self.assertEqual(row['progress']['failureStage'],'hook_configuration')
        self.assertIn('Append Task',row['message'])
        self.assertEqual(self.writes(),[])
        self.assertFalse(any(c.args[0]=='/rpc/task/continue' for c in self.rpc.call_args_list))

    def test_hook_is_rechecked_before_append_and_release_prevents_send(self):
        self.flow.enqueue('T1',self.cfg,self.plan)
        original=self.query;hook_reads=0
        def release(path,body,cfg):
            nonlocal hook_reads
            if '/getHookByDetail/' in path:
                hook_reads+=1
                if hook_reads==2:self.hooks[1]['status']='COMPLETED'
            return original(path,body,cfg)
        self.rpc.side_effect=release
        self.flow.tick('T1')
        self.assertEqual(hook_reads,2)
        self.assertEqual(self.writes(),[])
        self.assertEqual(self.flow.row('T1')['state'],'preparing')

    def test_background_rejection_and_unknown_reply_are_never_resent(self):
        self.flow.enqueue('T1',self.cfg,self.plan)
        self.write_error=TimeoutError()
        self.flow.tick('T1');self.flow.tick('T1')
        row=self.flow.row('T1')
        self.assertEqual(row['state'],'blocked')
        self.assertEqual(row['progress']['failureStage'],'append_uncertain')
        self.assertTrue(row['progress']['appendSubmitted'])
        self.assertEqual(len(self.writes()),1)

    def test_background_read_failure_cancel_and_expiry_never_append(self):
        self.flow.enqueue('T1',self.cfg,self.plan)
        self.error=TimeoutError()
        self.flow.tick('T1')
        self.assertEqual(self.flow.row('T1')['state'],'preparing')
        self.assertEqual(self.writes(),[])
        self.flow.cancel_guard('T1',lambda:None)
        self.error=None;self.flow.tick('T1')
        self.assertEqual(self.writes(),[])
        self.assertIn('취소 요청',self.flow.row('T1')['message'])

    def test_background_deadline_does_not_write(self):
        self.flow.enqueue('T1',self.cfg,self.plan)
        row=self.flow.row('T1')
        self.flow.save('T1','preparing',row['progress']|dict(deadline=0),'')
        self.flow.tick('T1')
        self.assertEqual(self.flow.row('T1')['progress']['failureStage'],'hook_timeout')
        self.assertEqual(self.writes(),[])

    def test_restart_of_unsent_preparation_rechecks_callback_before_first_append(self):
        self.flow.enqueue('T1',self.cfg,self.plan)
        self.cfg=self.cfg|{'host':'other'}
        self.flow.tick('T1')
        self.assertEqual(self.writes(),[])
        self.cfg=self.cfg|{'host':'server'}
        self.hooks[1]['status']='EXECUTING'
        restored=WaypointFlow(lambda:self.cfg,self.rpc,self.flow.db_path)
        restored.tick('T1')
        self.assertEqual(restored.row('T1')['state'],'preparing')
        self.assertEqual(self.writes(),[])
        self.hooks[1]['status']='CALLBACK'
        restored.tick('T1')
        self.assertEqual(restored.row('T1')['state'],'armed')
        self.assertEqual(len(self.writes()),1)

    def test_executing_hook_is_not_callback_ready_and_never_appends(self):
        self.flow.enqueue('T1',self.cfg,self.plan)
        self.hooks[1]['status']='EXECUTING'
        self.flow.tick('T1')
        self.assertEqual(self.flow.row('T1')['state'],'preparing')
        self.assertIn('EXECUTING',self.flow.row('T1')['message'])
        self.assertEqual(self.writes(),[])


if __name__=='__main__':unittest.main()
