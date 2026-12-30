"""In-memory Lothar sessions with optional host-bound environment login."""
import json
import os
import threading
import time
from http.cookiejar import CookieJar, DefaultCookiePolicy
from urllib.error import HTTPError
from urllib.request import Request, HTTPRedirectHandler, HTTPCookieProcessor, build_opener


class AuthError(ValueError):
    pass


def login_token(result):
    """Handle flat and enveloped login responses without logging their values."""
    containers = [result]
    data = result.get('data')
    if isinstance(data, dict):
        containers.append(data)
    values = [obj.get(key) for obj in containers for key in ('token', 'accessToken', 'access_token')]
    if isinstance(data, str):
        values.append(data)
    for value in values:
        if not isinstance(value, str) or not value:
            continue
        if value.startswith('Bearer '):
            value = value[7:]
        if value and len(value) <= 16384 and '\r' not in value and '\n' not in value:
            return value
    return ''


def login_shape(result):
    # Report only presence/types of fixed fields. Never retain response values,
    # dynamic keys, credentials, or a token for troubleshooting.
    data = result.get('data')
    return 'token=' + ('문자열' if isinstance(result.get('token'), str) else '없음') + ', data=' + ('객체' if isinstance(data, dict) else '문자열' if isinstance(data, str) else '없음')


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):
        return None


def lothar_web_url(cfg, path):
    """Use the same gateway as Lothar's browser, not the public RPC port."""
    host = cfg['host']
    if not host:
        raise AuthError('먼저 Lothar 서버 주소를 저장하고 연결하세요.')
    if ':' in host:
        host = f'[{host}]'
    try:
        port = int(os.environ.get('LOTHAR_WEB_PORT', '5555'))
        if not 1 <= port <= 65535:
            raise ValueError()
    except (TypeError, ValueError):
        raise AuthError('Lothar 웹 포트 설정을 확인하세요.')
    return f'{cfg["scheme"]}://{host}:{port}/prod-api{path}'


class LotharCookiePolicy(DefaultCookiePolicy):
    def set_ok(self, cookie, request):
        # The observed Lothar gateway issues this HttpOnly session cookie.
        # Do not retain username/password/remember-me cookies.
        return cookie.name == 'tusk.session.id' and super().set_ok(cookie, request)


def auth_request(cfg, path, payload=None, token=None, cookie_jar=None):
    host = cfg['host']
    if not host:
        raise AuthError('먼저 Lothar 서버 주소를 저장하고 연결하세요.')
    if ':' in host:
        host = f'[{host}]'
    headers = {'Accept': 'application/json'}
    if token:
        headers['Authorization'] = 'Bearer ' + token
    body = None
    if payload is not None:
        headers['Content-Type'] = 'application/json;charset=utf-8'
        body = json.dumps(payload, ensure_ascii=False).encode('utf-8')
    req = Request(lothar_web_url(cfg, path), data=body, headers=headers)
    jar = cookie_jar if cookie_jar is not None else CookieJar(policy=LotharCookiePolicy())
    with build_opener(NoRedirect, HTTPCookieProcessor(jar)).open(req, timeout=cfg['timeout']) as response:
        raw = response.read(2 * 1024 * 1024 + 1)
    if len(raw) > 2 * 1024 * 1024:
        raise AuthError('Lothar 인증 응답을 확인할 수 없습니다.')
    result = json.loads(raw)
    if not isinstance(result, dict):
        raise AuthError('Lothar 인증 응답을 확인할 수 없습니다.')
    if path == '/login' and len(jar):
        result['_session_cookies'] = jar
    return result


