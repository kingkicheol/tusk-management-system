import unittest
from unittest.mock import Mock
from task_targets import TaskTargets


class TargetTests(unittest.TestCase):
    def setUp(self):
        self.cfg=dict(host='test',port=7777)
        self.rpc=Mock(return_value=[dict(taskId='T1',status='EXECUTING',legoName='DEF',oriText='a1',destText='b1',agvExc='R1')])
        self.feed=TaskTargets(lambda:self.cfg,self.rpc)
        self.robots=[dict(id='R1',taskId='T1',offline=False)]

    def test_default_pick_drop_and_shared_cache(self):
        packet=self.feed.read(self.robots)
        self.assertEqual(packet['tasks']['T1'],dict(pick='a1',drop='b1',robotId='R1'))
        self.assertEqual(packet,self.feed.read(self.robots))
        self.rpc.assert_called_once_with('/rpc/task/info',{'taskIdList':['T1'],'pageNum':1,'pageSize':1},self.cfg)

    def test_finished_and_missing_endpoint_tasks_are_not_drawn(self):
        for task in [dict(taskId='T1',status='COMPLETED',legoName='DEF',oriText='a1',destText='b1'),dict(taskId='T1',status='EXECUTING',legoName='custom',oriText=None,destText=' ')]:
            self.rpc.return_value=[task];self.feed.next_read=0
            self.assertEqual(self.feed.read(self.robots)['tasks'],{})

    def test_all_configuration_names_and_single_destination(self):
        for name in ['DEF', 'DEF_Box', 'custom', 'TRANSFER-V2', None]:
            self.rpc.return_value=[dict(taskId='T1',status='EXECUTING',legoName=name,oriText=' a1 ',destText=' b1 ',agvExc='R1')]
            self.feed.next_read=0
            self.assertEqual(self.feed.read(self.robots)['tasks']['T1'],dict(pick='a1',drop='b1',robotId='R1'))
        self.rpc.return_value=[dict(taskId='T1',status='EXECUTING',legoName='CHARGE',destText='CHARGE-1')]
        self.feed.next_read=0
        self.assertEqual(self.feed.read(self.robots)['tasks']['T1'],dict(pick=None,drop='CHARGE-1',robotId=''))

    def test_box_delivery_response_from_live_server(self):
        self.rpc.return_value = [dict(taskId='T1', status='EXECUTING', agvExc='R1',
                                     taskDetailCount=2, legoName='DEF_Box', oriText='e2', destText='f1')]
        packet = self.feed.read(self.robots)
        self.assertIsNone(packet['error'])
        self.assertEqual(packet['tasks']['T1'], dict(pick='e2', drop='f1', robotId='R1'))

    def test_no_tasks_or_offline_robots_do_not_query(self):
        self.assertEqual(self.feed.read([])['tasks'],{})
        self.assertEqual(self.feed.read([dict(id='R1',taskId='T1',offline=True)])['tasks'],{})
        self.rpc.assert_not_called()

    def test_task_lookup_failure_clears_stale_targets(self):
        self.feed.read(self.robots);self.feed.next_read=0
        self.rpc.side_effect=TimeoutError('offline')
        packet=self.feed.read(self.robots)
        self.assertEqual(packet['tasks'],{})
        self.assertIn('offline',packet['error'])
