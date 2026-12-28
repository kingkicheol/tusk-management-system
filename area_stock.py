"""Resolve actual area members before issuing any storage writes."""
import json

def area_workbenches(map_data, area_name, rpc, cfg):
    areas = [a for a in (map_data.get('mapAreaList') or []) if isinstance(a, dict) and a.get('areaName') == area_name and not a.get('isDoor')]
    if len(areas) != 1:
        raise ValueError('Area를 하나로 식별할 수 없습니다.')
    by_code, names = {}, set()
    for point in map_data.get('mapDataList', []):
        if not isinstance(point, dict) or str(point.get('dataType')) != '40':
            continue
        entries = point.get('storageList') or []
        point_names = [s['name'] for s in entries if isinstance(s, dict) and isinstance(s.get('name'), str) and s['name']]
        names.update(point_names)
        by_code[str(point.get('dataCode'))] = point_names
    members = areas[0].get('allPoints')
    if isinstance(members, str):
        try:
            members = json.loads(members)
        except (ValueError, TypeError):
            members = None
    targets = []
    if isinstance(members, list):
        for member in members:
            if not isinstance(member, (str, int)) or isinstance(member, bool):
                raise ValueError('Area 구성원 정보가 올바르지 않습니다. 상태 변경을 중단했습니다.')
            value = str(member)
            if value in names:
                targets.append(value)
            elif value in by_code:
                targets.extend(by_code[value])
            else:
                raise ValueError(f'Area 구성원 {value}를 지도에서 확인할 수 없습니다. 상태 변경을 중단했습니다.')
    else:
        # Query only areaNames: combining other filters may broaden results on some servers.
        entries = rpc('/rpc/storage/info', {'areaNames': [area_name]}, cfg)
        if not isinstance(entries, list):
            raise ValueError('Area 워크벤치 목록 조회 응답이 올바르지 않습니다.')
        targets = [s['name'] for s in entries if isinstance(s, dict) and s.get('name') in names]
    targets = list(dict.fromkeys(targets))
    if not targets:
        raise ValueError('Area에 포함된 워크벤치가 없어 변경 요청을 보내지 않았습니다.')
    return targets
