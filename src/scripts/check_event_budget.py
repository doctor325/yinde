"""Offline retention against frozen full pools; no inference or network."""
import json
from pathlib import Path

from search import evidence_pipeline, person_recall, punctuated_search
from search.strike_budget import filter_hits


SRC = Path(__file__).resolve().parents[1]


def saved_cases():
    for run, fixture, numbers in (
        ('budget-six-20261227-140835', 'reranker_budget_six', range(1, 7)),
        ('person-check-20261225-224420', 'independent_person_check', range(1, 4)),
    ):
        cases = json.loads((SRC / 'docs' / (fixture + '.json')).read_text(encoding='utf8'))['cases']
        for number in numbers:
            data = json.loads((SRC / 'data' / run / f'{number}.json').read_text(encoding='utf8'))
            case = cases[number-1]
            if data['query'] != case['query']:
                raise ValueError('Snapshot query changed')
            yield case, data['results']['full'] if 'results' in data else data


def replay(case, data, conn):
    query = case['query']
    plan = evidence_pipeline.parse(query)
    ids = data.get('candidate_ids', data.get('audited_candidate_ids'))
    pipeline = data.get('pipeline', data.get('evidence_pipeline'))
    ranks = {r['chunk_id']: r['channel_ranks'] for r in pipeline['candidate_diagnostics']}
    if len(ids) != len(ranks) or set(ids) != set(ranks):
        raise ValueError('Incomplete saved pool')
    pool = []
    for cid in ids:
        row = conn.execute('SELECT payload FROM chunks WHERE chunk_id=?', (cid,)).fetchone()
        pool.append(dict(chunk=json.loads(row[0]), channel_ranks=ranks[cid]))
    # Rebuild opening metadata only for candidates originally admitted by this route.
    if any('person_opening' in r for r in ranks.values()):
        entries = {c['chunk_id']: entry for c, entry in person_recall.candidates(conn, plan)}
        for h in pool:
            cid = h['chunk']['chunk_id']
            if 'person_opening' in h['channel_ranks'] and cid in entries:
                h['person_opening'] = entries[cid]
    selected, info = filter_hits(query, pool, event_plan=plan)
    kept = {h['chunk']['chunk_id'] for h in selected}
    # No expected ID, display rank, score or previous audit is sent to the selector.
    first = [h['chunk']['chunk_id'] for h in data['hits'][:5]]
    targets = {h['chunk']['chunk_id'] for h in pool if
               (h['chunk']['chunk_id'] == case['id'] if 'id' in case else
                h['chunk']['page_id'] == case['page'] and case['quote'] in h['chunk']['text_orig'])}
    old = {r['chunk_id'] for r in pipeline['candidate_diagnostics'] if r['audit_status'] == 'clues_present'}
    print(query, len(ids), len(kept), info['reason'], info['role_ids'],
          'lost5', [cid for cid in first if cid not in kept],
          'target', sorted(targets), 'lost_targets', sorted(targets-kept), 'lost_marks', sorted(old-kept))
    return len(ids), len(kept), len(set(first) & kept), int(first[0] in kept)


if __name__ == '__main__':
    with punctuated_search.connect() as conn:
        rows = [replay(case, data, conn) for case, data in saved_cases()]
    print('before after top5 first', *map(sum, zip(*rows)))
