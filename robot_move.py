"""Validated point moves through Lothar's authenticated monitor client API."""
import json
import math
import sqlite3
import threading
import time
from contextlib import closing
from urllib.error import HTTPError


class MoveError(ValueError):
    def __init__(self, message, submitted=False, retryable=True):
        super().__init__(message)
        self.submitted, self.retryable = submitted, retryable


def field(body, name):
    value = body.get(name)
    if not isinstance(value, str) or not value.strip() or len(value) > 200:
        raise MoveError(f'{name} 값을 확인하세요.')
    return value


def move_robot_reason(robot, map_id):
    if robot.get('offline') is not False:
        return '로봇이 오프라인이거나 연결 상태를 확인할 수 없습니다.'
    if str(robot.get('mapId') or '') != str(map_id):
        return '선택한 로봇과 목적지가 같은 지도에 있어야 합니다.'
    if robot.get('operatingMode') != 'AUTOMATIC':
        return '자동 운전 상태인 로봇만 이동할 수 있습니다.'
    if robot.get('taskId') not in (None, '') or robot.get('driving') is not False:
        return '작업 또는 이동 중인 로봇에는 이동 명령을 보낼 수 없습니다.'
    if robot.get('paused') is not False or robot.get('fieldViolation') is not False:
        return '일시 정지·안전 구역 상태를 확인하세요.'
    if type(robot.get('agvStat')) is not int or robot['agvStat'] != 0:
        return '대기 상태가 아니거나 오류가 있는 로봇에는 이동 명령을 보낼 수 없습니다.'
    return ''


