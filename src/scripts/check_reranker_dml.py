"""Isolated DirectML vs installed CPU reranker. Run from src with -m scripts.check_reranker_dml."""
from collections import Counter
import json
from pathlib import Path
import subprocess
import sys
from unittest.mock import patch

from scripts.check_reranker_threads import sample, rank, Reranker, STATE

PROBE = STATE / 'gpu-probe'
DML = 'DmlExecutionProvider'


def measure(gpu):
    if gpu:
        sys.path.insert(0, str(PROBE))
    import onnxruntime as ort
    location = PROBE if gpu else STATE / 'deps'
    if not Path(ort.__file__).resolve().is_relative_to(location.resolve()):
        raise RuntimeError('Unexpected runtime path')
    print(ort.__version__, ort.get_available_providers(), file=sys.stderr, flush=True)
    create = ort.InferenceSession

    def session(path, sess_options, providers):
        if not gpu:
            return create(path, sess_options=sess_options, providers=providers)
        if DML not in ort.get_available_providers():
            raise RuntimeError('DirectML unavailable')
        sess_options.enable_mem_pattern = False
        sess_options.execution_mode = ort.ExecutionMode.ORT_SEQUENTIAL
        sess_options.enable_profiling = True
        sess_options.profile_file_prefix = str(PROBE / 'assignment')
        model = create(path, sess_options=sess_options, providers=[DML, 'CPUExecutionProvider'])
        model.disable_fallback()
        if model.get_providers()[0] != DML:
            raise RuntimeError('DirectML session fell back to CPU')
        return model

    with patch.object(ort, 'InferenceSession', session):
        model = Reranker(STATE)
    report = dict(version=ort.__version__, load=model.load_ms, cases=[])
    report['warmup_ms'] = model.score('热身', ['本地模型计时'] * 4)['ms']
    if gpu:
        profile = Path(model.model.end_profiling())
        nodes = [e['args'] for e in json.loads(profile.read_text(encoding='utf8'))
                 if e.get('cat') == 'Node' and e.get('args', {}).get('provider')]
        report['providers'] = Counter(n['provider'] for n in nodes)
        report['cpu_ops'] = Counter(n.get('op_name') for n in nodes if n['provider'] != DML)
        if not report['providers'][DML]:
            raise RuntimeError('No DirectML execution recorded')
    for case in (2, 3):
        path = STATE.parent / 'person-check-20261225-224420' / f'{case}.json'
        result = model.score(*sample(path))
        if result['reused_rows']:
            raise RuntimeError('Unexpected cache hit')
        report['cases'].append(result)
    print(json.dumps(report))


def compare():
    def run(mode):
        data = subprocess.check_output(
            [sys.executable, '-B', '-X', 'utf8', '-m', 'scripts.check_reranker_dml', mode],
            timeout=90)
        result = json.loads(data)
        print(mode, {k: v for k, v in result.items() if k != 'cases'}, flush=True)
        return result['cases']

    gpu = run('gpu')
    cpu = run('cpu')
    for i, (a, b) in enumerate(zip(cpu, gpu, strict=True), 2):
        x, y = a['scores'], b['scores']
        print(i, 'cpu/dml ms', a['inference_ms'], b['inference_ms'],
              'max_delta', max(abs(l-r) for l, r in zip(x, y, strict=True)),
              'same_order', rank(x) == rank(y), 'same_top5', rank(x)[:5] == rank(y)[:5],
              'same_truncation', a['truncated_indices'] == b['truncated_indices'])


if __name__ == '__main__':
    if len(sys.argv) == 1:
        compare()
    else:
        measure(sys.argv[1] == 'gpu')
