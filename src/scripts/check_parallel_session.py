"""Cold first search, then two distinct follow-ups on the same local worker."""
import argparse
from contextlib import closing
import json
import sqlite3

from pathlib import Path
from scripts.check_parallel_recall import digest
from scripts.pipeline import config
from search import punctuated_search, semantic_bridge


def measure(case, db, overlap, cold):
    previews = []
    result = punctuated_search.run(case['query'], mode='evidence', cur=db.cursor(),
        on_preview=previews.append, parallel_recall=overlap, preload_reranker=overlap)
    pipeline = result['evidence_pipeline']
    details = pipeline['rerank_details']
    if (len(previews) != 1 or bool(details.get('load_ms')) != cold or details['reused_rows']
            or (cold and details['preloaded'] != overlap)):
        raise ValueError('Unexpected model load, cache reuse or missing preview')
    hits = result['hits']
    target = next(h for h in hits[:5] if h['chunk']['chunk_id'] == case['id'])
    role = target['role_detail']
    if not role['citations'] or role['reversed'] != (case['axis'] == '反转'):
        raise ValueError('Missing or reversed role citation')
    timings = result['timings']
    row = dict(question=case['query'], preview_ms=previews[0]['elapsed_ms'],
               total_ms=result['elapsed_ms'], semantic_ms=timings['semantic_ms'],
               wait_ms=timings.get('semantic_wait_ms', timings['semantic_ms']),
               inference_ms=details['inference_ms'], rows=len(result['audited_candidate_ids']),
               rank=hits.index(target)+1, reversed=role['reversed'])
    print(row, flush=True)
    row['hashes'] = [digest(v) for v in (previews[0]['hits'], result['audited_candidate_ids'],
                                         pipeline['candidate_diagnostics'], hits)]
    return row


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('mode', choices=('serial', 'overlap'))
    args = parser.parse_args()
    root = Path(__file__).resolve().parents[1]
    cases = json.loads((root/'docs/reranker_budget_six.json').read_text(encoding='utf8'))['cases'][3:6]
    baseline = root/'data/parallel-session-serial.json'
    overlap = args.mode == 'overlap'
    prior = json.loads(baseline.read_text(encoding='utf8')) if overlap else []
    try:
        with closing(sqlite3.connect(config.DB_PATH.as_uri()+'?mode=ro', uri=True)) as db:
            db.row_factory = sqlite3.Row
            rows = [measure(case, db, overlap, i == 0) for i, case in enumerate(cases)]
    finally:
        semantic_bridge.worker.close()
    output = root/'data'/f'parallel-session-{args.mode}.json'
    output.write_text(json.dumps(rows, ensure_ascii=False, indent=2), encoding='utf8')
    if overlap:
        for left, right in zip(prior, rows, strict=True):
            if left['question'] != right['question'] or left['hashes'] != right['hashes']:
                raise ValueError('Preview, pool, scores or cards changed: '+right['question'])
        print('All previews, candidate IDs, diagnostics and cards match.')


if __name__ == '__main__':
    main()
