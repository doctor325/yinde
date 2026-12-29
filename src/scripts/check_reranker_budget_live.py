"""Paired FP32 budget experiment. Only invoked from the command line."""
from contextlib import closing
from copy import deepcopy
import json
from pathlib import Path
import sqlite3
import sys
from datetime import datetime
from time import perf_counter
from unittest.mock import patch

from scripts.check_reranker_budget import shortlist
from scripts.pipeline import config
from search import evidence_pipeline, person_recall, punctuated_search

SRC = Path(__file__).resolve().parents[1]


def compare(case, cursor, model, order, output=None, *, selector=None):
    evaluate = evidence_pipeline.evaluate
    attach = person_recall.attach
    pools, results, elapsed = {}, {}, {}

    def paired(query, conn, dense, batches, book, **kwargs):
        for mode in order:
            def select(hits, extra, limit):
                attach(hits, extra, limit)
                rows = [(h['chunk']['chunk_id'], dict(h['channel_ranks'])) for h in hits]
                pools[mode] = rows
                if mode == 'reduced':
                    keep = set(selector(query, hits) if selector else
                               shortlist(rows, (3 * len(rows) + 3) // 4))
                    hits[:] = [h for h in hits if h['chunk']['chunk_id'] in keep]

            def score(q, texts):
                report = model.score(q, texts)
                if report['reused_rows']:
                    raise RuntimeError('Unexpected cache hit')
                return report

            model._batches.clear()
            inputs = deepcopy((dense, batches))
            with patch.object(person_recall, 'attach', select):
                start = perf_counter()
                results[mode] = evaluate(query, conn, *inputs, book, rerank=score, **kwargs)
                elapsed[mode] = (perf_counter() - start) * 1000
        return results['full']

    with patch.object(evidence_pipeline, 'evaluate', paired):
        response = punctuated_search.run(case['query'], mode='evidence', cur=cursor)
    if pools['full'] != pools['reduced'] or not pools['full']:
        raise ValueError('Admission changed before pruning')
    # One shared retrieval. Remove both measured branches from the outer timer.
    common = response['elapsed_ms'] - sum(elapsed.values())
    if output:
        output.write_text(json.dumps(dict(query=case['query'], common_ms=common,
                                         elapsed=elapsed, results=results), ensure_ascii=False), encoding='utf8')
    print(case['query'], 'shared_ms', round(common, 1), flush=True)
    with punctuated_search.connect() as db:
        targets = set()
        for cid, _ in pools['full']:
            payload = db.execute('SELECT payload FROM chunks WHERE chunk_id=?', (cid,)).fetchone()[0]
            if case['quote'] in json.loads(payload)['text_orig']:
                targets.add(cid)
    for mode in order:
        result = results[mode]
        data = result['pipeline']
        rows = data['candidate_diagnostics']
        top = [h['chunk']['chunk_id'] for h in result['hits'][:5]]
        clues = [(h['chunk']['chunk_id'], h['evidence_focus']['text'][:90])
                 for h in result['hits'] if h['evidence_audit']['status'] == 'clues_present']
        print(mode, len(rows), 'rerank_ms', data['reranker_ms'], 'branch_ms', round(elapsed[mode], 1),
              'top', top, 'quote_ranks', [r['final_rank'] for r in rows if r['chunk_id'] in targets],
              'clues', clues, flush=True)

    return results


def main():
    from semantic_worker import STATE
    from search.semantic_reranker import Reranker
    six = sys.argv[1:] == ['--six']
    if sys.argv[1:] and not six:
        raise SystemExit('Expected --six or no arguments')
    fixture = 'reranker_budget_six.json' if six else 'independent_person_check.json'
    cases = json.loads((SRC / 'docs' / fixture).read_text(encoding='utf8'))['cases']
    if six:
        out = SRC / 'data' / datetime.now().strftime('budget-six-%Y%m%d-%H%M%S')
        out.mkdir()
        print(out, flush=True)
    model = Reranker(STATE)
    model.score('热身', ['计时'] * 4)
    with closing(sqlite3.connect(config.DB_PATH.as_uri() + '?mode=ro', uri=True)) as db:
        db.row_factory = sqlite3.Row
        if six:
            for i, case in enumerate(cases, 1):
                order = ('full', 'reduced') if i % 2 else ('reduced', 'full')
                compare(case, db.cursor(), model, order, out / f'{i}.json')
            return
        compare(cases[0], db.cursor(), model, ('full', 'reduced'))
        compare(cases[2], db.cursor(), model, ('reduced', 'full'))


if __name__ == '__main__':
    main()
