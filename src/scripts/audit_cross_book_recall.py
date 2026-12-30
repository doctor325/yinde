"""Offline, question-only follow-up probes for the exposed two-book pilot."""
import json
import re
from difflib import SequenceMatcher

from scripts.audit_pilot_ranks import first_rank, snapshot_orders
from scripts.verify_rag_semantic36 import LOCK, PRIVATE, read_locked, require, verify_source
from search import local_rag, punctuated, punctuated_search as search, source_catalog
from search.polity_evidence import Sources, covered

BUDGET = 20


def _common_terms(question, chunk):
    """Collect non-nested common strings without crossing book-title boundaries."""
    body = search.normalize(chunk['text_orig'])
    matches = []
    for part in re.split(r'《[^》]+》|[，。！？、；]', question):
        text = search.normalize(part)
        for start, _, length in SequenceMatcher(None, text, body, autojunk=False).get_matching_blocks():
            if length >= 2:
                term = text[start:start + length]
                if not any(term in other or other in term for other in matches):
                    matches.append(term)
    return tuple(matches)


def terms_from_hit(question, chunk):
    return _common_terms(question, chunk)[:2]


def choose_terms(question, hits, books, strategy):
    """Use the original order to break ties; never infer roles from term overlap."""
    if strategy not in ('first', 'coverage'):
        raise ValueError('unknown anchor strategy')
    best = ()
    for hit in hits[:5]:
        chunk = hit['chunk']
        if chunk['book_id'] not in books or chunk['layer'] != 'body':
            continue
        terms = _common_terms(question, chunk)
        if len(terms) < 2:
            continue
        if strategy == 'first':
            return terms[:2]
        if sum(map(len, terms)) > sum(map(len, best)):
            best = terms
    return best[:2]


def matches(chunk, terms):
    text = search.normalize(chunk['text_orig'])
    return chunk['layer'] == 'body' and all(term in text for term in terms)


def unique_hits(hits):
    seen = set()
    for hit in hits:
        cid = hit['chunk']['chunk_id']
        if cid not in seen:
            yield hit
            seen.add(cid)


def follow_up(db, question, hits, *, strategy='first'):
    names, _ = source_catalog.mentions(question)
    books = {}
    for name in names:
        ids = source_catalog.book_ids(name)
        if len(ids) != 1:
            return {'reason': 'ambiguous book'}
        books[ids[0]] = name
    if len(books) != 2:
        return {'reason': 'requires two distinct books'}
    terms = choose_terms(question, hits, books, strategy)
    if len(terms) < 2:
        return {'reason': 'no anchor pair'}
    present = {h['chunk']['book_id'] for h in hits[:5] if matches(h['chunk'], terms)}
    missing = [book for book in books if book not in present]
    if len(missing) != 1:
        return {'reason': 'no unique gap'}

    # Cache identical probes shared by arms. The budget limits returned rows, not scans.
    cache = {}

    def probe(term, book):
        if (term, book) not in cache:
            cache[term, book] = search.lexical(db, term, book, page_size=BUDGET)
        return cache[term, book]

    pair = ' '.join(terms)
    result = {}
    for mode, targets in [('global', [None]), ('equal', list(books)), ('gap', missing)]:
        added = []
        for book in targets:
            added.extend(probe(pair, book)['hits'][:BUDGET // len(targets)])
        # Keep the existing order. Only move the first matching body from the
        # missing book into the last visible slot if it is outside the top five.
        extra = next((h for h in added if h['chunk']['book_id'] in missing
                      and matches(h['chunk'], terms)), None)
        promoted = hits[:4] + ([extra] if extra else []) + hits[4:]
        result[mode] = (added, list(unique_hits(promoted))[:5])
    return dict(terms=terms, missing=books[missing[0]], arms=result, probes=cache)


def single_anchor_control(db, term, book):
    # Separate diagnostic only. Never supply these extra rows to the arms.
    return search.lexical(db, term, book, page_size=100)


def main():
    manifest = json.loads(LOCK.read_bytes())
    case, = [c for c in read_locked('pilot.questions.json', manifest)
             if len(source_catalog.mentions(c['question'])[0]) == 2]
    key, query = case['id'], case['question']
    folder = PRIVATE / 'pilot-first'
    saved = json.loads((folder / f'{key}-search.json').read_bytes())
    pool = snapshot_orders(saved, query)['admission']
    with search.connect() as db, punctuated.connect() as library:
        sources = Sources(None, library, {})
        hits = saved['hits']
        trial = follow_up(db, query, hits)
        require('arms' in trial, trial.get('reason'))
        print('subject', saved['query_plan']['subject'], 'terms', trial['terms'], 'gap', trial['missing'])
        print('probes', {k: v['total'] for k, v in trial['probes'].items()})
        book, = source_catalog.book_ids(trial['missing'])
        control = single_anchor_control(db, trial['terms'][0], book)
        print('single anchor', trial['missing'], control['total'])
        arms = {'original': ([], hits[:5]), **trial['arms']}
        packets = {label: local_rag.evidence_packet(dict(query=query, hits=rows), sources)
                   for label, (_, rows) in arms.items()}

        # Only scoring can access expected locations.
        refs = read_locked('pilot.gold.json', manifest)[key]['sources']
        for ref in refs:
            verify_source(library, ref, key)
            page = [json.loads(r[0]) for r in db.execute(
                'SELECT payload FROM chunks WHERE page_id=?', (ref['page_id'],))]
            ids = [c['chunk_id'] for c in page if first_rank([c], ref)]
            single_rank = first_rank([h['chunk'] for h in control['hits']], ref) if ref['book_id'] == book else 'n/a'
            print(ref['title'], 'indexed', ids, 'in pool', set(ids).intersection(pool),
                  'first anchor scoped rank', single_rank)
        for label, (added, rows) in arms.items():
            units = packets[label]['evidence']
            for u in units:
                sources.check(u)
            print(label, 'rows', len(added), 'new', len({h['chunk']['chunk_id'] for h in added} - set(pool)))
            for ref in refs:
                span = ref['block'], ref['start'], ref['end']
                ids = [u['id'] for u in units if u['page_id'] == ref['page_id']
                       and covered(span, u['ranges'])]
                print(ref['title'], 'probe', first_rank([h['chunk'] for h in added], ref),
                      'top5', first_rank([h['chunk'] for h in rows], ref), 'packet', ids)


if __name__ == '__main__':
    main()
