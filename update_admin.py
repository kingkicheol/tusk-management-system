"""Browser-specific update administrator sessions; secrets stay on the server."""
import hmac
import os
import secrets
import threading
import time
from pathlib import Path

from update_client import UpdateClientError

COOKIE_NAME = 'tms_update_session'
SESSION_SECONDS = 30 * 60


class UpdateAdmin:
    def __init__(self):
        self.lock = threading.RLock()
        self.sessions = {}
        self.failures = 0
        self.retry_after = 0

    @staticmethod
    def configured():
        return bool(os.environ.get('TMS_UPDATE_ADMIN_USERNAME', '').strip() and os.environ.get('TMS_UPDATE_ADMIN_PASSWORD', ''))

    def _session(self, token):
        now = time.time()
        self.sessions = {key:value for key,value in self.sessions.items() if value['expiresAt'] > now}
        return self.sessions.get(token) if isinstance(token, str) and len(token) <= 128 else None

    def status(self, token):
        with self.lock:
            session = self._session(token)
            return dict(configured=self.configured(), loggedIn=bool(session),
                        expiresAt=session['expiresAt'] if session else None,
                        csrfToken=session['csrfToken'] if session else '')

    def login(self, username, password, old_token=None):
        with self.lock:
            if not self.configured():
                raise UpdateClientError('서버 .env에 TMS_UPDATE_ADMIN_USERNAME과 TMS_UPDATE_ADMIN_PASSWORD를 설정하세요.', 503)
            now = time.monotonic()
            if now < self.retry_after:
                raise UpdateClientError('로그인 시도가 많습니다. 잠시 후 다시 시도하세요.', 429)
            if self.retry_after:
                self.failures, self.retry_after = 0, 0
            valid_input = isinstance(username, str) and isinstance(password, str) and len(username) <= 128 and len(password) <= 4096
            valid_user = valid_input and hmac.compare_digest(username.strip().encode(), os.environ.get('TMS_UPDATE_ADMIN_USERNAME', '').strip().encode())
            valid_password = valid_input and hmac.compare_digest(password.encode(), os.environ.get('TMS_UPDATE_ADMIN_PASSWORD', '').encode())
            if not (valid_user and valid_password):
                self.failures += 1
                if self.failures >= 5:
                    self.retry_after = now + 60
                raise UpdateClientError('관리자 ID 또는 비밀번호를 확인하세요.', 401)
            self.failures, self.retry_after = 0, 0
            self._session(old_token)
            if old_token:
                self.sessions.pop(old_token, None)
            if len(self.sessions) >= 64:
                self.sessions.pop(next(iter(self.sessions)))
            token = secrets.token_urlsafe(32)
            self.sessions[token] = dict(expiresAt=time.time()+SESSION_SECONDS, csrfToken=secrets.token_urlsafe(24))
            return token, self.status(token)

    def require(self, token, csrf):
        with self.lock:
            session = self._session(token)
            if not session:
                raise UpdateClientError('업데이트 관리자 로그인이 필요합니다.', 401)
            if not isinstance(csrf, str) or not hmac.compare_digest(csrf.encode(), session['csrfToken'].encode()):
                raise UpdateClientError('업데이트 인증을 다시 확인하세요.', 403)

    def logout(self, token):
        with self.lock:
            self.sessions.pop(token, None)

    @staticmethod
    def internal_key():
        try:
            with Path(os.environ.get('TMS_UPDATER_KEY_FILE', '/run/tms-updater/web.key')).open() as source:
                raw = source.read(258)
            key = raw.strip()
            if len(raw) >= 258 or not 32 <= len(key) <= 256 or '\r' in key or '\n' in key:
                raise ValueError()
            return key
        except (OSError, ValueError):
            raise UpdateClientError('서버 내부 업데이트 인증이 준비되지 않았습니다. 새 TAR의 install.sh를 실행하세요.', 503) from None
