"""Read one previously exposed case with supplemental evidence and one new question."""
import json
from pathlib import Path

from scripts.audit_cross_book_recall import follow_up
from scripts.local_rag_pilot import _live_search
from scripts.verify_rag_semantic36 import LOCK, PRIVATE, read_locked
from search import local_rag, punctuated, punctuated_search
from search.local_evidence_reader import LocalReader
from search.polity_evidence import Sources

OUT = PRIVATE.parent / 'cross-book-pair-01'
QUESTION = '《史记》和《汉书》里陈平分肉时，父老称赞他后，他本人说如果能治理天下会怎样？'


def save(name, value):
    with (OUT / (name + '.json')).open('x', encoding='utf8') as f:
        json.dump(value, f, ensure_ascii=False, indent=2)


def prepare(key, saved, db, sources):
    query, hits = saved['query'], saved['hits']
    trial = follow_up(db, query, hits)
    original = local_rag.evidence_packet(saved, sources)
    save(key + '-before', original)
    if 'arms' in trial:
        added, top = trial['arms']['gap']
        summary = dict(terms=trial['terms'], missing=trial['missing'],
                       candidates=[h['chunk']['chunk_id'] for h in added])
        packet = local_rag.evidence_packet(dict(query=query, hits=top), sources)
    else:
        summary, packet = trial, original
    for unit in packet['evidence']:
        sources.check(unit)
    save(key + '-probe', summary)
    save(key + '-packet', packet)
    print(key, summary, original['hit_ids'], packet['hit_ids'], flush=True)
    return query, packet


def main():
    OUT.mkdir()
    manifest = json.loads(LOCK.read_bytes())
    old = next(c for c in read_locked('pilot.questions.json', manifest)
               if c['id'] == 'dfada1f0d5ef')
    snapshot = PRIVATE / 'pilot-first' / (old['id'] + '-search.json')
    saved = json.loads(snapshot.read_bytes())
    if saved['query'] != old['question']:
        raise ValueError('pilot query mismatch')
    save('questions', [old['question'], QUESTION])
    live = _live_search(QUESTION)
    save('new-search', live)
    print('search ms', live['elapsed_ms'], flush=True)
    with punctuated.connect() as lib, punctuated_search.connect() as db:
        sources = Sources(None, lib, {})
        prepared = {k: prepare(k, s, db, sources) for k, s in [('pilot', saved), ('new', live)]}
        with LocalReader(model='qwen3-4b', timeout=120, log_dir=OUT) as reader:
            for key, (query, packet) in prepared.items():
                try:
                    raw = local_rag.read(reader, query, packet)
                    save(key + '-raw', raw)
                    answer = local_rag.resolve_answer(raw['output'], query, packet, sources)
                    save(key + '-answer', answer)
                    print(key, raw['elapsed_ms'], raw['output'], answer, flush=True)
                except (OSError, RuntimeError, ValueError, KeyError) as exc:
                    save(key + '-error', dict(error=str(exc)))
                    print(key, str(exc), flush=True)


if __name__ == '__main__':
    main()
