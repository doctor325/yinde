"""Offline question-only probe. Run from src with python -m scripts.check_query_roles."""
import json
from datetime import datetime
from pathlib import Path
from time import perf_counter

from search.local_evidence_reader import LocalReader

ROOT = Path(__file__).resolve().parents[1]
SYSTEM = """只分析问句，不回答，不按史实纠正用户。以下字段逐字截取问句中连续的原文，缺失填空字符串。
actor 是主要动作的发起人或所问属性的主人。recipient 是接受建议、授予或安排的人。
target 是动作直接作用的对象或所议行动的对手，不重复 recipient。
action 是核心行为或属性，进言时保留建议内容和否定、程度。context 是背景事件、时间或地点。
focus 只分类所问内容。人名只写人名，不带动作或背景。"""
FIELDS = ('actor', 'recipient', 'target', 'action', 'context')
SCHEMA = dict(type='object', additionalProperties=False, required=[*FIELDS, 'focus'],
              properties={**{key: dict(type='string') for key in FIELDS},
                          'focus': dict(type='string', enum=['名称', '事项', '原因', '方式', '时间', '地点', '其他'])})


def parse(reader, query):
    started = perf_counter()
    response = reader.request('/v1/chat/completions', dict(
        model='local', messages=[dict(role='system', content=SYSTEM), dict(role='user', content=query)],
        temperature=0, seed=20261111, max_tokens=160, chat_template_kwargs={'enable_thinking': False},
        response_format=dict(type='json_schema', json_schema=dict(name='roles', strict=True, schema=SCHEMA))))
    elapsed = round(perf_counter() - started, 3)
    choice = response['choices'][0]
    raw = choice['message']['content']
    errors = []
    try:
        result = json.loads(raw)
    except (ValueError, TypeError):
        result = None
    if choice['finish_reason'] != 'stop':
        errors.append('incomplete')
    if not isinstance(result, dict) or set(result) != set(SCHEMA['required']):
        errors.append('schema')
    else:
        for key in FIELDS:
            if not isinstance(result[key], str) or result[key] not in query:
                errors.append(key)
        if result['focus'] not in SCHEMA['properties']['focus']['enum']:
            errors.append('focus')
    return dict(query=query, raw=raw, errors=errors, seconds=elapsed, usage=response.get('usage'))


def main():
    fixture = ROOT / 'docs/role_detail_holdout.json'
    queries = [case['query'] for case in json.loads(fixture.read_text(encoding='utf8'))['cases']]
    out = ROOT / 'data' / datetime.now().strftime('query-roles-%Y%m%d-%H%M%S')
    out.mkdir()
    start = perf_counter()
    with LocalReader(log_dir=out, timeout=30) as reader:
        setup = dict(model=reader.model_key, backend=reader.backend, setup_seconds=round(perf_counter()-start, 3),
                     system=SYSTEM, schema=SCHEMA)
        (out / 'setup.json').write_text(json.dumps(setup, ensure_ascii=False), encoding='utf8')
        print(out.name, setup['setup_seconds'], flush=True)
        for i, query in enumerate(queries, 1):
            row = parse(reader, query)
            (out / f'{i}.json').write_text(json.dumps(row, ensure_ascii=False), encoding='utf8')
            print(i, row['seconds'], row['errors'], row['raw'], flush=True)


if __name__ == '__main__':
    main()
