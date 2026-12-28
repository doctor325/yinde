"""Run the variant probe through the real evidence pipeline, with no gold inputs."""
from contextlib import closing
from datetime import datetime
import json
import sqlite3

from scripts.check_query_roles import ROOT, LocalReader, parse
from scripts.check_role_recall import S, config, run
from scripts.check_role_variants import SOURCE, collect

INDEPENDENT = '李绩的表字叫什么？'


def main():
    out = ROOT / 'data' / datetime.now().strftime('variant-rank-%Y%m%d-%H%M%S')
    out.mkdir()
    print(out.name, flush=True)
    baseline = json.loads((SOURCE/'control-result.json').read_text(encoding='utf8'))
    with LocalReader(log_dir=out, timeout=30) as reader:
        independent = parse(reader, INDEPENDENT)
    (out/'independent.json').write_text(json.dumps(independent, ensure_ascii=False), encoding='utf8')
    print(independent['raw'], flush=True)
    with closing(sqlite3.connect(config.DB_PATH.as_uri()+'?mode=ro', uri=True)) as db, S.connect() as conn:
        db.row_factory = sqlite3.Row
        for key, row in [('control', baseline['probe']['model']), ('independent', independent)]:
            evidence = {}

            def retrieve(connection, model):
                pool, counts, variant, order = collect(connection, model)
                evidence['variant'] = variant
                return sorted(pool, key=order), counts

            result = run(conn, db.cursor(), row, retrieve=retrieve)
            probe = result['probe']
            probe.update(evidence)
            if key == 'control':
                print('same base', probe['original'] == baseline['audited_candidate_ids'])
            (out/f'{key}-result.json').write_text(json.dumps(result, ensure_ascii=False), encoding='utf8')
            print(key, probe['counts'], len(probe['original']), len(probe['added']),
                  probe['lookup_seconds'], result['elapsed_ms'], flush=True)
            for h in result['hits'][:5]:
                c = h['chunk']
                print(c['chunk_id'], h['evidence_audit']['status'], c['text_orig'].strip()[:38], flush=True)


if __name__ == '__main__':
    main()
