"""Offline dispatch audit from actual desktop packets. No model runs during replay."""
import json
import re
import sys

from scripts import audit_dispatch_independent as audit
from scripts.biography_context_probe import intent, normalize
from scripts.dispatch_diagnosis import claim_parts
from scripts.dispatch_role_events import extract, assess
from search import punctuated
from search.polity_evidence import Sources

OUT = audit.OUT.with_name('dispatch-independent-06')
QUESTIONS = ('《晋书》里荀崧派谁向周访求救？', '《晋书》里周访派谁向荀崧求救？')


def recover(ref, sources):
    """Allow only an opening identity outside the cited span. Both actions must be cited."""
    sources.check(ref)
    if len(ref['ranges']) != 1 or ref['layer'] != 'body':
        return []
    block, start, end = ref['ranges'][0]
    page, blocks = sources.page(ref['page_id'])
    part = blocks[block]
    if (part['kind'] != 'body' or ref['title'] != page['title']
            or not 0 <= start <= 1024 or not re.search('遣|使', ref['quote'])):
        return []
    # Use the original prefix for extraction, then reject any uncited action.
    full = dict(ref, ranges=[[block, 0, end]], quote=part['text'][:end])
    events = []
    for event in extract(full):
        if 'identity' not in event or event['request'][1] < start or event['response'][2] > end:
            continue
        _, a, b = event['identity']
        if b > start or normalize(ref['heading']) != event['actor']:
            continue
        if not re.match(r'\s*[㐀-鿿]{2,4}，字', part['text'][:start]):
            continue
        event['supplement'] = dict(page_id=page['page_id'], revision_id=page['revision_id'],
                                   source_sha256=page['source_sha256'], ranges=[[block, a, b]],
                                   quote=part['text'][a:b], book_id=page['book_id'])
        sources.check(event['supplement'])
        events.append(event)
    return events


def classify(question, claim, events):
    """Label the action, not the truth of every detail or the speaker's intent."""
    plan = intent(question)
    books, _ = claim_parts(question)
    titles, body = claim_parts(claim)
    if (not plan or plan[0] != 'recipient' or len(books) != 1 or (titles and titles != books)
            or len(events) != 1):
        return None
    event = events[0]
    if normalize(event['title'].split('/')[0]) != normalize(books[0]):
        return None
    sender, target = plan[1]
    text = normalize(body)
    if not re.fullmatch('[㐀-鿿0-9，, ]+', body):
        return None
    if sender == event['actor'] and target in event['recipients']:
        if text == sender + '派其' + event['kin'] + event['envoy'] + '向' + target + '求救':
            return 'envoy_with_supplement'
    if sender == event['responder'] and target == event['actor']:
        action = re.escape(sender) + '派遣?其子' + re.escape(event['general'])
        if re.fullmatch(action + r'率兵[一二三四五六七八九十百千万零0-9]+人(?:会|与)' +
                        re.escape(event['recipients'][0]) + r'(?:会合)?(?:共同)?救(?:援)?' + re.escape(target), text):
            return 'relief_only'
    result = assess(question, '《' + books[0] + '》' + body, events)
    return result['label'] if result else None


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
