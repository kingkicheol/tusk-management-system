import copy
import io
import json
import tempfile
import threading
import unittest
from urllib.error import URLError
from unittest.mock import patch

from app import create_app, LotharRejected


class DeliveryTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.app = create_app(self.temp.name)
        self.app.testing = True
        self.client = self.app.test_client()
        self.client.post('/api/settings', json={'host': 'example.local'})
        self.body = dict(sample=False, mapName='M', pick='a1', drop='a2', configId='DEF', mode='single', taskId='DELIVERY-1',containerTypeId=7)
        self.storages = [dict(name=name, carrierId=carrier, lockStatus=lock) for name, carrier, lock in
                         [('a1', 'BOX', 'unlock'), ('a2', None, 'unlock'), ('a3', 'BOX-2', 'lock'), ('a4', '', 'lock'), ('via1', None, 'unlock')]]
        self.map_data = dict(mapDataList=[dict(dataCode=str(i), dataType=40, storageList=[dict(name=s['name'])])
                                         for i, s in enumerate(self.storages)],
                             mapAreaList=[dict(areaName='A', allPoints=['a1', 'a3']), dict(areaName='B', allPoints=['a2', 'a4'])])
        self.calls = []
        self.configs = [dict(name=n) for n in ['DEF','DEF-P2G-PICK','DEF-P2G-MOVE','DEF-P2G-DROP']]
        self.invalid_pick_config=False
        self.types=[dict(containerTypeId=7,name='Pallet'),dict(containerTypeId=5,name='Shelf'),dict(containerTypeId=0,name='Type zero')]
        self.type_error=None
        self.route_details = []
        self.append_error = None
        self.elapsed = 0
        self.app.extensions['waypoint_flow'].clock = lambda: self.elapsed
        self.app.extensions['waypoint_flow'].sleep = lambda seconds: setattr(self, 'elapsed', self.elapsed + seconds)
        self.read_error = None
        self.create_error = None
        self.entered = self.release = None

        owner = self
        class Opener:
            def open(self, req, timeout):
                from urllib.parse import urlsplit
                path = urlsplit(req.full_url).path.removeprefix('/prod-api')
                payload = json.loads(req.data) if req.data else None
                owner.calls.append((path, payload))
                if path == '/rpc/map/info':
                    value = owner.map_data
                elif path == '/rpc/task/config':
                    value = owner.configs
                elif path == '/task/taskLego/getTaskLegoDetail':
                    from urllib.parse import parse_qs
                    name=parse_qs(urlsplit(req.full_url).query)['legoName'][0]
                    actions=['pick','drop'] if name=='DEF' else ['pick']
                    value=dict(name=name,taskLegoDetails=[dict(idx=i+1,taskActions=[action],nodeMap={'BEFORE_LEAVE':dict(hooks=[dict(name='action',hookType='robot',robotAction=action),dict(name='append',hookType='continueTask',taskType='append')],hookChain='(action, append)')}) for i,action in enumerate(actions)])
                    if owner.invalid_pick_config:value['taskLegoDetails'][0]['nodeMap']['BEFORE_LEAVE']['hooks'].pop()
                elif path == '/rpc/container/type':
                    if owner.type_error:raise owner.type_error
                    value=owner.types
                elif path == '/rpc/storage/info':
                    if owner.read_error:
                        raise owner.read_error
                    value = owner.storages
                    if payload.get('areaNames'):
                        value = [s for s in value if s['name'] in ['a2', 'a4']]
                elif path.endswith('/getTaskDetail'):
                    value = owner.route_details
                elif '/getHookByDetail/' in path:
                    value = [dict(name='action',robotAction='drop' if len(owner.route_details)==2 else 'pick',status='COMPLETED'),
                             dict(name='append',hookType='continueTask',taskType='append',status='CALLBACK')]
                elif path == '/rpc/task/info':
                    value = [dict(taskId=payload['taskIdList'][0], status='EXECUTING')]
                elif path == '/rpc/task/append':
                    if owner.append_error:
                        raise owner.append_error
                    value = None
                elif path == '/rpc/task/create':
                    if owner.entered:
                        owner.entered.set()
                        if not owner.release.wait(5):
                            raise TimeoutError('test synchronization timed out')
                    if owner.create_error:
                        raise owner.create_error
                    value = None
                else:
                    raise AssertionError(path)
                return io.BytesIO(json.dumps(dict(code=200, data=value)).encode())
        self.patcher = patch('urllib.request.build_opener', return_value=Opener())
        self.patcher.start()
        self.addCleanup(self.patcher.stop)

    def post(self, **changes):
        url = '/api/tasks/p2g' if changes.get('deliveryMode') == 'p2g' else '/api/tasks'
        if changes.get('deliveryMode')=='p2g' and 'configId' not in changes:
            changes['configId']='DEF-P2G-PICK'
        response = self.client.post(url, json=self.body | changes)
        if response.json.get('routePending'):
            self.app.extensions['waypoint_flow'].tick(response.json['taskId'])
        return response

    def route_setup(self):
        self.map_data['mapDataList'].append(dict(dataCode='500100', dataType=1))
        self.route_details = [dict(taskId='DELIVERY-1', taskDetailId=10, destText='a1', actionList=['pick'], status='EXECUTING')]


    def test_p2g_default_sends_named_actions_with_wire_wait_false(self):
        self.route_setup()
        with patch('lothar_auth.LotharAuth.status', return_value={'loggedIn': True}):
            response = self.post(deliveryMode='p2g', waypoints=['via1'])
        self.assertEqual(response.status_code, 200, response.json)
        writes = [(p,b) for p,b in self.calls if p in ('/rpc/task/create','/rpc/task/append')]
        self.assertEqual(writes,[('/rpc/task/create',dict(taskId='DELIVERY-1',targets=['a1'],configId='DEF-P2G-PICK',containerTypeId=7)),
                                 ('/rpc/task/append',dict(taskId='DELIVERY-1',taskTargets=[dict(action='DEF-P2G-MOVE',target='via1',wait=False),dict(action='DEF-P2G-DROP',target='a2',wait=False)]))])
        plan=self.app.extensions['waypoint_flow'].row('DELIVERY-1')['plan']
        self.assertTrue(plan[1]['wait'],'Waypoint ten-second policy is independent of wire wait')
        self.assertFalse(plan[1]['apiWait'])

    def test_common_point_and_via_point_are_rejected_before_pick_creation(self):
        self.map_data['mapDataList'] += [dict(dataCode='500015',dataType=1),dict(dataCode='500019',dataType=50)]
        with patch('lothar_auth.LotharAuth.status',return_value={'loggedIn':True}):
            for targets in [['500015'],['500019'],['via1','500015']]:
                with self.subTest(targets=targets):
                    response=self.post(deliveryMode='p2g',waypoints=targets)
                    self.assertEqual(response.status_code,400,response.json)
                    self.assertFalse(response.json['submitted'])
                    self.assertTrue(response.json['retryable'])
                    self.assertIn('워크벤치만',response.json['error'])
        self.assertFalse(any(p in ('/rpc/task/create','/rpc/task/append') for p,_ in self.calls))



    def test_named_action_rejection_never_falls_back_to_manual_actions(self):
        self.route_setup()
        self.append_error = LotharRejected('invalid action DEF-P2G-MOVE')
        with patch('lothar_auth.LotharAuth.status', return_value={'loggedIn': True}):
            response = self.post(deliveryMode='p2g', waypoints=['via1'])
            again = self.post(deliveryMode='p2g', waypoints=['via1'])
        self.assertEqual(response.status_code,200,response.json)
        row=self.app.extensions['waypoint_flow'].row('DELIVERY-1')
        self.assertEqual(row['progress']['failureStage'],'append_rejected')
        self.assertIn('invalid action DEF-P2G-MOVE',row['message'])
        self.assertEqual(again.status_code,200)
        self.assertEqual(sum(p=='/rpc/task/append' for p,_ in self.calls),1)
        self.assertFalse(any(p=='/rpc/task/continue' for p,_ in self.calls))

    def test_required_p2g_configurations_are_checked_before_create(self):
        self.route_setup()
        original=list(self.configs)
        with patch('lothar_auth.LotharAuth.status',return_value={'loggedIn':True}):
            for missing in ['DEF-P2G-PICK','DEF-P2G-MOVE','DEF-P2G-DROP']:
                self.configs=[c for c in original if c['name']!=missing]
                response=self.post(deliveryMode='p2g',waypoints=['via1'])
                self.assertEqual(response.status_code,400,response.json)
        self.assertFalse(any(p=='/rpc/task/create' for p,_ in self.calls))

    def test_removed_experiment_route_and_payload_do_not_create_tasks(self):
        response=self.client.post('/api/tasks/p2g-test',json=self.body)
        self.assertEqual(response.status_code,404)
        for variant in ['pair_then_append','named_actions','named_pick']:
            response=self.client.post('/api/tasks/p2g',json=self.body|dict(deliveryMode='p2g',testVariant=variant,waypoints=['via1']))
            self.assertEqual(response.status_code,400,response.json)
        self.assertFalse(any(p=='/rpc/task/create' for p,_ in self.calls))

    def test_p2g_rejects_other_pick_configurations_before_create(self):
        self.route_setup()
        with patch('lothar_auth.LotharAuth.status',return_value={'loggedIn':True}):
            response=self.post(deliveryMode='p2g',configId='DEF',waypoints=['via1'])
        self.assertEqual(response.status_code,400,response.json)
        self.assertIn('DEF-P2G-PICK',response.json['error'])
        self.assertFalse(any(p=='/rpc/task/create' for p,_ in self.calls))

    def assert_blocked(self, text, **changes):
        count = sum(path == '/rpc/task/create' for path, _ in self.calls)
        response = self.post(**changes)
        self.assertIn(response.status_code, [400, 502], response.json)
        self.assertIn(text, response.json['error'])
        self.assertIs(response.json['submitted'], False)
        self.assertIs(response.json['retryable'], True)
        self.assertEqual(sum(path == '/rpc/task/create' for path, _ in self.calls), count)

    def test_valid_delivery_queries_latest_state_immediately_before_create(self):
        response = self.post()
        self.assertEqual(response.status_code, 200, response.json)
        self.assertEqual(self.calls[-2:], [('/rpc/storage/info', {'mapNames': ['M']}),
                                         ('/rpc/task/create', {'taskId': 'DELIVERY-1', 'targets': ['a1', 'a2'], 'configId': 'DEF'})])

    def test_p2g_starts_nonwaiting_pick_then_appends_waiting_moves_and_nonwaiting_drop_once(self):
        self.configs = [dict(name='DEF'),dict(name='DEF-P2G-PICK',robotGroup='T10',containerType=5),dict(name='DEF-P2G-MOVE'),dict(name='DEF-P2G-DROP')]
        self.map_data['mapDataList'].append(dict(dataCode='500100', dataType=1))
        self.route_details = [dict(taskId='DELIVERY-1', taskDetailId=10, destText='a1', actionList=['move', 'pick'], status='EXECUTING')]
        with patch('lothar_auth.LotharAuth.status', return_value={'loggedIn': True}):
            response = self.post(deliveryMode='p2g', waypoints=['via1'])
            self.assertEqual(response.status_code, 200, response.json)
            again = self.post(deliveryMode='p2g', waypoints=['via1'])
            self.assertEqual(again.status_code, 200, again.json)
        writes = [(p, b) for p, b in self.calls if p in ('/rpc/task/create', '/rpc/task/append')]
        self.assertEqual(writes, [('/rpc/task/create', dict(taskId='DELIVERY-1', targets=['a1'], configId='DEF-P2G-PICK', robotGroup='T10', containerTypeId=7)),
                                 ('/rpc/task/append', dict(taskId='DELIVERY-1', taskTargets=[dict(target='via1', action='DEF-P2G-MOVE', wait=False), dict(target='a2', action='DEF-P2G-DROP', wait=False)]))])
        self.assertFalse(self.app.extensions['waypoint_flow'].row('DELIVERY-1')['plan'][0]['wait'])

    def test_p2g_http_returns_queued_before_pick_arrival_and_worker_appends_later(self):
        self.configs.append(dict(name='pick'))
        self.map_data['mapDataList'].append(dict(dataCode='500100',dataType=1))
        with patch('lothar_auth.LotharAuth.status',return_value={'loggedIn':True}):
            response=self.client.post('/api/tasks/p2g',json=self.body|dict(deliveryMode='p2g',waypoints=['via1'],configId='DEF-P2G-PICK'))
        self.assertEqual(response.status_code,200,response.json)
        self.assertTrue(response.json['routePending'])
        self.assertEqual(self.elapsed,0)
        self.assertFalse(any(p in ('/rpc/task/append','/rpc/task/continue') for p,_ in self.calls))
        flow=self.app.extensions['waypoint_flow']
        self.assertEqual(flow.row('DELIVERY-1')['state'],'preparing')
        with patch('lothar_auth.LotharAuth.status',return_value={'loggedIn':True}):
            duplicate=self.client.post('/api/tasks/p2g',json=self.body|dict(taskId='DELIVERY-2',deliveryMode='p2g',waypoints=['via1'],configId='DEF-P2G-PICK'))
        self.assertEqual(duplicate.status_code,409,duplicate.json)
        self.assertEqual(sum(p=='/rpc/task/create' for p,_ in self.calls),1)
        flow.tick('DELIVERY-1')
        self.assertFalse(any(p=='/rpc/task/append' for p,_ in self.calls))
        self.route_details=[dict(taskId='DELIVERY-1',taskDetailId=10,destText='a1',actionList=['pick'],status='EXECUTING')]
        flow.tick('DELIVERY-1')
        self.assertEqual(sum(p=='/rpc/task/append' for p,_ in self.calls),1)
        self.assertFalse(any(p=='/rpc/task/continue' for p,_ in self.calls))

    def test_container_type_endpoint_returns_named_server_types(self):
        result=self.client.get('/api/container-types')
        self.assertEqual(result.status_code,200,result.json)
        self.assertEqual(result.json,self.types)
        self.assertEqual(self.calls[-1],('/rpc/container/type',None))

    def test_p2g_uses_selected_pick_configuration_not_hardcoded_pick(self):
        self.route_setup()
        with patch('lothar_auth.LotharAuth.status',return_value={'loggedIn':True}):
            response=self.post(deliveryMode='p2g',configId='DEF-P2G-PICK',waypoints=['via1'])
        self.assertEqual(response.status_code,200,response.json)
        creates=[b for p,b in self.calls if p=='/rpc/task/create']
        self.assertEqual(creates[0]['configId'],'DEF-P2G-PICK')

    def test_missing_append_hook_blocks_before_any_pick_task_is_created(self):
        self.route_setup();self.invalid_pick_config=True
        with patch('lothar_auth.LotharAuth.status',return_value={'loggedIn':True}):
            response=self.post(deliveryMode='p2g',configId='DEF-P2G-PICK',waypoints=['via1'])
        self.assertEqual(response.status_code,400,response.json)
        self.assertFalse(response.json['submitted'])
        self.assertTrue(response.json['retryable'])
        self.assertIn('Append Task Hook',response.json['error'])
        self.assertFalse(any(p in ('/rpc/task/create','/rpc/task/append') for p,_ in self.calls))

    def test_p2g_missing_invalid_or_removed_type_never_creates(self):
        self.route_setup()
        for value in [None,True,False,'7',7.5,-1,2147483648,999]:
            with self.subTest(value=value):
                response=self.post(deliveryMode='p2g',waypoints=['via1'],containerTypeId=value)
                self.assertEqual(response.status_code,400,response.json)
                self.assertFalse(response.json['submitted'])
                self.assertTrue(response.json['retryable'])
                self.assertIn('컨테이너 타입',response.json['error'])
        self.assertFalse(any(p=='/rpc/task/create' for p,_ in self.calls))

    def test_type_lookup_failure_empty_or_malformed_catalogue_blocks_create(self):
        self.route_setup()
        self.type_error=URLError('offline')
        response=self.post(deliveryMode='p2g',waypoints=['via1'])
        self.assertEqual(response.status_code,502,response.json)
        self.assertFalse(response.json['submitted'])
        self.type_error=None
        for rows in [[],{},[None],[dict(containerTypeId=True,name='bad')],
                     [dict(containerTypeId=7,name='')],self.types+[self.types[0]]]:
            self.types=rows
            response=self.post(deliveryMode='p2g',waypoints=['via1'])
            self.assertEqual(response.status_code,400,response.json)
        self.assertFalse(any(p=='/rpc/task/create' for p,_ in self.calls))

    def test_type_zero_is_preserved_and_type_change_is_not_same_idempotent_request(self):
        self.route_setup()
        with patch('lothar_auth.LotharAuth.status',return_value={'loggedIn':True}):
            response=self.post(deliveryMode='p2g',waypoints=['via1'],containerTypeId=0)
            changed=self.post(deliveryMode='p2g',waypoints=['via1'],containerTypeId=7)
        self.assertEqual(response.status_code,200,response.json)
        self.assertEqual(response.json['containerTypeId'],0)
        self.assertEqual(changed.status_code,409,changed.json)
        writes=[b for p,b in self.calls if p=='/rpc/task/create']
        self.assertEqual(len(writes),1)
        self.assertEqual(writes[0]['containerTypeId'],0)
        self.assertTrue(any(p=='/rpc/container/type' for p,_ in self.calls))

    def test_p2g_invalid_routes_and_missing_configuration_never_create(self):
        with patch('lothar_auth.LotharAuth.status', return_value={'loggedIn': True}):
            for changes in [dict(deliveryMode='p2g', waypoints=[]), dict(deliveryMode='p2g', waypoints=['a1']), dict(deliveryMode='p2g', waypoints=['NOT-IN-MAP']), dict(deliveryMode='p2g', waypoints=['a3']), dict(waypoints=['a3'])]:
                response = self.post(**changes)
                self.assertEqual(response.status_code, 400, response.json)
        self.assertFalse(any(p == '/rpc/task/create' for p, _ in self.calls))

    def test_p2g_partial_creation_is_uncertain_and_cannot_be_retried(self):
        self.configs.append(dict(name='pick'))
        self.map_data['mapDataList'].append(dict(dataCode='500100', dataType=1))
        with patch('lothar_auth.LotharAuth.status', return_value={'loggedIn': True}):
            response = self.post(deliveryMode='p2g', waypoints=['via1'])
            self.assertEqual(response.status_code, 200, response.json)
            self.assertTrue(response.json['routePending'])
            flow=self.app.extensions['waypoint_flow']
            row=flow.row('DELIVERY-1')
            self.assertEqual(row['state'],'preparing')
            flow.save('DELIVERY-1','preparing',row['progress']|dict(deadline=0),'')
            flow.tick('DELIVERY-1')
            row=flow.row('DELIVERY-1')
            self.assertEqual(row['progress']['failureStage'],'hook_timeout')
            self.assertFalse(row['progress']['appendSubmitted'])
            self.assertIn('append는 전송하지 않았습니다',row['message'])
            self.assertEqual(self.post(deliveryMode='p2g', waypoints=['via1']).status_code, 200)
        self.assertEqual(sum(p == '/rpc/task/create' for p, _ in self.calls), 1)
        self.assertFalse(any(p == '/rpc/task/continue' for p, _ in self.calls))

    def test_empty_pick_and_full_drop(self):
        self.storages[0]['carrierId'] = None
        self.assert_blocked('화물이 없습니다')
        self.storages[0]['carrierId'] = 'BOX'
        self.storages[1]['carrierId'] = 'OTHER'
        self.assert_blocked('이미 화물이 있습니다')

    def test_lock_at_either_end(self):
        self.assert_blocked('Pick 워크벤치 a3에 Lock', pick='a3')
        self.assert_blocked('Drop 워크벤치 a4에 Lock', drop='a4')

    def test_missing_or_ambiguous_or_invalid_status_fails_closed(self):
        original = copy.deepcopy(self.storages)
        variants = [[], {}, original + [original[0]],
                    [dict(name='a1', lockStatus='unlock'), original[1]],
                    [dict(name='a1', carrierId='BOX'), original[1]],
                    [dict(name='a1', carrierId='BOX', lockStatus='unexpected'), original[1]],
                    [dict(name='a1', carrierId=False, lockStatus='unlock'), original[1]]]
        for variant in variants:
            with self.subTest(variant=variant):
                self.storages = variant
                self.assert_blocked('상태')

    def test_failed_read_does_not_use_last_success_and_same_id_can_retry(self):
        # Prime the viewer's shared status cache with a successful response.
        snapshot = self.client.get('/api/storage?name=M')
        self.assertEqual(snapshot.status_code, 200)
        self.assertIsNone(snapshot.json['error'])
        self.read_error = URLError('offline')
        self.assert_blocked('offline')
        self.read_error = None
        self.storages[0]['carrierId'] = None
        self.assert_blocked('화물이 없습니다')
        self.storages[0]['carrierId'] = 'BOX'
        self.assertEqual(self.post().status_code, 200)

    def test_area_accepts_one_eligible_member_and_keeps_area_name(self):
        self.storages[2].pop('lockStatus')  # Unknown members do not hide a known usable member.
        response = self.post(pick='A', drop='B')
        self.assertEqual(response.status_code, 200, response.json)
        self.assertEqual(self.calls[-1][1]['targets'], ['A', 'B'])

    def test_area_empty_full_locked_and_unknown(self):
        self.storages[0]['carrierId'] = self.storages[2]['carrierId'] = None
        self.assert_blocked('Pick Area A에 출고할 화물이 없습니다', pick='A', drop='B')
        self.storages[0]['carrierId'] = 'BOX'
        self.storages[0]['lockStatus'] = 'lock'
        self.assert_blocked('모두 Lock', pick='A', drop='B')
        self.storages[0]['lockStatus'] = 'unlock'
        self.storages[1]['carrierId'] = self.storages[3]['carrierId'] = 'BOX'
        self.assert_blocked('빈자리가 없습니다', pick='A', drop='B')
        self.storages[1]['carrierId'] = None
        self.storages[1]['lockStatus'] = 'lock'
        self.assert_blocked('모두 Lock', pick='A', drop='B')
        self.storages[1].pop('carrierId')
        self.assert_blocked('상태 확인 불가', pick='A', drop='B')

    def test_area_fallback_queries_members_then_fresh_map_snapshot(self):
        self.map_data['mapAreaList'][1].pop('allPoints')
        self.assertEqual(self.post(drop='B').status_code, 200)
        self.assertIn(('/rpc/storage/info', {'areaNames': ['B']}), self.calls)
        self.assertEqual(self.calls[-2][1], {'mapNames': ['M']})

    def test_invalid_area_members_never_dispatch(self):
        self.map_data['mapAreaList'][1]['allPoints'] = ['not-on-this-map']
        self.assert_blocked('지도에서 확인할 수 없습니다', drop='B')

    def test_success_replay_and_changed_payload_same_id(self):
        one = self.post()
        count = len(self.calls)
        self.assertEqual(self.post().json, one.json)
        self.assertEqual(len(self.calls), count)
        self.assertEqual(self.post(drop='B').status_code, 409)

    def test_unknown_dispatch_blocks_new_id_for_same_operation(self):
        self.create_error = URLError('lost response')
        response = self.post()
        self.assertEqual(response.status_code, 502)
        self.assertIs(response.json['submitted'], True)
        self.assertIs(response.json['retryable'], False)
        duplicate = self.post(taskId='DELIVERY-2')
        self.assertEqual(duplicate.status_code, 409)
        self.assertIn('DELIVERY-1', duplicate.json['error'])
        self.assertEqual(sum(path == '/rpc/task/create' for path, _ in self.calls), 1)

    def test_concurrent_clicks_same_or_new_id_only_dispatch_once(self):
        self.entered, self.release = threading.Event(), threading.Event()
        result = []
        def send():
            with self.app.test_client() as client:
                result.append(client.post('/api/tasks', json=self.body))
        worker = threading.Thread(target=send)
        worker.start()
        try:
            self.assertTrue(self.entered.wait(3))
            self.assertEqual(self.post().status_code, 409)
            self.assertEqual(self.post(taskId='OTHER-TAB').status_code, 409)
        finally:
            self.release.set()
            worker.join(5)
        self.assertFalse(worker.is_alive())
        self.assertEqual(result[0].status_code, 200)
        self.assertEqual(sum(path == '/rpc/task/create' for path, _ in self.calls), 1)
