"""Offline dispatch audit from actual desktop packets. No model runs during replay."""
import json
import sys

from scripts import audit_dispatch_independent as audit
from scripts.biography_context_probe import normalize
from scripts.dispatch_supplement import classify, recover, opening_anchor
from scripts.dispatch_role_events import extract
from search import punctuated
from search.polity_evidence import Sources

OUT = audit.OUT.with_name('dispatch-independent-06')
QUESTIONS = ('《晋书》里荀崧派谁向周访求救？', '《晋书》里周访派谁向荀崧求救？')


def boundaries():
    with punctuated.connect() as db:
        sources = Sources(None, db, {})
        page, blocks = sources.page(22606)
        assert int(page['revision_id']) == 2645530
        base = json.loads((OUT / '0/result.json').read_bytes())['evidence'][0]
        for idx, expected in [(29, '范汪'), (35, '劉惔'), (37, '張憑')]:
            text = blocks[idx]['text']
            ref = dict(base, heading=expected, ranges=[[idx, 15, 30]], quote=text[15:30])
            assert opening_anchor(ref, sources)['quote'] == expected
            assert not opening_anchor(dict(ref, heading='荀崧'), sources)
        for idx, parent in [(25, '荀崧'), (31, '范汪')]:
            text = blocks[idx]['text']
            ref = dict(base, heading=parent, ranges=[[idx, 15, 30]], quote=text[15:30])
            assert not opening_anchor(ref, sources)
        print('Three independent openings, mismatched titles and two child biographies passed')


def controls():
    """Exercise source and role boundaries without search or generation."""
    with punctuated.connect() as db:
        sources = Sources(None, db, {})
        row = json.loads((OUT / '0/result.json').read_bytes())
        ref = row['evidence'][0]
        events = recover(ref, sources)
        assert len(events) == 1
        for invalid in ('荀崧派其小女灌向周访求救？', '「荀崧派其小女灌向周访求救。」',
                        '荀崧未派其小女灌向周访求救。', '荀崧派其子灌向周访求救。',
                        '《宋书》里荀崧派其小女灌向周访求救。'):
            assert classify(QUESTIONS[0], invalid, events) is None
        assert classify(QUESTIONS[0], '荀崧派其小女灌向周访求救。', events) == 'envoy_with_supplement'
        assert classify(QUESTIONS[1], '周访派抚向荀崧求救。', events) == 'response_as_appeal'
        assert classify(QUESTIONS[1], '周访派其子撫率兵三千人会石览救荀崧。', events) == 'relief_only'
        for changed in (dict(ref, revision_id=-1), dict(ref, source_sha256='invalid')):
            try:
                recover(changed, sources)
            except ValueError:
                continue
            raise AssertionError('changed citation accepted')
        print('Source, claim and direction controls passed')


def desktop_cards():
    """Render the actual Python review payload with the desktop card function."""
    import subprocess
    from scripts.review_dispatch_pair import review
    cards = []
    with punctuated.connect() as db:
        sources = Sources(None, db, {})
        for i, q in enumerate(QUESTIONS):
            folder = OUT / str(i)
            saved = json.loads((folder / 'search.json').read_bytes())['found']
            row = json.loads((folder / 'result.json').read_bytes())
            assert saved['query'] == q
            result = review(q, row, row['answer'], saved['hits'][:5], sources)
            assert result['claim_status'] == ('partial', 'insufficient')[i], result
            for item in result['rows']:
                if item['repeated_question']:
                    continue
                d = item['detail']
                assert d['label'] == ('envoy_with_supplement', 'relief_only')[i]
                assert d['id'] == 'E1' and d['supplement']['quote'] == '荀崧'
                for part in (d['request'], d['response']):
                    block, a, b = part['focus']
                    assert sources.page(22606)[1][block]['text'][a:b] == part['quote']
            cards.append(dict(review=result, evidence=row['evidence'], answer=row['answer']))
        wrong = dict(text='周访派抚向荀崧求救。', evidence_ids=['E1'])
        changed = dict(row['answer'], claims=[wrong])
        result = review(q, row, changed, saved['hits'][:5], sources)
        assert result['claim_status'] == 'conflict'
        cards.append(dict(review=result, evidence=row['evidence'], answer=changed))
        changed['claims'] = [dict(wrong, evidence_ids=['E2'])]
        assert review(q, row, changed, saved['hits'][:5], sources)['claim_status'] == 'insufficient'
    script = r"""
const fs=require('fs'),assert=require('node:assert/strict');
const s=fs.readFileSync('frontend/punctuated_search.js','utf8');
const render=new Function('qs','esc',
  s.slice(s.indexOf('function punctuatedHitLink('),s.indexOf('function punctuatedDissuasionEvidence('))+
  s.slice(s.indexOf('function desktopReadingHtml('),s.indexOf('function startDesktopReading('))+
  ';return desktopReadingHtml')(x=>new URLSearchParams(x).toString(),String);
JSON.parse(fs.readFileSync(0,'utf8')).forEach((row,i)=>{
  const html=render(row,'#/search');
  assert(html.includes(['求救使者与原文相符','未说明谁去求救','当成了求救使者'][i]));
  assert(html.includes('程序补查') && html.includes('使其小女灌') && html.includes('訪即遣子撫'));
  for(const range of ['4&end=6','404&end=436','436&end=454']){
    assert.equal(html.split('#/punctuated/22606?block=23&start='+range+'&').length,2);
  }
});
console.log('Saved claims, direction contrast and card ranges passed');
"""
    subprocess.run(['node', '-e', script], input=json.dumps(cards).encode(), check=True)


def replay():
    with punctuated.connect() as db:
        sources = Sources(None, db, {})
        for i, q in enumerate(QUESTIONS):
            folder = OUT / str(i)
            saved = json.loads((folder / 'search.json').read_bytes())['found']
            row = json.loads((folder / 'result.json').read_bytes())
            assert saved['query'] == q
            refs = {r['id']: sources.check(r) for r in row['evidence']}
            print(i, [h['chunk']['chunk_id'] for h in saved['hits'][:5]])
            labels = []
            for claim in row['answer']['claims']:
                if normalize(claim['text']) == normalize(q):
                    continue
                cited = [refs[k] for k in claim['evidence_ids']]
                direct = [e for r in cited for e in extract(r)]
                assert not direct
                events = [e for r in cited for e in recover(r, sources)]
                label = classify(q, claim['text'], events)
                print(label, events)
                assert label == ('envoy_with_supplement', 'relief_only')[i]
                labels.append(label)
                event, = events
                assert event['id'] == 'E1' and event['supplement']['quote'] == '荀崧'
                assert event['request'] == [23,404,436] and event['response'] == [23,436,454]
                assert not classify(q, claim['text'], [e for r in cited[1:] for e in recover(r, sources)])
                assert not classify(q, claim['text'].replace('灌','抚').replace('撫','灌'), events)
                assert not classify(q, claim['text'], events + events)
                ref = refs[event['id']]
                block, start, _ = ref['ranges'][0]
                cut = event['response'][1]
                cropped = dict(ref, ranges=[[block,start,cut]], quote=ref['quote'][:cut-start])
                assert not recover(cropped, sources)
                assert not recover(dict(ref, heading='其他人物'), sources)
            assert labels


if __name__ == '__main__':
    if sys.argv[1:] == ['--capture']:
        audit.OUT = OUT
        try:
            for index, query in enumerate(QUESTIONS):
                audit.capture(index, query)
        finally:
            audit.semantic_bridge.worker.close()
    elif not sys.argv[1:]:
        replay()
    else:
        raise SystemExit('use --capture to search or omit for offline replay')
