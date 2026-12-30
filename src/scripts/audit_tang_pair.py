"""Paired Tang histories: replay first searches, without generating answers."""
import argparse
import json
from pathlib import Path

from scripts.audit_cross_book_recall import follow_up
from scripts.verify_rag_semantic36 import require
from search import local_rag, punctuated, punctuated_search, source_catalog
from search.polity_evidence import Sources, covered, ranges

OUT = Path(__file__).resolve().parents[1] / 'data/local-rag-pilot/cross-book-pair-02'
QUESTIONS = {
    'help': '《旧唐书》和《新唐书》里，张巡守睢阳时派谁去临淮求援？',
    'arrows': '《旧唐书》和《新唐书》里，张巡守雍丘时怎么从敌军那里弄到箭的？',
}


def capture():
    from scripts.local_rag_pilot import _live_search
    OUT.mkdir(parents=True, exist_ok=True)
    for key, question in QUESTIONS.items():
        path = OUT / f'{key}.json'
        if not path.exists():
            saved = _live_search(question)
            with path.open('x', encoding='utf8') as stream:
                json.dump(saved, stream, ensure_ascii=False)


def anchors(key, sources):
    # Use only for post-retrieval scoring. Other sufficient passages need review.
    refs = {
        'help': [(99963, 2601744, 26, '時賀蘭進明以重兵守臨淮', '求援於進明'),
                 (100422, 1554070, 12, '巡復遣如臨淮告急', '霽雲左右射')],
        'arrows': [(100422, 1554070, 12, '巡縛槁為人千餘', '得箭數十萬')],
    }
    for page, revision, block, left, right in refs[key]:
        meta, blocks = sources.page(page)
        require(meta['revision_id'] == revision, 'source revision changed')
        text = blocks[block]['text']
        start = text.index(left)
        yield page, (block, start, text.index(right, start) + len(right))


def measure(hits, refs, question, sources):
    packet = local_rag.evidence_packet(dict(query=question, hits=hits[:5]), sources)
    units = [sources.check(u) for u in packet['evidence']]
    scores = {}
    for page, span in refs:
        rank = next((i for i, h in enumerate(hits, 1)
                     if h['chunk']['page_id'] == page and covered(span, ranges(h['chunk']))), None)
        parts = [r for u in units if u['page_id'] == page for r in u['ranges']]
        scores[page] = (rank, covered(span, parts))
    return dict(scores=scores, evidence=units, chunks=[h['chunk'] for h in hits[:5]])


def compare(db, sources, key, question):
    saved = json.loads((OUT / f'{key}.json').read_bytes())
    require(saved['query'] == question and saved['mode'] == 'evidence', 'unexpected snapshot')
    books = {}
    for name in source_catalog.mentions(question)[0]:
        books[name], = source_catalog.book_ids(name)
    require(len(set(books.values())) == 2, 'need two books')
    refs = list(anchors(key, sources))
    print(key, saved['elapsed_ms'], 'ms')
    for removed in [None, *books]:
        kept = [h for h in saved['hits'] if h['chunk']['book_id'] != books.get(removed)]
        before = measure(kept, refs, question, sources)
        print('withdraw', removed, 'remaining', len(kept), before['scores'])
        for strategy in ['first', 'coverage']:
            trial = follow_up(db, question, kept, strategy=strategy)
            row = dict(removed=removed, strategy=strategy, before=before,
                       terms=trial.get('terms'), missing=trial.get('missing'),
                       reason=trial.get('reason'), arms={})
            print(strategy, row['terms'], row['missing'], row['reason'] or '')
            for label, (added, hits) in trial.get('arms', {}).items():
                result = measure(hits, refs, question, sources)
                result['probe_ids'] = [h['chunk']['chunk_id'] for h in added]
                row['arms'][label] = result
                print(label, len(added), result['scores'], 'last', result['chunks'][-1]['chunk_id'])
            yield row


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--capture', action='store_true', help='search only missing snapshots')
    if parser.parse_args().capture:
        capture()
    with punctuated_search.connect() as db, punctuated.connect() as lib:
        sources = Sources(None, lib, {})
        for key, question in QUESTIONS.items():
            rows = list(compare(db, sources, key, question))
            (OUT / f'{key}-review.json').write_text(json.dumps(rows, ensure_ascii=False),
                                                    encoding='utf8')


if __name__ == '__main__':
    main()
