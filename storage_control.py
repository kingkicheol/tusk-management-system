"""Workbench lock changes through Lothar's authenticated storage API."""
import threading


class StorageControl:
    def __init__(self, settings, rpc):
        self.settings, self.rpc = settings, rpc
        self.lock = threading.Lock()

    def change(self, body):
        if not isinstance(body, dict) or body.get('sample') is not False or body.get('kind') != 'workbench':
            raise ValueError('실제 지도 워크벤치에서만 잠금을 변경할 수 있습니다.')
        name, map_name, action = body.get('name'), body.get('mapName'), body.get('action')
        if not all(isinstance(v, str) and v.strip() and len(v) <= 200 for v in (name, map_name)) or action not in ('lock', 'unlock'):
            raise ValueError('워크벤치와 잠금 동작을 확인하세요.')
        with self.lock:
            cfg = self.settings()
            data = self.rpc('/rpc/map/info', {'mapName': map_name}, cfg)
            points = data.get('mapDataList', []) if isinstance(data, dict) else []
            members = [s for p in points if isinstance(p, dict) and str(p.get('dataType')) == '40'
                       for s in (p.get('storageList') or []) if isinstance(s, dict) and s.get('name') == name]
            if len(members) != 1:
                raise ValueError('선택한 지도에서 워크벤치를 정확히 확인할 수 없습니다.')
            rows = self.rpc('/tkmap/mapStorage/data', {'name': name, 'mapName': map_name, 'pageNum': 1, 'pageSize': 100}, cfg)
            if not isinstance(rows, list):
                raise ValueError('저장소 ID를 조회하지 못했습니다.')
            matches = [r for r in rows if isinstance(r, dict) and r.get('name') == name]
            if len(matches) != 1:
                raise ValueError('저장소 ID가 없거나 이름이 중복되어 잠금을 변경하지 않았습니다.')
            row = matches[0]
            map_id = data.get('id', data.get('mapId'))
            if row.get('mapName') is None and row.get('tkMapId') is None:
                raise ValueError('저장소의 지도 소속을 확인할 수 없습니다.')
            if ((row.get('mapName') is not None and row['mapName'] != map_name) or
                    (row.get('tkMapId') is not None and (map_id is None or str(row['tkMapId']) != str(map_id)))):
                raise ValueError('저장소가 선택한 지도와 일치하지 않습니다.')
            ident = row.get('id')
            if isinstance(ident, bool) or not isinstance(ident, (str, int)) or not str(ident).strip():
                raise ValueError('저장소 ID를 확인할 수 없습니다.')
            if row.get('lockStatus') not in ('lock', 'unlock'):
                raise ValueError('최신 잠금 상태를 확인할 수 없습니다.')
            if self.settings() != cfg:
                raise ValueError('서버 설정이 변경되었습니다. 다시 선택하세요.')
            changed = row['lockStatus'] != action
            if changed:
                self.rpc('/tkmap/mapStorage/status', {'lockStatus': action, 'ids': [ident]}, cfg)
            return dict(ok=True, changed=changed, name=name, action=action,
                        message=f'{name} · ' + ('잠금' if action == 'lock' else '잠금 해제') + (' 요청이 수락되었습니다.' if changed else ' 상태입니다.'))
