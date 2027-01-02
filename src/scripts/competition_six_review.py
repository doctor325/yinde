"""Read only named development snapshots. Check source locations, not claim truth."""
import json
from pathlib import Path

from search import punctuated
from search.polity_evidence import Sources, source_ref

ROOT = Path(__file__).resolve().parents[1] / 'data/local-rag-pilot'


def read(path):
    return json.loads(path.read_bytes())


def snapshots():
    pilot = ROOT / 'semantic36/pilot-first'
    for case, key, target in [
        ('人物', '1599cb74b124', (245581, '為更名義')),
        ('时间地点', '35f75e05bdbd', (284185, '泰和九年九月生衡於新鄭縣')),
        ('原因', 'c4ef8332ea6e', (74011, '而坐居臣上')),
    ]:
        yield (case, [target], *(read(pilot / f'{key}-{kind}.json')
                               for kind in ('search', 'packet', 'answer')))
    old = ROOT / 'independent6-20261211'
    results = {r['id']: r for r in read(old / 'report.json')['results']}
    books = [(32085, '行至鄿大澤鄉'), (283228, '九百人屯大澤鄉')]
    for case, key, targets in [('证据不足', 'insufficient', [(28714, '凡三往')]),
                               ('对读旧版', 'accounts', books)]:
        search = read(old / f'{key}-search.json')
        assert search['query'] == results[key]['question']
        yield case, targets, search, read(old / f'{key}-packet.json'), results[key]['answer']
    for case, folder, targets in [
        ('事件', 'dispatch-independent-06/0', [(84410, '使其小女灌求救')]),
        ('对读新版', 'competition-six-4c4128c/accounts', books),
    ]:
        row = read(ROOT / folder / 'result.json')
        yield case, targets, read(ROOT / folder / 'search.json')['found'], row, row['answer']


def main():
    with punctuated.connect() as db:
        src = Sources(None, db, {})
        for case, targets, search, packet, answer in snapshots():
            chunks = [h['chunk'] for h in search['hits'][:5]]
            for chunk in chunks:
                src.check(source_ref(chunk, 0, len(chunk['text_orig'])))
            refs = {r['id']: src.check(r) for r in packet['evidence']}
            cited = [k for c in answer['claims'] for k in c['evidence_ids']]
            assert all(k in refs for k in cited)
            print(case, answer['status'], '证据数', len(refs), '引用次数', len(cited))
            for cid, phrase in targets:
                rank = next((i for i, c in enumerate(chunks, 1)
                             if c['chunk_id'] == cid and phrase in c['text_orig']), None)
                matches = [(k, r['title'], k in cited) for k, r in refs.items() if phrase in r['quote']]
                print(cid, rank, matches)
            if case == '对读新版':
                print(search['query'], answer['claims'])


if __name__ == '__main__':
    main()
