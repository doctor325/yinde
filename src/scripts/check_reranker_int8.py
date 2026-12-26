"""Offline CPU comparison only. Never write to the active model or index."""
import json
from pathlib import Path
import shutil
import subprocess
import sys
from tempfile import TemporaryDirectory

from scripts.check_reranker_threads import STATE, Reranker, rank, sample
from scripts.setup_semantic_reranker import REVISION, digest

TRIAL = STATE / 'reranker-int8-probe'
MODEL = 'onnx/model.onnx'
SOURCE = '15b9a8c3da82eddf263df571281166e00e9308fe19d077084b642ebfcaf06d2b'


def build():
    import onnxruntime as ort
    from onnxruntime.quantization import QuantType, quantize_dynamic

    source = STATE / 'reranker'
    receipt = json.loads((source / 'receipt.json').read_text(encoding='utf8'))
    if receipt['revision'] != REVISION or digest(source / MODEL) != SOURCE:
        raise ValueError('Unexpected source revision or weights')
    with TemporaryDirectory(dir=STATE) as tmp:
        folder = Path(tmp) / 'reranker'
        (folder / 'onnx').mkdir(parents=True)
        for entry in receipt['files']:
            name = entry['file']
            if name == MODEL:
                continue
            if Path(name).name != name or digest(source / name) != entry['sha256']:
                raise ValueError('Unexpected metadata file')
            shutil.copyfile(source / name, folder / name)
        opts = dict(per_channel=True, op_types_to_quantize=['MatMul', 'Gather'])
        target = folder / MODEL
        quantize_dynamic(source / MODEL, target, weight_type=QuantType.QInt8, **opts)
        meta = next(item for item in receipt['files'] if item['file'] == MODEL)
        meta['parent'] = dict(meta)
        meta.update(source='local-dynamic-QInt8', sha256=digest(target), bytes=target.stat().st_size)
        receipt['quantization'] = dict(ort=ort.__version__, **opts)
        (folder / 'receipt.json').write_text(json.dumps(receipt, indent=2), encoding='utf8')
        TRIAL.mkdir()
        folder.rename(TRIAL / 'reranker')
        print('bytes', meta['bytes'], 'sha256', meta['sha256'], flush=True)


def measure(state):
    model = Reranker(state)
    model.score('热身', ['本地模型计时'] * 4)
    reports = []
    for i in (2, 3):
        query, texts = sample(STATE.parent / 'person-check-20261225-224420' / f'{i}.json')
        result = model.score(query, texts)
        single = model.score(query, texts[:1])
        if result['reused_rows'] or single['reused_rows']:
            raise RuntimeError('Unexpected cache reuse')
        result['single_delta'] = abs(result['scores'][0] - single['scores'][0])
        reports.append(result)
    print(json.dumps(dict(load=model.load_ms, cases=reports)))


def compare():
    def run(mode):
        raw = subprocess.check_output([sys.executable, '-B', '-m', 'scripts.check_reranker_int8', mode],
                                      timeout=90)
        data = json.loads(raw)
        print(mode, data['load'], flush=True)
        return data['cases']

    baseline = run('fp32')
    trial = run('int8')
    for i, (a, b) in enumerate(zip(baseline, trial, strict=True), 2):
        x, y = a['scores'], b['scores']
        delta = [abs(u-v) for u, v in zip(x, y, strict=True)]
        print(i, 'inference_ms', a['inference_ms'], b['inference_ms'],
              'single_delta', a['single_delta'], b['single_delta'],
              'max/mean', max(delta), sum(delta)/len(delta),
              'order', rank(x), rank(y), 'same_top5', rank(x)[:5] == rank(y)[:5],
              'same_truncation', a['truncated_indices'] == b['truncated_indices'])


if __name__ == '__main__':
    if sys.argv[1:] == ['build']:
        build()
    elif sys.argv[1:] == ['fp32']:
        measure(STATE)
    elif sys.argv[1:] == ['int8']:
        measure(TRIAL)
    elif not sys.argv[1:]:
        compare()
    else:
        raise SystemExit('Expected build or no arguments')
