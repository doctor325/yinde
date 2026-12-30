"""Score full pools once and replay event selection on the same FP32 scores."""
from contextlib import closing
from copy import deepcopy
import json
from pathlib import Path
import sqlite3
from unittest.mock import patch

from scripts.pipeline import config
from search import evidence_pipeline as E, punctuated_search as S, semantic_bridge

SRC = Path(__file__).resolve().parents[1]


def run_pair(case, db, fixture):
    evaluate = E.evaluate
    saved = {}
    results = {}

    def paired(query, conn, dense, batches, book, **kwargs):
        def capture(q, texts):
            saved['input'] = q, tuple(texts)
            saved['report'] = semantic_bridge.worker.rerank(q, texts)
            return saved['report']

        results['full'] = evaluate(query, conn, *deepcopy((dense, batches)), book, rerank=capture, **kwargs)
        ids = results['full']['candidate_ids']

        def replay(q, texts):
            original, pairs = saved['input']
            if original != q:
                raise ValueError('Question changed')
            # Match in admission order and verify IDs after the call.
            positions = iter(range(len(pairs)))
            indices = [next(i for i in positions if pairs[i] == text) for text in texts]
            saved['indices'] = indices
            report = saved['report']
            return dict(scores=[report['scores'][i] for i in indices], ms=0,
                        truncated_indices=[j for j,i in enumerate(indices) if i in report['truncated_indices']])

        results['trial'] = evaluate(query, conn, dense, batches, book, rerank=replay, event_budget=True, **kwargs)
        if [ids[i] for i in saved.get('indices', [])] != results['trial']['candidate_ids']:
            raise ValueError('Candidate mapping changed')
        return results['full']

    with patch.object(E, 'evaluate', paired):
        response = S.run(case['query'], cur=db.cursor(), mode='evidence')
    print(case['query'], response['elapsed_ms'], results['trial']['pipeline']['event_budget'])
    refs = dict(fixture['references'])
    for mode, result in results.items():
        rows = result['pipeline']['candidate_diagnostics']
        hits = result['hits']
        print(mode, len(rows), 'top', [h['chunk']['chunk_id'] for h in hits[:5]],
              'refs', [(r['chunk_id'], r['final_rank']) for r in rows if r['chunk_id'] in refs])
        for hit in hits:
            chunk = hit['chunk']
            role = hit.get('role_detail', {})
            status = hit['evidence_audit']['status']
            if chunk['chunk_id'] in refs or role or status == 'clues_present':
                print(chunk['chunk_id'], status, role.get('reversed'),
                      [v['quote'] for v in role.get('citations', {}).values()],
                      fixture['quote'] in chunk['text_orig'])
    return results


def main():
    fixture = json.loads((SRC/'docs/appointment_budget_pair.json').read_text(encoding='utf-8-sig'))
    with S.connect() as conn:
        for cid,title in fixture['references']:
            c = json.loads(conn.execute('SELECT payload FROM chunks WHERE chunk_id=?', (cid,)).fetchone()[0])
            if c['title'] != title or fixture['quote'] not in c['text_orig']:
                raise ValueError('Source changed')
    out = SRC/'data/appointment-budget-9164ddb'
    out.mkdir(exist_ok=True)
    try:
        with closing(sqlite3.connect(config.DB_PATH.as_uri()+'?mode=ro', uri=True)) as db:
            db.row_factory = sqlite3.Row
            for i, case in enumerate(fixture['cases']):
                results = run_pair(case, db, fixture)
                (out/f'{i}.json').write_text(json.dumps(results, ensure_ascii=False), encoding='utf8')
    finally:
        semantic_bridge.worker.close()


if __name__ == '__main__':
    main()
