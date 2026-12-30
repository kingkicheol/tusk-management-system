"""Persistent P-to-G routes; only confirmed arrival hooks can auto-continue."""
import json
import math
import sqlite3
import threading
import time
from urllib.parse import quote
from urllib.error import HTTPError, URLError
from task_control import flags
from p2g_config import validate_append_config


class RouteError(ValueError):
    def __init__(self, message, stage='route', append_sent=False, outcome='not_sent'):
        super().__init__(message)
        self.stage, self.append_sent, self.outcome = stage, append_sent, outcome


def scope(cfg):
    return json.dumps([cfg['host'], cfg['port'], cfg.get('scheme', 'http')])


class WaypointFlow:
    def __init__(self, settings, rpc, db_path, permitted=lambda: True, rejected_type=(), clock=None, sleep=None, preparation_timeout=30):
        self.settings, self.rpc, self.db_path, self.permitted = settings, rpc, db_path, permitted
        self.lock = threading.RLock()
        self.thread_lock = threading.Lock()
        self.rejected_type = rejected_type
        self.clock, self.sleep = clock or time.monotonic, sleep or time.sleep
        self.preparation_timeout = preparation_timeout
        self.thread = None
        with self.db() as db:
            db.execute('CREATE TABLE IF NOT EXISTS waypoint_routes (task_id TEXT PRIMARY KEY, server TEXT, plan TEXT, state TEXT, progress TEXT, message TEXT)')
            # A process may have died after sending but before saving its reply.
            db.execute("UPDATE waypoint_routes SET state='blocked',message='이전 전송 결과를 Lothar에서 확인하세요. 자동 재전송하지 않습니다.' WHERE state IN ('appending','continuing')")
            for ident, raw in db.execute("SELECT task_id,progress FROM waypoint_routes WHERE state='preparing'").fetchall():
                try:
                    progress = json.loads(raw)
                    deadline = progress.get('deadline')
                    safe = (progress.get('appendSubmitted') is False and type(progress.get('initialSteps')) is int
                            and progress['initialSteps'] in (1, 2) and type(deadline) in (int, float)
                            and math.isfinite(deadline) and deadline > time.time())
                except (ValueError, TypeError, AttributeError):
                    safe = False
                # 'appending' is committed BEFORE every append write. A pure
                # preparing row is therefore safe to OBSERVE again, not resend.
                message = ('[Append Hook 대기] 재시작 후 최신 Pick·Hook 상태를 다시 확인합니다. append는 아직 전송하지 않았습니다.' if safe
                           else '[Append Hook 대기] 이전 대기 기록을 확인할 수 없거나 시간이 만료되었습니다. 자동 전송을 중단했습니다. Lothar에서 확인하세요.')
                db.execute('UPDATE waypoint_routes SET state=?,message=? WHERE task_id=?', ('preparing' if safe else 'blocked', message, ident))
            for ident, raw in db.execute("SELECT task_id,progress FROM waypoint_routes WHERE state='armed'").fetchall():
                progress = json.loads(raw)
                progress.pop('arrival', None);progress.pop('since', None)
                db.execute('UPDATE waypoint_routes SET progress=? WHERE task_id=?', (json.dumps(progress), ident))

    def db(self):
        return closing_connection(self.db_path)

    def row(self, ident, cfg=None):
        with self.db() as db:
            row = db.execute('SELECT server,plan,state,progress,message FROM waypoint_routes WHERE task_id=?', (ident,)).fetchone()
        if not row or row[0] != scope(cfg or self.settings()):
            return None
        return dict(server=row[0], plan=json.loads(row[1]), state=row[2], progress=json.loads(row[3]), message=row[4])

    def save(self, ident, state, progress, message):
        with self.db() as db:
            db.execute('UPDATE waypoint_routes SET state=?,progress=?,message=? WHERE task_id=?', (state, json.dumps(progress), message, ident))

    def enqueue(self, ident, cfg, plan, initial_steps=1):
        # Persist before returning from create. Travel can take minutes; it must
        # not keep the HTTP request (or a browser retry) alive until pickup.
        with self.lock:
            with self.db() as db:
                progress = dict(initialSteps=initial_steps, deadline=time.time()+1800, appendSubmitted=False)
                db.execute('INSERT INTO waypoint_routes VALUES (?,?,?,?,?,?)', (ident, scope(cfg), json.dumps(plan), 'preparing', json.dumps(progress), '[Append Hook 대기] 작업 생성 완료 · Pick 완료와 Append Task Hook 대기 확인 중'))

    def append(self, ident, cfg, plan, initial_steps=1):
        """Bounded synchronous runner for callers without the background worker."""
        self.enqueue(ident, cfg, plan, initial_steps)
        try:
            marker = self.wait_initial_detail(ident, cfg, plan[:initial_steps])
            self.send_append(ident, cfg, plan, initial_steps, marker)
        except RouteError as exc:
            with self.lock:
                row = self.row(ident, cfg)
                if row and row['state'] == 'preparing':
                    self.save(ident, 'blocked', dict(failureStage=exc.stage, appendSubmitted=False), str(exc))
            raise
    def send_append(self, ident, cfg, plan, initial_steps, marker):
        with self.lock:
            try:
                self.check_preparing(ident, cfg)
            except RouteError as exc:
                row = self.row(ident, cfg)
                if row and row['state'] == 'preparing':
                    self.save(ident, 'blocked', dict(failureStage=exc.stage, appendSubmitted=False), str(exc))
                raise
            # Re-read at the write boundary: the hook may have been released,
            # completed or replaced since the first observation.
            fresh, _ = self.initial_hook(ident, cfg, plan[:initial_steps], self.rpc)
            self.check_preparing(ident, cfg)
            if fresh != marker:
                return False
            self.save(ident, 'appending', dict(stage='append', appendSubmitted=True), '[경유지 추가] Pick 완료·Append Hook 대기 확인 · append 전송 중')
            try:
                self.rpc('/rpc/task/append', {'taskId': ident, 'taskTargets': [dict(action=p.get('apiAction', p['action']), target=p['target'], wait=p.get('apiWait', p['wait'])) for p in plan[initial_steps:]]}, cfg)
            except self.rejected_type as exc:
                message = '[경유지 추가 거부] Lothar가 append를 거부했습니다: ' + str(exc)[:300] + ' · Pick 태스크는 이미 생성되었습니다. 자동 재전송하지 않습니다.'
                self.save(ident, 'blocked', dict(failureStage='append_rejected', appendSubmitted=True, appendOutcome='rejected'), message)
                raise RouteError(message, 'append_rejected', True, 'rejected') from exc
            except Exception as exc:
                rejected = isinstance(exc, HTTPError) and exc.code in (400, 401, 403, 404, 405, 422, 429)
                stage, outcome = ('append_rejected', 'rejected') if rejected else ('append_uncertain', 'unknown')
                message = (f'[경유지 추가 거부] append 요청이 HTTP {exc.code}로 거부되었습니다.' if rejected else '[경유지 추가 결과 미확인] append를 전송했지만 응답을 확인하지 못했습니다.')
                message += ' Pick 태스크는 이미 생성되었습니다. Lothar에서 확인하세요. 자동 재전송하지 않습니다.'
                self.save(ident, 'blocked', dict(failureStage=stage, appendSubmitted=True, appendOutcome=outcome), message)
                raise RouteError(message, stage, True, outcome) from exc
            self.save(ident, 'armed', dict(continued=initial_steps-1), '경유지·Drop 추가 완료 · 다음 목적지 이동 중')
            return True

    def check_preparing(self, ident, cfg):
        row = self.row(ident)
        if scope(cfg) != scope(self.settings()):
            raise RouteError('[상세 단계 준비 대기] 서버 연결이 변경되어 중단했습니다. append는 전송하지 않았습니다. 기존 서버의 Pick 태스크를 확인하세요.', 'details_wait')
        if not row or row['state'] != 'preparing':
            raise RouteError('[상세 단계 준비 대기] 취소 또는 중단 요청으로 append를 전송하지 않았습니다. 생성된 Pick 태스크를 확인하세요.', 'details_wait')
        if not self.permitted():
            raise RouteError('[상세 단계 준비 대기] TMS 업데이트 중이므로 append를 전송하지 않았습니다. 생성된 Pick 태스크를 확인하세요.', 'details_wait')
        if time.time() >= row['progress'].get('deadline', float('inf')):
            raise RouteError('[Append Hook 대기 시간 초과] 30분 내에 Pick 완료·Append Hook 대기를 확인하지 못했습니다. append는 전송하지 않았습니다. 생성된 Pick 태스크를 확인하세요.', 'hook_timeout')

    def initial_hook(self, ident, cfg, initial, read):
        rows = read('/rpc/task/info', {'taskIdList': [ident], 'pageNum': 1, 'pageSize': 2}, cfg)
        if not isinstance(rows, list) or any(not isinstance(r, dict) for r in rows):
            raise RouteError('[상세 단계 조회] 태스크 상태 응답 형식이 올바르지 않습니다. append는 전송하지 않았습니다.', 'details_lookup')
        matches = [r for r in rows if str(r.get('taskId')) == ident]
        if len(matches) > 1:
            raise RouteError('[상세 단계 검증] Task ID가 중복되어 중단했습니다. append는 전송하지 않았습니다.', 'details_validation')
        if not matches:
            return None, '생성된 Task ID의 조회 반영을 기다리고 있습니다.'
        task = matches[0]
        if task.get('status') == 'COMPLETED' and not flags(task.get('additionalFlag')) & {'C', 'F'}:
            raise RouteError('[Pick 작업 종료] Append Hook 대기를 확인하기 전에 태스크가 완료되었습니다. Pick Configuration의 Before Leaving에 Append Task Hook이 연결됐는지 확인하세요. append는 전송하지 않았습니다.', 'task_state')
        if task.get('status') not in ('CREATED', 'EXECUTING') or flags(task.get('additionalFlag')) & {'C', 'F'}:
            raise RouteError('[Append Hook 대기] 태스크가 완료·취소되었거나 상태를 확인할 수 없어 중단했습니다. append는 전송하지 않았습니다.', 'task_state')
        details = read('/task/taskLothar/getTaskDetail', {'taskId': ident}, cfg)
        if not isinstance(details, list) or any(not isinstance(d, dict) for d in details):
            raise RouteError('[상세 단계 조회] 상세 응답이 올바른 배열이 아닙니다. append는 전송하지 않았습니다.', 'details_lookup')
        if len(details) > len(initial):
            raise RouteError('[상세 단계 검증] 생성 요청의 초기 단계 외의 단계가 이미 있습니다. append는 전송하지 않았습니다.', 'details_validation')
        for detail, step in zip(details, initial):
            wrong_task = detail.get('taskId') is not None and str(detail['taskId']) != ident
            wrong_target = detail.get('destText') and detail['destText'] not in step.get('acceptedTargets', [step['target']])
            wrong_action = isinstance(detail.get('actionList'), list) and detail['actionList'] and step['action'] not in detail['actionList']
            wrong_status = detail.get('status') is not None and detail['status'] not in ('CREATED', 'EXECUTING', 'COMPLETED')
            if wrong_task or wrong_target or wrong_action or wrong_status:
                raise RouteError('[상세 단계 검증] 생성된 단계의 Task ID·목적지·동작·상태가 예상과 다릅니다. append는 전송하지 않았습니다.', 'details_validation')
        if len(details) != len(initial) or not all(self.matches(d, ident, p) for d, p in zip(details, initial)):
            return None, '최초 상세 단계의 ID·목적지·동작 준비를 기다리고 있습니다.'
        ids = [str(d['taskDetailId']) for d in details]
        if len(set(ids)) != len(ids):
            raise RouteError('[상세 단계 검증] 상세 단계 ID가 중복됩니다. append는 전송하지 않았습니다.', 'details_validation')
        if all(d['status'] == 'COMPLETED' for d in details):
            raise RouteError('[Append Hook 대기] 초기 작업이 이미 완료되었습니다. Pick 설정의 Before Leaving에 Append Task Hook이 있는지 확인하세요. append는 전송하지 않았습니다.', 'details_validation')
        # Append operates on the LAST detail. An executing Pick detail alone is
        # insufficient: its robot action must be completed at an append hook.
        if task['status'] != 'EXECUTING' or any(d['status'] != 'COMPLETED' for d in details[:-1]) or details[-1]['status'] != 'EXECUTING':
            return None, '마지막 초기 단계의 실행을 기다리고 있습니다.'
        hooks = read('/task/taskLothar/getHookByDetail/' + quote(ids[-1], safe=''), None, cfg)
        hooks = self.unwrap_hooks(hooks)
        if not hooks:
            return None, 'Pick Hook 조회 반영을 기다리고 있습니다.'
        waiting = [h for h in hooks if h.get('hookType') == 'continueTask' and h.get('status') == 'CALLBACK']
        if len(waiting) > 1:
            raise RouteError('[Append Hook 검증] 실행 중인 대기 Hook이 중복됩니다. append는 전송하지 않았습니다.', 'hook_validation')
        if not waiting:
            statuses = ', '.join(f"{h.get('name')}: {h.get('status')}" for h in hooks if h.get('hookType') == 'continueTask')
            return None, 'Pick 동작 완료와 Append Task Hook의 CALLBACK 대기를 확인 중입니다.' + (f' 현재 {statuses}' if statuses else '')
        hook = waiting[0]
        # taskType is the field used by Lothar's ContinueTask Hook editor.
        if hook.get('taskType') != 'append':
            raise RouteError('[Append Hook 설정] 현재 대기 Hook이 Append Task가 아닙니다. Pick 설정의 Before Leaving → Resume Task → Interface Name을 Append Task로 설정하세요. append는 전송하지 않았습니다.', 'hook_configuration')
        action = initial[-1]['action']
        action_done = any(h.get('robotAction') == action and h.get('status') == 'COMPLETED' for h in hooks)
        if not action_done:
            return None, f'{action} 동작 완료를 확인하지 못해 Append Hook에서 대기 중입니다.'
        if not isinstance(hook.get('name'), str) or not hook['name'].strip():
            raise RouteError('[Append Hook 검증] 대기 Hook 이름을 확인할 수 없습니다. append는 전송하지 않았습니다.', 'hook_validation')
        return (ids[-1], hook['name']), 'Pick 완료·Append Hook 대기 확인'

    @staticmethod
    def unwrap_hooks(hooks):
        if not isinstance(hooks, list) or any(not isinstance(h, dict) for h in hooks):
            raise RouteError('[Hook 조회] 응답이 올바른 배열이 아닙니다. 자동 전송을 보류합니다.', 'hook_lookup')
        hooks = [h.get('hook', h) for h in hooks]
        if any(not isinstance(h, dict) for h in hooks):
            raise RouteError('[Hook 조회] Hook 응답을 해석할 수 없습니다. 자동 전송을 보류합니다.', 'hook_lookup')
        return hooks

    def wait_initial_detail(self, ident, cfg, initial):
        started = self.clock()
        last = 'Pick 완료와 Append Task Hook 대기를 확인 중입니다.'
        def read(path, payload, _cfg):
            budget = self.preparation_timeout - (self.clock() - started)
            if budget <= 0:
                raise RouteError('[Append Hook 대기 시간 초과] append는 전송하지 않았습니다.', 'hook_timeout')
            return self.rpc(path, payload, cfg | {'timeout': min(float(cfg.get('timeout', 8)), budget)})
        while True:
            with self.lock:
                self.check_preparing(ident, cfg)
            try:
                marker, last = self.initial_hook(ident, cfg, initial, read)
                with self.lock:
                    self.check_preparing(ident, cfg)
                if marker and self.clock()-started < self.preparation_timeout:
                    return marker
            except self.rejected_type as exc:
                raise RouteError('[상세 단계 조회 거부] Lothar 로그인·조회 권한을 확인하세요: ' + str(exc)[:300] + ' · append는 전송하지 않았습니다.', 'details_lookup') from exc
            except HTTPError as exc:
                if exc.code in (400, 401, 403, 404, 405, 422):
                    raise RouteError(f'[상세 단계 조회 거부] HTTP {exc.code} 응답입니다. append는 전송하지 않았습니다.', 'details_lookup') from exc
                last = f'조회 HTTP {exc.code} 응답 후 다시 확인 중입니다.'
            except (TimeoutError, URLError, OSError):
                last = '조회 연결이 끊기거나 시간 초과되어 다시 확인 중입니다.'
            remaining = self.preparation_timeout - (self.clock() - started)
            if remaining <= 0:
                raise RouteError(f'[Append Hook 대기 시간 초과] {last} append는 전송하지 않았습니다. 생성된 Pick 태스크를 Lothar에서 확인하세요.', 'hook_timeout')
            self.sleep(min(1, remaining))

    def prepare_tick(self, ident, cfg, row):
        progress = row['progress']
        try:
            self.check_preparing(ident, cfg)
            if time.time() >= progress['deadline']:
                raise RouteError('[Append Hook 대기 시간 초과] 30분 내에 Pick 완료·Append Hook 대기를 확인하지 못했습니다. append는 전송하지 않았습니다. 생성된 Pick 태스크를 확인하세요.', 'hook_timeout')
            initial_steps = progress['initialSteps']
            marker, message = self.initial_hook(ident, cfg, row['plan'][:initial_steps], self.rpc)
            with self.lock:
                self.check_preparing(ident, cfg)
                if marker and self.send_append(ident, cfg, row['plan'], initial_steps, marker):
                    return
                self.save(ident, 'preparing', progress, '[Append Hook 대기] ' + message)
        except RouteError as exc:
            with self.lock:
                current = self.row(ident, cfg)
                if current and current['state'] in ('preparing', 'appending'):
                    self.save(ident, 'blocked', progress | dict(failureStage=exc.stage, appendSubmitted=exc.append_sent, appendOutcome=exc.outcome), str(exc))
        except Exception:
            # Read failures never turn into a write. Retry only the observation.
            with self.lock:
                current = self.row(ident, cfg)
                if current and current['state'] == 'preparing':
                    self.save(ident, 'preparing', progress, '[Append Hook 조회 실패] 로그인·연결·조회 권한을 확인하세요. append는 전송하지 않았습니다. 상태 재확인 중')

    @staticmethod
    def matches(detail, ident, step):
        if not isinstance(detail, dict) or str(detail.get('taskId', ident)) != ident:
            return False
        actions = detail.get('actionList')
        return (isinstance(actions, list) and any(a in actions for a in (step['action'], step.get('apiAction')) if a)
                and detail.get('destText') in step.get('acceptedTargets', [step['target']])
                and detail.get('status') in ('CREATED', 'EXECUTING', 'COMPLETED')
                and isinstance(detail.get('taskDetailId'), (str, int)) and not isinstance(detail.get('taskDetailId'), bool)
                and 0 < len(str(detail['taskDetailId']).strip()) <= 200)

    def observe(self, ident, cfg, plan):
        rows = self.rpc('/rpc/task/info', {'taskIdList': [ident], 'pageNum': 1, 'pageSize': 2}, cfg)
        rows = [r for r in rows if isinstance(r, dict) and str(r.get('taskId')) == ident] if isinstance(rows, list) else []
        if len(rows) != 1:
            raise ValueError('태스크 최신 상태를 확인할 수 없습니다.')
        task = rows[0]
        if task.get('status') in ('COMPLETED', 'CANCELED', 'CANCELLED') or flags(task.get('additionalFlag')) & {'C', 'F'}:
            return None
        if task.get('status') != 'EXECUTING':
            return False
        details = self.rpc('/task/taskLothar/getTaskDetail', {'taskId': ident}, cfg)
        if not isinstance(details, list) or len(details) > len(plan) or any(not self.matches(d, ident, p) for d, p in zip(details, plan)):
            raise RouteError('태스크 단계 또는 목적지가 변경되어 자동 재개를 중단했습니다.')
        ids = [str(d['taskDetailId']) for d in details]
        if len(set(ids)) != len(ids):
            raise RouteError('태스크 단계 ID가 중복됩니다.')
        if len(details) < len(plan):
            # Append acceptance can precede publication of the added details.
            # Retry reads only; never resend append or continue a partial plan.
            return False
        active = [(i, d) for i, d in enumerate(details) if d['status'] == 'EXECUTING']
        if len(active) != 1:
            return False
        index, detail = active[0]
        if not plan[index]['wait']:
            return False
        # A task executing a move is not necessarily at its destination yet.
        hooks = self.rpc('/task/taskLothar/getHookByDetail/' + quote(str(detail['taskDetailId']), safe=''), None, cfg)
        if not isinstance(hooks, list) or not hooks or any(not isinstance(h, dict) for h in hooks):
            raise ValueError('도착 대기 Hook을 확인할 수 없습니다.')
        hooks = self.unwrap_hooks(hooks)
        waiting = [h for h in hooks if h.get('hookType') == 'continueTask' and h.get('status') == 'CALLBACK']
        action_done = any(h.get('robotAction') in {plan[index]['action'], plan[index].get('apiAction')} and h.get('robotAction') is not None and h.get('status') == 'COMPLETED' for h in hooks)
        if len(waiting) != 1 or not action_done or not isinstance(waiting[0].get('name'), str) or not waiting[0]['name']:
            return False
        if waiting[0].get('taskType') != 'continue':
            raise RouteError('경유지 대기 Hook이 Continue Task가 아니므로 자동 재개를 중단했습니다.')
        return index, str(detail['taskDetailId']), str(waiting[0].get('name', ''))

    def tick(self, ident, now=None):
        row = self.row(ident)
        if row and row['state'] == 'preparing':
            # Network polling must not prevent cancellation of a travelling Pick.
            self.prepare_tick(ident, self.settings(), row)
            return
        with self.lock:
            row = self.row(ident)
            if not row or row['state'] != 'armed' or not self.permitted():
                return
            cfg = self.settings()
            progress = row['progress']
            try:
                observation = self.observe(ident, cfg, row['plan'])
                if observation is None:
                    self.save(ident, 'done', progress, '태스크 종료')
                    return
                if observation is False:
                    progress.pop('arrival', None);progress.pop('since', None)
                    self.save(ident, 'armed', progress, '도착 대기')
                    return
                index, detail_id, hook_name = observation
                if progress.get('continued', -1) >= index:
                    return
                marker = [index, detail_id, hook_name]
                now = time.monotonic() if now is None else now
                if progress.get('arrival') != marker:
                    progress.update(arrival=marker, since=now)
                delay = 10
                remaining = max(0, delay - (now - progress['since']))
                if remaining:
                    number = sum(p['action'] == 'move' for p in row['plan'][:index+1])
                    self.save(ident, 'armed', progress, f'경유지 {number} 도착 · {int(remaining + .999)}초 후 출발')
                    return
                # A fresh hook read at the send boundary must match the same step.
                if self.observe(ident, cfg, row['plan']) != observation or scope(cfg) != scope(self.settings()) or not self.permitted():
                    progress.pop('arrival', None);progress.pop('since', None)
                    self.save(ident, 'armed', progress, '최신 도착 상태 재확인 중')
                    return
                self.save(ident, 'continuing', progress, '재개 요청 중')
                try:
                    self.rpc('/rpc/task/continue', {'taskId': ident}, cfg)
                except Exception:
                    self.save(ident, 'blocked', progress, 'Continue 결과 확인 필요 · 자동 재전송하지 않습니다.')
                    return
                progress.update(continued=index)
                progress.pop('arrival', None);progress.pop('since', None)
                self.save(ident, 'armed', progress, '다음 목적지 이동 중')
            except RouteError as exc:
                self.save(ident, 'blocked', progress, str(exc))
            except Exception:
                progress.pop('arrival', None);progress.pop('since', None)
                self.save(ident, 'armed', progress, '도착 대기 상태 조회 실패 · 자동 재개 보류')

    def cancel_guard(self, ident, action):
        # Serialize cancellation with auto-continue so neither overtakes the other.
        with self.lock:
            row = self.row(ident)
            if row and row['state'] in ('armed', 'preparing'):
                self.save(ident, 'blocked', row['progress'], '취소 요청으로 자동 재개 중단')
            return action()

    def decorate(self, packet):
        for task in packet['tasks']:
            row = self.row(task['taskId'])
            if row:
                task['routeMessage'] = row['message']
                task['routeManaged'] = row['state'] not in ('done',)
                task['routeTargets'] = [p['target'] for p in row['plan']]
                if task['routeManaged']:
                    task['canEdit'] = False
        return packet

    def targets(self, packet):
        packet = {**packet, 'tasks': {key: dict(task) for key, task in packet['tasks'].items()}}
        for ident, task in packet['tasks'].items():
            row = self.row(ident)
            if row:
                index = min(row['progress'].get('continued', -1) + 1, len(row['plan']) - 1)
                task.update(routeManaged=True, currentTarget=row['plan'][index]['target'] if row['state'] in ('preparing', 'armed') else None)
        return packet

    def start(self):
        if self.thread and self.thread.is_alive():
            return
        with self.thread_lock:
            if self.thread and self.thread.is_alive():
                return
            with self.db() as db:
                exists = db.execute("SELECT 1 FROM waypoint_routes WHERE server=? AND state IN ('preparing','armed')", (scope(self.settings()),)).fetchone()
            if not exists:
                return
            self.thread = threading.Thread(target=self.run, daemon=True, name='tms-waypoint-flow')
            self.thread.start()

    def run(self):
        while True:
            with self.lock:
                with self.db() as db:
                    ids = [r[0] for r in db.execute("SELECT task_id FROM waypoint_routes WHERE server=? AND state IN ('preparing','armed')", (scope(self.settings()),))]
                if not ids:
                    self.thread = None
                    return
            for ident in ids:
                self.tick(ident)
            time.sleep(1)


