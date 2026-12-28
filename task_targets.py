"""Read-only origin/destination context for all executing task configurations."""
import threading
import time


class TaskTargets:
    def __init__(self, settings, rpc):
        self.settings, self.rpc = settings, rpc
        self.lock = threading.Lock()
        self.key, self.next_read, self.tasks, self.error = None, 0, {}, None

    def read(self, robots):
        cfg = self.settings()
        ids = sorted({str(r['taskId']) for r in robots if r.get('taskId') and not r.get('offline')})
        if not ids:
            return dict(tasks={}, receivedAt=time.time()*1000, error=None)
        key = (cfg['host'], cfg['port'], tuple(ids))
        with self.lock:
            if self.key == key and time.monotonic() < self.next_read:
                return dict(tasks=self.tasks, receivedAt=self.stamp, error=self.error)
            self.key, self.tasks, self.error = key, {}, None
            try:
                tasks = self.rpc('/rpc/task/info', {'taskIdList': ids, 'pageNum': 1, 'pageSize': len(ids)}, cfg)
                if not isinstance(tasks, list):
                    raise ValueError('작업 조회 응답이 올바르지 않습니다.')
                for task in tasks:
                    if not isinstance(task, dict) or str(task.get('taskId')) not in ids:
                        continue
                    if task.get('status') != 'EXECUTING':
                        continue
                    # Use the returned endpoints, without filtering by configuration name.
                    pick = task.get('oriText')
                    drop = task.get('destText')
                    pick = pick.strip() if isinstance(pick, str) and pick.strip() else None
                    drop = drop.strip() if isinstance(drop, str) and drop.strip() else None
                    if pick or drop:
                        self.tasks[str(task['taskId'])] = dict(pick=pick, drop=drop, robotId=str(task.get('agvExc') or ''))
            except Exception as exc:
                self.error = str(exc)
            self.stamp = time.time()*1000
            self.next_read = time.monotonic()+(6 if self.error else 2)
            return dict(tasks=self.tasks, receivedAt=self.stamp, error=self.error)
