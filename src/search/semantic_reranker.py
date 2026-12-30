"""Offline pairwise relevance scores. No entity-specific rules or generation."""
from collections import OrderedDict
import json
import time
from pathlib import Path


def _verified_tokenizer(folder, files, digest, load, overlap):
    """Never parse an unverified tokenizer or return before weight verification."""
    by_name = {item['file']: item for item in files}
    if len(by_name) != len(files) or not {'tokenizer.json', 'onnx/model.onnx'} <= by_name.keys():
        raise ValueError('Incomplete or duplicate reranker receipt')

    def verify(item):
        if digest(folder / item['file']) != item['sha256']:
            raise ValueError('Reranker digest mismatch')

    def weights():
        start = time.perf_counter()
        verify(by_name['onnx/model.onnx'])
        return time.perf_counter() - start

    def tokenizer():
        start = time.perf_counter()
        value = load(str(folder / 'tokenizer.json'))
        return value, time.perf_counter() - start

    start = time.perf_counter()
    for item in files:
        if item['file'] != 'onnx/model.onnx':
            verify(item)
    assets = time.perf_counter() - start
    if overlap:
        from concurrent.futures import ThreadPoolExecutor
        with ThreadPoolExecutor(max_workers=1) as pool:
            pending = pool.submit(weights)
            value, token_time = tokenizer()
            weight_time = pending.result()
    else:
        weight_time = weights()
        value, token_time = tokenizer()
    timings = dict(verify=assets+weight_time, weight_verify=weight_time,
                   tokenizer=token_time, preparation=time.perf_counter()-start)
    return value, {k: round(v*1000, 2) for k,v in timings.items()}


def _batch_sizes(widths, limit):
    """Minimize padded positions for sorted widths without adding calls.

    At a batch boundary only 0..limit-1 unused slots can remain. Prefer
    full earlier batches on ties, preserving the original layout if optimal.
    """
    n = len(widths)
    calls = (n + limit - 1) // limit
    spare = calls * limit - n
    if not spare:
        return (limit,) * calls
    plans = {0: (0, ())}
    for step in range(calls):
        following = {}
        for used, (cost, sizes) in plans.items():
            for skipped in range(spare - used + 1):
                size = limit - skipped
                end = (step + 1) * limit - used - skipped
                if end > n:
                    continue
                candidate = (cost + size * widths[end - 1], sizes + (size,))
                prev = following.get(used + skipped)
                if (prev is None or candidate[0] < prev[0] or
                        (candidate[0] == prev[0] and candidate[1] > prev[1])):
                    following[used + skipped] = candidate
        plans = following
    return plans[spare][1]


class Reranker:
    def __init__(self, state, *, threads=8, overlap=False):
        started = time.perf_counter()
        import numpy as np
        import onnxruntime as ort
        from tokenizers import Tokenizer
        from scripts.setup_semantic_reranker import digest, REVISION
        self.np = np
        folder = Path(state) / 'reranker'
        receipt = json.loads((folder / 'receipt.json').read_text(encoding='utf-8'))
        if receipt['revision'] != REVISION:
            raise ValueError('Unexpected reranker revision')
        self.tokenizer, preparation = _verified_tokenizer(
            folder, receipt['files'], digest, Tokenizer.from_file, overlap)
        self.tokenizer.no_padding()
        self._batches = OrderedDict()
        # Preserve the question, limit only candidate text, record truncations below.
        self.tokenizer.no_truncation()
        ort.disable_telemetry_events()
        options = ort.SessionOptions()
        options.intra_op_num_threads = threads
        options.inter_op_num_threads = 1
        session = time.perf_counter()
        self.model = ort.InferenceSession(str(folder / 'onnx/model.onnx'), sess_options=options,
                                          providers=['CPUExecutionProvider'])
        self.inputs = {x.name for x in self.model.get_inputs()}

        self.load_ms = dict(total=round((time.perf_counter()-started)*1000, 2),
                            **preparation,
                            session=round((time.perf_counter()-session)*1000, 2))

    def score(self, query, texts, *, batch_size=4, balance_padding=False):
        from search.zh import to_simplified
        if not isinstance(query, str) or not 1 <= len(query.strip()) <= 300:
            raise ValueError('Invalid query')
        if not isinstance(texts, list) or len(texts) > 120 or any(not isinstance(t, str) or len(t) > 1000 for t in texts):
            raise ValueError('Invalid candidates')
        if type(batch_size) is not int or batch_size not in (2, 4):
            raise ValueError('Invalid reranker batch size')
        started = time.perf_counter()
        question = to_simplified(query)
        pairs = [(question, to_simplified(t)) for t in texts]
        tokenize = time.perf_counter()
        self.tokenizer.no_truncation()
        encoded = self.tokenizer.encode_batch(pairs) if pairs else []
        lengths = [len(x.ids) for x in encoded]
        truncated = [i for i, n in enumerate(lengths) if n > 512]
        if truncated:
            self.tokenizer.enable_truncation(max_length=512, strategy='only_second')
            for i, item in zip(truncated, self.tokenizer.encode_batch([pairs[i] for i in truncated])):
                encoded[i] = item
        token_ms = (time.perf_counter()-tokenize)*1000
        inference_ms = 0.0
        scores = self.np.empty(len(texts), dtype='float32')
        order = sorted(range(len(texts)), key=lambda i: lengths[i])
        reused = 0
        if balance_padding:
            sizes = _batch_sizes([len(encoded[i].ids) for i in order], batch_size)
        else:
            sizes = [min(batch_size, len(order)-i) for i in range(0, len(order), batch_size)]
        lo = 0
        for size in sizes:
            ids = order[lo:lo+size]
            lo += size
            batch = [encoded[i] for i in ids]
            width = max(len(x.ids) for x in batch)
            for item in batch:
                item.pad(width, pad_id=1, pad_token='<pad>')
            inputs = {name: self.np.asarray([getattr(x, field) for x in batch], dtype='int64')
                      for name, field in (('input_ids', 'ids'), ('attention_mask', 'attention_mask'), ('token_type_ids', 'type_ids'))
                      if name in self.inputs}
            # Cache only identical ONNX inputs, including padding, shape and row order.
            # Each worker owns one model instance. No score survives a worker restart.
            key = tuple((name, a.shape, a.tobytes()) for name, a in inputs.items())
            if key in self._batches:
                self._batches.move_to_end(key)
                values = self._batches[key]
                reused += len(ids)
            else:
                start = time.perf_counter()
                values = self.model.run(None, inputs)[0].reshape(-1)
                inference_ms += (time.perf_counter()-start)*1000
                if len(values) != len(ids) or not self.np.isfinite(values).all():
                    raise ValueError('Invalid reranker output')
                self._batches[key] = values.copy()
                if len(self._batches) > 128:
                    self._batches.popitem(last=False)
            scores[ids] = values
        return {'scores': scores.tolist(), 'truncated_indices': truncated, 'reused_rows': reused,
                'tokenize_ms': round(token_ms, 2), 'inference_ms': round(inference_ms, 2),
                'ms': round((time.perf_counter()-started)*1000, 2)}
