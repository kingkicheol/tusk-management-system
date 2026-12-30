import json
import os
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import patch

from app import create_app
from update_admin import UpdateAdmin, COOKIE_NAME
from update_client import UpdateClient, UpdateClientError


class UpdateAdminTests(unittest.TestCase):
    def setUp(self):
        env=patch.dict(os.environ,{'TMS_UPDATE_ADMIN_USERNAME':'admin','TMS_UPDATE_ADMIN_PASSWORD':'private-password'})
        env.start();self.addCleanup(env.stop)
        self.admin=UpdateAdmin()

    def test_login_logout_and_expiry(self):
        token,packet=self.admin.login('admin','private-password')
        self.admin.require(token,packet['csrfToken'])
        self.assertNotIn('private-password',json.dumps(packet))
        self.assertNotIn(token,json.dumps(packet))
        with self.assertRaises(UpdateClientError):self.admin.require(token,'wrong')
        self.admin.logout(token)
        with self.assertRaises(UpdateClientError):self.admin.require(token,packet['csrfToken'])
        token,packet=self.admin.login('admin','private-password')
        with patch('update_admin.time.time',return_value=packet['expiresAt']+1):
            self.assertFalse(self.admin.status(token)['loggedIn'])
            with self.assertRaises(UpdateClientError):self.admin.require(token,packet['csrfToken'])

    def test_wrong_password_throttles_and_recovers(self):
        for _ in range(5):
            with self.assertRaises(UpdateClientError) as error:self.admin.login('admin','wrong')
            self.assertEqual(error.exception.status,401)
        with self.assertRaises(UpdateClientError) as error:self.admin.login('admin','private-password')
        self.assertEqual(error.exception.status,429)
        with patch('update_admin.time.monotonic',return_value=time.monotonic()+61):
            self.assertTrue(self.admin.login('admin','private-password')[1]['loggedIn'])

    def test_unconfigured_and_invalid_values_never_authenticate(self):
        for username,password in [(None,None),('admin',None),([],{}),('admin','wrong')]:
            with self.assertRaises(UpdateClientError):self.admin.login(username,password)
        with patch.dict(os.environ,{'TMS_UPDATE_ADMIN_PASSWORD':''}):
            self.assertFalse(self.admin.configured())
            with self.assertRaises(UpdateClientError):self.admin.login('admin','')

    def test_restart_discards_sessions_and_multiple_browsers_remain_independent(self):
        first,packet=self.admin.login('admin','private-password')
        second,_=self.admin.login('admin','private-password')
        self.admin.logout(second)
        self.assertTrue(self.admin.status(first)['loggedIn'])
        self.assertFalse(UpdateAdmin().status(first)['loggedIn'])
        third,_=self.admin.login('admin','private-password',first)
        self.assertFalse(self.admin.status(first)['loggedIn'])
        self.assertTrue(self.admin.status(third)['loggedIn'])

    def test_internal_key_has_no_browser_input_or_unbounded_read(self):
        with tempfile.TemporaryDirectory() as directory:
            path=Path(directory)/'web.key'
            with patch.dict(os.environ,{'TMS_UPDATER_KEY_FILE':str(path)}):
                with self.assertRaises(UpdateClientError):self.admin.internal_key()
                path.write_text('internal-key-'+'x'*32)
                self.assertEqual(self.admin.internal_key(),'internal-key-'+'x'*32)
                path.write_text('x'*300)
                with self.assertRaises(UpdateClientError):self.admin.internal_key()

    def test_http_auth_cookie_csrf_origin_and_password_redaction(self):
        with tempfile.TemporaryDirectory() as directory:
            client=create_app(directory).test_client()
            self.assertFalse(client.get('/api/update/auth').json['loggedIn'])
            bad=client.post('/api/update/auth',json={'username':'admin','password':'private-password'},headers={'Origin':'http://evil'})
            self.assertEqual(bad.status_code,403)
            reply=client.post('/api/update/auth',json={'username':'admin','password':'private-password'})
            self.assertEqual(reply.status_code,200)
            cookie=reply.headers['Set-Cookie']
            for flag in ('HttpOnly','SameSite=Strict','Path=/api/update','Max-Age=1800'):self.assertIn(flag,cookie)
            self.assertNotIn('private-password',reply.get_data(as_text=True))
            self.assertTrue(client.get('/api/update/auth').json['loggedIn'])
            self.assertEqual(client.post('/api/update/apply',json={'jobId':'J'}).status_code,403)
            self.assertEqual(client.delete('/api/update/auth').status_code,403)
            headers={'X-TMS-Update-CSRF':reply.json['csrfToken']}
            with patch.object(UpdateAdmin,'internal_key',return_value='hidden-internal-key'),patch.object(UpdateClient,'call',return_value={'phase':'checking'}):
                self.assertEqual(client.post('/api/update/apply',json={'jobId':'J'},headers=headers).status_code,200)
            self.assertFalse(client.delete('/api/update/auth',headers=headers).json['loggedIn'])
            self.assertFalse(client.get('/api/update/auth').json['loggedIn'])
            for path in Path(directory).rglob('*'):
                if path.is_file():self.assertNotIn(b'private-password',path.read_bytes())

    def test_login_requires_json_and_https_cookie_is_secure(self):
        with tempfile.TemporaryDirectory() as directory:
            client=create_app(directory).test_client()
            self.assertEqual(client.post('/api/update/auth',data='{}').status_code,400)
            self.assertEqual(client.post('/api/update/auth',json={'username':'admin','password':'private-password'},headers={'Sec-Fetch-Site':'cross-site'}).status_code,403)
            reply=client.post('/api/update/auth',json={'username':'admin','password':'private-password'},base_url='https://localhost')
            self.assertIn('Secure',reply.headers['Set-Cookie'])


if __name__=='__main__':unittest.main()