class LotharAuth:
    def __init__(self, settings, transport=auth_request):
        self.settings, self.transport = settings, transport
        self.lock = threading.RLock()
        self.auto_lock = threading.Lock()
        self._auto_suspended = False
        self._next_auto = 0
        self._auto_error = ''
        self.key = None
        self.generation = 0
        self.clear()

    @staticmethod
    def scope(cfg):
        return (cfg['host'], cfg['port'], cfg['scheme'])

    def clear(self, expired=False):
        self._token, self._username = '', ''
        self._cookies = None
        self._disabled = True
        self._expired = expired
        self._verified = False
        self._next_check = 0
        self.generation += 1

    def bind(self, cfg):
        if self.key != self.scope(cfg):
            self.clear()
            self.key = self.scope(cfg)
            self._disabled = False
            self._auto_suspended = False
            self._next_auto = 0
            self._auto_error = ''

    def auto_configured(self, cfg):
        # Never send the deployment account to an address entered in the UI
        # unless it exactly matches the administrator's configured login host.
        return bool(cfg['host'] and cfg['host'].casefold() == os.environ.get('LOTHAR_LOGIN_HOST', '').strip().casefold()
                    and os.environ.get('LOTHAR_USERNAME', '').strip() and os.environ.get('LOTHAR_PASSWORD', ''))

    def ensure_login(self, cfg):
        with self.auto_lock:
            with self.lock:
                if self.scope(self.settings()) != self.scope(cfg):
                    return
                self.bind(cfg)
                if (not self.auto_configured(cfg) or self._auto_suspended
                        or self._verified or time.monotonic() < self._next_auto):
                    return
                generation = self.generation
                self._next_auto = time.monotonic() + 60
            try:
                self.login(os.environ.get('LOTHAR_USERNAME', ''), os.environ.get('LOTHAR_PASSWORD', ''),
                           _expected=(self.scope(cfg), generation))
            except AuthError:
                with self.lock:
                    if self.key == self.scope(cfg) and self.generation == generation:
                        self._auto_error = '자동 로그인에 실패했습니다. 서버 연결과 .env의 로그인 설정을 확인하세요. 60초 후 다시 시도합니다.'

    def token(self, cfg):
        with self.lock:
            self.bind(cfg)
            return self._token or (os.environ.get('LOTHAR_API_TOKEN', '') if not self._disabled and self._cookies is None else '')

    def cookies(self, cfg):
        with self.lock:
            self.bind(cfg)
            return self._cookies

    def call(self, cfg, path, payload=None, token=None, cookies=None):
        kwargs = {'token': token}
        if cookies is not None:
            kwargs['cookie_jar'] = cookies
        if payload is not None:
            return self.transport(cfg, path, payload, **kwargs)
        return self.transport(cfg, path, **kwargs)

    def invalidate(self, cfg, token, cookies=None):
        with self.lock:
            if self.scope(cfg) == self.key and ((token and token == self.token(cfg)) or (cookies is not None and cookies is self._cookies)):
                self.clear(expired=True)

    def status(self, verify=False):
        cfg = self.settings()
        if verify:
            self.ensure_login(cfg)
        token = self.token(cfg)
        cookies = self.cookies(cfg)
        if verify and (token or cookies is not None):
            with self.lock:
                check = time.monotonic() >= self._next_check
                if check:
                    self._next_check = time.monotonic() + 30
            if check:
                try:
                    result = self.call(cfg, '/getInfo', token=token, cookies=cookies)
                    if result.get('code') == 401:
                        self.invalidate(cfg, token, cookies)
                    elif result.get('code', 200) == 200:
                        user = result.get('user')
                        with self.lock:
                            if self.key == self.scope(cfg) and token == self.token(cfg) and cookies is self._cookies:
                                self._verified = True
                                if isinstance(user, dict) and isinstance(user.get('username'), str):
                                    self._username = user['username']
                except HTTPError as exc:
                    if exc.code == 401:
                        self.invalidate(cfg, token, cookies)
                except Exception:
                    pass
        if verify:
            self.ensure_login(cfg)
        with self.lock:
            # Never attach an old server's authentication state to a new address.
            current = self.settings()
            token = self.token(current)
            configured = bool(token) or self._cookies is not None
            return dict(loggedIn=configured and self._verified, configured=configured,
                        username=self._username, expired=self._expired,
                        source='session' if self._token or self._cookies is not None else 'environment' if token else 'none',
                        autoLogin=self.auto_configured(current), autoLoginPaused=self._auto_suspended,
                        autoLoginError=self._auto_error,
                        host=current['host'], generation=self.generation)

    def login(self, username, password, _expected=None):
        if not isinstance(username, str) or not username.strip() or len(username) > 128:
            raise AuthError('Lothar ID를 입력하세요.')
        if not isinstance(password, str) or not password or len(password) > 4096:
            raise AuthError('Lothar 비밀번호를 입력하세요.')
        cfg = self.settings()
        if not cfg['host']:
            raise AuthError('먼저 Lothar 서버 주소를 저장하고 연결하세요.')
        # A generation check rejects late replies after logout, another login, or
        # a server change, without keeping credentials for automatic retries.
        with self.lock:
            self.bind(cfg)
            if _expected is not None and _expected != (self.scope(cfg), self.generation):
                raise AuthError('연결 또는 로그인 상태가 변경되었습니다. 다시 로그인하세요.')
            generation = self.generation
        try:
            # The shipped UI calls the third API argument with an undefined
            # captcha code, so JSON contains only username and password. Do not
            # add rememberMe flags that are absent from the actual UI request.
            result = self.transport(cfg, '/login', {'username': username.strip(), 'password': password})
        except Exception:
            raise AuthError('Lothar 로그인 응답을 확인하지 못했습니다. 연결 상태를 확인한 뒤 다시 시도하세요.') from None
        finally:
            password = None
        if result.get('code') != 200:
            msg = str(result.get('msg', '')).lower()
            if any(word in msg for word in ('captcha', 'verification code', '验证码')):
                raise AuthError('추가 인증이 필요합니다. Lothar 화면에서 인증 방식을 확인하세요.')
            raise AuthError('Lothar 로그인이 거부되었습니다. ID·비밀번호와 계정 상태를 확인하세요.')
        token = login_token(result)
        cookies = result.pop('_session_cookies', None)
        if not isinstance(cookies, CookieJar) or not len(cookies):
            cookies = None
        if not token and cookies is None:
            raise AuthError('Lothar 로그인 응답에 토큰 또는 세션 쿠키가 없습니다. 응답 구조: ' + login_shape(result))
        try:
            info = self.call(cfg, '/getInfo', token=token, cookies=cookies)
        except Exception:
            raise AuthError('발급된 로그인 정보로 Lothar 계정을 확인하지 못했습니다. 연결 상태를 확인하고 다시 로그인하세요.') from None
        user = info.get('user')
        if not isinstance(user, dict) and isinstance(info.get('data'), dict):
            user = info['data'].get('user')
        if info.get('code', 200) != 200 or not isinstance(user, dict):
            raise AuthError('발급된 로그인 정보로 Lothar 계정 조회가 거부되었습니다. 로그인 응답 형식 또는 인증 설정을 확인해야 합니다.')
        with self.lock:
            if self.scope(self.settings()) != self.scope(cfg) or self.generation != generation:
                raise AuthError('연결 또는 로그인 상태가 변경되었습니다. 다시 로그인하세요.')
            self._token, self._username = token, user.get('username') if isinstance(user.get('username'), str) else username.strip()
            self._cookies = cookies
            self._disabled, self._expired, self._verified = False, False, True
            self._next_check = 0
            self._auto_suspended = False
            self._auto_error = ''
            self.generation += 1
        return self.status()

    def logout(self):
        cfg = self.settings()
        token = self.token(cfg)
        cookies = self.cookies(cfg)
        with self.lock:
            self.clear()
            self._auto_suspended = True
            self._auto_error = ''
        if token or cookies is not None:
            try:
                self.call(cfg, '/logout', token=token, cookies=cookies)
            except Exception:
                pass
        return self.status()
