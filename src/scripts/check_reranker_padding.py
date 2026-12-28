"""Compare CPU padding costs on saved evidence cards, without a new search."""
import json
from datetime import datetime

from semantic_worker import STATE
from search.semantic_reranker import Reranker

DATA = STATE.parent
CASES = [('parallel-rank-20261228-151334/ambiguous.json', (4, 2)),
         ('role-recall-20261227-225935/3-result.json', (2, 4))]


def input_text(hit):
    c, focus = hit['chunk'], hit['evidence_focus']
    if any(hit.get(k) for k in ('person_opening', 'campaign_context', 'reward_context')) or focus.get('activity_context'):
        raise ValueError('Expected ordinary context cards')
    text = c['text_orig']
    previous = [n['text_orig'][-60:] for n in hit['context_chunks'] if n['chunk_id'] < c['chunk_id']]
    following = [n['text_orig'][:60] for n in hit['context_chunks'] if n['chunk_id'] > c['chunk_id']]
    before = text[max(0, focus['start']-60):focus['start']] or '\n'.join(previous)
    after = text[focus['end']:focus['end']+60] or '\n'.join(following)
    return (c['book_title']+' '+c.get('heading','')+'\n当前原文：'+focus['text']+
            '\n前文：'+before+'\n后文：'+after)[:1000]


class BatchMeter:
    def __init__(self, session):
        self.session = session
        self.shapes = []

    def run(self, outputs, inputs):
        mask = inputs['attention_mask']
        self.shapes.append((mask.shape, int(mask.sum())))
        return self.session.run(outputs, inputs)


def main():
    model = Reranker(STATE)
    model.score('热身', ['本地计时']*4)
    model.model = BatchMeter(model.model)
    result = dict(load=model.load_ms, cases=[])
    for path, order in CASES:
        d = json.loads((DATA/path).read_text(encoding='utf8'))
        hits = d['hits'][:12]
        texts = [input_text(h) for h in hits]
        query = d['evidence_pipeline']['rerank_query']
        runs = {}
        for size in order:
            model._batches.clear()
            model.model.shapes.clear()
            report = model.score(query, texts, batch_size=size)
            shapes = model.model.shapes.copy()
            if report['reused_rows'] or sum(shape[0] for shape, _ in shapes) != 12:
                raise ValueError('Incomplete measurement')
            tokens = sum(n for _, n in shapes)
            padding = sum(b*w for (b,w), _ in shapes) - tokens
            runs[size] = dict(**report, shapes=shapes, tokens=tokens, padding=padding,
                              rank=sorted(range(len(hits)), key=lambda i: -report['scores'][i]))
            print(path, size, tokens, padding, report['inference_ms'], report['ms'], flush=True)
        a, b = runs[4], runs[2]
        delta = max(abs(x-y) for x, y in zip(a['scores'], b['scores'], strict=True))
        same = a['rank'] == b['rank'] and a['truncated_indices'] == b['truncated_indices']
        print('max_abs_delta', delta, 'same_order_and_truncation', same, flush=True)
        result['cases'].append(dict(path=path, ids=[h['chunk']['chunk_id'] for h in hits],
                                    runs=runs, max_abs_delta=delta, same=same))
    out = DATA / datetime.now().strftime('padding-probe-%Y%m%d-%H%M%S.json')
    out.write_text(json.dumps(result), encoding='utf8')
    print(out.name, model.load_ms)


if __name__ == '__main__':
    main()
