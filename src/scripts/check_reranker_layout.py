"""Compare fixed-count batch layouts on two saved, non-divisible card sets."""
import json

from scripts.check_reranker_padding import BatchMeter, DATA
from search.semantic_reranker import Reranker
from semantic_worker import STATE


def pair_text(hit):
    c, f = hit['chunk'], hit['evidence_focus']
    if f.get('activity_context') or hit.get('campaign_context') or hit.get('reward_context'):
        raise ValueError('Unsupported context')
    prev = [n['text_orig'][-60:] for n in hit['context_chunks'] if n['chunk_id'] < c['chunk_id']]
    nxt = [n['text_orig'][:60] for n in hit['context_chunks'] if n['chunk_id'] > c['chunk_id']]
    before = c['text_orig'][max(0, f['start']-60):f['start']] or '\n'.join(prev)
    after = c['text_orig'][f['end']:f['end']+60] or '\n'.join(nxt)
    text = c['book_title']+' '+c.get('heading','')+'\n当前原文：'+f['text']
    if opening := hit.get('person_opening'):
        text = '传记开篇：'+opening['quote']+'\n'+text
    return (text+'\n前文：'+before+'\n后文：'+after)[:1000]


def main():
    advice = json.loads((DATA/'budget-six-20261227-140835/4.json').read_text(encoding='utf8'))['results']['full']
    tool = json.loads((DATA/'stream-review-20261229-134114/3.json').read_text(encoding='utf8'))[-1]['value']
    samples = [(pipeline['rerank_query'], [pair_text(h) for h in rows[:18]], order)
               for pipeline, rows, order in ((advice['pipeline'], advice['hits'], (False, True)),
                                             (tool['evidence_pipeline'], tool['hits'], (True, False)))]
    model = Reranker(STATE)
    model.score('热身', ['本地计时']*4)
    model.model = BatchMeter(model.model)
    for query, texts, order in samples:
        reports = {}
        for balanced in order:
            model._batches.clear()
            model.model.shapes.clear()
            report = model.score(query, texts, balance_padding=balanced)
            shapes = model.model.shapes
            if len(shapes) != 5 or sum(s[0] for s, _ in shapes) != 18 or report['reused_rows']:
                raise ValueError('Incomplete or cached measurement')
            pads = sum(b*w-n for (b,w), n in shapes)
            print(query, balanced, [s for s, _ in shapes], pads, report['inference_ms'], flush=True)
            reports[balanced] = report
        a, b = reports[False], reports[True]
        delta = max(abs(x-y) for x,y in zip(a['scores'], b['scores'], strict=True))
        same = sorted(range(18), key=a['scores'].__getitem__) == sorted(range(18), key=b['scores'].__getitem__)
        print('max_abs_delta', delta, 'same_order', same, 'same_truncation',
              a['truncated_indices'] == b['truncated_indices'])


if __name__ == '__main__':
    main()
