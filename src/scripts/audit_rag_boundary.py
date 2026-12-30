"""Offline audit of saved evidence only. No new retrieval or model inference."""
import hashlib
import json
from pathlib import Path

from search import local_rag, punctuated
from search.polity_evidence import Sources

DATA = Path(__file__).resolve().parents[1] / 'data'
FROZEN = '0ee594f000a705fb58fe598e9d7e907c2a56819f609156597230df40169c250e'


def load(path):
    return json.loads(path.read_text(encoding='utf-8-sig'))


def historical(sources):
    folder = DATA / 'local-rag-pilot/independent6-20261211'
    frozen = folder / 'frozen.json'
    report = load(folder / 'report.json')
    if hashlib.sha256(frozen.read_bytes()).hexdigest() != FROZEN or report['frozen_sha256'] != FROZEN:
        raise ValueError('Frozen evaluation changed')
    for case, row in zip(load(frozen), report['results'], strict=True):
        name = case['id']
        if (name, case['question']) != (row['id'], row['question']):
            raise ValueError('Wrong row')
        # Never resolve historical E-numbers against a newly built packet.
        packet = load(folder / f'{name}-packet.json')
        for ref in packet['evidence']:
            sources.check(ref)
        answer = local_rag.resolve_answer(row['output'], row['question'], packet, sources)
        print(name, 'units', len(packet['evidence']), 'omitted', len(packet.get('omitted', [])),
              'raw/then/now', row['output']['status'], row['answer']['status'], answer['status'],
              [claim['text'] for claim in answer['claims']])


def direction_probe(sources):
    """Construct opposing claims about one attested action, not model outputs."""
    fixture = load(DATA.parent / 'docs/appointment_budget_pair.json')
    saved = load(DATA / 'appointment-budget-9164ddb/0.json')['full']
    question = fixture['cases'][0]['query']
    packet = local_rag.evidence_packet(dict(saved, query=question), sources)
    ref = next(item for item in packet['evidence'] if fixture['quote'] in item['quote'])
    for text, key in [('难当任命保宗为镇南将军。', ref['id']),
                      ('保宗任命难当为镇南将军。', ref['id']),
                      ('难当任命保宗为镇南将军。', 'E9999')]:
        raw = dict(status='answer', claims=[dict(text=text, evidence_ids=[key])])
        try:
            result = local_rag.resolve_answer(raw, question, packet, sources)
        except ValueError as exc:
            if key != 'E9999':
                raise
            print('invalid ID', str(exc))
        else:
            print('constructed', key, text, result['status'], result['claims'])


if __name__ == '__main__':
    with punctuated.connect() as library:
        sources = Sources(None, library, {})
        historical(sources)
        direction_probe(sources)
