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


def holdout():
    """Collect each complete pool once. Flag changed pools for separate paired scoring."""
    from datetime import datetime
    from time import perf_counter
    from unittest.mock import patch
    from scripts.pipeline import config
    from search import person_recall

    fixture = json.loads((SRC / 'docs/strike_budget_holdout.json').read_text(encoding='utf8'))
    out = SRC / 'data' / datetime.now().strftime('strike-holdout-%Y%m%d-%H%M%S')
    out.mkdir()
    print(out.name, flush=True)
    attach = person_recall.attach
    with closing(sqlite3.connect(config.DB_PATH.as_uri() + '?mode=ro', uri=True)) as db:
        db.row_factory = sqlite3.Row
        for i, case in enumerate(fixture['cases'], 1):
            query = case['query']
            pool = []

            def capture(hits, extra, limit):
                attach(hits, extra, limit)
                pool.extend(dict(chunk=h['chunk'], channel_ranks=dict(h['channel_ranks'])) for h in hits)

            with patch.object(person_recall, 'attach', capture):
                full = punctuated_search.run(query, mode='evidence', cur=db.cursor())
            if not pool or [h['chunk']['chunk_id'] for h in pool] != full['audited_candidate_ids']:
                raise ValueError('Incomplete candidate capture')
            start = perf_counter()
            kept = select(query, pool)
            elapsed = round((perf_counter() - start) * 1000, 2)
            ref = fixture['reference']
            ranks = [d['final_rank'] for d in full['evidence_pipeline']['candidate_diagnostics']
                     if d['chunk_id'] == ref['chunk_id']]
            for h in pool:
                c = h['chunk']
                if c['chunk_id'] == ref['chunk_id'] and (
                        c['revision_id'] != ref['revision_id'] or c['title'] != ref['title']
                        or ref['quote'] not in c['text_orig']):
                    raise ValueError('Reference changed')
            cards = [(h['chunk']['chunk_id'], h['role_detail']['reversed']) for h in full['hits']
                     if h.get('role_detail')]
            marked = [h['chunk']['chunk_id'] for h in full['hits']
                      if h['evidence_audit']['status'] == 'clues_present']
            report = dict(full=full, kept=kept, selection_ms=elapsed)
            (out / f'{i}.json').write_text(json.dumps(report, ensure_ascii=False), encoding='utf8')
            print(query, len(pool), len(kept), 'selector_ms', elapsed, 'ref_rank', ranks,
                  'cards', cards, 'marked', marked, 'total_ms', full['elapsed_ms'],
                  'rerank_ms', full['evidence_pipeline']['reranker_ms'], flush=True)
            if kept != full['audited_candidate_ids']:
                raise RuntimeError('Pool changed: paired FP32 verification required before deployment')


def paired_cases(*, dispute=False):
    """Compare both directions after role changes, with no tuning of the selector."""
    from datetime import datetime
    from semantic_worker import STATE
    from search.semantic_reranker import Reranker
    from scripts.pipeline import config
    from scripts.check_reranker_budget_live import compare

    if dispute:
        fixture = json.loads((SRC / 'docs/strike_budget_holdout.json').read_text(encoding='utf8'))
        ref = fixture['reference']
        cid, quote = ref['chunk_id'], ref['quote']
        cases = [(case['query'], case['reverse']) for case in fixture['cases']]
    else:
        cid, _, _, quote = json.loads((SRC / 'docs/stream_instrument_holdout.json').read_text(
            encoding='utf8'))['cases'][0]['references'][0]
        cases = [('夏无且用什么打荆轲？', False), ('荆轲用什么打夏无且？', True)]
    prefix = 'strike-dispute' if dispute else 'strike-short'
    out = SRC / 'data' / datetime.now().strftime(prefix + '-%Y%m%d-%H%M%S')
    out.mkdir()
    print(out.name, flush=True)
    model = Reranker(STATE)
    model.score('热身', ['计时'] * 4)
    with closing(sqlite3.connect(config.DB_PATH.as_uri() + '?mode=ro', uri=True)) as db:
        db.row_factory = sqlite3.Row
        for i, (query, reverse) in enumerate(cases):
            order = ('full', 'reduced') if i == 0 else ('reduced', 'full')
            results = compare(dict(query=query, quote=quote), db.cursor(), model, order,
                              out / f'{i+1}.json', selector=select)
            cards = {}
            for mode in order:
                hits = results[mode]['hits']
                cards[mode] = {h['chunk']['chunk_id']: h['role_detail'] for h in hits if h.get('role_detail')}
                target = cards[mode].get(cid)
                print(mode, 'visible_rank', next((j for j,h in enumerate(hits, 1)
                      if h['chunk']['chunk_id'] == cid), None), 'direction_ok',
                      target is not None and target['reversed'] == reverse, flush=True)
                if dispute:
                    if not target or target['reversed'] != reverse:
                        raise ValueError('Incorrect or missing role attribution')
                    if cid not in [h['chunk']['chunk_id'] for h in hits[:5]]:
                        raise ValueError('Evidence outside first five')
                    refs = target['citations']
                    if refs['所用器物']['quote'] != '笏' or refs['原文所记结果']['quote'] != '流血':
                        raise ValueError('Missing instrument or outcome')
                    if reverse and any(h['evidence_audit']['status'] == 'clues_present' for h in hits):
                        raise ValueError('Unexpected reverse confirmation')
                    print(mode, {k: v['quote'] for k, v in refs.items()})
            print('identical_cards', cards['full'] == cards['reduced'], flush=True)
            if dispute and cards['full'] != cards['reduced']:
                raise ValueError('Role citations changed during pruning')


if __name__ == '__main__':
    commands = {'--live': live, '--holdout': holdout, '--short-pair': paired_cases,
                '--dispute-pair': lambda: paired_cases(dispute=True)}
    if len(sys.argv) == 2 and sys.argv[1] in commands:
        from search.semantic_bridge import worker
        try:
            commands[sys.argv[1]]()
        finally:
            worker.close()
    elif not sys.argv[1:]:
        replay()
    else:
        raise SystemExit('Expected --live, --holdout, --short-pair, --dispute-pair or no arguments')
