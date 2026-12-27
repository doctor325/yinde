"""Replay saved cards offline. Ordering hints do not change evidence status."""
import json
import re
from datetime import datetime
from time import perf_counter

from scripts.check_role_recall import ROOT, S, lookup_terms
from search import zh

SOURCE = ROOT / 'data/role-recall-20261227-225935'


def slots(row):
    """Only use verbatim spans. Invalid envelopes disable all hints."""
    if set(row['errors']) - {'actor', 'recipient', 'action', 'target', 'context', 'focus'}:
        return {}
    raw = json.loads(row['raw'])
    return {key: value for key, value in raw.items()
            if key not in row['errors'] and isinstance(value, str) and value
            and value in row['query'] and
            (key not in ('actor', 'recipient') or re.fullmatch(r'[一-鿿]{2,5}', value))}


def tempo_agrees(topic, body):
    """Require a single clear recommendation for questions about haste."""
    def stance(text):
        if re.search('不可不|不得不|未必|不宜不|不应不|何不|岂|是否', text):
            return
        votes = set()
        for m in re.finditer(r'(不宜|不可|不应|不要|不必|勿|毋|莫|别|宜|应当|当|须|务必|尽快|赶紧)'
                             r'(?:再|马上|立即)?(急|速|疾|进兵|出兵|缓|持久|暂缓|等候|徐)', text):
            positive = m[1] in ('宜','应当','当','须','务必','尽快','赶紧')
            slow = m[2] in ('缓','持久','暂缓','等候','徐')
            votes.add(positive != slow)
        if len(votes) == 1:
            return votes.pop()

    if not re.search('急|速|赶紧|尽快|缓|持久|暂时|马上|立即', topic):
        return False
    asked = stance(topic)
    return asked is not None and asked == stance(body)


def hint(row, source):
    fields = slots(row)
    actor, other = fields.get('actor'), fields.get('recipient')
    if not actor or not other or actor == other:
        return
    text = zh.to_simplified(source)
    if len(text) != len(source):
        return
    question = zh.to_simplified(row['query'])
    actor, other = map(zh.to_simplified, (actor, other))
    context = re.sub(r'(的时候|那年|期间|时)$', '', zh.to_simplified(fields.get('context', '')))
    if re.search('任命|官职|授予|任职', question) and len(context) >= 2:
        # Preserve order, tolerate a short intervening particle in the dating phrase.
        date = r'[曰为爲于於]?'.join(map(re.escape, context))
        office = rf'(?:以{other}[为爲]|拜{other}|授{other})[一-鿿]{{2,10}}'
        m = re.search(rf'{date}[，。；、\s]*(?:乃|遂)?{office}', text)
        if m:
            return dict(kind='dated_appointment', span=m.span(), quote=source[m.start():m.end()])
    if not re.search('劝|进谏|建议|谏言', question):
        return
    # Abbreviated addressee is only a ranking clue, never an identity proof.
    names = other if len(other) != 2 else f'(?:{other}|{other[1:]})'
    speech = rf'{actor}(?:又|乃|遂)?(?:说|劝|谏|谓){names}(?:曰|云)?[：:]?[「“](?P<body>[^「」“”]+)[」”]'
    topic = question.partition(other)[2]
    for name in (fields.get('target'), actor, other):
        if name:
            topic = topic.replace(zh.to_simplified(name), '')
    # Match content characters in order within a single short clause.
    chars = ''.join(re.findall('[一-鿿]', re.sub('[的了着和与在对把为什么是否如何别不再]', '', topic)))
    pairs = [chars[i]+chars[j] for i in range(len(chars))
             for j in range(i+1, min(i+4, len(chars)))]
    for m in re.finditer(speech, text):
        overlap = sorted({p for p in pairs if p in m['body'] and p[0] != p[1]})
        if overlap and tempo_agrees(topic, m['body']):
            return dict(kind='addressed_speech', span=m.span(), quote=source[m.start():m.end()], overlap=overlap)


def replay(d):
    cards = []
    for i, hit in enumerate(d['hits'], 1):
        c = hit['chunk']
        cards.append(dict(cid=c['chunk_id'], before=i, status=hit['evidence_audit']['status'],
                          hint=hint(d['probe']['model'], c['text_orig'])))
    # Do not displace already supported cards.
    unconfirmed = iter(sorted((c for c in cards if c['status'] == 'insufficient'),
                              key=lambda c: not c['hint']))
    return [next(unconfirmed) if c['status'] == 'insufficient' else c for c in cards]


def main():
    out = ROOT / 'data' / datetime.now().strftime('role-order-%Y%m%d-%H%M%S')
    out.mkdir()
    print(out.name)
    for key in ('2', '3', 'control'):
        d = json.loads((SOURCE/f'{key}-result.json').read_text(encoding='utf8'))
        cards = replay(d)
        print(key, [(i, c) for i, c in enumerate(cards, 1) if c['hint']])
        (out/f'{key}.json').write_text(json.dumps(cards, ensure_ascii=False), encoding='utf8')
    row = json.loads((SOURCE/'control.json').read_text(encoding='utf8'))
    names = {k: v for k, v in slots(row).items() if k in ('actor', 'recipient')}
    # Feed only checked terms to the original lookup helper, keep full failure record.
    start = perf_counter()
    with S.connect() as conn:
        pool, counts = lookup_terms(conn, row['query'], list(dict.fromkeys(names.values())))
    print(counts, len(pool), round(perf_counter()-start, 3))
    existing = set(d['audited_candidate_ids'])
    added = [x for x in pool if x['chunk']['chunk_id'] not in existing][:20]
    print('new', len(added))
    (out/'lookup.json').write_text(json.dumps(dict(row=row, names=names, pool=pool,
        added=[x['chunk']['chunk_id'] for x in added]), ensure_ascii=False), encoding='utf8')
    for i, item in enumerate(pool, 1):
        c = item['chunk']
        m = re.search('以人[为爲]|[一三][鑑鑒鏡監]|明得失|正衣冠', c['text_orig'])
        if m:
            print(i, c['chunk_id'], item in added, c['text_orig'][max(0,m.start()-12):m.end()+45])


if __name__ == '__main__':
    main()
