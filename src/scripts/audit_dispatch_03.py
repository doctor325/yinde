"""Freeze question-only snapshots and compare retrieval with biography excerpts."""
import json
from scripts.audit_tang_pair import OUT as TANG
from scripts.local_rag_pilot import _live_search
from scripts.biography_context_probe import intent, supplement
from search import local_rag, punctuated
from search.polity_evidence import Sources

OUT = TANG.parent / 'dispatch-03'
QUESTIONS = [
    '《晋书》里郭默派谁向刘琨求救？',
    '《晋书》里郭默派谁向石勒求救？',
    '《后汉书》里孔融派谁向刘备求救？',
    '《后汉书》里臧洪派谁向吕布求救？',
    '《后汉书》里臧洪派谁向袁绍求救？',
]


def get(index):
    q = QUESTIONS[index]
    path = OUT / f'{index}.json'
    if not path.exists():
        saved = _live_search(q)
        with path.open('x', encoding='utf8') as f:
            json.dump(saved, f, ensure_ascii=False)
    saved = json.loads(path.read_bytes())
    if saved['query'] != q:
        raise ValueError('question changed')
    return saved


def inspect(index, sources):
    saved = get(index)
    q = saved['query']
    top = saved['hits'][:5]
    packet = local_rag.evidence_packet(saved, sources)
    extra = supplement(q, top, sources, 'event')
    print(index, saved['elapsed_ms'], intent(q), [h['chunk']['heading'] for h in top])
    if index in (0, 1, 3, 4):
        opposite = QUESTIONS[{0: 1, 1: 0, 3: 4, 4: 3}[index]]
        print('same hits, swapped recipient', [u['ranges'] for u in supplement(opposite, top, sources, 'event')])
    print('selected', [(u['page_id'], u['ranges']) for u in extra])
    for group, texts in [('top', [h['chunk']['text_orig'] for h in top]),
                         ('packet', [u['quote'] for u in packet['evidence']]),
                         ('event', [u['quote'] for u in extra])]:
        for i, text in enumerate(texts, 1):
            if '求救' in text or '質于' in text or group == 'event':
                p = max(0, text.find('求救') - 24)
                print(group, i, text[p:p+82], flush=True)


if __name__ == '__main__':
    import sys
    OUT.mkdir(exist_ok=True, parents=True)
    with punctuated.connect() as lib:
        src = Sources(None, lib, {})
        for number in sys.argv[1:]:
            inspect(int(number), src)
