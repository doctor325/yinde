"""Narrow cross-check for cited appeals with an independently located biography opening."""
import re

from scripts.biography_context_probe import intent, normalize
from scripts.dispatch_diagnosis import claim_parts
from scripts.dispatch_role_events import assess, extract
from search.evidence_context import IDENTITY


def opening_anchor(ref, sources):
    """Do not borrow a preceding biography, trust a hit label alone or cross blocks."""
    sources.check(ref)
    if len(ref['ranges']) != 1 or ref['layer'] != 'body':
        return None
    block, start, _ = ref['ranges'][0]
    page, blocks = sources.page(ref['page_id'])
    if (not block or not 0 < start <= 1024 or ref['title'] != page['title']
            or blocks[block]['kind'] != 'body' or blocks[block-1]['kind'] != 'heading'):
        return None
    prefix = blocks[block]['text'][:start]
    opening = re.match(r'\s*([㐀-鿿]{2,4})，字', prefix)
    if not opening or re.search(r'(?:^|[。\n])\s*[㐀-鿿]{2,4}，字', prefix[opening.end():]):
        return None
    name = normalize(opening[1])
    if name != normalize(blocks[block-1]['text']) or name != normalize(ref.get('heading') or ''):
        return None
    anchor = {key: page[key] for key in IDENTITY}
    anchor.update(quote=opening[1], ranges=[[block, *opening.span(1)]])
    return sources.check(anchor)


def recover(ref, sources):
    """Allow only an opening identity outside the cited span. Both actions must be cited."""
    anchor = opening_anchor(ref, sources)
    if not anchor:
        return []
    block, start, end = ref['ranges'][0]
    _, blocks = sources.page(ref['page_id'])
    part = blocks[block]
    if not re.search('遣|使', ref['quote']):
        return []
    # Use the original prefix for extraction, then reject any uncited action.
    full = dict(ref, ranges=[[block, 0, end]], quote=part['text'][:end])
    events = []
    for event in extract(full):
        if 'identity' not in event or event['request'][1] < start or event['response'][2] > end:
            continue
        if event['identity'] != anchor['ranges'][0] or event['actor'] != normalize(anchor['quote']):
            continue
        event['supplement'] = anchor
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


def detail_for(question, text, refs, sources):
    events = [event for ref in refs for event in recover(ref, sources)]
    label = classify(question, text, events)
    if label not in ('envoy_with_supplement', 'relief_only', 'response_as_appeal'):
        return None
    event, = events
    ref = next(r for r in refs if r['id'] == event['id'])
    _, offset, _ = ref['ranges'][0]

    def excerpt(span):
        _, a, b = span
        return dict(focus=span, quote=ref['quote'][a-offset:b-offset])

    result = {'envoy_with_supplement': 'partial', 'relief_only': 'insufficient',
              'response_as_appeal': 'role_mismatch'}[label]
    return dict(field='linked_appeal', result=result, label=label, id=ref['id'],
                supplement=event['supplement'], request=excerpt(event['request']),
                response=excerpt(event['response']))
