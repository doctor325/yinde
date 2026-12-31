"""Small local reader comparison. No production route, live search or gold input."""
import json

from scripts.audit_dispatch_03 import OUT as DISPATCH, QUESTIONS
from scripts.audit_tang_pair import OUT as TANG, QUESTIONS as TANG_QUESTIONS
from scripts.biography_context_probe import supplement
from search import local_rag, punctuated
from search.local_evidence_reader import LocalReader
from search.polity_evidence import Sources

OUT = DISPATCH.parent / 'dispatch-reader-01'


def save(key, value):
    with (OUT / (key + '.json')).open('x', encoding='utf8') as f:
        json.dump(value, f, ensure_ascii=False, indent=2)


def original(path, question, sources):
    saved = json.loads(path.read_bytes())
    if saved['query'] != question:
        raise ValueError('Snapshot question changed')
    packet = local_rag.evidence_packet(saved, sources)
    for unit in packet['evidence']:
        sources.check(unit)
    return saved, packet


def paired(sources):
    question = TANG_QUESTIONS['help']
    saved, base = original(TANG / 'help.json', question, sources)
    evidence = list(base['evidence'])
    for ref in supplement(question, saved['hits'], sources, 'event'):
        page, _ = sources.page(ref['page_id'])
        unit = dict(ref, id=f'E{len(evidence)+1}', source_url=page['source_url'],
                    edition='维基文库录入本 · 标点版', href=local_rag.reader_href(ref))
        evidence.append(sources.check(unit))
    if len(evidence) == len(base['evidence']):
        raise ValueError('No experimental difference')
    if sum(len(e['quote']) for e in evidence) > local_rag.MAX_SOURCE_CHARS:
        raise ValueError('Comparison would discard existing evidence')
    _, common = original(DISPATCH / '0.json', QUESTIONS[0], sources)
    return [('before', question, base), ('after', question, dict(base, evidence=evidence)),
            ('appeal', QUESTIONS[0], common), ('hostage', QUESTIONS[1], common)]


def main():
    with punctuated.connect() as lib:
        sources = Sources(None, lib, {})
        cases = paired(sources)
        OUT.mkdir()
        save('inputs', cases)
        with LocalReader(model='qwen3-4b', timeout=120, log_dir=OUT) as reader:
            for tag, query, packet in cases:
                try:
                    raw = local_rag.read(reader, query, packet)
                    save(tag + '-raw', raw)
                    print(tag, raw['elapsed_ms'], raw['output'], flush=True)
                    answer = local_rag.resolve_answer(raw['output'], query, packet, sources)
                    save(tag + '-answer', answer)
                    print(answer['status'], answer['claims'], flush=True)
                except (RuntimeError, ValueError, OSError, KeyError) as exc:
                    save(tag + '-error', dict(error=str(exc)))
                    print(tag, str(exc), flush=True)
                    if isinstance(exc, TimeoutError):
                        raise


if __name__ == '__main__':
    main()
