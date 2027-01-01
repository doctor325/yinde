"""Replay only frozen independent outputs; never call the model or search."""
import json

from scripts.audit_dispatch_independent import OUT, CASES
from scripts.review_dispatch_pair import review
from scripts.dispatch_diagnosis import paired_envoys, family_appeal, sender_context
from scripts.dispatch_display import findings
from search import punctuated
from search.polity_evidence import Sources


def replay_family():
    folder = OUT / 'appeal-recheck'
    saved = json.loads((folder / 'search.json').read_bytes())['found']
    row = json.loads((folder / 'result.json').read_bytes())
    assert saved['query'] == CASES[0]
    with punctuated.connect() as lib:
        result = review(CASES[0], row, row['answer'], saved['hits'][:5], Sources(None, lib, {}))
    detail = result['rows'][-1]['detail']
    print(result['claim_status'], detail)
    assert result['claim_status'] == 'partial' and detail['evidence']['id'] == 'E2'
    assert '遣子純求救於苻堅。堅使其將王猛救之。' in findings(result, row['evidence'])
    plan = ('recipient', ('甲乙', '丙丁'))
    claim = '甲乙向丙丁求救的是儿子戊。'
    quote = '甲乙守城。乙被围，遣子戊求救于丙丁。丁使其将庚辛救之。'
    def check(q, text=claim):
        return family_appeal(plan, text, [dict(id='E1', book_id='B', layer='body', quote=q)], {'B'})
    assert check(quote)['envoy'] == '戊'
    assert not check(quote, claim.replace('戊', '庚辛'))
    assert not check(quote, '丙丁向甲乙求救的是儿子戊。')
    for other in (quote[5:], quote.replace('遣', '未遣'), quote.replace('丙丁', '丙申'),
                  '「' + quote + '」', quote + quote):
        assert not check(other), other


def replay_family_roles():
    """Hold the real E2 fixed while changing the claimed roles."""
    folder = OUT / 'appeal-recheck'
    row = json.loads((folder / 'result.json').read_bytes())
    saved = json.loads((folder / 'search.json').read_bytes())['found']
    original = row['answer']['claims'][-1]
    with punctuated.connect() as lib:
        sources = Sources(None, lib, {})

        def evaluate(text):
            answer = dict(row['answer'], claims=[dict(original, text=text)])
            return review(CASES[0], row, answer, saved['hits'][:5], sources)

        result = evaluate(original['text'])
        ref = result['rows'][0]['detail']['evidence']
        block, start, end = ref['focus']
        source = next(item for item in row['evidence'] if item['id'] == ref['id'])
        assert sources.page(source['page_id'])[1][block]['text'][start:end] == ref['quote']
        for wrong in ('李俨向苻坚求救的是他的儿子王猛。', '苻坚向李俨求救的是他的儿子纯。',
                      '李俨向苻坚求救的是他的儿子李纯。'):
            assert evaluate(wrong)['claim_status'] == 'insufficient'
        print(ref)


def replay_sender_context():
    folder = OUT / 'appeal-recheck'
    row = json.loads((folder / 'result.json').read_bytes())
    saved = json.loads((folder / 'search.json').read_bytes())['found']
    with punctuated.connect() as lib:
        sources = Sources(None, lib, {})
        result = review(CASES[0], row, row['answer'], saved['hits'][:5], sources)
        detail = result['rows'][-1]['detail']
        assert result['claim_status'] == 'partial'
        anchor = detail['identity']
        assert '背苻堅就李儼' in anchor['quote'] and anchor['id'] == 'E2'
        assert anchor['quote'] in findings(result, row['evidence'])
        for item in (anchor, detail['evidence']):
            block, start, end = item['focus']
            assert sources.page(22617)[1][block]['text'][start:end] == item['quote']
        print(anchor)

        def excerpt(pid, rev, begin, sentence):
            page, blocks = sources.page(pid)
            assert int(page['revision_id']) == rev
            text = blocks[1]['text']
            a = text.index(begin)
            b = text.index(sentence, a) + len(sentence)
            return dict(id='X', layer='body', quote=text[a:b], ranges=[[1, a, b]])

        sentence = '迥遣子質於陳，以求援。'
        ref = excerpt(55507, 2183266, '相州總管尉遲迥', sentence)
        other = sender_context(ref, '尉迟迥', '迥', sentence)
        print(other)
        block, a, b = other['focus']
        assert sources.page(55507)[1][block]['text'][a:b] == other['quote']
        assert '尉遲迥' in other['quote'] and 'envoy' not in other
        for insert in ('又有張迥。', '「迥曰。」', '\n', '甲至。乙至。丙至。'):
            changed = ref['quote'].replace(sentence, insert + sentence)
            modified = dict(ref, quote=changed, ranges=[[1, 0, len(changed)]])
            assert not sender_context(modified, '尉迟迥', '迥', sentence)
        assert not sender_context(dict(ref, ranges=[[1, 0, 2], [1, 4, 6]]), '尉迟迥', '迥', sentence)
        missing = '男生據國內城，遣子獻誠入朝求救，蓋蘇文弟淨土亦請割地降。'
        ref = excerpt(33310, 2638640, '子男生代爲莫離支', missing)
        assert not sender_context(ref, '泉男生', '男生', missing)


def main():
    with punctuated.connect() as lib:
        sources = Sources(None, lib, {})
        for i, q in enumerate(CASES):
            saved = json.loads((OUT / str(i) / 'search.json').read_bytes())['found']
            row = json.loads((OUT / str(i) / 'result.json').read_bytes())
            assert q == saved['query']
            result = review(q, row, row['answer'], saved['hits'][:5], sources)
            print(i, result['claim_status'], result['rows'][-1]['detail'])
            assert result['claim_status'] == ('insufficient', 'partial', 'conflict')[i]
            if i:
                assert result['rows'][-1]['detail']['envoys'] == ['舒元', '楊訥']
                assert '舒元、楊訥' in findings(result, row['evidence'])
    plan = ('recipient', ('甲乙', '丙丁'))
    ref = dict(id='E1', book_id='B', heading='丙丁', layer='body')
    for phrase, expected in [('甲乙危急，遣王甲、李乙求救於丁。', True),
                             ('甲乙危急，未遣王甲、李乙求救於丁。', False),
                             ('甲乙危急，遣王甲、李乙求救於戊。', False),
                             ('甲乙危急，遣王甲、李乙出師應之。', False),
                             ('曰：「甲乙危急，遣王甲、李乙求救於丁。」', False)]:
        found = paired_envoys(plan, '甲乙派王甲向丙丁求救', [dict(ref, quote=phrase)], {'B'})
        assert bool(found) == expected, phrase


if __name__ == '__main__':
    main()
