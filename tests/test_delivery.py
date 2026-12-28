import copy
import io
import json
import tempfile
import threading
import unittest
from urllib.error import URLError
from unittest.mock import patch

from app import create_app


class DeliveryTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.app = create_app(self.temp.name)
        self.client = self.app.test_client()
        self.client.post('/api/settings', json={'host': 'example.local'})
        self.body = dict(sample=False, mapName='M', pick='a1', drop='a2', configId='DEF', mode='single', taskId='DELIVERY-1')
        self.storages = [dict(name=name, carrierId=carrier, lockStatus=lock) for name, carrier, lock in
                         [('a1', 'BOX', 'unlock'), ('a2', None, 'unlock'), ('a3', 'BOX-2', 'lock'), ('a4', '', 'lock')]]
        self.map_data = dict(mapDataList=[dict(dataCode=str(i), dataType=40, storageList=[dict(name=s['name'])])
                                         for i, s in enumerate(self.storages)],
                             mapAreaList=[dict(areaName='A', allPoints=['a1', 'a3']), dict(areaName='B', allPoints=['a2', 'a4'])])
        self.calls = []
        self.read_error = None
        self.create_error = None
        self.entered = self.release = None

        owner = self
        class Opener:
            def open(self, req, timeout):
                path = req.full_url.split(':7777')[1]
                payload = json.loads(req.data) if req.data else None
                owner.calls.append((path, payload))
                if path == '/rpc/map/info':
                    value = owner.map_data
                elif path == '/rpc/task/config':
                    value = [{'name': 'DEF'}]
                elif path == '/rpc/storage/info':
                    if owner.read_error:
                        raise owner.read_error
                    value = owner.storages
                    if payload.get('areaNames'):
                        value = [s for s in value if s['name'] in ['a2', 'a4']]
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
        return self.client.post('/api/tasks', json=self.body | changes)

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
