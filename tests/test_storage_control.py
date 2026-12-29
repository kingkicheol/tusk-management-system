import tempfile
import unittest
from unittest.mock import Mock, patch

from app import create_app
from storage_control import StorageControl


class StorageControlTests(unittest.TestCase):
    def setUp(self):
        self.cfg = dict(host='server', port=7777, scheme='http')
        self.row = dict(id=201, name='a1', tkMapId=5, lockStatus='unlock')
        self.rows = [self.row]
        self.rpc = Mock(side_effect=self.query)
        self.control = StorageControl(lambda: self.cfg, self.rpc)
        self.body = dict(sample=False, mapName='M', name='a1', kind='workbench', action='lock')

    def query(self, path, body, cfg):
        if path == '/rpc/map/info':
            return dict(id=5, mapDataList=[dict(dataType=40, dataCode='500403', storageList=[dict(name='a1')])])
        if path == '/tkmap/mapStorage/data':
            return self.rows
        if path == '/tkmap/mapStorage/status':
            self.row['lockStatus'] = body['lockStatus']
            return None
        raise AssertionError(path)

    def writes(self):
        return [c for c in self.rpc.call_args_list if c.args[0] == '/tkmap/mapStorage/status']

    def test_uses_storage_id_not_point_id_or_name_and_fresh_state_prevents_repeat(self):
        self.assertTrue(self.control.change(self.body)['changed'])
        self.assertEqual(self.writes()[0].args[1], dict(ids=[201], lockStatus='lock'))
        self.assertFalse(self.control.change(self.body)['changed'])
        self.assertEqual(len(self.writes()), 1)
        self.control.change(self.body | {'action': 'unlock'})
        self.assertEqual(self.writes()[1].args[1], dict(ids=[201], lockStatus='unlock'))

    def test_invalid_target_unknown_state_wrong_map_and_duplicate_names_do_not_write(self):
        for change in [dict(sample=True), dict(kind='area'), dict(name='500403'), dict(action='bad')]:
            with self.assertRaises(ValueError):
                self.control.change(self.body | change)
        for row in [self.row | {'id': None}, self.row | {'tkMapId': 7}, self.row | {'lockStatus': None}]:
            self.rows = [row]
            with self.assertRaises(ValueError):
                self.control.change(self.body)
        self.rows = [self.row, dict(self.row)]
        with self.assertRaises(ValueError):
            self.control.change(self.body)
        self.assertEqual(self.writes(), [])

    def test_http_requires_login_and_same_origin_and_never_retries_timeout(self):
        with tempfile.TemporaryDirectory() as directory:
            client = create_app(directory).test_client()
            with patch('lothar_auth.LotharAuth.status', return_value={'loggedIn': False}), patch.object(StorageControl, 'change') as change:
                self.assertEqual(client.post('/api/storage/lock', json=self.body).status_code, 401)
                change.assert_not_called()
            with patch('lothar_auth.LotharAuth.status', return_value={'loggedIn': True}), patch.object(StorageControl, 'change', side_effect=TimeoutError) as change:
                self.assertEqual(client.post('/api/storage/lock', json=self.body, headers={'Origin': 'https://other.example'}).status_code, 403)
                reply = client.post('/api/storage/lock', json=self.body)
                self.assertEqual(reply.status_code, 502)
                self.assertTrue(reply.json['submitted'])
                change.assert_called_once()
