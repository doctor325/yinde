"""Controlled two-way withdrawal from the exposed Chen Ping search snapshot."""
import json

from scripts.audit_cross_book_recall import follow_up
from scripts.audit_pilot_ranks import snapshot_orders
from scripts.read_cross_book_pair import OUT, QUESTION
from scripts.verify_rag_semantic36 import require
from search import local_rag, punctuated, punctuated_search, source_catalog
from search.polity_evidence import Sources, covered, ranges


def replay(db, sources, saved, strategy):
    snapshot_orders(saved, QUESTION)
    books = {}
    for name in source_catalog.mentions(QUESTION)[0]:
        book, = source_catalog.book_ids(name)
        books[name] = book
    require(len(set(books.values())) == 2, 'expected two books')
    results = {}
    for removed in [None, *books]:
        kept = [h for h in saved['hits'] if h['chunk']['book_id'] != books.get(removed)]
        require(bool(kept), 'empty control')
        trial = follow_up(db, QUESTION, kept, strategy=strategy)
        before = kept[:5]
        if removed is None:
            require('arms' not in trial, 'unexpected complete-case probe')
        outputs = {'before': ([], before), **trial.get('arms', {})}
        rows = {}
        for label, (added, hits) in outputs.items():
            packet = local_rag.evidence_packet(dict(query=QUESTION, hits=hits), sources)
            for item in packet['evidence']:
                sources.check(item)
            rows[label] = (added, hits, packet['evidence'])
        results[removed] = (trial, rows)
    return results


def score(sources, results):
    # Only the scoring side knows the expected editions, blocks and wording.
    expected = [(9468, 1961615, 1, '亦如是肉矣！'),
                (19665, 2583161, 3, '亦如此肉矣！')]
    refs = []
    for page, revision, block, end in expected:
        meta, blocks = sources.page(page)
        require(meta['revision_id'] == revision, 'edition changed')
        text = blocks[block]['text']
        start = text.index('里中社，平爲宰，分肉')
        refs.append((page, (block, start, text.index(end, start) + len(end))))
    for removed, (trial, rows) in results.items():
        print('removed', removed, 'terms', trial.get('terms'), trial.get('reason', ''),
              'target', trial.get('missing'))
        for label, (added, hits, evidence) in rows.items():
            ranks, citations = [], []
            for page, span in refs:
                ranks.append(next((i for i, h in enumerate(hits, 1)
                                   if h['chunk']['page_id'] == page
                                   and covered(span, ranges(h['chunk']))), None))
                citations.append([u['id'] for u in evidence if u['page_id'] == page
                                  and covered(span, u['ranges'])])
            print(label, 'returned', len(added), 'top', [h['chunk']['chunk_id'] for h in hits],
                  'ranks', ranks, 'packet', citations)


def main():
    import argparse
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--strategy', choices=('first', 'coverage'), default='first')
    args = parser.parse_args()
    saved = json.loads((OUT / 'new-search.json').read_bytes())
    with punctuated_search.connect() as db, punctuated.connect() as lib:
        sources = Sources(None, lib, {})
        results = replay(db, sources, saved, args.strategy)
        score(sources, results)


if __name__ == '__main__':
    main()
