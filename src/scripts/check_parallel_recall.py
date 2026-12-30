"""Compare one cold evidence request per invocation, using only local assets."""
import argparse
from contextlib import closing
import hashlib
import json
from pathlib import Path
import sqlite3

from scripts.pipeline import config
from search import punctuated_search, semantic_bridge


def digest(value):
    return hashlib.sha256(json.dumps(value, sort_keys=True).encode()).hexdigest()


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('mode', choices=('serial', 'overlap'))
    args = parser.parse_args()
    root = Path(__file__).resolve().parents[1]
    fixture = json.loads((root/'docs/appointment_budget_pair.json').read_text(encoding='utf-8-sig'))
    question = fixture['cases'][0]['query']
    overlap = args.mode == 'overlap'
    previews = []
    try:
        with closing(sqlite3.connect(config.DB_PATH.as_uri()+'?mode=ro', uri=True)) as db:
            db.row_factory = sqlite3.Row
            result = punctuated_search.run(question, mode='evidence', cur=db.cursor(),
                on_preview=previews.append, parallel_recall=overlap, preload_reranker=overlap)
    finally:
        semantic_bridge.worker.close()
    pipeline = result['evidence_pipeline']
    details = pipeline['rerank_details']
    if (len(previews) != 1 or not details.get('load_ms') or details['reused_rows']
            or details['preloaded'] != overlap):
        raise ValueError('Expected one preview and fresh model scores')
    hits = result['hits']
    if hits[0]['role_detail']['citations']['任命与官职']['quote'] != fixture['quote']:
        raise ValueError('Expected appointment citation missing')
    print(args.mode, 'preview', previews[0]['elapsed_ms'], 'total', result['elapsed_ms'],
          result['timings'], 'rerank_call', pipeline['rerank_call_ms'], details)
    print('rows', len(result['audited_candidate_ids']), 'top', [h['chunk']['chunk_id'] for h in hits[:5]])
    for name, value in (('preview', previews[0]['hits']), ('pool', result['audited_candidate_ids']),
                        ('diagnostics', pipeline['candidate_diagnostics']), ('cards', hits)):
        print(name, digest(value))


if __name__ == '__main__':
    main()