class RobotMove:
    def __init__(self, settings, rpc, db_path, rejected_type):
        self.settings, self.rpc, self.db_path, self.rejected_type = settings, rpc, db_path, rejected_type
        self.lock = threading.Lock()
        with closing(sqlite3.connect(db_path)) as db, db:
            db.execute('CREATE TABLE IF NOT EXISTS robot_moves (server TEXT, request_id TEXT, robot_id TEXT, fingerprint TEXT, state TEXT, stamp REAL, response TEXT, PRIMARY KEY(server,request_id))')

    @staticmethod
    def server(cfg):
        return json.dumps([cfg['host'], cfg['port'], cfg.get('scheme', 'http')])

    def preflight(self, body, cfg):
        map_name, point_id, robot_id = (field(body, k) for k in ('mapName', 'dataCode', 'robotId'))
        data = self.rpc('/rpc/map/info', {'mapName': map_name}, cfg)
        if not isinstance(data, dict) or not isinstance(data.get('mapDataList'), list):
            raise MoveError('목적지 지도를 확인할 수 없습니다.')
        map_id = data.get('id', data.get('mapId'))
        if isinstance(map_id, bool) or not isinstance(map_id, (str, int)) or not str(map_id).strip():
            raise MoveError('지도 ID를 확인할 수 없습니다.')
        if data.get('mapId') is not None and str(data['mapId']) != str(map_id):
            raise MoveError('지도 ID가 일치하지 않습니다.')
        points = [p for p in data['mapDataList'] if isinstance(p, dict) and str(p.get('dataCode')) == point_id]
        if len(points) != 1:
            raise MoveError('선택한 지도에 없는 목적지입니다. 지도를 새로고침하세요.')
        point = points[0]
        if point.get('isDelete') is True or point.get('dataType') not in (1, 10, 40, 41, 42, 50):
            raise MoveError('이동 목적지로 사용할 수 없는 포인트입니다.')
        if point.get('tkMapId') is not None and str(point['tkMapId']) != str(map_id):
            raise MoveError('포인트가 선택한 지도에 속하지 않습니다.')
        if any(isinstance(point.get(k), bool) or point.get(k) in (None, '') for k in ('x', 'y')):
            raise MoveError('목적지 좌표를 확인할 수 없습니다.')
        try:
            if not all(math.isfinite(float(point[k])) for k in ('x', 'y')):
                raise ValueError()
        except (TypeError, ValueError):
            raise MoveError('목적지 좌표를 확인할 수 없습니다.')
        robots = self.rpc('/rpc/robot/status', {}, cfg)
        matches = [r for r in robots if isinstance(r, dict) and str(r.get('id')) == robot_id] if isinstance(robots, list) else []
        if len(matches) != 1:
            raise MoveError('선택한 로봇의 최신 상태를 확인할 수 없습니다.')
        reason = move_robot_reason(matches[0], map_id)
        if reason:
            raise MoveError(reason)
        return dict(dataCode=point_id, tkMapId=map_id, agvNo=robot_id)

    def send(self, body):
        if not isinstance(body, dict) or body.get('sample') is not False:
            raise MoveError('실제 서버 지도에서만 이동 명령을 보낼 수 있습니다.')
        request_id, robot_id = field(body, 'requestId'), field(body, 'robotId')
        operation = {k: field(body, k) for k in ('mapName', 'dataCode', 'robotId')}
        fingerprint = json.dumps(operation, sort_keys=True)
        cfg = self.settings()
        server = self.server(cfg)
        with self.lock:
            with closing(sqlite3.connect(self.db_path)) as db:
                previous = db.execute('SELECT fingerprint,state,response FROM robot_moves WHERE server=? AND request_id=?', (server, request_id)).fetchone()
            if previous:
                if previous[0] != fingerprint:
                    raise MoveError('이미 다른 이동 요청에 사용한 요청 ID입니다.', retryable=False)
                if previous[1] == 'accepted':
                    return json.loads(previous[2])
                raise MoveError('이미 전송했거나 결과를 확인하지 못한 요청입니다. Lothar에서 확인하세요.', submitted=True, retryable=False)
            try:
                payload = self.preflight(body, cfg)
            except MoveError:
                raise
            except Exception:
                raise MoveError('최신 상태 조회에 실패해 이동 명령을 보내지 않았습니다.')
            if self.server(self.settings()) != server:
                raise MoveError('연결 설정이 변경되었습니다. 다시 선택하세요.')
            with closing(sqlite3.connect(self.db_path)) as db, db:
                db.execute('BEGIN IMMEDIATE')
                active = db.execute("SELECT request_id FROM robot_moves WHERE server=? AND robot_id=? AND (state IN ('sending','unknown') OR (state='accepted' AND stamp>?)) LIMIT 1", (server, robot_id, time.time()-5)).fetchone()
                if active:
                    raise MoveError(f'이 로봇의 이전 이동 요청을 확인하세요. 요청 ID: {active[0]}', retryable=False)
                db.execute('INSERT INTO robot_moves VALUES (?,?,?,?,?,?,NULL)', (server, request_id, robot_id, fingerprint, 'sending', time.time()))
            try:
                # Exact UI action: only point ID, trusted map ID and selected robot.
                self.rpc('/monitor/client/move', payload, cfg)
            except self.rejected_type as exc:
                with closing(sqlite3.connect(self.db_path)) as db, db:
                    db.execute('DELETE FROM robot_moves WHERE server=? AND request_id=?', (server, request_id))
                message = str(exc)
                if any(word in message.lower() for word in ('not login', '401', 'unauthorized', '403', 'forbidden')):
                    message = 'Lothar 이동 권한 또는 로그인 인증이 필요합니다. TMS 서버의 Lothar 인증 연결을 확인하세요.'
                raise MoveError(message)
            except Exception as exc:
                if isinstance(exc, HTTPError) and exc.code in (401, 403, 404, 405):
                    with closing(sqlite3.connect(self.db_path)) as db, db:
                        db.execute('DELETE FROM robot_moves WHERE server=? AND request_id=?', (server, request_id))
                    message = 'Lothar 이동 권한 또는 로그인 인증이 필요합니다.' if exc.code in (401, 403) else 'Lothar 서버가 이 이동 API를 지원하지 않습니다.'
                    raise MoveError(message)
                with closing(sqlite3.connect(self.db_path)) as db, db:
                    db.execute("UPDATE robot_moves SET state='unknown' WHERE server=? AND request_id=?", (server, request_id))
                raise MoveError('이동 명령의 결과를 확인하지 못했습니다. Lothar에서 로봇 상태를 확인하세요. 자동 재전송하지 않았습니다.', submitted=True, retryable=False)
            result = dict(requestId=request_id, robotId=robot_id, dataCode=payload['dataCode'], mapId=str(payload['tkMapId']), message='이동 요청이 수락되었습니다.')
            with closing(sqlite3.connect(self.db_path)) as db, db:
                db.execute("UPDATE robot_moves SET state='accepted',response=?,stamp=? WHERE server=? AND request_id=?", (json.dumps(result, ensure_ascii=False), time.time(), server, request_id))
            return result
