"""Shared read-only task overview; queue order is a priority-based candidate."""
from datetime import datetime, timedelta, timezone
import math
import threading
import time


def timestamp(value):
    if value is None or isinstance(value, bool):
        return None
    try:
        number = float(value)
    except (TypeError, ValueError):
        try:
            parsed = datetime.fromisoformat(value.replace('Z', '+00:00'))
            number = parsed.replace(tzinfo=parsed.tzinfo or timezone.utc).timestamp() * 1000
        except (TypeError, ValueError, AttributeError):
            return None
    return number if math.isfinite(number) and number >= 0 else None


class TaskOverview:
    PAGE_SIZE = 100
    MAX_PAGES = 20

    def __init__(self, settings, rpc):
        self.settings, self.rpc = settings, rpc
        self.lock = threading.Lock()
        self.key = None
        self.reset()

    def reset(self):
        self.values = dict(completed=None, running=[], next=None, queued=[])
        self.updated = dict(completed=0, running=0, next=0)
        self.errors = {}
        self.next_read = 0
        self.completed_initialized = False
        self.list_cache = {}

    def rows(self, status, cfg, begin=None, only_page=None):
        result, seen = [], set()
        size = 20 if only_page is not None else self.PAGE_SIZE
        pages = [only_page] if only_page is not None else range(1, self.MAX_PAGES + 1)
        for page in pages:
            query = dict(pageNum=page, pageSize=size)
            if status is not None:
                query['status'] = status
            if begin is not None:
                query['endTime4Begin'] = begin
            items = self.rpc('/rpc/task/info', query, cfg)
            if not isinstance(items, list):
                raise ValueError('태스크 목록 응답이 올바르지 않습니다.')
            for item in items:
                if not isinstance(item, dict) or not isinstance(item.get('status'), str) or (status is not None and item.get('status') != status) or not isinstance(item.get('taskId'), (str, int)) or isinstance(item.get('taskId'), bool) or not str(item['taskId']).strip():
                    raise ValueError('태스크 상태 또는 ID를 확인할 수 없습니다.')
                ident = str(item['taskId'])
                if ident in seen:
                    continue
                seen.add(ident)
                priority = item.get('priority')
                priority = float(priority) if isinstance(priority, (int, float)) and not isinstance(priority, bool) and math.isfinite(priority) else None
                result.append(dict(taskId=ident, status=item['status'], additionalFlag=item.get('additionalFlag'),
                                   pick=item.get('oriText') if isinstance(item.get('oriText'), str) else '',
                                   drop=item.get('destText') if isinstance(item.get('destText'), str) else '',
                                   config=item.get('legoName') if isinstance(item.get('legoName'), str) else '',
                                   robotId=str(item.get('agvExc') or ''), priority=priority,
                                   createTime=timestamp(item.get('createTime')), startTime=timestamp(item.get('startTime')),
                                   endTime=timestamp(item.get('endTime'))))
            if only_page is not None or len(items) < size:
                return result
        raise ValueError('태스크가 조회 상한을 초과해 순서를 확인할 수 없습니다.')

    def list_page(self, status, page):
        if status not in (None, 'EXECUTING', 'CREATED', 'COMPLETED') or not 1 <= page <= 10000:
            raise ValueError('태스크 상태 또는 페이지가 올바르지 않습니다.')
        cfg = self.settings()
        key = (cfg['host'], cfg['port'], cfg.get('scheme', 'http'), status, page)
        with self.lock:
            now = time.monotonic()
            self.list_cache = {k: value for k, value in self.list_cache.items() if value[0] > now}
            cached = self.list_cache.get(key)
            if cached:
                return cached[1]
            tasks = self.rows(status, cfg, only_page=page)
            packet = dict(tasks=tasks, page=page, hasMore=len(tasks) == 20, status=status)
            self.list_cache[key] = (time.monotonic() + 3, packet)
            return packet

    def completed(self, cfg):
        previous = self.values['completed']
        if previous:
            anchor = datetime.fromtimestamp(previous['endTime'] / 1000, timezone.utc)
            windows = [anchor - timedelta(days=2)]
        elif self.completed_initialized:
            windows = [datetime.now(timezone.utc) - timedelta(days=2)]
        else:
            now = datetime.now(timezone.utc)
            windows = [now - timedelta(days=n) for n in (2, 14, 90)] + [None]
        for begin in windows:
            # A wide overlap accommodates the upstream server's local-time filter.
            rows = self.rows('COMPLETED', cfg, begin.strftime('%Y-%m-%d %H:%M:%S') if begin else None)
            if any(row['endTime'] is None for row in rows):
                raise ValueError('완료 시간을 확인할 수 없습니다.')
            if rows:
                candidate = max(rows, key=lambda row: (row['endTime'], row['taskId']))
                self.completed_initialized = True
                return max([candidate, previous], key=lambda row: row['endTime']) if previous else candidate
        self.completed_initialized = True
        return previous

    def read(self):
        cfg = self.settings()
        key = (cfg['host'], cfg['port'], cfg.get('scheme', 'http'))
        with self.lock:
            if key != self.key:
                self.reset()
                self.key = key
            if time.monotonic() >= self.next_read:
                self.errors = {}
                for section in ('completed', 'running', 'next'):
                    try:
                        if section == 'completed':
                            value = self.completed(cfg)
                        elif section == 'running':
                            value = sorted(self.rows('EXECUTING', cfg), key=lambda row: (row['startTime'] or row['createTime'] or 0, row['taskId']))
                        else:
                            rows = self.rows('CREATED', cfg)
                            queued = sorted(rows, key=lambda row: (-(row['priority'] if row['priority'] is not None else -math.inf), row['createTime'] if row['createTime'] is not None else math.inf, row['taskId']))
                            value = queued[0] if queued else None
                            self.values['queued'] = queued
                        self.values[section] = value
                        self.updated[section] = time.time() * 1000
                    except Exception as exc:
                        self.errors[section] = str(exc)
                self.next_read = time.monotonic() + (6 if self.errors else 3)
            return {**self.values, 'updatedAt': dict(self.updated), 'errors': dict(self.errors),
                    'queueOrder': 'priority-desc-createTime-asc'}
