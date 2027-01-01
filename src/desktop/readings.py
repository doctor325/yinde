"""Desktop-only local readings of bounded, session-owned search snapshots."""
from collections import OrderedDict
from copy import deepcopy
import secrets
import threading

from search import local_rag, punctuated
from search.local_evidence_reader import LocalReader
from search.polity_evidence import Sources, covered
from scripts.biography_context_probe import supplement
from scripts.review_dispatch_pair import review


def prepare(saved, sources):
    packet = local_rag.evidence_packet(saved, sources)
    evidence = packet['evidence']
    budget = local_rag.MAX_SOURCE_CHARS - sum(len(u['quote']) for u in evidence)
    for ref in supplement(saved['query'], saved['hits'], sources, 'event'):
        if ref['method'] != 'event' or len(ref['quote']) > budget:
            continue
        parts = [span for u in evidence if u['page_id'] == ref['page_id'] for span in u['ranges']]
        if all(covered(span, parts) for span in ref['ranges']):
            continue
        page, _ = sources.page(ref['page_id'])
        unit = dict(ref, id=f'E{len(evidence)+1}', source_url=page['source_url'],
                    edition='维基文库录入本 · 标点版', href=local_rag.reader_href(ref))
        evidence.append(sources.check(unit))
        budget -= len(unit['quote'])
    return packet


class Readings:
    def __init__(self, root):
        self.root = root
        self.lock = threading.Lock()
        self.serial = threading.Lock()
        self.entries = OrderedDict()
        self.active = None
        self.closed = False

    def remember(self, result):
        if not result.get('hits') or result.get('evidence_unavailable'):
            return None
        key = secrets.token_urlsafe(24)
        saved = dict(query=result['query'], hits=deepcopy(result['hits'][:5]))
        with self.lock:
            if self.closed:
                return None
            self.entries[key] = (saved, None)
            if len(self.entries) > 4:
                self.entries.popitem(last=False)
        return key

    def cancel(self, key):
        with self.lock:
            self.entries.pop(key, None)
            if self.active and self.active[0] == key:
                self.active[1].cancel()

    def close(self):
        with self.lock:
            self.closed = True
            self.entries.clear()
            if self.active:
                self.active[1].cancel()

    def generate(self, key):
        if not self.serial.acquire(blocking=False):
            raise BlockingIOError('reader busy')
        try:
            with self.lock:
                if key not in self.entries:
                    raise LookupError('expired')
                saved, cached = self.entries[key]
                if cached is not None:
                    return cached
                reader = LocalReader(home=self.root / 'src/data/evidence-reader')
                self.active = key, reader
            with punctuated.connect() as db:
                sources = Sources(None, db, {})
                packet = prepare(saved, sources)
                question = saved['query']
                if not packet['evidence']:
                    raise ValueError('no readable evidence')
                with reader:
                    raw = local_rag.read(reader, question, packet)
                answer = local_rag.resolve_answer(raw['output'], question, packet, sources)
                audit = review(question, packet, answer, saved['hits'], sources)
                result = dict(answer=answer, review=audit, evidence=packet['evidence'],
                              snapshot=key, elapsed_ms=raw['elapsed_ms'])
            with self.lock:
                if key not in self.entries:
                    raise LookupError('expired')
                self.entries[key] = saved, result
            return result
        finally:
            with self.lock:
                self.active = None
            self.serial.release()
