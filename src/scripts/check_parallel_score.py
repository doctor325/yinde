"""Offline paired reranking. Never change the source, query or audit verdict."""
from datetime import datetime
import json
import math

from scripts.check_parallel_rank import ROOT, S, spelling_notice
from search import evidence_pipeline as pipeline
from search.semantic_bridge import worker

SOURCE = ROOT / 'data/parallel-rank-20261228-151334'


def chunk(conn, cid):
    return json.loads(conn.execute('SELECT payload FROM chunks WHERE chunk_id=?', (cid,)).fetchone()[0])


def source_text(conn, c, plan):
    # Reconstruct the plain query_names candidate only, not enriched channels.
    f = pipeline.focus(c, plan)
    neighbors = pipeline.context(conn, c)
    prev = [n['text_orig'][-60:] for n in neighbors if n['chunk_id'] < c['chunk_id']]
    nxt = [n['text_orig'][:60] for n in neighbors if n['chunk_id'] > c['chunk_id']]
    before = c['text_orig'][max(0, f['start']-60):f['start']] or '\n'.join(prev)
    after = c['text_orig'][f['end']:f['end']+60] or '\n'.join(nxt)
    return (c['book_title']+' '+c.get('heading', '')+'\n当前原文：'+f['text']+
            '\n前文：'+before+'\n后文：'+after)


def variants(conn, trace):
    link = trace[0]['link']
    refs = []
    for ref in (link['source'], link['parallel']):
        c = chunk(conn, ref['chunk_id'])
        assert all(c[k] == ref[k] for k in ('page_id','book_id','revision_id','source_sha256'))
        assert c['text_orig'][ref['start']:ref['end']] == ref['quote']
        refs.append(c['book_title']+'：'+ref['quote'])
    c = chunk(conn, link['chunks'][0])
    opening = link['opening']
    assert all(c[k] == opening[k] for k in ('page_id','book_id','revision_id','source_sha256'))
    assert opening['quote'] in c['text_orig']
    return c, '\n'.join(refs)


def negative_controls(saved):
    """Counterfactual only: label unrelated biographies and measure false boosts."""
    d = json.loads((SOURCE/'ambiguous.json').read_text(encoding='utf8'))
    report = json.loads(saved.read_text(encoding='utf8'))
    pipe = d['evidence_pipeline']
    assert pipe['rerank_query'] == report['cases']['ambiguous']['query']
    header = report['texts'][1].split('\n', 1)[0]
    rows = pipe['candidate_diagnostics']
    with S.connect() as conn:
        target = chunk(conn, report['cid'])['heading']
        texts, ids = [], []
        for cid in (222826, 85643):
            c = chunk(conn, cid)
            raw = source_text(conn, c, d['query_plan'])
            assert c['heading'] and c['heading'] != target
            ids.append(cid)
            texts.extend([raw, header.replace(target, c['heading'])+'\n'+raw])
    response = worker.rerank(pipe['rerank_query'], texts)
    assert not response.get('truncated_indices')
    for i, cid in enumerate(ids):
        base = next(r for r in rows if r['chunk_id'] == cid)
        old, new = response['scores'][2*i:2*i+2]
        assert abs(base['score'] - old) < 0.01, (cid, old, base['score'])
        rank = 1+sum(r['score'] >= new for r in rows if r['chunk_id'] != cid)
        print(cid, texts[2*i+1].splitlines()[0], old, new, base['model_rank'], rank)


def main():
    data = {key: json.loads((SOURCE/f'{key}.json').read_text(encoding='utf8'))
            for key in ('ambiguous','scoped')}
    first = data['ambiguous']['probe']
    trace = first['identity_trace']
    notice = spelling_notice(first['model'], trace)
    assert notice and len(trace) == 1 and len(notice['opening_ids']) == 1
    with S.connect() as conn:
        c, refs = variants(conn, trace)
        cid = c['chunk_id']
        assert first['added'] == [cid]
        raw = source_text(conn, c, data['ambiguous']['query_plan'])
    actor = json.loads(first['model']['raw'])['actor']
    header = f"检索名：{actor}。传记名：{c['heading']}。两者可能相关，身份未确认。\n"
    texts = [raw, header+raw, header+refs+'\n'+raw]
    report = dict(cid=cid, texts=texts, cases={})
    for key, d in data.items():
        pipe = d['evidence_pipeline']
        rows = pipe['candidate_diagnostics']
        base = next((r for r in rows if r['chunk_id'] == cid), None)
        assert len(rows) == len(d['audited_candidate_ids'])
        assert bool(base) == (key == 'ambiguous')
        eligible = bool(spelling_notice(d['probe']['model'], trace))
        assert eligible == (key == 'ambiguous')
        response = worker.rerank(pipe['rerank_query'], texts)
        scores = response['scores']
        assert len(scores) == 3 and all(map(math.isfinite, scores)) and not response.get('truncated_indices')
        others = [r['score'] for r in rows if r['chunk_id'] != cid]
        ranks = [1+sum(other >= score for other in others) for score in scores]
        delta = scores[0]-base['score'] if base else None
        if base and (abs(delta) > 0.01 or ranks[0] != base['model_rank']):
            raise ValueError(f'Baseline mismatch {delta}, {ranks}')
        report['cases'][key] = dict(query=pipe['rerank_query'], eligible=eligible,
            count=len(others)+1, scores=scores, ranks=ranks, baseline_delta=delta, ms=response['ms'])
        print(key, report['cases'][key], flush=True)
    out = ROOT / 'data' / datetime.now().strftime('parallel-score-%Y%m%d-%H%M%S.json')
    out.write_text(json.dumps(report, ensure_ascii=False), encoding='utf8')
    print(out.name)


if __name__ == '__main__':
    main()
