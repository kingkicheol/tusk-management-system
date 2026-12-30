"""Task cancellation with fresh checks and a persistent record of uncertain sends."""
import json
import sqlite3
import threading
from contextlib import closing


def flags(value):
    if isinstance(value, str):
        try:
            value = json.loads(value)
        except (ValueError, TypeError):
            return set()
    return set(value) if isinstance(value, list) and all(isinstance(v, str) for v in value) else set()


def task_indicator(task):
    marks = flags(task.get('additionalFlag'))
    if 'C' in marks or task.get('status') in ('CANCELED', 'CANCELLED'):
        return 'red', '취소'
    if 'F' in marks:
        return 'red', '강제완료'
    return {'CREATED': ('yellow', '대기 중'), 'EXECUTING': ('blue', '진행 중'),
            'COMPLETED': ('green', '완료')}.get(task.get('status'), ('gray', '상태 미확인'))


def pickup_phase(details, task_id=None):
    """Use explicit Lothar pick actions; unknown custom actions stay unknown."""
    if not isinstance(details, list) or not details or any(not isinstance(d, dict) for d in details):
        return 'unknown'
    if task_id is not None and any(d.get('taskId') is not None and str(d['taskId']) != task_id for d in details):
        return 'unknown'
    pickups = []
    for detail in details:
        actions = detail.get('actionList', [])
        actions = actions if isinstance(actions, list) else []
        if isinstance(detail.get('action'), str):
            actions = actions + [detail['action']]
        if any(isinstance(a, str) and a.upper() in ('PICK', 'PICKUP', 'PICK_UP') for a in actions):
            pickups.append(detail)
    if not pickups or any(d.get('status') not in ('CREATED', 'EXECUTING', 'COMPLETED') for d in pickups):
        return 'unknown'
    if any(d['status'] == 'COMPLETED' for d in pickups):
        return 'picked'
    if any(d['status'] == 'EXECUTING' for d in pickups):
        return 'picking'
    return 'before'


class CancelError(ValueError):
    def __init__(self, message, submitted=False):
        super().__init__(message)
        self.submitted = submitted


