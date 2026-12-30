"""Read-only preflight for Lothar configurations that can accept append."""
import re
from urllib.parse import quote


def validate_append_config(rpc, cfg, name, paired=False):
    data = rpc('/task/taskLego/getTaskLegoDetail?legoName=' + quote(name, safe=''), None, cfg)
    if not isinstance(data, dict) or data.get('name', name) != name:
        raise ValueError(f'{name} 작업 설정 상세를 확인할 수 없습니다. 작업을 생성하지 않습니다.')
    details = data.get('taskLegoDetails')
    expected = ['pick', 'drop'] if paired else ['pick']
    if not isinstance(details, list) or len(details) != len(expected) or any(not isinstance(d, dict) for d in details):
        raise ValueError(f'{name}은 {"Pick·Drop 두 단계" if paired else "Pick 한 단계"} 설정이어야 합니다.')
    if all(type(d.get('idx')) is int for d in details):
        details = sorted(details, key=lambda d: d['idx'])
    if any(d.get('taskActions') != [action] for d, action in zip(details, expected)):
        raise ValueError(f'{name}의 작업 순서가 {"Pick → Drop" if paired else "Pick"}과 다릅니다.')
    node_map = details[-1].get('nodeMap')
    before = node_map.get('BEFORE_LEAVE') if isinstance(node_map, dict) else None
    hooks = before.get('hooks') if isinstance(before, dict) else None
    guide = f'{name}의 {"Drop" if paired else "Pick"} → Before Leaving → Resume Task → Interface Name을 Append Task로 설정하세요.'
    if not isinstance(hooks, list) or any(not isinstance(h, dict) for h in hooks):
        raise ValueError('Append Task Hook이 없습니다. ' + guide)
    append = [h for h in hooks if h.get('hookType') == 'continueTask' and h.get('taskType') == 'append']
    if len(append) != 1 or not isinstance(append[0].get('name'), str) or not append[0]['name'].strip() or append[0].get('skipTask'):
        raise ValueError('실행 가능한 Append Task Hook 하나가 필요합니다. ' + guide)
    chain = before.get('hookChain')
    # Verify the hook is actually referenced, not merely saved in the editor.
    # Parallel/conditional chains need a dedicated review rather than guessing
    # that pickup always finishes before the append hook.
    names = re.findall(r'[^(),\s]+', chain) if isinstance(chain, str) else []
    if not names or any(c in chain for c in '[]') or names.count(append[0]['name']) != 1:
        raise ValueError('Before Leaving의 실행 순서에 Append Task Hook을 순차 연결하세요. ' + guide)
    pick_hooks = [h.get('name') for h in hooks if h.get('hookType') == 'robot' and h.get('robotAction') == expected[-1]]
    if any(n in names and names.index(n) >= names.index(append[0]['name']) for n in pick_hooks):
        raise ValueError('로봇 동작 완료 뒤에 Append Task Hook이 실행되도록 순서를 확인하세요. ' + guide)
    return dict(configId=name, appendHook=append[0]['name'], action=expected[-1])
