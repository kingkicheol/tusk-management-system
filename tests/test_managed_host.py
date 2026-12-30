import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from app import create_app


class ManagedHostTests(unittest.TestCase):
    def test_auto_login_hides_entire_card_before_first_auth_request(self):
        hidden = '<section id="lothar-auth-card" class="lothar-auth-card" aria-labelledby="lothar-auth-heading" hidden>'
        with tempfile.TemporaryDirectory() as directory, patch.dict(os.environ, {
            'LOTHAR_LOGIN_HOST':'lothar.local', 'LOTHAR_USERNAME':'operator', 'LOTHAR_PASSWORD':'private-password'
        }):
            client = create_app(directory).test_client()
            html = client.get('/').get_data(as_text=True)
            self.assertIn(hidden, html)
            self.assertNotIn('private-password', html)
            with patch.dict(os.environ, {'LOTHAR_PASSWORD':''}):
                self.assertNotIn(hidden, client.get('/').get_data(as_text=True))

    def test_environment_host_connects_without_saved_settings_or_credentials(self):
        with tempfile.TemporaryDirectory() as directory, patch.dict(os.environ, {'LOTHAR_LOGIN_HOST':' 192.168.29.200 '}):
            client = create_app(directory).test_client()
            packet = client.get('/api/settings').json
            self.assertEqual(packet['host'], '192.168.29.200')
            self.assertTrue(packet['hostManaged'])
            self.assertIn('<form id="server-form" hidden>', client.get('/').get_data(as_text=True))
            self.assertFalse((Path(directory)/'settings.json').exists())

    def test_managed_host_cannot_be_changed_but_background_settings_can(self):
        with tempfile.TemporaryDirectory() as directory, patch.dict(os.environ, {'LOTHAR_LOGIN_HOST':'lothar.local'}):
            client = create_app(directory).test_client()
            for host in ('other.local', '', None):
                reply = client.post('/api/settings', json={'host':host, 'hostManaged':False})
                self.assertEqual(reply.status_code, 400)
                self.assertIn('LOTHAR_LOGIN_HOST', reply.json['error'])
            reply = client.post('/api/settings', json={'originX':2, 'hostManaged':False})
            self.assertEqual(reply.status_code, 200)
            self.assertEqual(reply.json['host'], 'lothar.local')
            self.assertTrue(reply.json['hostManaged'])
            self.assertEqual(reply.json['originX'], 2)
            self.assertNotIn('hostManaged', json.loads((Path(directory)/'settings.json').read_text()))

    def test_environment_overrides_saved_host_without_overwriting_fallback(self):
        with tempfile.TemporaryDirectory() as directory, patch.dict(os.environ, {'LOTHAR_LOGIN_HOST':''}):
            client = create_app(directory).test_client()
            client.post('/api/settings', json={'host':'old.local'})
            with patch.dict(os.environ, {'LOTHAR_LOGIN_HOST':'new.local'}):
                self.assertEqual(client.get('/api/settings').json['host'], 'new.local')
                client.post('/api/settings', json={'resolution':0.04})
            packet = client.get('/api/settings').json
            self.assertEqual(packet['host'], 'old.local')
            self.assertFalse(packet['hostManaged'])
            self.assertNotIn('<form id="server-form" hidden>', client.get('/').get_data(as_text=True))
            client.post('/api/settings', json={'host':'editable.local'})
            self.assertEqual(client.get('/api/settings').json['host'], 'editable.local')

    def test_invalid_environment_address_is_rejected(self):
        for host in ('http://lothar.local:5555', 'lothar.local/path', 'lothar.local\\evil'):
            with self.subTest(host=host), tempfile.TemporaryDirectory() as directory, patch.dict(os.environ, {'LOTHAR_LOGIN_HOST':host}):
                client = create_app(directory).test_client()
                self.assertEqual(client.get('/api/settings').status_code, 400)


if __name__ == '__main__':
    unittest.main()