class TaskControl:
    def __init__(self, settings, rpc, db_path, rejected_type):
        self.settings, self.rpc, self.db_path, self.rejected_type = settings, rpc, db_path, rejected_type
        self.lock = threading.Lock()
        with closing(sqlite3.connect(db_path)) as db, db:
            db.execute('CREATE TABLE IF NOT EXISTS cancellations (server TEXT, task_id TEXT, state TEXT, PRIMARY KEY(server,task_id))')

    @staticmethod
    def server(cfg):
        return json.dumps([cfg['host'], cfg['port'], cfg.get('scheme', 'http')])

    def state(self, cfg, ident):
        with closing(sqlite3.connect(self.db_path)) as db:
            row = db.execute('SELECT state FROM cancellations WHERE server=? AND task_id=?', (self.server(cfg), ident)).fetchone()
            return row[0] if row else None

    def save_state(self, cfg, ident, state):
        with closing(sqlite3.connect(self.db_path)) as db, db:
            db.execute('INSERT INTO cancellations VALUES (?,?,?) ON CONFLICT(server,task_id) DO UPDATE SET state=excluded.state', (self.server(cfg), ident, state))

    def reason(self, task, cfg, robots=None, details=None, cancel_states=None):
        if task_indicator(task)[0] == 'red' or task['status'] not in ('CREATED', 'EXECUTING'):
            return '완료·취소된 태스크는 취소할 수 없습니다.'
        state = cancel_states.get(task['taskId']) if cancel_states is not None else self.state(cfg, task['taskId'])
        if state in ('pending', 'uncertain', 'accepted'):
            return '이미 취소 요청을 보냈습니다. Lothar에서 결과를 확인해 주세요.'
        # Lothar decides whether the current robot operation can be cancelled.
        # Pickup/load information remains visible, but no longer disables cancel.
        return ''

    def overview(self, packet):
        """Decorate cached summary copies without extra upstream/detail requests."""
        cfg = self.settings()
        with closing(sqlite3.connect(self.db_path)) as db:
            states = dict(db.execute('SELECT task_id,state FROM cancellations WHERE server=?', (self.server(cfg),)))
        result = dict(packet)
        for section, error_key in (('running', 'running'), ('queued', 'next')):
            tasks = [dict(task) for task in packet.get(section, [])]
            for task in tasks:
                reason = self.reason(task, cfg, cancel_states=states)
                if packet.get('errors', {}).get(error_key):
                    reason = '최신 상태를 조회하지 못했습니다.'
                task.update(canCancel=not reason, cancelReason=reason)
            result[section] = tasks
        result['next'] = result['queued'][0] if result['queued'] else None
        return result

    def decorate(self, packet):
        cfg = self.settings()
        tasks = [dict(task) for task in packet['tasks']]
        warning = ''
        try:
            meta = self.rpc('/task/taskLothar/data', {'pageNum': packet['page'], 'pageSize': 20}, cfg)
            if not isinstance(meta, list):
                raise ValueError('invalid metadata')
            by_id = {str(row.get('taskId')): row for row in meta if isinstance(row, dict)}
            for task in tasks:
                row = by_id.get(task['taskId'])
                if row and 'additionalFlag' in row:
                    task['additionalFlag'] = row['additionalFlag']
        except Exception:
            warning = '추가 상태 조회 권한이 없어 과거 취소·강제완료 구분이 제한됩니다.'
        robots = None
        if any(task['status'] == 'EXECUTING' for task in tasks):
            try:
                robots = self.rpc('/rpc/robot/status', {}, cfg)
            except Exception:
                robots = []
        for task in tasks:
            accepted = self.state(cfg, task['taskId']) == 'accepted'
            if accepted:
                task['additionalFlag'] = '["C"]'
            task['indicator'], task['statusLabel'] = task_indicator(task)
            if accepted and task['status'] not in ('COMPLETED', 'CANCELED', 'CANCELLED'):
                task['statusLabel'] = '취소 요청 수락'
            details, phase = None, 'unknown'
            if task['status'] == 'EXECUTING':
                try:
                    details = self.rpc('/task/taskLothar/getTaskDetail', {'taskId': task['taskId']}, cfg)
                except Exception:
                    details = []
                phase = pickup_phase(details, task['taskId'])
                matches = [r for r in (robots or []) if str(r.get('id')) == task.get('robotId') and str(r.get('taskId')) == task['taskId']]
                if len(matches) == 1 and matches[0].get('load') is True:
                    phase = 'loaded'
            task['pickupPhase'] = phase
            task['pickupLabel'] = {'before': '픽업 전', 'picking': '픽업 중', 'picked': '픽업 완료', 'loaded': '적재 중'}.get(phase, '확인 불가' if task['status'] == 'EXECUTING' else '—')
            task['cancelReason'] = self.reason(task, cfg, robots, details)
            task['canCancel'] = not task['cancelReason']
            task['canEdit'] = task['status'] in ('CREATED', 'EXECUTING') and task['indicator'] != 'red' and self.state(cfg, task['taskId']) not in ('pending', 'uncertain', 'accepted')
        return {**packet, 'tasks': tasks, 'warning': warning}

    def current(self, ident, cfg):
        rows = self.rpc('/rpc/task/info', {'taskIdList': [ident], 'pageNum': 1, 'pageSize': 2}, cfg)
        matches = [r for r in rows if isinstance(r, dict) and str(r.get('taskId')) == ident] if isinstance(rows, list) else []
        if len(matches) != 1 or not isinstance(matches[0].get('status'), str):
            raise CancelError('태스크 최신 상태를 확인할 수 없습니다.')
        row = matches[0]
        return dict(taskId=ident, status=row['status'], robotId=str(row.get('agvExc') or ''), additionalFlag=row.get('additionalFlag'))

    def cancel(self, ident):
        cfg = self.settings()
        with self.lock:
            try:
                task = self.current(ident, cfg)
                reason = self.reason(task, cfg)
                if reason:
                    raise CancelError(reason)
                # Re-read so completion/cancellation during preflight never sends.
                task = self.current(ident, cfg)
                reason = self.reason(task, cfg)
                if reason:
                    raise CancelError(reason)
            except CancelError:
                raise
            except Exception:
                raise CancelError('최신 상태 조회에 실패해 취소 요청을 보내지 않았습니다.')
            self.save_state(cfg, ident, 'pending')
            try:
                self.rpc('/rpc/task/cancel', {'taskId': ident}, cfg)
            except self.rejected_type as exc:
                self.save_state(cfg, ident, 'rejected')
                raise CancelError(str(exc))
            except Exception:
                self.save_state(cfg, ident, 'uncertain')
                raise CancelError('취소 결과를 확인하지 못했습니다. Lothar에서 확인해 주세요. 자동 재전송하지 않습니다.', submitted=True)
            self.save_state(cfg, ident, 'accepted')
            return dict(taskId=ident, message='취소 요청이 수락되었습니다.')
