"""Offline additive name recall probe. Run with python -m scripts.check_role_recall."""
from contextlib import closing
from datetime import datetime
import json
import sqlite3
from time import perf_counter
from unittest.mock import patch

from scripts.check_query_roles import ROOT, LocalReader, parse
from scripts.pipeline import config
from search import person_recall, punctuated_search as S

CONTROL = '唐太宗为什么把魏征比作镜子？'
CACHE = ROOT / 'data/query-roles-20261227-184602'


def supplements(conn, row):
    if row['errors']:
        return [], {}
    roles = json.loads(row['raw'])
    # Probe only two slots. The model frequently puts a non-person in target.
    terms = list(dict.fromkeys(v for v in (roles['actor'], roles['recipient']) if 2 <= len(v) <= 5))
    return lookup_terms(conn, row["query"], terms)


def lookup_terms(conn, query, terms):
    chunks, counts = {}, {}
    for term in terms:
        batch = S.lexical(conn, term, page_size=100)
        counts[term] = batch['total']
        for rank, hit in enumerate(batch['hits'], 1):
            chunk = hit['chunk']
            record = chunks.setdefault(chunk['chunk_id'], dict(chunk=chunk, ranks={}))
            record['ranks'][term] = rank
    query = S.lookup_text(S.normalize(query))
    for term in terms:
        query = query.replace(S.lookup_text(S.normalize(term)), ' ')
    pairs = {word[i:i+2] for word in query.split() for i in range(len(word)-1)}
    for item in chunks.values():
        text = S.lookup_text(S.normalize(item['chunk']['text_orig']))
        item['overlap'] = sum(pair in text for pair in pairs)
    return sorted(chunks.values(), key=lambda x: (-x['overlap'], -len(x['ranks']),
                                                  min(x['ranks'].values()), x['chunk']['chunk_id'])), counts


def run(conn, cursor, row, *, retrieve=supplements):
    start = perf_counter()
    candidates, counts = retrieve(conn, row)
    lookup = round(perf_counter()-start, 3)
    attach = person_recall.attach
    original, added = [], []

    def extend(hits, extra, limit):
        attach(hits, extra, limit)
        original.extend(h['chunk']['chunk_id'] for h in hits)
        for rank, item in enumerate(candidates, 1):
            if len(hits) >= limit or len(added) >= 20:
                break
            chunk = item['chunk']
            if chunk['chunk_id'] not in original:
                added.append(chunk['chunk_id'])
                hits.append(dict(chunk=chunk, channels=['query_names'], channel_ranks={'query_names': rank}))

    with patch.object(person_recall, 'attach', extend):
        result = S.run(row['query'], mode='evidence', cur=cursor)
    assert original and set(original + added) == set(result['audited_candidate_ids'])
    result['probe'] = dict(model=row, lookup_seconds=lookup, counts=counts, original=original, added=added,
                           pool=[dict(cid=c['chunk']['chunk_id'], ranks=c['ranks'], overlap=c['overlap'])
                                 for c in candidates])
    return result


def main():
    out = ROOT / 'data' / datetime.now().strftime('role-recall-%Y%m%d-%H%M%S')
    out.mkdir()
    print(out, flush=True)
    with LocalReader(log_dir=out, timeout=30) as reader:
        control = parse(reader, CONTROL)
    (out/'control.json').write_text(json.dumps(control, ensure_ascii=False), encoding='utf8')
    print(control['raw'], flush=True)
    with closing(sqlite3.connect(config.DB_PATH.as_uri()+'?mode=ro', uri=True)) as db, S.connect() as conn:
        db.row_factory = sqlite3.Row
        for key in ('2', '3', 'control'):
            row = control if key == 'control' else json.loads((CACHE/f'{key}.json').read_text(encoding='utf8'))
            result = run(conn, db.cursor(), row)
            (out/f'{key}-result.json').write_text(json.dumps(result, ensure_ascii=False), encoding='utf8')
            probe = result['probe']
            print(key, probe['counts'], len(probe['original']), len(probe['added']), probe['lookup_seconds'],
                  result['elapsed_ms'], [h['chunk']['chunk_id'] for h in result['hits'][:5]], flush=True)


if __name__ == '__main__':
    main()
