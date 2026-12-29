"""One pass through the authenticated local desktop endpoint. No UI automation."""
import argparse
from datetime import datetime
from hashlib import sha256
from http.cookiejar import CookieJar
import json
from pathlib import Path
from time import perf_counter
from urllib.parse import urlencode
from urllib.request import build_opener, HTTPCookieProcessor, ProxyHandler

from desktop.runtime import DesktopServer

ROOT = Path(__file__).resolve().parents[2]


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--cases', choices=('stream_role_cases', 'stream_instrument_holdout',
                                            'stream_instrument_transfer'),
                        default='stream_role_cases')
    fixture = parser.parse_args().cases
    raw = (ROOT / 'src/docs' / (fixture + '.json')).read_bytes()
    queries = [case['query'] for case in json.loads(raw)['cases']]
    out = ROOT/'src/data'/datetime.now().strftime('stream-review-%Y%m%d-%H%M%S')
    out.mkdir()
    (out/'fixture.sha256').write_text(sha256(raw).hexdigest(), encoding='ascii')
    print(out.name, flush=True)
    client = build_opener(ProxyHandler({}), HTTPCookieProcessor(CookieJar()))
    server = DesktopServer(ROOT).start()
    try:
        with client.open(server.entry, timeout=15) as page:
            assert b'window.YindeSearchStream=true' in page.read()
        for i, query in enumerate(queries, 1):
            path = '/api/desktop/search-stream?' + urlencode({'q': query, 'strategy': 'evidence', 'page': 1})
            started = perf_counter()
            stages = []
            with client.open(server.origin+path, timeout=150) as response:
                for line in response:
                    elapsed = round(perf_counter()-started, 3)
                    event = json.loads(line)
                    event['seconds'] = elapsed
                    stages.append(event)
                    result = event['value']
                    if event['stage'] != 'error':
                        assert result['query'] == query
                        print(i, event['stage'], elapsed, [h['chunk']['chunk_id'] for h in result['hits'][:5]], flush=True)
            (out/f'{i}.json').write_text(json.dumps(stages, ensure_ascii=False), encoding='utf8')
            if not stages or stages[-1]['stage'] != 'final':
                raise RuntimeError(f'Incomplete stream for case {i}')
    finally:
        server.close()
        from search.semantic_bridge import worker
        worker.close()


if __name__ == '__main__':
    main()
