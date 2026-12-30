import copy
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock

from waypoint_flow import WaypointFlow, RouteError


class WaypointFlowTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory();self.addCleanup(self.tmp.cleanup)
        self.cfg = dict(host='server', port=7777, scheme='http')
        self.plan = [dict(target='a1', action='pick', wait=False), dict(target='P1', action='move', wait=True),
                     dict(target='P2', action='move', wait=True), dict(target='b1', action='drop', wait=False)]
        self.details = [dict(taskId='T1', taskDetailId=i+1, destText=p['target'], actionList=[p['action']], status='CREATED') for i, p in enumerate(self.plan)]
        self.stage = 'EXECUTING';self.current = 0;self.arrived = True;self.fail_read = False;self.fail_send = False
        self.allowed = True
        self.rpc = Mock(side_effect=self.call)
        self.flow = WaypointFlow(lambda: self.cfg, self.rpc, Path(self.tmp.name)/'flow.db', lambda: self.allowed)
        self.initial_only = True
        self.flow.append('T1', self.cfg, self.plan)
        self.initial_only = False

    def call(self, path, body, cfg):
        if self.fail_read and path not in ('/rpc/task/append', '/rpc/task/continue'):
            raise TimeoutError()
        if path == '/rpc/task/append':
            return None
        if path == '/rpc/task/continue':
            if self.fail_send:raise TimeoutError()
            return None
        if path == '/rpc/task/info':
            return [dict(taskId=body['taskIdList'][0], status=self.stage)]
        if path.endswith('/getTaskDetail'):
            if self.initial_only:return [dict(copy.deepcopy(self.details[0]),status='EXECUTING')]
            result=copy.deepcopy(self.details)
            for i, d in enumerate(result):d['status']='COMPLETED' if i<self.current else 'EXECUTING' if i==self.current else 'CREATED'
            return result
        if '/getHookByDetail/' in path:
            return [dict(name='action', robotAction=self.plan[self.current]['action'], status='COMPLETED' if self.arrived else 'EXECUTING'),
                    dict(name='wait', hookType='continueTask', taskType='append' if self.initial_only else 'continue', status='CALLBACK' if self.arrived else 'CREATED')]
        raise AssertionError(path)

    def sends(self):
        return [c for c in self.rpc.call_args_list if c.args[0] == '/rpc/task/continue']

    def test_append_contains_ordered_waiting_moves_and_final_drop(self):
        sent = [c for c in self.rpc.call_args_list if c.args[0] == '/rpc/task/append']
        self.assertEqual(len(sent), 1)
        self.assertEqual(sent[0].args[1], dict(taskId='T1', taskTargets=self.plan[1:]))

    def test_only_waypoints_wait_ten_seconds_and_pick_drop_are_never_continued(self):
        self.flow.tick('T1', 1)
        self.assertEqual(len(self.sends()), 0)
        self.flow.tick('T1', 20)
        self.assertEqual(len(self.sends()), 0)
        self.current=1;self.arrived=False
        self.flow.tick('T1', 30);self.flow.tick('T1', 100)
        self.assertEqual(len(self.sends()), 0, 'Moving is not arrival')
        self.arrived=True
        self.flow.tick('T1', 101);self.flow.tick('T1', 110.9)
        self.assertEqual(len(self.sends()), 0)
        self.flow.tick('T1', 111);self.flow.tick('T1', 120)
        self.assertEqual(len(self.sends()), 1)
        self.current=2
        self.flow.tick('T1', 121);self.flow.tick('T1', 131)
        self.assertEqual(len(self.sends()), 2)
        self.current=3;self.flow.tick('T1', 200)
        self.assertEqual(len(self.sends()), 2, 'Drop is never auto-continued')

    def test_custom_actions_wire_wait_false_still_continue_after_confirmed_ten_seconds(self):
        for step in self.plan[1:]:
            step.update(apiWait=False,apiAction='DEF-P2G-MOVE' if step['action']=='move' else 'DEF-P2G-DROP')
        for detail in self.details:detail['taskId']='T2'
        self.initial_only=True;self.flow.append('T2',self.cfg,self.plan);self.initial_only=False
        request=[c.args[1] for c in self.rpc.call_args_list if c.args[0]=='/rpc/task/append' and c.args[1]['taskId']=='T2'][0]
        self.assertTrue(all(p['wait'] is False for p in request['taskTargets']))
        self.current=1;self.arrived=False
        self.flow.tick('T2',0);self.flow.tick('T2',30)
        self.assertEqual(self.sends(),[])
        self.arrived=True
        self.flow.tick('T2',31);self.flow.tick('T2',40.9)
        self.assertEqual(self.sends(),[])
        self.flow.tick('T2',41);self.flow.tick('T2',50)
        self.assertEqual(len(self.sends()),1)
        self.assertEqual(self.sends()[0].args[1],dict(taskId='T2'))
        self.current=3;self.flow.tick('T2',100)
        self.assertEqual(len(self.sends()),1,'Drop has no automatic Continue')

    def test_lost_read_resets_arrival_timer(self):
        self.current=1;self.flow.tick('T1', 0)
        self.fail_read=True;self.flow.tick('T1', 9)
        self.fail_read=False;self.flow.tick('T1', 10);self.flow.tick('T1', 19)
        self.assertEqual(self.sends(), [])
        self.flow.tick('T1', 20)
        self.assertEqual(len(self.sends()), 1)

    def test_uncertain_continue_is_never_repeated_even_after_restart(self):
        self.current=1
        self.fail_send=True;self.flow.tick('T1', 0);self.flow.tick('T1', 20)
        self.assertEqual(len(self.sends()), 1)
        restored=WaypointFlow(lambda:self.cfg,self.rpc,self.flow.db_path)
        restored.tick('T1', 50)
        self.assertEqual(len(self.sends()), 1)
        self.assertEqual(restored.row('T1')['state'], 'blocked')

    def test_restart_reconfirms_arrival_and_does_not_repeat_completed_continue(self):
        self.flow.tick('T1', 1)
        self.current=1;self.flow.tick('T1', 2)
        restored=WaypointFlow(lambda:self.cfg,self.rpc,self.flow.db_path)
        restored.tick('T1', 200);restored.tick('T1', 209)
        self.assertEqual(len(self.sends()), 0)
        restored.tick('T1', 210)
        self.assertEqual(len(self.sends()), 1)

    def test_cancel_and_finished_task_never_auto_continue(self):
        self.flow.cancel_guard('T1', lambda:None)
        self.flow.tick('T1', 20)
        self.assertEqual(self.sends(), [])
        self.flow.save('T1','armed',{},'')
        self.stage='CANCELED';self.flow.tick('T1', 30)
        self.assertEqual(self.flow.row('T1')['state'],'done')
        self.assertEqual(self.sends(), [])

    def test_server_switch_update_and_external_target_change_never_continue(self):
        self.allowed=False;self.flow.tick('T1', 0)
        self.allowed=True
        self.cfg=self.cfg|{'host':'other'};self.flow.tick('T1', 0)
        self.cfg=self.cfg|{'host':'server'}
        self.details[1]['destText']='changed';self.flow.tick('T1', 50)
        self.assertEqual(self.sends(), [])
        self.assertEqual(self.flow.row('T1')['state'], 'blocked')

    def test_initial_task_with_extra_drop_is_not_appended(self):
        self.initial_only=False
        count=len([c for c in self.rpc.call_args_list if c.args[0]=='/rpc/task/append'])
        with self.assertRaises(RouteError):self.flow.append('T2',self.cfg,self.plan)
        self.assertEqual(len([c for c in self.rpc.call_args_list if c.args[0]=='/rpc/task/append']),count)

    def test_interrupted_write_becomes_blocked_on_restart(self):
        self.flow.save('T1','continuing',{},'')
        restored=WaypointFlow(lambda:self.cfg,self.rpc,self.flow.db_path)
        restored.tick('T1', 20)
        self.assertEqual(restored.row('T1')['state'],'blocked')
        self.assertEqual(self.sends(), [])

    def test_append_details_delayed_in_query_are_waited_for_without_resending(self):
        self.initial_only=True
        self.flow.tick('T1',0)
        self.assertEqual(self.flow.row('T1')['state'],'armed')
        self.assertEqual(self.sends(),[])
        self.initial_only=False;self.current=1
        self.flow.tick('T1',1);self.flow.tick('T1',11)
        self.assertEqual(len(self.sends()),1)
        self.assertEqual(sum(c.args[0]=='/rpc/task/append' for c in self.rpc.call_args_list),1)


if __name__=='__main__':unittest.main()
