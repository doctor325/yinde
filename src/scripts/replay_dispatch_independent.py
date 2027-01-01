"""Replay only frozen independent outputs; never call the model or search."""
import json

from scripts.audit_dispatch_independent import OUT, CASES
from scripts.review_dispatch_pair import review
from scripts.dispatch_diagnosis import paired_envoys
from scripts.dispatch_display import findings
from search import punctuated
from search.polity_evidence import Sources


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
