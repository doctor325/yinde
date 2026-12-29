"""Offline only. Protect verified roles in both directions before pruning."""
from contextlib import closing
import json
from pathlib import Path
import sqlite3
import sys

from scripts.check_reranker_budget import GENERAL, shortlist
from search import punctuated_search, role_detail

SRC = Path(__file__).resolve().parents[1]
RUNS = ('stream-review-20261228-232513', 'stream-review-20261229-132802',
        'stream-review-20261229-134114')


def checked(query, chunks):
    hits = [dict(chunk=c, evidence_audit={}) for c in chunks]
    role_detail.review(query, hits)
    return {h['chunk']['chunk_id']: h['role_detail'] for h in hits if 'role_detail' in h}


def select(query, hits):
    """Do not reduce an unrecognized question or an ungrounded candidate pool."""
    rows = [(h['chunk']['chunk_id'], h['channel_ranks']) for h in hits]
    frame = role_detail.parse(query)
    if not frame or frame['kind'] != 'strike':
        return [cid for cid, _ in rows]
    roles = checked(query, [h['chunk'] for h in hits])
    if not roles:
        return [cid for cid, _ in rows]
    keep = set(roles)
    # Never drop a specialized channel or a leading single-channel hit.
    keep.update(cid for cid, ranks in rows if set(ranks) - GENERAL or min(ranks.values()) <= 10)
    rest = [row for row in rows if row[0] not in keep]
    budget = max(20, (3 * len(rows) + 3) // 4)
    keep.update(shortlist(rest, max(0, budget-len(keep))))
    return [cid for cid, _ in rows if cid in keep]


def replay():
    totals = [0] * 6
    with punctuated_search.connect() as db:
        for run in RUNS:
            paths = sorted((SRC / 'data' / run).glob('[1-4].json'))
            if len(paths) != dict(zip(RUNS, (3, 2, 4)))[run]:
                raise ValueError('Incomplete input: ' + run)
            for path in paths:
                d = json.loads(path.read_text(encoding='utf8'))[-1]['value']
                q = d['query']
                if role_detail.parse(q)['kind'] != 'strike':
                    continue
                ranks = {r['chunk_id']: r['channel_ranks']
                         for r in d['evidence_pipeline']['candidate_diagnostics']}
                hits = []
                for cid in d['audited_candidate_ids']:
                    chunk = json.loads(db.execute('SELECT payload FROM chunks WHERE chunk_id=?', (cid,)).fetchone()[0])
                    hits.append(dict(chunk=chunk, channel_ranks=ranks[cid]))
                kept = set(select(q, hits))
                # Only now read display order. Replay on today's code, not old audit labels.
                original = [h['chunk'] for h in d['hits']]
                if any(c != next(h['chunk'] for h in hits if h['chunk']['chunk_id'] == c['chunk_id'])
                       for c in original):
                    raise ValueError('Changed source: ' + q)
                roles = checked(q, original)
                retained = checked(q, [c for c in original if c['chunk_id'] in kept])
                top = [c['chunk_id'] for c in original[:5]]
                lost = [cid for cid in top if cid not in kept]
                changed = [cid for cid in roles if roles[cid] != retained.get(cid)]
                print(q, len(hits), len(kept), 'roles', list(roles), 'lost5', lost, 'changed', changed)
                counts = [len(hits), len(kept), int(top[0] in kept), 5-len(lost), len(roles), len(changed)]
                totals = [a+b for a,b in zip(totals, counts)]
    print('pool kept first top5 roles changed', totals)


def live():
    from semantic_worker import STATE
    from search.semantic_reranker import Reranker
    from scripts.pipeline import config
    from scripts.check_reranker_budget_live import compare

    case = json.loads((SRC / 'docs/stream_instrument_transfer.json').read_text(encoding='utf8'))['cases'][0]
    model = Reranker(STATE)
    model.score('热身', ['计时'] * 4)
    with closing(sqlite3.connect(config.DB_PATH.as_uri() + '?mode=ro', uri=True)) as db:
        db.row_factory = sqlite3.Row
        results = compare(dict(query=case['query'], quote=case['references'][0][3]),
                          db.cursor(), model, ('reduced', 'full'), selector=select)

    def cards(mode):
        return {h['chunk']['chunk_id']: h['role_detail'] for h in results[mode]['hits']
                if 'role_detail' in h}

    if not cards('full') or cards('full') != cards('reduced'):
        raise ValueError('Different or absent role citations')
    for mode, result in results.items():
        if result['hits'][0]['chunk']['chunk_id'] != case['references'][0][0]:
            raise ValueError('Expected source not first: ' + mode)
        print(mode, 'roles', [(cid, role['reversed'], role['citations']['所用器物']['quote'],
                               role['citations']['原文所记结果']['quote']) for cid, role in cards(mode).items()])


if __name__ == '__main__':
    if sys.argv[1:] == ['--live']:
        from search.semantic_bridge import worker
        try:
            live()
        finally:
            worker.close()
    elif not sys.argv[1:]:
        replay()
    else:
        raise SystemExit('Expected --live or no arguments')