def prepare_route(pick, drop, waypoints, map_data, configs, config_id, areas, rpc, cfg, map_name, container_type_id=None):
    if not waypoints:
        raise ValueError('P to G 경유지를 한 곳 이상 선택하세요.')
    if len(set([pick, *waypoints, drop])) != len(waypoints) + 2:
        raise ValueError('Pick·경유지·Drop은 서로 다른 대상을 선택하세요.')
    from area_stock import area_workbenches
    benches = {s['name'] for p in map_data['mapDataList'] if isinstance(p, dict) and str(p.get('dataType')) == '40' and isinstance(p.get('storageList'), list)
               for s in p['storageList'] if isinstance(s, dict) and isinstance(s.get('name'), str)}
    point_ids = {str(p['dataCode']) for p in map_data['mapDataList'] if isinstance(p, dict) and str(p.get('dataType')) in ('1', '50') and p.get('dataCode') is not None}
    if any(w not in benches | point_ids or w in areas or (w in benches and w in point_ids) for w in waypoints):
        raise ValueError('경유지는 현재 지도의 워크벤치 또는 일반·경유 포인트로 선택하세요. Area·중복 이름은 사용할 수 없습니다.')
    first_config = 'DEF-P2G-PICK'
    if config_id != first_config:
        raise ValueError('P to G는 DEF-P2G-PICK 설정을 사용합니다. 창을 다시 열어 주세요.')
    missing = {'DEF-P2G-PICK', 'DEF-P2G-MOVE', 'DEF-P2G-DROP'} - {c.get('name') for c in configs if isinstance(c, dict)}
    if missing:
        raise ValueError('Lothar에 다음 P to G 설정이 필요합니다: ' + ', '.join(sorted(missing)))
    validate_append_config(rpc, cfg, first_config)
    selected = next(c for c in configs if isinstance(c, dict) and c.get('name') == config_id)
    payload = dict(targets=[pick], configId=first_config)
    if selected.get('robotGroup'):
        payload['robotGroup'] = selected['robotGroup']
    payload['containerTypeId'] = container_type_id
    members = area_workbenches(map_data, pick, rpc, cfg) if pick in areas else [pick]
    plan = [dict(target=pick, action='pick', wait=False, acceptedTargets=list(dict.fromkeys([pick, *members])))]
    plan += [dict(target=w, action='move', wait=True) for w in waypoints]
    drop_members = area_workbenches(map_data, drop, rpc, cfg) if drop in areas else [drop]
    plan += [dict(target=drop, action='drop', wait=False, acceptedTargets=list(dict.fromkeys([drop, *drop_members])))]
    # A visit needs no empty/full requirement, but a locked or unknown bench cannot be used.
    visits = set(waypoints) & benches
    if visits:
        values = rpc('/rpc/storage/info', {'mapNames': [map_name]}, cfg)
        if not isinstance(values, list):
            raise ValueError('경유지 잠금 상태를 조회할 수 없습니다.')
        for name in visits:
            rows = [s for s in values if isinstance(s, dict) and s.get('name') == name]
            if len(rows) != 1 or rows[0].get('known') is False or str(rows[0].get('lockStatus', '')).strip().lower() not in ('unlock', 'unlocked'):
                raise ValueError(f'경유지 {name}가 잠겨 있거나 잠금 상태를 확인할 수 없습니다.')
    for step in plan[1:]:
        step['apiAction'] = 'DEF-P2G-MOVE' if step['action'] == 'move' else 'DEF-P2G-DROP'
        # Wire wait is false; waypoint dwell is supplied by the named config's
        # Continue Task hook and TMS's confirmed-arrival ten-second timer.
        step['apiWait'] = False
    return payload, plan


class closing_connection:
    def __init__(self, path):
        self.path = path
    def __enter__(self):
        self.connection = sqlite3.connect(self.path, timeout=15)
        return self.connection
    def __exit__(self, *args):
        try:
            self.connection.__exit__(*args)
        finally:
            self.connection.close()
