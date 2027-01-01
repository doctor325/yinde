"""Independent appeal pair. Only replay uses expected evidence or roles."""
import json
import sys

from scripts import audit_dispatch_independent as audit
from scripts.dispatch_role_events import assess, extract
from search import punctuated
from search.polity_evidence import Sources

QUESTIONS = ('《旧唐书》里安庆绪派谁向史思明求救？', '《旧唐书》里史思明派谁向安庆绪求救？')
OUT = audit.OUT.with_name('dispatch-independent-05')


def compare(question, claim, refs):
    """Compare a dispatch followed by a military response. No verification upgrade."""
    return assess(question, claim, [event for ref in refs for event in extract(ref)])


def replay():
    with punctuated.connect() as db:
        sources = Sources(None, db, {})
        for i, q in enumerate(QUESTIONS):
            folder = OUT / str(i)
            row = json.loads((folder / 'result.json').read_bytes())
            saved = json.loads((folder / 'search.json').read_bytes())['found']
            assert saved['query'] == q
            claim, = row['answer']['claims']
            refs = [sources.check(e) for e in row['evidence'] if e['id'] in claim['evidence_ids']]
            result = compare(q, claim['text'], refs)
            print(i, result)
            assert result and result['label'] == ('envoy_supported', 'response_as_appeal')[i]
            assert result['envoy'] == '薛嵩' and result['general'] == '李归仁'
            for key, phrase in [('request', '遣薛嵩'), ('response', '遣將李歸仁')]:
                block, a, b = result[key]
                assert phrase in sources.page(99878)[1][block]['text'][a:b]
            assert not compare(q, claim['text'], [e for e in refs if e['id'] != result['id']])
    q = '《甲书》里甲乙派谁向丙丁求救？'
    claim = '《甲书》里甲乙派戊己向丙丁求救。'
    original = '甲乙守城。乙遣戊己求救於丙丁。丁遣將庚辛率兵赴之。'

    def check(quote):
        return compare(q, claim, [dict(id='X', layer='body', title='甲书/卷一',
                                       quote=quote, ranges=[[0, 0, len(quote)]])])

    assert check(original)['label'] == 'envoy_supported'
    for text in (original.replace('乙遣', '乙未遣'), original.replace('丁遣', '壬遣'),
                 original.replace('。丁', '。\n丁'), '「' + original + '」', original[5:]):
        assert not check(text), text


if __name__ == '__main__':
    if sys.argv[1:] == ['--capture']:
        audit.OUT = OUT
        try:
            for index, question in enumerate(QUESTIONS):
                audit.capture(index, question)
        finally:
            audit.semantic_bridge.worker.close()
    elif not sys.argv[1:]:
        replay()
    else:
        raise SystemExit('use --capture to search or omit for offline replay')
