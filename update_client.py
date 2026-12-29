"""Narrow Unix-socket proxy; the web container never receives Docker access."""
import http.client
import json
import os
import socket

MAX_UPLOAD = 1024 * 1024 * 1024
ACTIVE_PHASES = {'loading', 'stopping', 'backup', 'switching', 'checking', 'rolling_back', 'recovery_failed'}


class UpdateClientError(ValueError):
    def __init__(self, message, status=503):
        super().__init__(message)
        self.status = status


class UnixHTTPConnection(http.client.HTTPConnection):
    def connect(self):
        if not hasattr(socket,'AF_UNIX'):
            raise OSError('Unix sockets are unavailable on this host')
        self.sock = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        self.sock.settimeout(self.timeout)
        self.sock.connect(self.host)


class UpdateClient:
    def call(self, path, *, stream=None, length=0, key='', payload=None):
        if path not in ('/status', '/authorize', '/upload', '/apply'):
            raise UpdateClientError('지원하지 않는 업데이트 요청입니다.', 400)
        if payload is not None:
            import io
            raw = json.dumps(payload).encode()
            stream, length = io.BytesIO(raw), len(raw)
        if '\r' in key or '\n' in key or len(key) > 256:
            raise UpdateClientError('업데이트 키를 확인하세요.', 400)
        conn = UnixHTTPConnection(os.environ.get('TMS_UPDATER_SOCKET', '/run/tms-updater/control.sock'), timeout=300 if path == '/upload' else 8)
        try:
            conn.putrequest('GET' if path == '/status' else 'POST', path)
            conn.putheader('Content-Length', str(length))
            if key:
                conn.putheader('X-TMS-Update-Key', key)
            conn.endheaders()
            remaining = length
            while remaining:
                chunk = stream.read(min(1024*1024, remaining))
                if not chunk:
                    raise UpdateClientError('업로드 파일이 끝까지 전달되지 않았습니다.', 400)
                conn.send(chunk)
                remaining -= len(chunk)
            response = conn.getresponse()
            raw = response.read(65537)
            if len(raw) > 65536:
                raise UpdateClientError('업데이트 서비스 응답을 확인할 수 없습니다.')
            packet = json.loads(raw)
            if response.status >= 400:
                raise UpdateClientError(packet.get('error', '업데이트 요청이 거부되었습니다.'), response.status)
            return packet
        except UpdateClientError:
            raise
        except (OSError, ValueError, http.client.HTTPException):
            raise UpdateClientError('업데이트 서비스가 연결되지 않았습니다. 서버에서 최초 설치가 필요합니다.') from None
        finally:
            conn.close()

    def status(self):
        try:
            return {'available': True, **self.call('/status')}
        except UpdateClientError as exc:
            return dict(available=False, phase='unavailable', message=str(exc))
