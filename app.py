"""TMS (Tusk Management System): robot operations powered by Lothar APIs."""
import ipaddress
import json
import math
import os
import sqlite3
import time
import zipfile
import io
from contextlib import closing, contextmanager
from pathlib import Path
from urllib.error import HTTPError, URLError
from urllib.request import Request

from flask import Flask, jsonify, render_template, request, send_file
from PIL import Image, UnidentifiedImageError
from robot_feed import RobotFeed
from storage_feed import StorageFeed
from storage_control import StorageControl
from task_targets import TaskTargets
from area_stock import area_workbenches
from slam_import import decode_slam_zip
from map_image import transparent_slam
from delivery_validation import validate_delivery
from task_overview import TaskOverview
from task_control import TaskControl, CancelError
from task_edit import TaskEdit, EditError
from robot_move import RobotMove, MoveError
from lothar_auth import LotharAuth, AuthError, lothar_web_url
from update_client import UpdateClient, UpdateClientError, MAX_UPLOAD, ACTIVE_PHASES
from update_admin import UpdateAdmin, COOKIE_NAME, SESSION_SECONDS
from waypoint_flow import WaypointFlow, RouteError, prepare_route
from container_types import container_types
from p2g_config import validate_append_config

ROOT = Path(__file__).resolve().parent
API_SCHEME = "http"
API_PORT = 7777
DEFAULTS = {"host": "", "port": 7777, "scheme": "http", "timeout": 8,
            "resolution": 0.05, "baseOriginX": 0.0, "baseOriginY": 0.0,
            "originX": 0.0, "originY": 0.0, "rotation": 0.0}


class LotharRejected(ValueError):
    """The upstream returned an explicit failure response."""


def workstation_names(point):
    storages = point.get('storageList')
    if not isinstance(storages, list):
        return []
    return list(dict.fromkeys(s['name'] for s in storages if isinstance(s, dict) and isinstance(s.get('name'), str) and s['name'].strip()))


def validated_host(value):
    host = str(value).strip()
    if host:
        try:
            ipaddress.ip_address(host)
        except ValueError:
            import re
            if not re.fullmatch(r"[A-Za-z0-9](?:[A-Za-z0-9.-]{0,251}[A-Za-z0-9])?", host):
                raise ValueError("호스트에는 IP 또는 도메인만 입력하세요. HTTP와 7777 포트는 고정입니다.")
    return host


