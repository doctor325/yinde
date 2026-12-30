"""One local search, two warm CPU layouts, no candidate pruning or model changes."""
from contextlib import closing
from copy import deepcopy
import json
from pathlib import Path
import sqlite3
from time import perf_counter
from unittest.mock import patch

from scripts.check_reranker_padding import BatchMeter
from scripts.pipeline import config
from search import evidence_pipeline, punctuated_search, semantic_bridge
from search.semantic_reranker import Reranker
from semantic_worker import STATE


def compare(query, cursor, model):
    evaluate = evidence_pipeline.evaluate
    results, reports, inputs, measurements = {}, {}, {}, {}
    paired_ms = 0

    def paired(question, conn, dense, batches, book, **kwargs):
        nonlocal paired_ms
        start = perf_counter()
        for mode in ('balanced', 'default'):
            def score(q, texts):
                inputs[mode] = (q, tuple(texts))
                report = model.score(q, texts, balance_padding=mode == 'balanced')
                reports[mode] = report
                return report

            model._batches.clear()
            model.model.shapes.clear()
            channels = deepcopy((dense, batches))
            t = perf_counter()
            result = evaluate(question, conn, *channels, book, rerank=score, **kwargs)
            elapsed = (perf_counter() - t) * 1000
            results[mode] = result
            shapes = model.model.shapes
            count = len(result['candidate_ids'])
            report = reports[mode]
            if (not count or len(shapes) != (count + 3)//4 or report['reused_rows']
                    or sum(b for (b, _), _ in shapes) != count):
                raise ValueError('Unexpected call count or cache reuse')
            measurements[mode] = dict(rows=count, calls=len(shapes),
                tokens=sum(n for _, n in shapes), padding=sum(b*w-n for (b,w), n in shapes),
                inference_ms=report['inference_ms'], score_ms=report['ms'],
                evidence_ms=round(elapsed, 2))
        paired_ms = (perf_counter() - start) * 1000
        return results['default']

    with patch.object(evidence_pipeline, 'evaluate', paired):
        response = punctuated_search.run(query, cur=cursor, mode='evidence')
    common = response['elapsed_ms'] - paired_ms
    for name, row in measurements.items():
        row['estimated_total_ms'] = round(common + row['evidence_ms'], 2)
        print(name, row)
    a, b = results['default'], results['balanced']
    if inputs['default'] != inputs['balanced'] or a['candidate_ids'] != b['candidate_ids']:
        raise ValueError('Different candidate pools or model inputs')
    original, trial = reports['default'], reports['balanced']
    delta = max(abs(x-y) for x,y in zip(original['scores'], trial['scores'], strict=True))
    print('shared_ms', round(common, 2), 'max_abs_delta', delta)
    if delta or original['truncated_indices'] != trial['truncated_indices']:
        raise ValueError('Scores or truncations changed')
    if a['pipeline']['candidate_diagnostics'] != b['pipeline']['candidate_diagnostics']:
        raise ValueError('Candidate order, channels or audit status changed')
    if a['hits'] != b['hits']:
        raise ValueError('Displayed evidence changed')
    return a['hits']


def main():
    fixture = Path(__file__).resolve().parents[1]/'docs/reranker_budget_six.json'
    case = json.loads(fixture.read_text(encoding='utf8'))['cases'][3]
    model = Reranker(STATE)
    model.score('热身', ['本地计时']*4)
    model.model = BatchMeter(model.model)
    try:
        with closing(sqlite3.connect(config.DB_PATH.as_uri()+'?mode=ro', uri=True)) as db:
            db.row_factory = sqlite3.Row
            hits = compare(case['query'], db.cursor(), model)
    finally:
        semantic_bridge.worker.close()
    top = [h['chunk']['chunk_id'] for h in hits[:5]]
    role = hits[0]['role_detail']
    refs = role['citations']
    print('top', top, 'citations', {k:v['quote'][:65] for k,v in refs.items()})
    if (top[0] != case['id'] or role['reversed'] or
            set(refs) != {'围攻与退兵意向', '进言者', '理由与建议', '称谓依据'}):
        raise ValueError('Expected first result or citations missing')


if __name__ == '__main__':
    main()
