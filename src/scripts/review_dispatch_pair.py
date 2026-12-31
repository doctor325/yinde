"""Offline event-coverage check. Never upgrades a claim to verified fact."""
import json

from scripts.biography_context_probe import intent, supplement
from scripts.read_dispatch_pair import OUT, paired
from search import punctuated, source_catalog
from search.evidence_context import IDENTITY
from search.polity_evidence import Sources, covered


def review(question, packet, answer, hits, sources):
    plan = intent(question)
    names, labels = source_catalog.mentions(question)
    if not plan or plan[0] not in ('recipient', 'dispatch') or not names or labels:
        return dict(status='not_applicable')
    witnesses = supplement(question, hits, sources, 'event')
    refs = {item['id']: sources.check(item) for item in packet['evidence']}
    rows = []
    for claim in answer['claims']:
        citations = [refs[key] for key in claim['evidence_ids']]
        direct = {}
        for event in witnesses:
            if event['method'] != 'event':
                continue
            same = [c for c in citations if all(c[k] == event[k] for k in IDENTITY)]
            parts = [r for item in same for r in item['ranges']]
            if all(covered(span, parts) for span in event['ranges']):
                direct[event['book_id']] = [item['id'] for item in same
                    if any(i == j and a < d and c < b for i, a, b in item['ranges']
                           for j, c, d in event['ranges'])]
        missing = [name for name in names if not set(source_catalog.book_ids(name)) & direct.keys()]
        repeat = source_catalog.normalize(claim['text']) == source_catalog.normalize(question)
        rows.append(dict(text=claim['text'], direct=direct, missing=missing, repeated_question=repeat))
    eligible = [r for r in rows if not r['repeated_question']]
    status = 'event_present' if eligible and all(not r['missing'] for r in eligible) else 'needs_review'
    return dict(status=status, rows=rows)


def main():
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
            print(tag, report[tag])
        (OUT / 'event-review.json').write_text(json.dumps(report, ensure_ascii=False, indent=2),
                                               encoding='utf8')


if __name__ == '__main__':
    main()