def create_app(data_dir=None):
    app = Flask(__name__)
    app.config['TEMPLATES_AUTO_RELOAD'] = True
    app.config['SEND_FILE_MAX_AGE_DEFAULT'] = 0
    app.config['SAMPLE_ENABLED'] = os.environ.get('TMS_ENABLE_SAMPLE','1') == '1'
    app.config["MAX_CONTENT_LENGTH"] = 20 * 1024 * 1024
    store = Path(data_dir) if data_dir else ROOT / "instance"
    store.mkdir(parents=True, exist_ok=True)
    config_file, background = store / "settings.json", store / "background.png"
    task_db = store / "tasks.sqlite3"

    @contextmanager
    def database():
        with closing(sqlite3.connect(task_db)) as connection:
            with connection:
                yield connection

    with database() as db:
        db.execute('CREATE TABLE IF NOT EXISTS submissions (task_id TEXT PRIMARY KEY, payload TEXT NOT NULL, state TEXT NOT NULL, response TEXT)')

    def settings():
        cfg = DEFAULTS | (json.loads(config_file.read_text(encoding="utf-8")) if config_file.exists() else {})
        managed_host = os.environ.get('LOTHAR_LOGIN_HOST', '').strip()
        if managed_host:
            cfg['host'] = validated_host(managed_host)
        return cfg | {"scheme": API_SCHEME, "port": API_PORT, "sampleEnabled": app.config['SAMPLE_ENABLED'], "hostManaged": bool(managed_host)}

    def save(cfg):
        temp = config_file.with_suffix(".tmp")
        persisted = {k: v for k, v in cfg.items() if k != 'hostManaged'}
        if cfg.get('hostManaged'):
            # Environment selection must not overwrite the user's saved fallback.
            old = json.loads(config_file.read_text(encoding='utf-8')) if config_file.exists() else {}
            persisted['host'] = old.get('host', DEFAULTS['host'])
        temp.write_text(json.dumps(persisted, ensure_ascii=False, indent=2), encoding="utf-8")
        temp.replace(config_file)

    lothar_auth = LotharAuth(settings)
    update_client = UpdateClient()
    update_admin = UpdateAdmin()

    @app.before_request
    def update_guard():
        if request.path == '/api/update/upload':
            request.max_content_length = MAX_UPLOAD
        if request.method in ('POST','PUT','DELETE','PATCH') and request.path.startswith('/api/') and not request.path.startswith('/api/update/'):
            state = update_client.status()
            if state.get('phase') in ACTIVE_PHASES:
                return jsonify(error='TMS 업데이트 중입니다. 완료 후 다시 시도하세요.', submitted=False, retryable=True), 423

    @app.get('/api/version')
    def release_version():
        return jsonify(version=(ROOT/'VERSION').read_text().strip())

    @app.get('/api/update/status')
    def update_status():
        return jsonify(currentVersion=(ROOT/'VERSION').read_text().strip(), **update_client.status())

    def update_same_origin():
        origin = request.headers.get('Origin')
        return (not origin or origin.rstrip('/') == request.host_url.rstrip('/')) and request.headers.get('Sec-Fetch-Site') != 'cross-site'

    @app.route('/api/update/auth', methods=['GET', 'POST', 'DELETE'])
    def update_auth():
        token = request.cookies.get(COOKIE_NAME)
        if request.method == 'GET':
            return jsonify(update_admin.status(token))
        if not update_same_origin():
            return jsonify(error='다른 사이트에서 보낸 인증 요청은 허용하지 않습니다.'), 403
        try:
            if request.method == 'DELETE':
                update_admin.require(token, request.headers.get('X-TMS-Update-CSRF', ''))
                update_admin.logout(token)
                response = jsonify(update_admin.status(None))
                response.delete_cookie(COOKIE_NAME, path='/api/update', httponly=True, samesite='Strict')
                return response
            if not request.is_json or not request.content_length or request.content_length > 8192:
                return jsonify(error='관리자 로그인 정보를 확인하세요.'), 400
            body = request.get_json(silent=True)
            if not isinstance(body, dict):
                return jsonify(error='관리자 로그인 정보를 확인하세요.'), 400
            password = body.pop('password', None)
            try:
                token, packet = update_admin.login(body.get('username'), password, token)
            finally:
                password = None
            response = jsonify(packet)
            response.set_cookie(COOKIE_NAME, token, max_age=SESSION_SECONDS, path='/api/update',
                                secure=request.is_secure, httponly=True, samesite='Strict')
            return response
        except UpdateClientError as exc:
            return jsonify(error=str(exc)), exc.status

    @app.post('/api/update/upload')
    @app.post('/api/update/apply')
    def update_request():
        if not update_same_origin():
            return jsonify(error='다른 사이트에서 보낸 업데이트 요청은 허용하지 않습니다.'), 403
        try:
            update_admin.require(request.cookies.get(COOKIE_NAME), request.headers.get('X-TMS-Update-CSRF', ''))
            key = update_admin.internal_key()
            if request.path.endswith('/upload'):
                if request.mimetype != 'application/octet-stream' or not request.content_length or not 0 < request.content_length <= MAX_UPLOAD:
                    return jsonify(error='1GB 이하의 배포 TAR을 선택하세요.'), 400
                update_client.call('/authorize',key=key)
                return jsonify(update_client.call('/upload',stream=request.stream,length=request.content_length,key=key))
            body=request.get_json(silent=True)
            if not isinstance(body,dict) or not isinstance(body.get('jobId'),str) or len(body['jobId'])>100:
                return jsonify(error='검사한 업데이트 파일을 확인하세요.'), 400
            return jsonify(update_client.call('/apply',payload={'jobId':body['jobId']},key=key))
        except UpdateClientError as exc:
            return jsonify(error=str(exc)), exc.status

    def rpc(path, payload=None, cfg=None):
        cfg = cfg or settings()
        if not cfg["host"]:
            raise ValueError("설정에서 Lothar 서버 IP 또는 호스트를 입력하세요.")
        host = cfg["host"]
        if ":" in host:
            host = f"[{host}]"
        url = f'{cfg["scheme"]}://{host}:{cfg["port"]}{path}'
        private_api = path.startswith(('/task/taskLothar/', '/tkmap/mapStorage/')) or path in ('/monitor/client/move', '/huskar/createHuskarTask', '/huskar/lego/data') or path.startswith('/task/taskLego/getTaskLegoDetail?')
        if private_api:
            url = lothar_web_url(cfg, path)
        headers = {"Accept": "application/json"}
        lothar_auth.ensure_login(cfg)
        token = lothar_auth.token(cfg)
        cookies = lothar_auth.cookies(cfg) if private_api else None
        if token:
            headers["Authorization"] = f"Bearer {token}"
        body = None if payload is None else json.dumps(payload).encode()
        if body is not None:
            headers["Content-Type"] = "application/json"
        # Do not follow redirects to other upstream services.
        from urllib.request import HTTPRedirectHandler, build_opener
        class NoRedirect(HTTPRedirectHandler):
            def redirect_request(self, *args, **kwargs):
                return None
        upstream = Request(url, data=body, headers=headers)
        if cookies is not None:
            cookies.add_cookie_header(upstream)
        try:
            with build_opener(NoRedirect).open(upstream, timeout=cfg["timeout"]) as response:
                if cookies is not None:
                    cookies.extract_cookies(response, upstream)
                raw = response.read(16 * 1024 * 1024 + 1)
        except HTTPError as exc:
            if exc.code == 401:
                lothar_auth.invalidate(cfg, token, cookies)
            raise
        if len(raw) > 16 * 1024 * 1024:
            raise ValueError("API 응답이 16MB를 초과했습니다.")
        # Huskar uses native HTTP acknowledgements as well as RPC envelopes.
        # A blank 2xx acknowledgement must not trigger a second batch request.
        if path == '/huskar/createHuskarTask' and not raw.strip():
            return None
        result = json.loads(raw)
        if isinstance(result, dict) and result.get('code') == 401:
            lothar_auth.invalidate(cfg, token, cookies)
        if path == '/huskar/lego/data' and isinstance(result, list):
            return result
        if path == '/huskar/createHuskarTask' and (result is None or result is True):
            return result
        if path in ('/task/taskLothar/data', '/tkmap/mapStorage/data') and isinstance(result, dict) and 'code' not in result and isinstance(result.get('content'), list):
            return result['content']
        if not isinstance(result, dict) or result.get("code") != 200:
            error = f'Lothar 응답 오류: {result.get("msg", "code가 200이 아닙니다") if isinstance(result, dict) else "잘못된 형식"}'
            if isinstance(result, dict) and result.get('code') is not None:
                raise LotharRejected(error)
            raise ValueError(error)
        return result.get("data")

    @app.errorhandler(ValueError)
    def invalid(exc):
        return jsonify(error=str(exc)), 400

    @app.errorhandler(413)
    def too_large(exc):
        return jsonify(error='업데이트 TAR은 1GB 이하로 올려주세요.' if request.path=='/api/update/upload' else '파일은 20MB 이하로 올려주세요.'), 413

    @app.errorhandler(HTTPError)
    @app.errorhandler(URLError)
    @app.errorhandler(TimeoutError)
    def upstream_error(exc):
        return jsonify(error=f"Lothar 연결 실패: {exc}"), 502

    @app.get("/")
    def index():
        cfg = settings()
        return render_template("index.html",sample_enabled=app.config['SAMPLE_ENABLED'],
                               server_host_managed=cfg['hostManaged'],
                               lothar_auto_login=lothar_auth.auto_configured(cfg))

    robot_feed = RobotFeed(settings, rpc, token_provider=lothar_auth.token)
    storage_feed = StorageFeed(settings, rpc)
    storage_control = StorageControl(settings, rpc)
    task_targets = TaskTargets(settings, rpc)
    task_overview = TaskOverview(settings, rpc)
    task_control = TaskControl(settings, rpc, task_db, LotharRejected)
    task_edit = TaskEdit(settings, rpc, task_db, LotharRejected)
    robot_move = RobotMove(settings, rpc, task_db, LotharRejected)
    waypoint_flow = WaypointFlow(settings, rpc, task_db, lambda: update_client.status().get('phase') not in ACTIVE_PHASES, rejected_type=LotharRejected)
    app.extensions['waypoint_flow'] = waypoint_flow

    @app.before_request
    def resume_waypoint_flow():
        if not app.testing:
            waypoint_flow.start()

    def clear_auth_caches():
        with task_overview.lock:
            task_overview.reset()
        with task_targets.lock:
            task_targets.next_read = 0
        with storage_feed.lock:
            storage_feed.cache.clear()

    @app.after_request
    def auth_no_cache(response):
        if request.path.startswith(('/api/lothar-auth','/api/update/')) or request.path in ('/api/task-edit','/api/version'):
            response.headers['Cache-Control'] = 'no-store'
            response.headers['Pragma'] = 'no-cache'
        return response

    @app.get('/api/lothar-auth')
    def lothar_auth_status():
        return jsonify(lothar_auth.status(verify=True))

    @app.post('/api/lothar-auth/login')
    @app.post('/api/lothar-auth/logout')
    def lothar_login():
        origin = request.headers.get('Origin')
        if origin and origin.rstrip('/') != request.host_url.rstrip('/'):
            return jsonify(error='다른 사이트에서 보낸 로그인 요청은 허용하지 않습니다.'), 403
        if not request.is_json:
            return jsonify(error='JSON 로그인 요청이 필요합니다.'), 400
        if request.path.endswith('/logout'):
            result = lothar_auth.logout()
        else:
            body = request.get_json(silent=True)
            if not isinstance(body, dict):
                return jsonify(error='ID와 비밀번호를 입력하세요.'), 400
            try:
                result = lothar_auth.login(body.get('username'), body.pop('password', None))
            except AuthError as exc:
                return jsonify(error=str(exc)), 400
        clear_auth_caches()
        return jsonify(result)

    @app.post('/api/robot-move')
    def move_robot():
        origin = request.headers.get('Origin')
        if origin and origin.rstrip('/') != request.host_url.rstrip('/'):
            return jsonify(error='다른 사이트에서 보낸 이동 요청은 허용하지 않습니다.', submitted=False, retryable=False), 403
        try:
            return jsonify(robot_move.send(request.get_json(silent=True)))
        except MoveError as exc:
            return jsonify(error=str(exc), submitted=exc.submitted, retryable=exc.retryable), 409 if not exc.retryable else 400

    @app.get('/api/task-overview')
    def task_status_overview():
        packet = task_control.overview(task_overview.read())
        waypoint_flow.decorate({'tasks': packet['running']})
        return jsonify(packet)

    @app.get('/api/task-list')
    def task_list():
        try:
            page = int(request.args.get('page', '1'))
        except ValueError:
            raise ValueError('페이지가 올바르지 않습니다.')
        return jsonify(waypoint_flow.decorate(task_control.decorate(task_overview.list_page(None, page))))

    @app.post('/api/task-cancel')
    def cancel_task():
        body = request.get_json(silent=True)
        ident = body.get('taskId') if isinstance(body, dict) else None
        if not isinstance(ident, str) or not ident.strip() or len(ident) > 200:
            return jsonify(error='태스크 ID가 올바르지 않습니다.', submitted=False), 400
        try:
            result = waypoint_flow.cancel_guard(ident, lambda: task_control.cancel(ident))
        except CancelError as exc:
            return jsonify(error=str(exc), submitted=exc.submitted), 409
        with task_overview.lock:
            task_overview.list_cache.clear()
            task_overview.next_read = 0
        return jsonify(result)

    @app.route('/api/task-edit', methods=['GET', 'POST'])
    def edit_task():
        if request.method == 'POST':
            origin = request.headers.get('Origin')
            if origin and origin.rstrip('/') != request.host_url.rstrip('/'):
                return jsonify(error='다른 사이트에서 보낸 수정 요청은 허용하지 않습니다.', submitted=False, retryable=False), 403
        if not lothar_auth.status(verify=True)['loggedIn']:
            return jsonify(error='Lothar에 로그인한 뒤 다시 시도하세요.', submitted=False, retryable=True), 401
        body = request.get_json(silent=True) if request.method == 'POST' else None
        ident = body.get('taskId') if isinstance(body, dict) else request.args.get('taskId')
        if isinstance(ident, str) and task_control.state(settings(), ident) in ('pending', 'uncertain', 'accepted'):
            return jsonify(error='취소 요청한 태스크는 수정할 수 없습니다. Lothar에서 상태를 확인하세요.', submitted=False, retryable=False), 409
        managed = waypoint_flow.row(ident) if isinstance(ident, str) else None
        if managed and managed['state'] != 'done':
            return jsonify(error='P to G 자동 경유 태스크는 목적지를 수정할 수 없습니다. 취소 후 새로 생성하세요.', submitted=False, retryable=False), 409
        try:
            if request.method == 'GET':
                return jsonify(task_edit.editor(ident))
            result = task_edit.send(body)
        except EditError as exc:
            return jsonify(error=str(exc), submitted=exc.submitted, retryable=exc.retryable), 409
        except (URLError, TimeoutError, OSError, ValueError):
            return jsonify(error='최신 태스크 상세 정보를 조회하지 못해 수정 요청을 보내지 않았습니다.', submitted=False, retryable=True), 502
        with task_overview.lock:
            task_overview.list_cache.clear()
            task_overview.next_read = 0
        with task_targets.lock:
            task_targets.next_read = 0
        return jsonify(result)

    @app.get("/api/robots")
    def robots():
        return jsonify(robot_feed.read())

    @app.get('/api/robot-targets')
    def robot_targets():
        snapshot = robot_feed.read()
        if snapshot['error'] or time.time()*1000-snapshot['receivedAt']>3500:
            return jsonify(tasks={}, receivedAt=0, error='로봇 위치 수신 대기 중')
        return jsonify(waypoint_flow.targets(task_targets.read(snapshot['robots'])))

    @app.get("/api/storage")
    def storage_status():
        name = request.args.get('name', '').strip()
        if not name:
            raise ValueError('지도를 선택하세요.')
        return jsonify(storage_feed.read(name))

    @app.post('/api/storage/modify')
    def modify_storage():
        origin = request.headers.get('Origin')
        if origin and origin.rstrip('/') != request.host_url.rstrip('/'):
            return jsonify(error='다른 사이트에서 보낸 변경 요청은 허용하지 않습니다.'), 403
        body = request.get_json(silent=True)
        if not isinstance(body, dict) or body.get('sample') is not False:
            raise ValueError('실제 서버 지도에서만 화물 상태를 변경할 수 있습니다.')
        map_name, name = body.get('mapName'), body.get('name')
        kind, action = body.get('kind'), body.get('action')
        if not all(isinstance(v, str) and v.strip() and len(v) <= 200 for v in (map_name, name)):
            raise ValueError('지도와 대상 이름을 확인하세요.')
        if kind not in ('workbench', 'area') or action not in ('in', 'out'):
            raise ValueError('올바른 대상 유형과 Stock In/Out 동작을 선택하세요.')
        cfg = settings()
        map_data = rpc('/rpc/map/info', {'mapName': map_name}, cfg)
        if not isinstance(map_data, dict):
            raise ValueError('지도 정보를 확인할 수 없습니다.')
        workbenches = {n for p in map_data.get('mapDataList', []) if isinstance(p, dict) and str(p.get('dataType')) == '40' for n in workstation_names(p)}
        areas = {a['areaName'] for a in (map_data.get('mapAreaList') or []) if isinstance(a, dict) and isinstance(a.get('areaName'), str) and a['areaName'] and not a.get('isDoor')}
        if name not in (areas if kind == 'area' else workbenches):
            raise ValueError('선택한 지도에 없는 대상입니다. ID 대신 대상 이름을 사용하세요.')
        if name in areas & workbenches:
            raise ValueError('Area와 워크벤치 이름이 중복되어 변경할 수 없습니다.')
        targets = area_workbenches(map_data, name, rpc, cfg) if kind == 'area' else [name]
        succeeded, failed, uncertain, pending = [], [], [], []
        for index, target in enumerate(targets):
            payload = [{'name': target, 'carrierId': '1' if action == 'in' else None}]
            try:
                rpc('/rpc/storage/modify', payload, cfg)
                succeeded.append(target)
            except LotharRejected as exc:
                failed.append(dict(name=target, error=str(exc)))
            except (ValueError, URLError, TimeoutError, OSError) as exc:
                uncertain.append(dict(name=target, error=str(exc)))
                pending = targets[index+1:]
                break
        storage_feed.invalidate(map_name)
        ok = not (failed or uncertain)
        message = f'{name} · 전체 {len(targets)}개 중 성공 {len(succeeded)}개'
        if failed:
            message += ' · 거부: '+', '.join(item['name'] for item in failed)
        if uncertain:
            message += ' · 결과 미확인: '+', '.join(item['name'] for item in uncertain)
        if pending:
            message += ' · 미전송: '+', '.join(pending)
        if not ok:
            message += '. 실제 상태를 다시 확인하세요. 자동 재전송하지 않았습니다.'
        result = dict(ok=ok, name=name, kind=kind, action=action, total=len(targets), succeeded=succeeded, failed=failed, uncertain=uncertain, pending=pending, message=message)
        if not ok:
            result['error'] = message
            return jsonify(result), 207 if succeeded else 502 if uncertain else 400
        return jsonify(result)

    @app.post('/api/storage/lock')
    def lock_storage():
        origin = request.headers.get('Origin')
        if origin and origin.rstrip('/') != request.host_url.rstrip('/'):
            return jsonify(error='다른 사이트에서 보낸 변경 요청은 허용하지 않습니다.'), 403
        if not lothar_auth.status(verify=True)['loggedIn']:
            return jsonify(error='Lothar에 로그인한 뒤 다시 시도하세요.'), 401
        body = request.get_json(silent=True)
        try:
            result = storage_control.change(body)
        except LotharRejected as exc:
            return jsonify(error='Lothar가 잠금 변경을 거부했습니다. 권한과 최신 상태를 확인하세요.', submitted=False), 400
        except (URLError, TimeoutError, OSError):
            return jsonify(error='잠금 변경 결과를 확인하지 못했습니다. 실제 상태를 확인하세요. 자동 재전송하지 않았습니다.', submitted=True), 502
        storage_feed.invalidate(body['mapName'])
        return jsonify(result)

    @app.route("/api/settings", methods=["GET", "POST"])
    def configuration():
        cfg = settings()
        if request.method == "POST":
            payload = request.get_json(silent=True)
            if not isinstance(payload, dict):
                raise ValueError("JSON 설정이 필요합니다.")
            if cfg['hostManaged'] and 'host' in payload and str(payload['host']).strip() != cfg['host']:
                raise ValueError('서버 주소는 .env의 LOTHAR_LOGIN_HOST에서 관리합니다.')
            cfg.update({k: v for k, v in payload.items() if k in DEFAULTS and k not in ("port", "scheme", "baseOriginX", "baseOriginY")})
            cfg["host"] = validated_host(cfg['host'])
            try:
                for key in ("timeout", "resolution", "originX", "originY", "rotation"):
                    cfg[key] = float(cfg[key])
                    if not math.isfinite(cfg[key]):
                        raise ValueError()
                if not (0 < cfg["timeout"] <= 60 and cfg["resolution"] > 0):
                    raise ValueError()
            except (TypeError, ValueError, OverflowError):
                raise ValueError("시간 제한(0~60초), 양수 해상도와 유효한 좌표를 입력하세요.")
            save(cfg)
            lothar_auth.token(cfg)
        return jsonify(cfg | {"hasBackground": background.exists(), "sampleEnabled": app.config['SAMPLE_ENABLED']})

    @app.get("/api/maps")
    def maps():
        data = rpc("/rpc/map/name")
        if not isinstance(data, list) or not all(isinstance(x, str) for x in data):
            raise ValueError("지도 이름 목록의 응답 형식을 확인하세요.")
        return jsonify(data)

    @app.get("/api/task-configs")
    def task_configs():
        data = rpc("/rpc/task/config")
        if not isinstance(data, list) or not all(isinstance(x, dict) and isinstance(x.get("name"), str) for x in data):
            raise ValueError("작업 설정 목록의 응답 형식을 확인하세요.")
        return jsonify(data)

    @app.get('/api/container-types')
    def get_container_types():
        return jsonify(container_types(rpc, settings()))

    @app.get('/api/p2g-config')
    def p2g_configuration():
        name = request.args.get('name', '').strip()
        if not name or len(name) > 200:
            raise ValueError('확인할 Pick Configuration을 선택하세요.')
        cfg = settings()
        return jsonify(validate_append_config(rpc, cfg, name, paired=request.args.get('paired') == '1'))

    @app.post("/api/tasks")
    @app.post("/api/tasks/p2g")
    def create_task():
        # Browser JSON requests must originate from this viewer.
        origin = request.headers.get("Origin")
        if origin and origin.rstrip('/') != request.host_url.rstrip('/'):
            return jsonify(error="다른 사이트에서 보낸 작업 요청은 허용하지 않습니다."), 403
        body = request.get_json(silent=True)
        if not isinstance(body, dict) or body.get("sample") is not False:
            raise ValueError("실제 서버 지도를 선택한 상태에서만 작업을 전송할 수 있습니다.")
        def field(key):
            value = body.get(key)
            if not isinstance(value, str) or not value.strip() or len(value) > 200:
                raise ValueError(f"{key} 값을 입력하세요 (최대 200자).")
            return value.strip()
        name, pick, drop = field("mapName"), field("pick"), field("drop")
        task_id, config_id = field("taskId"), field("configId")
        delivery_mode = body.get('deliveryMode', 'default')
        if 'testVariant' in body:
            raise ValueError('임시 전송 방식은 제거되었습니다. 페이지를 새로 고침하고 보내기를 사용하세요.')
        if request.path.endswith('/p2g') and delivery_mode != 'p2g':
            raise ValueError('P to G 요청 형식이 올바르지 않습니다.')
        waypoints = body.get('waypoints', [])
        if delivery_mode not in ('default', 'p2g') or not isinstance(waypoints, list) or len(waypoints) > 20 or any(not isinstance(w, str) or not w.strip() or len(w) > 200 for w in waypoints):
            raise ValueError('작업 방식과 경유지를 확인하세요. 경유지는 최대 20곳입니다.')
        waypoints = [w.strip() for w in waypoints]
        if delivery_mode == 'default' and waypoints:
            raise ValueError('경유지를 사용하려면 P to G를 선택하세요.')
        if pick == drop:
            raise ValueError("Pick과 Drop은 서로 다른 대상을 선택하세요.")
        mode = body.get('mode')
        if mode not in ('single', 'clear'):
            raise ValueError('Single time 또는 Clear the warehouse 모드를 선택하세요.')
        if delivery_mode == 'p2g' and mode != 'single':
            raise ValueError('P to G는 Single time 모드로 전송하세요.')
        cfg = settings()  # Keep the same upstream server throughout validation and dispatch.
        payload = {"taskId": task_id, "targets": [pick, drop], "configId": config_id}
        if mode == 'clear':
            payload['taskMode'] = 'CLEAR'
        if delivery_mode == 'p2g':
            payload.update(targets=[pick, *waypoints, drop], deliveryMode='p2g', containerTypeId=body.get('containerTypeId'))
        fingerprint = json.dumps({"host": cfg['host'], "port": cfg['port'], "scheme": cfg['scheme'], "mapName": name, **payload}, sort_keys=True)
        with database() as db:
            prior = db.execute('SELECT payload,state,response FROM submissions WHERE task_id=?', (task_id,)).fetchone()
        if prior:
            if prior[0] == fingerprint and prior[1] == 'success':
                return jsonify(json.loads(prior[2]))
            return jsonify(error="이 Task ID로 이미 전송을 시도했습니다. 서버의 작업 상태를 확인하세요. 같은 ID로 자동 재전송하지 않습니다.", submitted=False, retryable=False), 409
        try:
            map_data = rpc("/rpc/map/info", {"mapName": name}, cfg)
            if not isinstance(map_data, dict) or not isinstance(map_data.get("mapDataList"), list):
                raise ValueError("워크벤치 검증을 위한 지도 응답이 올바르지 않습니다.")
            workbenches = {name for p in map_data['mapDataList'] if isinstance(p, dict) and str(p.get("dataType")) == '40' for name in workstation_names(p)}
            areas = {a['areaName'] for a in map_data.get('mapAreaList', []) if isinstance(a, dict) and isinstance(a.get('areaName'), str) and a['areaName'] and not a.get('isDoor')}
            valid = workbenches | areas
            if pick not in valid or drop not in valid:
                raise ValueError("선택한 지도에 없는 대상입니다. 워크벤치 이름 또는 Area 이름으로 선택하세요.")
            if pick in workbenches & areas or drop in workbenches & areas:
                raise ValueError("워크벤치와 Area 이름이 중복됩니다. Lothar에서 이름을 구분하세요.")
            if pick in areas and drop in workbenches:
                raise ValueError("Area → Workbench 작업은 허용하지 않습니다. Area → Area 또는 Workbench → Area로 선택하세요.")
            configs = rpc("/rpc/task/config", cfg=cfg)
            if not isinstance(configs, list) or config_id not in {x.get('name') for x in configs if isinstance(x, dict)}:
                raise ValueError("서버에 등록된 Task Configuration을 선택하세요.")
            validate_delivery(map_data, name, pick, drop, areas, rpc, cfg)
            plan = None
            if mode == 'clear':
                if not lothar_auth.status(verify=True)['loggedIn']:
                    raise ValueError('Clear the warehouse는 Lothar에 로그인한 뒤 전송하세요.')
                huskar_configs = rpc('/huskar/lego/data', cfg=cfg)
                if not isinstance(huskar_configs, list) or not any(isinstance(c, dict) and c.get('name') == config_id for c in huskar_configs):
                    raise ValueError('Huskar에서 선택한 Task Configuration을 확인하지 못했습니다. 계정 권한과 설정을 확인하세요.')
                # Exact Huskar SEND_TASK shape: targets is a JSON string, not
                # the public RPC array. taskName tracks the request, not child IDs.
                payload = dict(position='', taskName=task_id, configId=config_id,
                               taskMode='CLEAR', taskType='SEND_TASK', containerType='',
                               aprNo='', group='', taskActions='',
                               targets=json.dumps([pick, drop], ensure_ascii=False, separators=(',', ':')))
            if delivery_mode == 'p2g':
                type_id = body.get('containerTypeId')
                if not isinstance(type_id, int) or isinstance(type_id, bool) or not 0 <= type_id <= 2147483647:
                    raise ValueError('컨테이너 타입을 선택하세요.')
                if type_id not in {t['containerTypeId'] for t in container_types(rpc, cfg)}:
                    raise ValueError('선택한 컨테이너 타입이 서버에 없습니다. 목록을 다시 불러와 선택하세요.')
                if not lothar_auth.status(verify=True)['loggedIn']:
                    raise ValueError('P to G의 도착 대기 상태를 확인하려면 Lothar에 로그인하세요.')
                initial, plan = prepare_route(pick, drop, waypoints, map_data, configs, config_id, areas, rpc, cfg, name, container_type_id=type_id)
                payload = {'taskId': task_id, **initial}
        except (ValueError, URLError, TimeoutError, OSError) as exc:
            return jsonify(error=f"작업을 전송하지 않았습니다: {exc}", submitted=False, retryable=True), 400 if isinstance(exc, ValueError) else 502
        try:
            with database() as db:
                db.execute('BEGIN IMMEDIATE')
                operation = json.loads(fingerprint)
                operation.pop('taskId')
                for (active_payload,) in db.execute("SELECT payload FROM submissions WHERE state IN ('sending','unknown') OR task_id IN (SELECT task_id FROM waypoint_routes WHERE state IN ('preparing','appending'))"):
                    active = json.loads(active_payload)
                    active_id = active.pop('taskId', None)
                    if active == operation:
                        return jsonify(error=f"같은 Pick·Drop 작업을 이미 전송 중이거나 이전 전송 결과를 확인하지 못했습니다. Lothar에서 Task ID {active_id}의 상태를 확인하세요.", submitted=False, retryable=False), 409
                db.execute('INSERT INTO submissions VALUES (?,?,?,NULL)', (task_id, fingerprint, 'sending'))
        except sqlite3.IntegrityError:
            return jsonify(error="이미 전송 중이거나 처리된 Task ID입니다.", submitted=False, retryable=False), 409
        try:
            rpc('/huskar/createHuskarTask' if mode == 'clear' else '/rpc/task/create', payload, cfg)
            if plan:
                waypoint_flow.enqueue(task_id, cfg, plan)
        except RouteError as exc:
            with database() as db:
                db.execute('UPDATE submissions SET state=? WHERE task_id=?', ('unknown', task_id))
            return jsonify(error=str(exc), taskId=task_id, submitted=True, retryable=False, taskCreated=True, failureStage=exc.stage, appendSubmitted=exc.append_sent, appendOutcome=exc.outcome), 502
        except LotharRejected as exc:
            with database() as db:
                db.execute('UPDATE submissions SET state=? WHERE task_id=?', ('rejected', task_id))
            return jsonify(error=f"{'[작업 생성 거부] ' if plan else ''}Lothar가 작업 요청을 거부했습니다: {exc}" + (f' · 요청 이름 {task_id}의 처리 내역을 Huskar에서 확인하세요. 자동 재전송하지 않습니다.' if mode == 'clear' else ''), taskId=task_id, submitted=True, retryable=False, failureStage='create_rejected', taskCreated=None if mode == 'clear' else False, appendSubmitted=False), 400
        except (ValueError, URLError, TimeoutError, OSError) as exc:
            with database() as db:
                db.execute('UPDATE submissions SET state=? WHERE task_id=?', ('unknown', task_id))
            identity = f'요청 이름 {task_id}를 Huskar 작업 기록에서' if mode == 'clear' else f'Task ID {task_id}를 Lothar에서'
            return jsonify(error=f"{'[작업 생성 결과 미확인] ' if plan else ''}작업 전송 결과를 확인하지 못했습니다: {exc}. {identity} 조회한 뒤 다음 작업을 진행하세요. 자동 재전송하지 않았습니다.", taskId=task_id, submitted=True, retryable=False, failureStage='create_uncertain', taskCreated=None, appendSubmitted=False), 502
        result = {"ok": True, "taskId": task_id, "targets": [p['target'] for p in plan] if plan else [pick, drop], "configId": config_id}
        if mode == 'clear':
            result.update(warehouseRequest=True, mode='clear', message='창고 비우기 요청 접수 완료 · 개별 태스크 생성과 진행은 Huskar에서 관리합니다.')
        if plan:
            result.update(routePending=True, containerTypeId=type_id, message='Pick 작업 생성 완료 · Pick 완료와 Append Task Hook 대기를 확인한 뒤 경유지·Drop을 추가합니다.')
        with database() as db:
            db.execute('UPDATE submissions SET state=?,response=? WHERE task_id=?', ('success', json.dumps(result), task_id))
        if plan and not app.testing:
            waypoint_flow.start()
        return jsonify(result)

    @app.get("/api/map")
    def map_info():
        name = request.args.get("name", "").strip()
        if not name:
            raise ValueError("지도를 선택하세요.")
        data = rpc("/rpc/map/info", {"mapName": name})
        if not isinstance(data, dict) or not isinstance(data.get("mapDataList"), list) or not isinstance(data.get("mapLineList"), list):
            raise ValueError("지도 상세 응답에 mapDataList와 mapLineList가 필요합니다.")
        return jsonify(data)

    @app.route("/api/background", methods=["GET", "POST", "DELETE"])
    def image():
        if request.method == "POST":
            upload = request.files.get("file")
            if not upload:
                raise ValueError("지도 이미지 파일을 선택하세요.")
            raw = upload.read()
            if upload.filename.lower().endswith('.zip') or zipfile.is_zipfile(io.BytesIO(raw)):
                converted, metadata = decode_slam_zip(raw)
                try:
                    converted.save(background.with_suffix('.tmp'), format='PNG')
                finally:
                    converted.close()
                cfg = settings()
                cfg.update({k: metadata[k] for k in ('resolution','baseOriginX','baseOriginY','originX','originY','rotation')})
                save(cfg)
                background.with_suffix('.tmp').replace(background)
                return jsonify(ok=True, settings=cfg | {'hasBackground': True}, mapInfo=metadata)
            try:
                with Image.open(io.BytesIO(raw)) as source:
                    if source.format not in ("PNG", "JPEG", "WEBP", "PPM", "BMP"):
                        raise ValueError("PNG, JPG, WebP, BMP 또는 PGM 파일을 사용하세요.")
                    if source.width * source.height > 40_000_000:
                        raise ValueError("지도 이미지는 4천만 픽셀 이하로 올려주세요.")
                    with transparent_slam(source) as overlay:
                        overlay.save(background.with_suffix(".tmp"), format="PNG")
                background.with_suffix(".tmp").replace(background)
                cfg = settings()
                cfg.update(baseOriginX=0.0, baseOriginY=0.0)
                save(cfg)
            except (UnidentifiedImageError, OSError, Image.DecompressionBombError):
                raise ValueError("이미지를 읽을 수 없습니다. 지원하는 지도 파일을 확인하세요.")
            return jsonify(ok=True, settings=cfg | {'hasBackground': True})
        if request.method == "DELETE":
            background.unlink(missing_ok=True)
            cfg = settings()
            cfg.update(baseOriginX=0.0, baseOriginY=0.0)
            save(cfg)
            return jsonify(ok=True)
        if not background.exists():
            return jsonify(error="등록된 배경 지도가 없습니다."), 404
        # Also render backgrounds uploaded before transparent ZIP support.
        with Image.open(background) as source:
            with transparent_slam(source) as overlay:
                output = io.BytesIO()
                overlay.save(output, format='PNG')
        output.seek(0)
        return send_file(output, mimetype="image/png", max_age=0)

    def demo():
        points, lines, areas = [], [], []
        def point(code, x, y, kind):
            p = dict(dataCode=code, x=x, y=y, dataType=kind)
            if kind == 40:
                p['storageList'] = [{'name': code.lower(), 'carrierId': '1' if sum(ord(c) for c in code)%3==0 else None, 'lockStatus': 'lock' if sum(ord(c) for c in code)%7==0 else 'unlock'}]
            points.append(p)
        for i in range(16):
            point(str(500000 + i), i * 2.0, 12, 1)
            if i:
                lines.append(dict(lineCode=f"L{i}", nodeStart=str(499999+i), nodeEnd=str(500000+i)))
        for area, start, rows, cols in [("A", 3, 4, 4), ("B", 18, 4, 1), ("T", 24, 4, 3)]:
            left, right = start-.9, start+(cols-1)*1.1+.9
            areas.append(dict(areaCode=f'DEMO-{area}', areaName=f'area_{area.lower()}', vertices=[dict(x=left,y=1),dict(x=right,y=1),dict(x=right,y=6.7),dict(x=left,y=6.7)]))
            for row in range(rows):
                for col in range(cols):
                    code = f"{area}{row*cols+col+1}"
                    point(code, start+col*1.1, 2+row*1.2, 40)
                    if row == rows-1:
                        near = str(500000+round((start+col*1.1)/2))
                        lines.append(dict(lineCode=f"W{code}", nodeStart=near, nodeEnd=code))
        point("CHARGE-1", 0, 7, 10)
        lines.append(dict(lineCode="LC", nodeStart="500000", nodeEnd="CHARGE-1"))
        return jsonify(mapDataList=points, mapLineList=lines, mapAreaList=areas)

    if app.config['SAMPLE_ENABLED']:
        app.add_url_rule('/api/demo','demo',demo)
    return app


if __name__ == "__main__":
    create_app().run(host="127.0.0.1", port=int(os.environ.get("PORT", "5000")), debug=False)
