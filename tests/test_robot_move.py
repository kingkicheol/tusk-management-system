import io
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, patch
from urllib.parse import urlsplit

from app import create_app, LotharRejected
from robot_move import RobotMove, MoveError


class RobotMoveTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.cfg = dict(host='test.local', port=7777, scheme='http')
        self.point = dict(dataCode='500225', tkMapId=5, dataType=1, x=1, y=2)
        self.map = dict(id=5, mapId='5', mapDataList=[self.point])
        self.robot = dict(id='34026', mapId='5', offline=False, driving=False, paused=False, fieldViolation=False, operatingMode='AUTOMATIC', agvStat=0, taskId=None)
        self.body = dict(sample=False, requestId='MOVE-1', robotId='34026', dataCode='500225', mapName='M')
        self.rpc = Mock(side_effect=self.query)
        self.service = RobotMove(lambda: self.cfg, self.rpc, Path(self.tmp.name)/'move.db', LotharRejected)

    def query(self, path, body, cfg):
        if path == '/rpc/map/info':
            return self.map
        if path == '/rpc/robot/status':
            return [self.robot]
        if path == '/monitor/client/move':
            return None
        raise AssertionError(path)

    def sends(self):
        return [call for call in self.rpc.call_args_list if call.args[0] == '/monitor/client/move']

    def test_exact_lothar_payload_and_idempotent_retry(self):
        one = self.service.send(self.body | {'tkMapId': 999})
        self.assertEqual(self.sends()[0].args[1], dict(dataCode='500225', tkMapId=5, agvNo='34026'))
        self.assertEqual(one, self.service.send(self.body))
        self.assertEqual(len(self.sends()), 1)
        with self.assertRaises(MoveError):
            self.service.send(self.body | {'dataCode': 'OTHER'})
        with self.assertRaises(MoveError):
            self.service.send(self.body | {'requestId': 'MOVE-2'})
        self.assertEqual(len(self.sends()), 1)

    def test_robot_states_block_without_a_command(self):
        original = dict(self.robot)
        for values in [dict(offline=True), dict(driving=True), dict(taskId='TASK-1'), dict(paused=True), dict(agvStat=129), dict(agvStat=None), dict(fieldViolation=True), dict(operatingMode='MANUAL'), dict(mapId='6'), dict(offline=None)]:
            self.robot = original | values
            with self.subTest(values=values), self.assertRaises(MoveError):
                self.service.send(self.body)
        self.assertEqual(self.sends(), [])

    def test_missing_point_map_mismatch_and_invalid_coordinates(self):
        for key, value in [('dataCode', 'OTHER'), ('tkMapId', 6), ('dataType', 999), ('x', None), ('x', float('nan')), ('isDelete', True)]:
            original = dict(self.point)
            self.point[key] = value
            with self.subTest(key=key, value=value), self.assertRaises(MoveError):
                self.service.send(self.body)
            self.point.clear()
            self.point.update(original)
        self.assertEqual(self.sends(), [])

    def test_workbench_uses_point_id_not_storage_name(self):
        self.point.update(dataType=40, storageList=[dict(name='a1')])
        self.service.send(self.body)
        self.assertEqual(self.sends()[0].args[1]['dataCode'], '500225')

    def test_invalid_sample_input_or_state_query_failure_never_sends(self):
        for body in [None, {}, self.body | {'sample': True}, self.body | {'requestId': ''}, self.body | {'robotId': 34026}]:
            with self.assertRaises(MoveError):
                self.service.send(body)
        self.rpc.side_effect = TimeoutError('network down')
        with self.assertRaises(MoveError) as error:
            self.service.send(self.body)
        self.assertFalse(error.exception.submitted)
        self.assertEqual(self.sends(), [])

    def test_login_rejection_is_retryable_and_not_claimed_accepted(self):
        original = self.query
        def query(path, body, cfg):
            if path == '/monitor/client/move':
                raise LotharRejected('Not Login')
            return original(path, body, cfg)
        self.rpc.side_effect = query
        with self.assertRaises(MoveError) as error:
            self.service.send(self.body)
        self.assertFalse(error.exception.submitted)
        self.assertTrue(error.exception.retryable)
        self.assertIn('인증', str(error.exception))
        self.rpc.side_effect = original
        self.assertEqual(self.service.send(self.body)['robotId'], '34026')

    def test_timeout_prevents_resend_even_after_restart_or_new_request_id(self):
        original = self.query
        def query(path, body, cfg):
            if path == '/monitor/client/move':
                raise TimeoutError('lost reply')
            return original(path, body, cfg)
        self.rpc.side_effect = query
        with self.assertRaises(MoveError) as error:
            self.service.send(self.body)
        self.assertTrue(error.exception.submitted)
        restored = RobotMove(lambda: self.cfg, self.rpc, self.service.db_path, LotharRejected)
        for ident in ['MOVE-1', 'MOVE-2']:
            with self.assertRaises(MoveError):
                restored.send(self.body | {'requestId': ident})
        self.assertEqual(len(self.sends()), 1)

    def test_http_endpoint_origin_payload_and_bearer_forwarding(self):
        owner = self
        calls = []
        class Opener:
            def open(self, req, timeout):
                parsed = urlsplit(req.full_url)
                path = parsed.path.removeprefix('/prod-api')
                if path == '/monitor/client/move':
                    owner.assertEqual(parsed.port, 5555)
                    owner.assertTrue(parsed.path.startswith('/prod-api/'))
                else:
                    owner.assertEqual(parsed.port, 7777)
                calls.append((path, json.loads(req.data)))
                self_token = req.get_header('Authorization')
                owner.assertEqual(self_token, 'Bearer test-token')
                return io.BytesIO(json.dumps(dict(code=200, data=owner.query(path, json.loads(req.data), owner.cfg))).encode())
        with tempfile.TemporaryDirectory() as directory:
            client = create_app(directory).test_client()
            client.post('/api/settings', json=dict(host='test.local'))
            denied = client.post('/api/robot-move', json=self.body, headers={'Origin': 'http://other.local'})
            self.assertEqual(denied.status_code, 403)
            with patch.dict('os.environ', {'LOTHAR_API_TOKEN': 'test-token'}), patch('urllib.request.build_opener', return_value=Opener()):
                response = client.post('/api/robot-move', json=self.body)
            self.assertEqual(response.status_code, 200, response.json)
            self.assertEqual(calls[-1], ('/monitor/client/move', dict(dataCode='500225', tkMapId=5, agvNo='34026')))
