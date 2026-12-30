import io
import json
import os
import tempfile
import threading
import unittest
from concurrent.futures import ThreadPoolExecutor
from http.cookiejar import Cookie, CookieJar
from pathlib import Path
from unittest.mock import Mock, patch
from urllib.parse import urlsplit

from app import create_app
from lothar_auth import LotharAuth


class AutoLoginTests(unittest.TestCase):
    def setUp(self):
        self.env = patch.dict(os.environ, dict(LOTHAR_LOGIN_HOST='lothar.local', LOTHAR_USERNAME='operator', LOTHAR_PASSWORD='secret'), clear=True)
        self.env.start()
        self.addCleanup(self.env.stop)
        self.cfg = dict(host='lothar.local', port=7777, scheme='http', timeout=8)
        self.calls = []
        def transport(cfg, path, payload=None, **kwargs):
            self.calls.append(path)
            if path == '/login':
                self.assertEqual(payload, dict(username='operator', password='secret'))
                return dict(code=200, token='private-token')
            return dict(code=200, user=dict(username='operator'))
        self.transport = Mock(side_effect=transport)
        self.auth = LotharAuth(lambda: dict(self.cfg), self.transport)

    def test_login_and_redaction(self):
        packet = self.auth.status(verify=True)
        self.assertTrue(packet['loggedIn'])
        self.assertTrue(packet['autoLogin'])
        self.assertNotIn('secret', json.dumps(packet))
        self.assertNotIn('private-token', json.dumps(packet))
        self.assertEqual(self.calls.count('/login'), 1)
        self.auth.ensure_login(self.cfg)
        self.assertEqual(self.calls.count('/login'), 1)

    def test_expired_session_reauthenticates_on_status(self):
        self.auth.status(verify=True)
        self.auth._next_auto = self.auth._next_check = 0
        original = self.transport.side_effect
        def expired_once(cfg, path, *args, **kwargs):
            if path == '/getInfo':
                self.transport.side_effect = original
                return dict(code=401)
            return original(cfg, path, *args, **kwargs)
        self.transport.side_effect = expired_once
        self.assertTrue(self.auth.status(verify=True)['loggedIn'])
        self.assertEqual(self.calls.count('/login'), 2)
        self.auth.invalidate(self.cfg, 'old-token')
        self.assertTrue(self.auth.status()['loggedIn'])

    def test_pinned_host_and_missing_configuration_never_send_password(self):
        self.cfg['host'] = 'other.local'
        self.assertFalse(self.auth.status(verify=True)['autoLogin'])
        self.transport.assert_not_called()
        self.cfg['host'] = 'lothar.local'
        for key in ('LOTHAR_PASSWORD', 'LOTHAR_USERNAME', 'LOTHAR_LOGIN_HOST'):
            with patch.dict(os.environ, {key:''}):
                self.auth.ensure_login(self.cfg)
                self.transport.assert_not_called()

    def test_failures_are_throttled_and_redacted(self):
        self.transport.side_effect = OSError('secret')
        for _ in range(4):
            packet = self.auth.status(verify=True)
        self.assertEqual(self.transport.call_count, 1)
        self.assertIn('60', packet['autoLoginError'])
        self.assertNotIn('secret', json.dumps(packet))
        self.assertFalse(packet['loggedIn'])

    def test_logout_pauses_auto_login_until_explicit_login(self):
        self.auth.status(verify=True)
        packet = self.auth.logout()
        self.assertTrue(packet['autoLoginPaused'])
        self.assertFalse(self.auth.status(verify=True)['loggedIn'])
        self.assertEqual(self.calls.count('/login'), 1)
        self.auth.login('operator', 'secret')
        self.assertFalse(self.auth.status()['autoLoginPaused'])

    def test_concurrent_requests_share_one_login(self):
        with ThreadPoolExecutor(max_workers=8) as pool:
            list(pool.map(lambda _: self.auth.ensure_login(self.cfg), range(16)))
        self.assertEqual(self.calls.count('/login'), 1)

    def test_late_automatic_login_after_logout_is_discarded(self):
        entered, release = threading.Event(), threading.Event()
        original = self.transport.side_effect
        def delayed(cfg, path, *args, **kwargs):
            if path == '/login':
                entered.set()
                release.wait(3)
            return original(cfg, path, *args, **kwargs)
        self.transport.side_effect = delayed
        with ThreadPoolExecutor(max_workers=1) as pool:
            pending = pool.submit(self.auth.ensure_login, self.cfg)
            self.assertTrue(entered.wait(3))
            self.auth.logout()
            release.set()
            pending.result(timeout=3)
        self.assertFalse(self.auth.status(verify=True)['loggedIn'])

    def test_cookie_session_is_supported(self):
        jar = CookieJar()
        jar.set_cookie(Cookie(0, 'tusk.session.id', 'private-cookie', None, False, 'lothar.local', False, False, '/', True, False, None, True, None, None, {}))
        self.transport.side_effect = lambda cfg,path,*args,**kwargs: dict(code=200, _session_cookies=jar) if path=='/login' else dict(code=200, user=dict(username='operator'))
        self.assertTrue(self.auth.status(verify=True)['loggedIn'])
        self.assertIs(self.auth.cookies(self.cfg), jar)
        self.assertNotIn('private-cookie', json.dumps(self.auth.status()))

    def test_rpc_uses_automatic_session_without_persisting_credentials_or_replaying(self):
        calls = []
        class Opener:
            def open(inner, req, timeout):
                path = urlsplit(req.full_url).path.removeprefix('/prod-api')
                calls.append(path)
                if path == '/login':
                    result = dict(code=200, token='private-token')
                elif path == '/getInfo':
                    result = dict(code=200, user=dict(username='operator'))
                else:
                    self.assertEqual(req.get_header('Authorization'), 'Bearer private-token')
                    result = dict(code=401, msg='expired')
                return io.BytesIO(json.dumps(result).encode())
        with tempfile.TemporaryDirectory() as directory:
            client = create_app(directory).test_client()
            client.post('/api/settings', json=dict(host='lothar.local'))
            with patch('lothar_auth.build_opener', return_value=Opener()), patch('urllib.request.build_opener', return_value=Opener()):
                client.get('/api/maps')
            self.assertEqual(calls, ['/login', '/getInfo', '/rpc/map/name'])
            for path in Path(directory).rglob('*'):
                if path.is_file():
                    self.assertNotIn(b'secret', path.read_bytes())
                    self.assertNotIn(b'private-token', path.read_bytes())


if __name__ == '__main__':
    unittest.main()
