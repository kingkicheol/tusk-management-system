"""Map-scoped, shared storage status cache (three seconds per upstream read)."""
import threading
import time


class StorageFeed:
    def __init__(self, settings, rpc):
        self.settings, self.rpc = settings, rpc
        self.lock = threading.Lock()
        self.cache = {}

    def invalidate(self, name):
        with self.lock:
            for key, value in self.cache.items():
                if key[-1] == name:
                    value['nextRead'] = 0

    def read(self, name):
        cfg = self.settings()
        key = (cfg['host'], cfg['port'], cfg['scheme'], name)
        with self.lock:
            now = time.monotonic()
            previous = self.cache.get(key, {})
            if now < previous.get('nextRead', 0):
                return previous['packet']
            try:
                items = self.rpc('/rpc/storage/info', {'mapNames': [name]}, cfg)
                if not isinstance(items, list):
                    raise ValueError('저장 위치 응답은 배열이어야 합니다.')
                # Missing carrierId is unknown, not an empty workstation.
                storages = [dict(name=s['name'], carrierId=s.get('carrierId'), known='carrierId' in s, lockStatus=s.get('lockStatus'))
                            for s in items if isinstance(s, dict) and isinstance(s.get('name'), str)]
                packet = dict(storages=storages, receivedAt=time.time()*1000, error=None)
                interval = 3
            except Exception as exc:
                packet = {**previous.get('packet', dict(storages=[], receivedAt=0)), 'error': str(exc)}
                interval = 6
            if len(self.cache) >= 32 and key not in self.cache:
                self.cache.pop(next(iter(self.cache)))
            self.cache[key] = dict(packet=packet, nextRead=time.monotonic()+interval)
            return packet
