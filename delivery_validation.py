"""Check delivery availability with a fresh, uncached storage snapshot."""
from area_stock import area_workbenches


def validate_delivery(map_data, map_name, pick, drop, areas, rpc, cfg):
    groups = {}
    for target in (pick, drop):
        groups[target] = area_workbenches(map_data, target, rpc, cfg) if target in areas else [target]
    # Never use StorageFeed's cached or last successful response for dispatch.
    items = rpc('/rpc/storage/info', {'mapNames': [map_name]}, cfg)
    if not isinstance(items, list):
        raise ValueError('최신 워크벤치 상태 조회 응답이 올바르지 않습니다.')
    by_name = {}
    for item in items:
        if isinstance(item, dict) and isinstance(item.get('name'), str):
            by_name.setdefault(item['name'], []).append(item)

    def state(name):
        matches = by_name.get(name, [])
        if len(matches) != 1:
            return None
        item = matches[0]
        lock = item.get('lockStatus')
        lock = lock.strip().lower() if isinstance(lock, str) else None
        carrier = item.get('carrierId')
        if ('carrierId' not in item or item.get('known') is False
                or (carrier is not None and (isinstance(carrier, bool) or not isinstance(carrier, (str, int, float))))
                or lock not in ('lock', 'locked', 'unlock', 'unlocked')):
            return None
        return carrier is not None and carrier != '', lock in ('lock', 'locked')

    for role, target, want_full in [('Pick', pick, True), ('Drop', drop, False)]:
        states = [(member, state(member)) for member in groups[target]]
        if any(value is not None and value == (want_full, False) for _, value in states):
            continue
        if target not in areas:
            value = states[0][1]
            if value is None:
                raise ValueError(f'{role} 워크벤치 {target}의 최신 화물·잠금 상태를 확인할 수 없습니다.')
            if value[1]:
                raise ValueError(f'{role} 워크벤치 {target}에 Lock이 걸려 있습니다.')
            raise ValueError(f'Pick 워크벤치 {target}에 화물이 없습니다.' if want_full else f'Drop 워크벤치 {target}에 이미 화물이 있습니다.')
        unknown = [member for member, value in states if value is None]
        if unknown:
            raise ValueError(f'{role} Area {target}에 사용 가능한 워크벤치를 확인하지 못했습니다. 상태 확인 불가: {", ".join(unknown)}')
        if any(value[0] == want_full for _, value in states):
            raise ValueError(f'{role} Area {target}의 {"화물이 있는" if want_full else "비어 있는"} 워크벤치가 모두 Lock 상태입니다.')
        raise ValueError(f'Pick Area {target}에 출고할 화물이 없습니다.' if want_full else f'Drop Area {target}에 입고 가능한 빈자리가 없습니다.')
