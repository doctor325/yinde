"""Real reranking of possible parallel biographies, never promote to identity proof."""
from contextlib import closing
from datetime import datetime
import json
import re
import sqlite3

from scripts.check_query_roles import ROOT, LocalReader, parse
from scripts.check_role_recall import S, config, run
from scripts.parallel_person_probe import attribute_owner, candidates

SAVED = ROOT / 'data/variant-rank-20261228-141556'
CONTROL = '《晋书》里慕容儁的左长史李绩的表字叫什么？'


def scope(query, link, actor):
    titles = re.findall('《([^》]+)》', query)
    book = S.normalize(link['opening']['title'].split('/')[0])
    if titles and {S.normalize(t) for t in titles} != {book}:
        return 'different_book'
    # No claim of coreference when an additional qualifier has not been checked.
    text = S.normalize(re.sub('《[^》]+》', '', query))
    if not re.fullmatch(r'(?:里|中|中的|里的)?'+re.escape(S.normalize(actor))+
                        r'的?(?:表字叫什么|字叫什么|字是什么)', text):
        return 'unverified_qualifier'
    return 'candidate_only'


def spelling_notice(row, trace):
    """Separate navigation suggestion, not a claim or a BGE rank."""
    actor = attribute_owner(row)
    if not actor:
        return None
    links = [t['link'] for t in trace if t['decision'] == 'candidate_only'
             and t['link']['status'] == 'possible_parallel_only'
             and t['link']['chunks'] and scope(row['query'], t['link'], actor) == 'candidate_only']
    if len(links) != 1:
        return None
    link = links[0]
    opening = link['opening']
    return dict(text=f"你指的是《{opening['title'].split('/')[0]}》中的{opening['name']}吗？"
                     "两处引文相近，人物身份尚未确认。",
                witnesses=[link['source'], link['parallel']], opening_ids=link['chunks'])


def evaluate(conn, cursor, row):
    trace = []

    def retrieve(connection, model):
        actor = attribute_owner(model)
        pool = {}
        for link in candidates(connection, model):
            decision = scope(model['query'], link, actor)
            trace.append(dict(link=link, decision=decision))
            if decision != 'candidate_only':
                continue
            for cid in link['chunks']:
                c = json.loads(connection.execute(
                    'SELECT payload FROM chunks WHERE chunk_id=?', (cid,)).fetchone()[0])
                pool[cid] = dict(chunk=c, ranks={'opening': len(pool)+1}, overlap=0)
        return list(pool.values()), {'openings': len(pool)}

    result = run(conn, cursor, row, retrieve=retrieve)
    result['probe']['identity_trace'] = trace
    result['probe']['notice'] = spelling_notice(row, trace)
    return result


def main():
    out = ROOT / 'data' / datetime.now().strftime('parallel-rank-%Y%m%d-%H%M%S')
    out.mkdir()
    print(out.name, flush=True)
    baseline = json.loads((SAVED/'independent-result.json').read_text(encoding='utf8'))
    first = baseline['probe']['model']
    with LocalReader(log_dir=out, timeout=30) as reader:
        control = parse(reader, CONTROL)
    print(control['raw'], flush=True)
    with closing(sqlite3.connect(config.DB_PATH.as_uri()+'?mode=ro', uri=True)) as db, S.connect() as conn:
        db.row_factory = sqlite3.Row
        for key, row in [('ambiguous', first), ('scoped', control)]:
            result = evaluate(conn, db.cursor(), row)
            p = result['probe']
            if key == 'ambiguous':
                print('same base', p['original'] == baseline['probe']['original'])
                shared = [t['link'] for t in p['identity_trace']]
            else:
                print('same-material decisions', [scope(CONTROL, link, attribute_owner(first)) for link in shared])
            (out/f'{key}.json').write_text(json.dumps(result, ensure_ascii=False), encoding='utf8')
            print(key, [t['decision'] for t in p['identity_trace']], len(p['original']), p['added'],
                  p['lookup_seconds'], result['elapsed_ms'], flush=True)
            for h in result['hits'][:5]:
                c = h['chunk']
                print(c['chunk_id'], h['evidence_audit']['status'], c['text_orig'].strip()[:34], flush=True)


if __name__ == '__main__':
    main()
