"""One cold reranker per arm. The encoder already imports the runtime in production."""
import gc
import json

from scripts.check_reranker_padding import CASES, DATA, STATE, Reranker, input_text


def main():
    import numpy
    import onnxruntime
    import tokenizers
    saved = json.loads((DATA / CASES[0][0]).read_text(encoding='utf8'))
    query = saved['evidence_pipeline']['rerank_query']
    texts = [input_text(h) for h in saved['hits'][:4]]
    reports = []
    for overlap in (False, True):
        model = Reranker(STATE, overlap=overlap)
        report = model.score(query, texts)
        print('overlap', overlap, model.load_ms, 'first_batch_ms', report['ms'], flush=True)
        if report['reused_rows']:
            raise ValueError('Unexpected score reuse')
        reports.append(report)
        del model
        gc.collect()
    for key in ('scores', 'truncated_indices'):
        if reports[0][key] != reports[1][key]:
            raise ValueError(f'{key} changed')
    print('Identical scores and truncation:', len(texts))


if __name__ == '__main__':
    main()
