import io
import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, patch
from urllib.error import HTTPError
from urllib.parse import urlsplit

from app import create_app
from lothar_auth import LotharAuth, AuthError, auth_request, lothar_web_url


class LotharAuthTests(unittest.TestCase):
    def setUp(self):
        self.cfg = dict(host='lothar.local', port=7777, scheme='http', timeout=8)
        self.transport = Mock(return_value={'code': 200, 'token': 'private-token', 'user': {'username': 'operator'}})
        self.auth = LotharAuth(lambda: dict(self.cfg), self.transport)

    def test_login_exact_protocol_and_redacted_status(self):
        packet = self.auth.login(' operator ', ' secret password ')
        self.assertEqual(self.transport.call_args_list[0].args, (self.cfg, '/login', {'username': 'operator', 'password': ' secret password '}))
        self.transport.assert_called_with(self.cfg, '/getInfo', token='private-token')
        self.assertTrue(packet['loggedIn'])
        self.assertEqual(packet['username'], 'operator')
        self.assertNotIn('private-token', json.dumps(packet))
        self.assertNotIn('password', json.dumps(packet))
        self.assertEqual(self.auth.token(self.cfg), 'private-token')
        self.assertFalse(any('password' in key.lower() for key in self.auth.__dict__))

    def test_invalid_credentials_and_malformed_response_are_redacted(self):
        for result in [{'code': 401, 'msg': 'wrong secret-password'}, {'code': 200}, {'code': 200, 'token': 'bad\r\ntoken'}]:
            self.transport.return_value = result
            with self.assertRaises(AuthError) as exc:
                self.auth.login('user', 'secret-password')
            self.assertNotIn('secret-password', str(exc.exception))
            self.assertFalse(self.auth.status()['loggedIn'])
        self.transport.side_effect = OSError('secret-password')
        with self.assertRaises(AuthError) as exc:
            self.auth.login('user', 'secret-password')
        self.assertNotIn('secret-password', str(exc.exception))

    def test_host_change_and_restart_discard_memory_session(self):
        with patch.dict(os.environ, {}, clear=True):
            self.auth.login('user', 'pw')
            restarted = LotharAuth(lambda: self.cfg, self.transport)
            self.assertFalse(restarted.status()['loggedIn'])
            self.cfg['host'] = 'another.local'
            self.assertEqual(self.auth.token(self.cfg), '')
            self.cfg['host'] = 'lothar.local'
            self.assertEqual(self.auth.token(self.cfg), '')

    def test_logout_clears_token_even_if_upstream_unreachable(self):
        self.auth.login('user', 'pw')
        self.transport.side_effect = TimeoutError()
        self.assertFalse(self.auth.logout()['configured'])
        self.transport.assert_called_with(self.cfg, '/logout', token='private-token')
        self.assertEqual(self.auth.token(self.cfg), '')

    def test_expiry_check_does_not_auto_login_and_old_401_cannot_clear_new_token(self):
        self.auth.login('user', 'pw')
        self.transport.return_value = {'code': 401}
        packet = self.auth.status(verify=True)
        self.assertTrue(packet['expired'])
        self.assertFalse(packet['loggedIn'])
        self.assertEqual([c.args[1] for c in self.transport.call_args_list], ['/login', '/getInfo', '/getInfo'])
        self.transport.return_value = {'code': 200, 'token': 'new-token', 'user': {'username': 'operator'}}
        self.auth.login('user', 'pw')
        self.auth.invalidate(self.cfg, 'private-token')
        self.assertTrue(self.auth.status()['loggedIn'])

    def test_get_info_validation_is_cached_and_forbidden_is_not_expiry(self):
        self.auth.login('user', 'pw')
        self.transport.return_value = {'code': 200, 'user': {'username': 'operator'}}
        self.assertEqual(self.auth.status(verify=True)['username'], 'operator')
        self.auth.status(verify=True)
        self.assertEqual(self.transport.call_count, 3)
        self.auth._next_check = 0
        self.transport.side_effect = HTTPError('http://lothar.local/getInfo', 403, 'Forbidden', {}, None)
        self.assertTrue(self.auth.status(verify=True)['loggedIn'])

    def test_late_login_response_after_logout_is_not_saved(self):
        def reply(*args):
            self.auth.logout()
            return {'code': 200, 'token': 'late-token'}
        self.transport.side_effect = reply
        with self.assertRaises(AuthError):
            self.auth.login('user', 'pw')
        self.assertFalse(self.auth.status()['loggedIn'])

    def test_environment_token_fallback_is_overridden_by_login_and_logout(self):
        with patch.dict(os.environ, {'LOTHAR_API_TOKEN': 'environment-token'}):
            self.assertEqual(self.auth.token(self.cfg), 'environment-token')
            self.assertEqual(self.auth.status()['source'], 'environment')
            self.auth.login('user', 'pw')
            self.assertEqual(self.auth.token(self.cfg), 'private-token')
            self.auth.logout()
            self.assertEqual(self.auth.token(self.cfg), '')

    def test_login_input_validation_never_connects(self):
        for user, password in [('', 'pw'), ('u', ''), ('u', None), (123, 'pw'), ('x'*129, 'pw')]:
            with self.assertRaises(AuthError):
                self.auth.login(user, password)
        self.transport.assert_not_called()

    def test_http_login_password_not_persisted_or_returned_and_rpc_uses_token(self):
        calls = []
        class Opener:
            def open(self, req, timeout):
                parsed = urlsplit(req.full_url)
                path = parsed.path.removeprefix('/prod-api')
                if path in ('/login', '/getInfo', '/logout'):
                    assert parsed.port == 5555 and parsed.path.startswith('/prod-api/')
                else:
                    assert parsed.port == 7777
                body = json.loads(req.data) if req.data else None
                calls.append((path, body, req.get_header('Authorization')))
                if path == '/login':
                    result = {'code': 200, 'token': 'test-secret-token'}
                elif path == '/getInfo':
                    result = {'code': 200, 'user': {'username': 'operator'}}
                elif path == '/rpc/map/name':
                    result = {'code': 200, 'data': ['M']}
                else:
                    result = {'code': 200}
                return io.BytesIO(json.dumps(result).encode())
        with tempfile.TemporaryDirectory() as directory:
            client = create_app(directory).test_client()
            client.post('/api/settings', json={'host': 'lothar.local'})
            with patch('lothar_auth.build_opener', return_value=Opener()), patch('urllib.request.build_opener', return_value=Opener()):
                denied = client.post('/api/lothar-auth/login', json={'username': 'u', 'password': 'secret-password'}, headers={'Origin': 'http://other.local'})
                self.assertEqual(denied.status_code, 403)
                self.assertEqual(calls, [])
                reply = client.post('/api/lothar-auth/login', json={'username': 'operator', 'password': 'secret-password'})
                self.assertEqual(reply.status_code, 200)
                self.assertNotIn('test-secret-token', reply.get_data(as_text=True))
                self.assertNotIn('secret-password', reply.get_data(as_text=True))
                self.assertEqual(reply.headers['Cache-Control'], 'no-store')
                self.assertTrue(client.get('/api/lothar-auth').json['loggedIn'])
                self.assertEqual(client.get('/api/maps').json, ['M'])
                self.assertEqual(calls[-1][2], 'Bearer test-secret-token')
                self.assertFalse(client.post('/api/lothar-auth/logout', json={}).json['loggedIn'])
            for path in Path(directory).rglob('*'):
                if path.is_file():
                    raw = path.read_bytes()
                    self.assertNotIn(b'secret-password', raw)
                    self.assertNotIn(b'test-secret-token', raw)

    def test_transport_disables_redirects_and_posts_only_verified_login_fields(self):
        response = io.BytesIO(b'{"code":200,"token":"example"}')
        opener = Mock()
        opener.open.return_value = response
        with patch('lothar_auth.build_opener', return_value=opener) as factory:
            self.assertEqual(auth_request(self.cfg, '/login', {'username':'u','password':'p'})['code'], 200)
        req = opener.open.call_args.args[0]
        self.assertEqual(req.full_url, 'http://lothar.local:5555/prod-api/login')
        self.assertIsNone(factory.call_args.args[0].redirect_request(None, None, None, None, None, None))

    def test_flat_nested_and_bearer_prefixed_tokens_are_verified(self):
        for response in [{'code':200,'data':{'token':'nested'}}, {'code':200,'data':'nested'}, {'code':200,'access_token':'Bearer nested'}, {'code':200,'data':{'accessToken':'nested'}}]:
            with self.subTest(response=response):
                self.transport.side_effect = [response, {'code':200,'data':{'user':{'username':'operator'}}}]
                self.assertTrue(self.auth.login('operator', 'pw')['loggedIn'])
                self.assertEqual(self.auth.token(self.cfg), 'nested')

    def test_tokenless_success_reports_only_structure_not_response_secrets(self):
        self.transport.return_value = {'code':200,'data':{'password':'DO_NOT_PRINT','unknownSecret':'DO_NOT_PRINT'}}
        with self.assertRaises(AuthError) as exc:
            self.auth.login('operator', 'DO_NOT_PRINT')
        self.assertIn('data=객체', str(exc.exception))
        self.assertNotIn('DO_NOT_PRINT', str(exc.exception))
        self.assertFalse(self.auth.status()['loggedIn'])

    def test_unverified_token_is_not_saved_or_reported_as_logged_in(self):
        self.transport.side_effect = [{'code':200,'data':{'token':'invalid-token'}}, {'code':401}]
        with self.assertRaises(AuthError):
            self.auth.login('operator', 'pw')
        self.assertFalse(self.auth.status()['loggedIn'])

    def test_web_gateway_port_override_and_ipv6(self):
        with patch.dict(os.environ, {'LOTHAR_WEB_PORT':'5556'}):
            self.assertEqual(lothar_web_url(self.cfg, '/login'), 'http://lothar.local:5556/prod-api/login')
            self.assertEqual(lothar_web_url(self.cfg | {'host':'::1'}, '/login'), 'http://[::1]:5556/prod-api/login')
        with patch.dict(os.environ, {'LOTHAR_WEB_PORT':'0'}):
            with self.assertRaises(AuthError):
                lothar_web_url(self.cfg, '/login')
