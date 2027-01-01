"""Independent appeal pair. Only replay uses expected evidence or roles."""
import json
import re
import sys

from scripts import audit_dispatch_independent as audit
from scripts.dispatch_diagnosis import claim_parts
from scripts.biography_context_probe import intent, normalize
from search import punctuated
from search.evidence_context import quotes_balanced, units
from search.polity_evidence import Sources

QUESTIONS = ('《旧唐书》里安庆绪派谁向史思明求救？', '《旧唐书》里史思明派谁向安庆绪求救？')
OUT = audit.OUT.with_name('dispatch-independent-05')


def compare(question, claim, refs):
    """Compare a dispatch followed by a military response. No verification upgrade."""
    plan = intent(question)
    titles, body = claim_parts(claim)
    if not plan or plan[0] != 'recipient' or len(titles) != 1:
        return None
    sender, target = plan[1]
    stated = re.fullmatch(re.escape(sender) + r'派([㐀-鿿]{2,4})向' + re.escape(target) + r'求[救援]', body)
    if not stated or sender == target or sender[1:] == target[1:]:
        return None
    found = []
    for ref in refs:
        text = ref['quote']
        if (ref['layer'] != 'body' or len(ref['ranges']) != 1 or not quotes_balanced(text)
                or normalize(ref['title'].split('/')[0]) != normalize(titles[0])
                or '《' + titles[0] + '》' not in question):
            continue
        spans = units(text)
        for (a, b), (_, c) in zip(spans, spans[1:]):
            if '\n' in text[a:c]:
                continue
            request = re.fullmatch(
                r'([㐀-鿿]{1,4})遣([㐀-鿿]{2,4}?)(?:以[㐀-鿿]{1,10})?求[救援][於于]([㐀-鿿]{2,5})(?:，且[^。遣「」]+)?。',
                text[a:b])
            response = re.fullmatch(
                r'(?:[一二三四五六七八九十正冬臘]{1,2}月，)?([㐀-鿿]{1,4})遣[將将]([㐀-鿿]{2,4})率[眾众兵軍军]赴之(?:，[^。遣「」]+)?。',
                text[b:c])
            if not request or not response:
                continue
            actor, envoy, to = map(normalize, request.groups())
            commander, general = map(normalize, response.groups())
            if to not in (sender, target) or commander not in (to, to[1:]):
                continue
            source = sender if to == target else target
            if actor not in (source, source[1:]) or envoy == general:
                continue
            # An abbreviated subject needs one earlier full name in this paragraph.
            if actor != source:
                context = text[:a].split('\n')[-1]
                prose = ''.join(context[x:y] for x, y in units(context)
                                if not any(ch in context[x:y] for ch in '「」『』“”'))
                if normalize(prose).count(source) != 1 or normalize(prose).count(actor) != 1:
                    continue
            if re.search('未|欲|勿|不|[質质]', request[0]) or any(ch in text[a:c] for ch in '「」『』“”'):
                continue
            label = None
            if source == sender and normalize(stated[1]) == envoy:
                label = 'envoy_supported'
            elif source == target and normalize(stated[1]) == general:
                label = 'response_as_appeal'
            if label:
                block, lo, _ = ref['ranges'][0]
                found.append(dict(label=label, envoy=envoy, general=general, id=ref['id'],
                                  request=[block, lo+a, lo+b], response=[block, lo+b, lo+c]))
    return found[0] if len(found) == 1 else None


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
