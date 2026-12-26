"""Read-only task context; never guess custom configuration target order."""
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
                    # DEF is documented as pick then drop. Other configurations may use different stages.
                    if task.get('legoName') == 'DEF' and isinstance(task.get('oriText'), str) and isinstance(task.get('destText'), str):
                        self.tasks[str(task['taskId'])] = dict(pick=task['oriText'], drop=task['destText'], robotId=str(task.get('agvExc') or ''))
            except Exception as exc:
                self.error = str(exc)
            self.stamp = time.time()*1000
            self.next_read = time.monotonic()+(6 if self.error else 2)
            return dict(tasks=self.tasks, receivedAt=self.stamp, error=self.error)
