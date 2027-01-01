"""Small independent dispatch audit; references are used only after generation."""
import json
import time
from unittest.mock import patch

from desktop.readings import Readings
from scripts.pipeline import config
from search import local_rag, punctuated_search, semantic_bridge
from search.attested_places import ATTESTED_PLACES
from search.local_evidence_reader import ROOT
from contextlib import closing
import sqlite3

CASES = (
    '《晋书》里李俨派谁向苻坚求救？',
    '《宋史》里李守贞派谁向李景求援？',
    '《宋史》里李景派谁向李守贞求援？',
)
OUT = ROOT / 'src/data/local-rag-pilot/dispatch-independent-04'


def capture(index, question):
    folder = OUT / str(index)
    folder.mkdir(parents=True, exist_ok=True)

    def save(name, data):
        with (folder / (name + '.json')).open('x', encoding='utf8') as f:
            json.dump(data, f, ensure_ascii=False)

    def load(name):
        return json.loads((folder / (name + '.json')).read_bytes())

    if not (folder / 'search.json').exists():
        start = time.monotonic()
        timing = {}

        def preview(value):
            if value.get('hits'):
                timing.setdefault('preview', round(time.monotonic() - start, 2))

        proc = semantic_bridge.worker.proc
        cold = proc is None or proc.poll() is not None
        with closing(sqlite3.connect(config.DB_PATH.as_uri() + '?mode=ro', uri=True)) as db:
            db.row_factory = sqlite3.Row
            found = punctuated_search.run(question, mode='evidence', cur=db.cursor(),
                                          place_attestations=ATTESTED_PLACES,
                                          parallel_recall=cold, preload_reranker=cold,
                                          on_preview=preview)
        timing['search'] = round(time.monotonic() - start, 2)
        save('search', dict(found=found, timing=timing))
    cached = load('search')
    saved = cached['found']
    if saved['query'] != question:
        raise ValueError('question mismatch')
    print(index, cached['timing'], len(saved['hits']), flush=True)
    if not (folder / 'result.json').exists():
        service = Readings(ROOT)
        original = local_rag.read

        def record(*args):
            raw = original(*args)
            save('raw', raw)
            return raw

        try:
            key = service.remember(saved)
            if not key:
                save('result', dict(evidence=[], answer={}, review={}))
            else:
                start = time.monotonic()
                with patch.object(local_rag, 'read', record):
                    result = service.generate(key)
                result.pop('snapshot')
                result['generation_stage'] = round(time.monotonic() - start, 2)
                save('result', result)
        finally:
            service.close()
    result = load('result')
    print(index, result.get('generation_stage'), result['answer'].get('status'),
          result['answer'].get('claims'), result['review'].get('claim_status'), flush=True)


if __name__ == '__main__':
    try:
        for number, query in enumerate(CASES):
            capture(number, query)
    finally:
        semantic_bridge.worker.close()
