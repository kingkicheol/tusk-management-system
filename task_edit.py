"""Fresh, revision-checked task edits using Lothar's own editing endpoints."""
import hashlib
import json
import math
import sqlite3
import threading
import time
from contextlib import closing
from urllib.error import HTTPError


class EditError(ValueError):
    def __init__(self, message, submitted=False, retryable=True):
        super().__init__(message)
        self.submitted, self.retryable = submitted, retryable


def text(value, label):
    if not isinstance(value, str) or not value.strip() or len(value) > 200:
        raise EditError(label + ' 값을 확인하세요.')
    return value.strip()


class TaskEdit:
    def __init__(self, settings, rpc, db_path, rejected_type):
        self.settings, self.rpc, self.db_path, self.rejected_type = settings, rpc, db_path, rejected_type
        self.lock = threading.Lock()
        self.target_lock = threading.Lock()
        self.target_cache = None
        with closing(sqlite3.connect(db_path)) as db, db:
            db.execute('CREATE TABLE IF NOT EXISTS task_edits (server TEXT, request_id TEXT, task_id TEXT, fingerprint TEXT, state TEXT, response TEXT, PRIMARY KEY(server,request_id))')

    @staticmethod
    def server(cfg):
        return json.dumps([cfg['host'], cfg['port'], cfg.get('scheme', 'http')])

    def snapshot(self, ident, cfg):
        rows = self.rpc('/rpc/task/info', {'taskIdList': [ident], 'pageNum': 1, 'pageSize': 2}, cfg)
        matches = [r for r in rows if isinstance(r, dict) and str(r.get('taskId')) == ident] if isinstance(rows, list) else []
        if len(matches) != 1 or matches[0].get('status') not in ('CREATED', 'EXECUTING'):
            raise EditError('완료·취소되었거나 최신 상태를 확인할 수 없는 태스크는 수정할 수 없습니다.')
        row = matches[0]
        details = self.rpc('/task/taskLothar/getTaskDetail', {'taskId': ident}, cfg)
        if not isinstance(details, list) or not details or any(not isinstance(d, dict) for d in details):
            raise EditError('태스크 상세 단계를 조회할 수 없습니다.')
        steps, seen = [], set()
        for index, d in enumerate(details):
            if d.get('taskId') is not None and str(d['taskId']) != ident:
                raise EditError('태스크 상세 이력이 일치하지 않습니다.')
            if d.get('status') not in ('CREATED', 'EXECUTING', 'COMPLETED', 'CANCELED', 'CANCELLED'):
                raise EditError('태스크 단계의 최신 상태를 확인할 수 없습니다.')
            if d['status'] not in ('CREATED', 'EXECUTING'):
                continue
            raw_id = d.get('taskDetailId')
            if isinstance(raw_id, bool) or not isinstance(raw_id, (str, int)) or not str(raw_id).strip() or str(raw_id) in seen:
                raise EditError('태스크 단계 ID를 확인할 수 없습니다.')
            seen.add(str(raw_id))
            actions = d.get('actionList')
            steps.append(dict(taskDetailId=raw_id, index=index+1, destText=d.get('destText') if isinstance(d.get('destText'), str) else '',
                              status=d['status'], actions=[a for a in actions if isinstance(a, str)] if isinstance(actions, list) else []))
        if not steps:
            raise EditError('수정할 수 있는 미완료 단계가 없습니다.')
        priority = row.get('priority')
        if isinstance(priority, bool) or not isinstance(priority, (int, float)) or not math.isfinite(priority) or priority != int(priority) or not 0 <= priority <= 100:
            priority = None
        else:
            priority = int(priority)
        packet = dict(taskId=ident, status=row['status'], priority=priority, steps=steps,
                      pick=row.get('oriText') if isinstance(row.get('oriText'), str) else '',
                      drop=row.get('destText') if isinstance(row.get('destText'), str) else '')
        packet['revision'] = hashlib.sha256(json.dumps(packet, sort_keys=True, ensure_ascii=False).encode()).hexdigest()
        return packet

    def editor(self, ident):
        ident = text(ident, '태스크 ID')
        cfg = self.settings()
        with self.lock:
            self.check_pending(cfg, ident)
            packet = self.snapshot(ident, cfg)
        targets, warning = self.targets(cfg)
        return {**packet, 'targets': targets, 'targetWarning': warning}

    def targets(self, cfg):
        """Offer names from server maps, independent of the map behind the dialog."""
        key = self.server(cfg)
        with self.target_lock:
            if self.target_cache and self.target_cache[0] == key and self.target_cache[1] > time.monotonic():
                return self.target_cache[2:]
            found, warning = {}, ''
            try:
                maps = self.rpc('/rpc/map/name', None, cfg)
                if not isinstance(maps, list) or len(maps) > 200 or any(not isinstance(n, str) for n in maps):
                    raise ValueError()
                for name in dict.fromkeys(maps):
                    try:
                        data = self.rpc('/rpc/map/info', {'mapName': name}, cfg)
                        if not isinstance(data, dict):
                            raise ValueError()
                        values = []
                        for point in data.get('mapDataList') or []:
                            if isinstance(point, dict) and str(point.get('dataType')) == '40':
                                values += [(s.get('name'), 'Workbench') for s in point.get('storageList') or [] if isinstance(s, dict)]
                        values += [(a.get('areaName'), 'Area') for a in data.get('mapAreaList') or [] if isinstance(a, dict) and not a.get('isDoor')]
                        for value, kind in values:
                            if not isinstance(value, str) or not value.strip():
                                continue
                            item = found.setdefault((value, kind), dict(value=value, group=kind, maps=[]))
                            if name not in item['maps']:
                                item['maps'].append(name)
                    except Exception:
                        warning = '일부 지도 대상 목록을 조회하지 못했습니다.'
            except Exception:
                warning = '대상 목록을 조회하지 못했습니다. 목적지를 직접 입력할 수 있습니다.'
            targets = sorted(found.values(), key=lambda r: (r['group'], r['value'].casefold()))
            self.target_cache = (key, time.monotonic() + (5 if warning else 30), targets, warning)
            return targets, warning

    def check_pending(self, cfg, ident):
        with closing(sqlite3.connect(self.db_path)) as db:
            row = db.execute("SELECT 1 FROM task_edits WHERE server=? AND task_id=? AND state IN ('pending','uncertain')", (self.server(cfg), ident)).fetchone()
        if row:
            raise EditError('이 태스크의 이전 수정 결과를 Lothar에서 확인해야 합니다. 자동 재전송하지 않습니다.', submitted=True, retryable=False)

    def send(self, body):
        if not isinstance(body, dict) or body.get('sample') is not False:
            raise EditError('실제 서버 태스크만 수정할 수 있습니다.')
        ident, request_id, revision = (text(body.get(k), label) for k, label in [('taskId', '태스크 ID'), ('requestId', '요청 ID'), ('revision', '조회 상태')])
        kind = body.get('kind')
        if kind not in ('target', 'priority'):
            raise EditError('목적지 또는 우선순위 변경을 선택하세요.')
        cfg = self.settings()
        operation = {k:body.get(k) for k in ('taskId', 'revision', 'kind', 'taskDetailId', 'destText', 'priority')}
        fingerprint = json.dumps(operation, sort_keys=True)
        key = (self.server(cfg), request_id)
        with self.lock:
            with closing(sqlite3.connect(self.db_path)) as db:
                previous = db.execute('SELECT fingerprint,state,response FROM task_edits WHERE server=? AND request_id=?', key).fetchone()
            if previous:
                if previous[0] != fingerprint:
                    raise EditError('이미 사용한 수정 요청 ID입니다.', retryable=False)
                if previous[1] == 'accepted':
                    return json.loads(previous[2])
                raise EditError('이미 처리한 수정 요청입니다. Lothar에서 결과를 확인하세요.', submitted=previous[1] in ('pending','uncertain'), retryable=False)
            self.check_pending(cfg, ident)
            current = self.snapshot(ident, cfg)
            if current['revision'] != revision:
                raise EditError('태스크 진행 상태가 변경되었습니다. 수정 창을 다시 열어 최신 단계를 확인하세요.')
            if kind == 'priority':
                value = body.get('priority')
                if type(value) is not int or not 0 <= value <= 100:
                    raise EditError('우선순위는 0~100 정수로 입력하세요.')
                if value == current['priority']:
                    raise EditError('현재 우선순위와 같습니다.')
                path, payload = '/task/taskLothar/modify', dict(taskId=ident, priority=value)
            else:
                step = [s for s in current['steps'] if str(s['taskDetailId']) == str(body.get('taskDetailId'))]
                if len(step) != 1:
                    raise EditError('선택한 단계는 이미 완료되었거나 이 태스크에 속하지 않습니다.')
                dest = text(body.get('destText'), '새 목적지')
                if dest == step[0]['destText']:
                    raise EditError('현재 목적지와 같습니다.')
                # Mirror Lothar's detail editor; do not convert names to point IDs.
                path = '/task/taskLothar/modifyDetail'
                payload = dict(taskId=ident, taskDetailId=step[0]['taskDetailId'], destText=dest)
            if self.settings() != cfg:
                raise EditError('서버 설정이 변경되었습니다. 다시 조회하세요.')
            with closing(sqlite3.connect(self.db_path)) as db, db:
                db.execute('INSERT INTO task_edits VALUES (?,?,?,?,?,?)', (*key, ident, fingerprint, 'pending', None))
            state, result = 'uncertain', None
            try:
                self.rpc(path, payload, cfg)
                state = 'accepted'
                result = dict(ok=True, taskId=ident, message='태스크 수정 요청이 수락되었습니다.')
            except (self.rejected_type, HTTPError) as exc:
                if isinstance(exc, HTTPError) and exc.code not in (400, 401, 403, 404, 405):
                    raise EditError('태스크 수정 결과를 확인하지 못했습니다. Lothar에서 확인하세요. 자동 재전송하지 않습니다.', submitted=True, retryable=False) from None
                state = 'rejected'
                raise EditError('Lothar가 수정을 거부했습니다. 권한과 목적지·태스크 상태를 확인하세요.') from None
            except Exception:
                raise EditError('태스크 수정 결과를 확인하지 못했습니다. Lothar에서 확인하세요. 자동 재전송하지 않습니다.', submitted=True, retryable=False) from None
            finally:
                with closing(sqlite3.connect(self.db_path)) as db, db:
                    db.execute('UPDATE task_edits SET state=?,response=? WHERE server=? AND request_id=?', (state, json.dumps(result), *key))
            return result
