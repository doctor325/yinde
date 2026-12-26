"""Compare two CPU thread counts on saved candidates without running retrieval."""
import json
from pathlib import Path

from semantic_worker import STATE
from search.semantic_reranker import Reranker


def sample(path):
    saved = json.loads(path.read_text(encoding='utf8'))
    texts = []
    for hit in saved['hits'][:8]:
        chunk, focus = hit['chunk'], hit['evidence_focus']
        text = chunk['text_orig']
        before = text[max(0, focus['start'] - 60):focus['start']]
        after = text[focus['end']:focus['end'] + 60]
        texts.append(chunk['book_title'] + ' ' + chunk.get('heading', '') +
                     '\n当前原文：' + focus['text'] + '\n前文：' + before + '\n后文：' + after)
    if len(texts) != 8:
        raise ValueError('Expected eight saved hits')
    return saved['query'], texts


def measure(threads, samples):
    # Keep only one session resident. Each question is unique, with no score reuse.
    model = Reranker(STATE, threads=threads)
    print(threads, 'load_ms', model.load_ms, flush=True)
    model.score('热身', ['本地模型计时'] * 4)
    results = {}
    for case in samples:
        model._batches.clear()
        report = model.score(*samples[case])
        if report['reused_rows']:
            raise ValueError('Unexpected cache hit')
        results[case] = report
        print(threads, case, 'inference_ms', report['inference_ms'], 'score_ms', report['ms'], flush=True)
    return results


def rank(scores):
    return sorted(range(len(scores)), key=lambda i: -scores[i])


def main():
    saved = Path(__file__).resolve().parents[1] / 'data/person-check-20261225-224420'
    samples = {case: sample(saved / f'{case}.json') for case in (2, 3)}
    baseline = measure(8, samples)
    trial = measure(4, samples)
    mismatch = False
    for case in samples:
        a, b = baseline[case], trial[case]
        delta = max(abs(x-y) for x, y in zip(a['scores'], b['scores'], strict=True))
        same = rank(a['scores']) == rank(b['scores'])
        print(case, 'max_abs_delta', delta, 'same_order', same)
        mismatch |= delta != 0 or not same or a['truncated_indices'] != b['truncated_indices']
    if mismatch:
        raise SystemExit('Scores, order or truncation changed')


if __name__ == '__main__':
    main()
