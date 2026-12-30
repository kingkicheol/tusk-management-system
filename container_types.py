"""Validate the public Lothar container type catalogue before selection/use."""


def container_types(rpc, cfg=None):
    rows = rpc('/rpc/container/type', cfg=cfg)
    if not isinstance(rows, list):
        raise ValueError('컨테이너 타입 목록 응답이 올바르지 않습니다.')
    result, seen = [], set()
    for row in rows:
        if not isinstance(row, dict):
            raise ValueError('컨테이너 타입 목록 항목이 올바르지 않습니다.')
        ident, name = row.get('containerTypeId'), row.get('name')
        if (not isinstance(ident, int) or isinstance(ident, bool) or not 0 <= ident <= 2147483647
                or not isinstance(name, str) or not name.strip() or len(name) > 200 or ident in seen):
            raise ValueError('컨테이너 타입 ID·이름이 올바르지 않거나 ID가 중복됩니다.')
        seen.add(ident)
        result.append(dict(containerTypeId=ident, name=name.strip()))
    return result
