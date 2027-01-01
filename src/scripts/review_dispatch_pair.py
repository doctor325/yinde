"""Offline event-coverage check. Never upgrades a claim to verified fact."""
import json
import re

from scripts.biography_context_probe import intent, recipient_envoy, supplement
from scripts.dispatch_diagnosis import claim_parts, explain
from scripts.dispatch_supplement import detail_for
from search import punctuated, source_catalog
from search.evidence_context import IDENTITY
from search.polity_evidence import Sources, covered


def check_claim(text, plan, events):
    """Compare explicit recipient claims only. Never infer missing names."""
    if not events:
        return 'missing_event'
    titles, body = claim_parts(text)
    if titles:
        cited = {event['book_id'] for event in events}
        scopes = [set(source_catalog.book_ids(title)) for title in titles]
        if not cited <= set().union(*scopes) or any(not cited & scope for scope in scopes):
            return 'book_mismatch'
    if plan[0] != 'recipient':
        return 'unsupported_form'
    sender, recipient = plan[1]
    # Internal punctuation remains part of the claim.
    match = re.fullmatch(r'([㐀-鿿]{2,5}?)(?:派遣|派|遣)(?:了)?([㐀-鿿0-9]{1,12}?)'
                         r'(?:去)?向([㐀-鿿]{2,5})(?:求救|求援)', body)
    if not match:
        return 'unsupported_form'
    actor, envoy, target = map(source_catalog.normalize, match.groups())
    if actor != sender or target != recipient:
        return 'role_mismatch'
    for event in events:
        original = recipient_envoy(sender, recipient, event['quote'])
        if not original:
            return 'unresolved_envoy'
        if envoy == original:
            continue
        count = r'([零一二三四五六七八九十百千万两0-9]+)人$'
        if re.sub(count, '', envoy) == re.sub(count, '', original):
            return 'count_unconfirmed'
        return 'envoy_unconfirmed'
    return 'literal_match'


def review(question, packet, answer, hits, sources):
    plan = intent(question)
    names, labels = source_catalog.mentions(question)
    if not plan or plan[0] not in ('recipient', 'dispatch') or not names or labels:
        return dict(status='not_applicable')
    witnesses = supplement(question, hits, sources, 'event')
    refs = {item['id']: sources.check(item) for item in packet['evidence']}
    books = {bid for name in names for bid in source_catalog.book_ids(name)}
    rows = []
    for claim in answer['claims']:
        citations = [refs[key] for key in claim['evidence_ids']]
        direct = {}
        events = []
        for event in witnesses:
            if event['method'] != 'event':
                continue
            same = [c for c in citations if all(c[k] == event[k] for k in IDENTITY)]
            parts = [r for item in same for r in item['ranges']]
            if all(covered(span, parts) for span in event['ranges']):
                events.append(event)
                direct[event['book_id']] = [item['id'] for item in same
                    if any(i == j and a < d and c < b for i, a, b in item['ranges']
                           for j, c, d in event['ranges'])]
        missing = [name for name in names if not set(source_catalog.book_ids(name)) & direct.keys()]
        repeat = source_catalog.normalize(claim['text']) == source_catalog.normalize(question)
        check = 'question_echo' if repeat else check_claim(claim['text'], plan, events)
        detail = explain(plan, claim['text'], events, citations, books, check)
        if (check == 'missing_event' and plan[0] == 'recipient' and len(books) == 1
                and detail['result'] == 'insufficient' and answer.get('status') == 'answer'):
            linked = detail_for(question, claim['text'], [c for c in citations if c['book_id'] in books], sources)
            if linked:
                detail = linked
                check = linked['label']
        rows.append(dict(text=claim['text'], direct=direct, missing=missing, repeated_question=repeat,
                         check=check, detail=detail))
    eligible = [r for r in rows if not r['repeated_question']]
    status = 'event_present' if eligible and all(not r['missing'] for r in eligible) else 'needs_review'
    supported = (status == 'event_present' and answer.get('status') == 'answer'
                 and all(r['detail']['result'] in ('literal_match', 'equivalent') for r in eligible))
    results = {r['detail']['result'] for r in eligible}
    if results & {'action_conflict', 'count_conflict', 'role_mismatch', 'book_mismatch'}:
        verdict = 'conflict'
    elif supported:
        verdict = 'equivalent' if 'equivalent' in results else 'literal_match'
    elif eligible and all(r['detail']['result'] == 'partial' and r['detail'].get('field') in
                          ('envoy_list', 'family_appeal', 'linked_appeal') for r in eligible):
        verdict = 'partial'
    elif status != 'event_present' or 'insufficient' in results:
        verdict = 'insufficient'
    elif 'unparsed' in results:
        verdict = 'unparsed'
    elif 'partial' in results:
        verdict = 'partial'
    else:
        verdict = 'needs_review'
    return dict(status=status, claim_status=verdict,
                rows=rows)


def main():
    from scripts.read_dispatch_pair import OUT, paired
    from scripts.local_rag_pilot import render
    saved = json.loads((OUT / 'inputs.json').read_bytes())
    with punctuated.connect() as lib:
        sources = Sources(None, lib, {})
        if json.loads(json.dumps(paired(sources))) != saved:
            raise ValueError('Inputs changed since local generation')
        from scripts.read_dispatch_pair import TANG, DISPATCH
        snapshots = [json.loads(path.read_bytes()) for path in (TANG / 'help.json', DISPATCH / '0.json')]
        report = {}
        for tag, question, packet in saved:
            snapshot, = [s for s in snapshots if [h['chunk']['chunk_id'] for h in s['hits'][:5]]
                         == packet['hit_ids']]
            answer = json.loads((OUT / f'{tag}-answer.json').read_bytes())
            report[tag] = review(question, packet, answer, snapshot['hits'], sources)
            row = dict(question=question, answer=answer, review=report[tag])
            html = render(dict(packet=packet, results=[row]))
            (OUT / f'{tag}-reading.html').write_text(html, encoding='utf8')
            print(tag, report[tag]['claim_status'])
        (OUT / 'dispatch-diagnosis.json').write_text(json.dumps(report, ensure_ascii=False, indent=2),
                                               encoding='utf8')


if __name__ == '__main__':
    main()
