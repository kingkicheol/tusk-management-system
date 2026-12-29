"""One shared upstream robot feed per Flask process, active only while viewed."""
import json
import math
import threading
import time

import websocket


def normalize_robots(message):
    if isinstance(message, dict):
        if message.get('code', 200) != 200:
            raise ValueError(message.get('msg', '로봇 상태 조회 거부'))
        message = message.get('data')
    if not isinstance(message, list):
        raise ValueError('로봇 상태 응답은 배열이어야 합니다.')
    robots = []
    for item in message:
        if not isinstance(item, dict) or item.get('id') is None:
            continue
        try:
            if any(item.get(k) is None or isinstance(item.get(k), bool) or item.get(k)=='' for k in ('x', 'y', 'theta')):
                continue
            pose = {key: float(item[key]) for key in ('x', 'y', 'theta')}
            if not all(math.isfinite(v) for v in pose.values()):
                continue
        except (ValueError, TypeError, KeyError):
            continue
        robots.append({**item, **pose, 'id': str(item['id']), 'mapId': str(item.get('mapId') or '')})
    return robots


class RobotFeed:
    def __init__(self, settings, rpc, token_provider=None):
        self.settings, self.rpc = settings, rpc
        self.token_provider = token_provider
        self.lock = threading.Lock()
        self.thread = None
        self.last_client = 0
        self.key = None
        self.snapshot = self.empty()

    @staticmethod
    def empty():
        return dict(robots=[], receivedAt=0, source='connecting', error=None)

    def read(self):
        cfg = self.settings()
        key = (cfg['host'], cfg['port'], cfg['scheme'])
        with self.lock:
            if self.key != key:
                self.key, self.snapshot = key, self.empty()
            self.last_client = time.monotonic()
            if not self.thread or not self.thread.is_alive():
                self.thread = threading.Thread(target=self._run, daemon=True, name='lothar-robot-feed')
                self.thread.start()
            return dict(self.snapshot)

    def _run(self):
        sock, socket_key, socket_token = None, None, None
        next_ws, delay = 0, 1
        try:
            while True:
                with self.lock:
                    if time.monotonic() - self.last_client > 10:
                        self.thread = None
                        return
                    key = self.key
                cfg = self.settings()
                if key != (cfg['host'], cfg['port'], cfg['scheme']):
                    time.sleep(.2)
                    continue
                if not cfg['host']:
                    time.sleep(1)
                    continue
                if socket_key != key:
                    if sock:
                        sock.close()
                    sock, socket_key, next_ws = None, key, 0
                started = time.monotonic()
                try:
                    import os
                    token = self.token_provider(cfg) if self.token_provider else os.environ.get('LOTHAR_API_TOKEN', '')
                    if token != socket_token:
                        if sock:
                            sock.close()
                        sock, socket_key, next_ws = None, key, 0
                        socket_token = token
                    if not sock and started >= next_ws:
                        try:
                            host = f"[{cfg['host']}]" if ':' in cfg['host'] else cfg['host']
                            headers = []
                            if token:
                                headers = ['Authorization: Bearer '+token]
                            sock = websocket.create_connection(f"ws://{host}:{cfg['port']}/push/robot/info", timeout=3, header=headers)
                        except Exception:
                            next_ws = time.monotonic() + 30
                    if sock:
                        try:
                            sock.send('all_device_info')
                            raw = sock.recv()
                            if len(raw) > 8 * 1024 * 1024:
                                raise ValueError('로봇 응답이 너무 큽니다.')
                            robots = normalize_robots(json.loads(raw))
                            source = 'websocket'
                        except Exception:
                            sock.close()
                            sock, next_ws = None, time.monotonic()+30
                            raise
                    else:
                        robots = normalize_robots(self.rpc('/rpc/robot/status', {}, cfg))
                        source = 'http'
                    with self.lock:
                        if self.key == key:
                            self.snapshot = dict(robots=robots, receivedAt=time.time()*1000, source=source, error=None)
                    delay = 1
                except Exception as exc:
                    with self.lock:
                        if self.key == key:
                            self.snapshot = {**self.snapshot, 'error': str(exc)}
                    delay = min(max(delay*2, 2), 15)
                time.sleep(max(.1, delay-(time.monotonic()-started)))
        finally:
            if sock:
                sock.close()
