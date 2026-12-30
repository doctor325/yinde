"""Offline rank audit of the six exposed questions. No model or holdout access."""
import json

from scripts.verify_rag_semantic36 import LOCK, PRIVATE, read_locked, require, verify_source
from search import punctuated, punctuated_search
from search.polity_evidence import covered, ranges

# Manual convenience baseline, picked from the question alone before first replay.
KEYWORDS = {
    '1599cb74b124': '蹇义',
    'dfada1f0d5ef': '任昉',
    '35f75e05bdbd': '许衡',
    'c4ef8332ea6e': '戴凭',
    'f0f08f5d3713': '张咏',
    'f15bd12605a1': '文选 武选',
}


def snapshot_orders(saved, query):
    require(saved['query'] == query and saved['mode'] == 'evidence' and not saved['book'],
            'wrong snapshot')
    pool = saved['audited_candidate_ids']
    rows = saved['evidence_pipeline']['candidate_diagnostics']
    require(len(set(pool)) == len(pool) == len(rows)
            and set(pool) == {r['chunk_id'] for r in rows}, 'candidate mismatch')
    orders = {'admission': pool}
    for field in ('model_rank', 'final_rank'):
        ordered = sorted(rows, key=lambda r: r[field])
        require([r[field] for r in ordered] == list(range(1, len(pool) + 1)), field)
        orders[field] = [r['chunk_id'] for r in ordered]
    require(orders['final_rank'][:20] == [h['chunk']['chunk_id'] for h in saved['hits']],
            'display order mismatch')
    return orders


def first_rank(chunks, ref):
    span = ref['block'], ref['start'], ref['end']
    for rank, chunk in enumerate(chunks, 1):
        if (chunk['page_id'] == ref['page_id']
                and covered(span, ranges(chunk))):
            require(all(chunk[k] == ref[k] for k in ('book_id', 'revision_id', 'source_sha256')),
                    'edition mismatch')
            return rank
    return None


def main():
    lock = json.loads(LOCK.read_bytes())
    folder = PRIVATE / 'pilot-first'
    require(json.loads((folder / 'run.json').read_bytes())['questions_sha256']
            == lock['pilot.questions.json'], 'questions changed')
    inputs = read_locked('pilot.questions.json', lock)
    rankings = {}
    with punctuated_search.connect() as db:
        for case in inputs:
            key, query = case['id'], case['question']
            terms = KEYWORDS[key]
            require(all(t in query for t in terms.split()), key)
            saved = json.loads((folder / f'{key}-search.json').read_bytes())
            orders = snapshot_orders(saved, query)
            chunks = {}
            for cid in orders['admission']:
                row = db.execute('SELECT payload FROM chunks WHERE chunk_id=?', (cid,)).fetchone()
                require(row is not None, key)
                chunks[cid] = json.loads(row[0])
                require(chunks[cid]['chunk_id'] == cid, key)
            for hit in saved['hits']:
                c = hit['chunk']
                require(c == chunks[c['chunk_id']], 'snapshot drift')
            groups = {}
            for label, text in [('literal', query), ('manual', terms)]:
                hits = punctuated_search.lexical(db, text, page_size=20)['hits']
                groups[label] = [h['chunk'] for h in hits]
            groups.update({label: [chunks[i] for i in ids] for label, ids in orders.items()})
            rankings[key] = groups

    gold = read_locked('pilot.gold.json', lock)
    with punctuated.connect() as library:
        for key, groups in rankings.items():
            refs = gold[key]['sources']
            for ref in refs:
                verify_source(library, ref, key)
            print(key, len(groups['admission']), {
                label: [first_rank(chunks, ref) for ref in refs]
                for label, chunks in groups.items()
            })


if __name__ == '__main__':
    main()
