"""Run the frozen search sample once, saving private evidence for review."""
from contextlib import closing
from functools import wraps
import hashlib
import json
from pathlib import Path
import sqlite3
from time import perf_counter
from unittest.mock import patch

from scripts.pipeline import config
from search import evidence_pipeline as E, punctuated_search as S, person_recall


def run(query, cursor):
    from search.semantic_bridge import worker
    profile = {}
    reused = []
    rerank_timings = []

    def timer(module, attr):
        original = getattr(module, attr)

        @wraps(original)
        def measured(*args, **kwargs):
            start = perf_counter()
            value = original(*args, **kwargs)
            key = ('worker' if module is worker else module.__name__) + '.' + attr
            if module is worker and attr == 'rerank':
                # Round trip includes lazy model setup, IPC and scoring.
                reused.append(value.get('reused_rows'))
                rerank_timings.append({k: value[k] for k in ('load_ms', 'preloaded', 'tokenize_ms', 'inference_ms') if k in value})
            profile[key] = profile.get(key, 0) + (perf_counter()-start)*1000
            return value
        return patch.object(module, attr, measured)

    from contextlib import ExitStack
    with ExitStack() as stack:
        for module, names in [(worker, ('_start', 'rerank')),
                              (E.R, ('candidates','rank')),
                              (E, ('context','audit','focus','biography_context_candidates')),
                              (person_recall, ('candidates','mark_name_overlap'))]:
            for name in names:
                stack.enter_context(timer(module, name))
        result = S.run(query, mode='evidence', cur=cursor)
    result['rerank_reused_rows'] = reused
    result['rerank_timings'] = rerank_timings
    result['profile_ms'] = {k:round(v, 2) for k,v in profile.items()}
    return result


def main(*, roles=False):
    src = Path(__file__).resolve().parents[1]
    fixture = 'role_detail_holdout.json' if roles else 'independent_person_check.json'
    frozen = (src/'docs'/fixture).read_bytes()
    from datetime import datetime
    prefix = 'role-check' if roles else 'person-check'
    out = src/'data'/datetime.now().strftime(prefix + '-%Y%m%d-%H%M%S')
    print(out, flush=True)
    out.mkdir(exist_ok=False)
    (out/'sample.sha256').write_text(hashlib.sha256(frozen).hexdigest(), encoding='ascii')
    with closing(sqlite3.connect(config.DB_PATH.as_uri()+'?mode=ro', uri=True)) as db, S.connect() as chunks:
        db.row_factory = sqlite3.Row
        for i, case in enumerate(json.loads(frozen)['cases'], 1):
            result = run(case['query'], db.cursor())
            ids = result['audited_candidate_ids']
            matches = {'quote': [], 'trap': []}
            for cid in ids:
                row = chunks.execute('SELECT payload FROM chunks WHERE chunk_id=?', (cid,)).fetchone()
                text = json.loads(row[0])['text_orig']
                for key in matches:
                    if case[key] in text:
                        matches[key].append(cid)
            result['matches'] = matches
            (out/f'{i}.json').write_text(json.dumps(result, ensure_ascii=False), encoding='utf8')
            print(i, result['elapsed_ms'], result['timings'], result['evidence_pipeline']['reranker_ms'],
                  result['profile_ms'], matches, flush=True)


if __name__ == '__main__':
    import argparse
    parser = argparse.ArgumentParser()
    parser.add_argument('--roles', action='store_true', help='Run the frozen role sample')
    main(roles=parser.parse_args().roles)
