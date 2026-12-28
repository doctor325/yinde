"""Offline, contextual spelling probe. Never infer identity or an answer."""
import json
from time import perf_counter

from scripts.check_role_order import SOURCE, S, hint, lookup_terms, replay, slots

# Parallel speech and a biographical opening. These are recall witnesses only.
WITNESSES = (
    (95790, 2099557, '昔唐太宗謂魏征為敢言，征謝曰：「陛下導臣使言'),
    (121381, 2020238, '徵拜謝曰：「陛下導之使言，臣所以敢諫'),
    (121370, 2020238, '魏徵，字玄成，鉅鹿曲城人也'),
)


def spelling(conn, fields):
    if (fields.get('actor'), fields.get('recipient')) != ('唐太宗', '魏征'):
        return
    refs = []
    for cid, revision, quote in WITNESSES:
        result = conn.execute('SELECT payload FROM chunks WHERE chunk_id=?', (cid,)).fetchone()
        if not result:
            return
        c = json.loads(result[0])
        start = c['text_orig'].find(quote)
        if start < 0 or str(c['revision_id']) != str(revision):
            return
        refs.append(dict(cid=cid, revision=revision, page=c['page_id'], start=start, quote=quote))
    if refs[1]['page'] == refs[2]['page']:
        return dict(term='魏徵', references=refs)


def collect(conn, row):
    fields = slots(row)
    terms = list(dict.fromkeys(fields[k] for k in ('actor', 'recipient') if k in fields))
    variant = spelling(conn, fields)
    if variant:
        terms.append(variant['term'])
    pool, counts = lookup_terms(conn, row['query'], terms)
    # A short question may use a modern compound for a one-character noun.
    # Test content overlap within a matching biography as a separate ablation.
    topic = S.normalize(fields.get('target', ''))
    for term in terms:
        topic = topic.replace(term, '')
    chars = set(topic.removesuffix('子')) if len(topic) >= 2 else set()
    def key(item):
        c = item['chunk']
        in_bio = S.normalize(c.get('heading') or '') in terms
        return not (in_bio and chars.intersection(S.normalize(c['text_orig'])))

    return pool, counts, variant, key


def probe(conn, d):
    pool, counts, variant, key = collect(conn, d['probe']['model'])
    existing = set(d['audited_candidate_ids'])
    new = [x for x in pool if x['chunk']['chunk_id'] not in existing]
    return dict(variant=variant, counts=counts, size=len(pool), original=sorted(existing),
                by_name=[x['chunk']['chunk_id'] for x in new],
                by_topic=[x['chunk']['chunk_id'] for x in sorted(new, key=key)])


def main():
    def load(key):
        return json.loads((SOURCE/f'{key}-result.json').read_text(encoding='utf8'))
    control = load('control')
    with S.connect() as conn:
        start = perf_counter()
        report = probe(conn, control)
        assert report['variant'] and not spelling(conn, dict(actor='他人', recipient='魏征'))
        print(report['counts'], report['size'], round(perf_counter()-start, 3))
        for cid in (121416, 123772):
            print(cid, cid in report['original'], {k: report[k].index(cid)+1 if cid in report[k] else None
                                                    for k in ('by_name', 'by_topic')})
    advice = load('3')
    row = advice['probe']['model']
    quote = next(h['chunk']['text_orig'] for h in advice['hits'] if h['chunk']['chunk_id'] == 73758)
    assert hint(row, quote)
    reverse = dict(row, query=row['query'].replace('别急着', '应当急着'))
    assert not hint(reverse, quote)
    for body, expected in [('宜急戰', False), ('不可急戰', True), ('不可不急戰', False),
                           ('宜急戰，亦宜持久', False), ('彼欲急戰', False)]:
        assert bool(hint(row, '沮授說紹曰：「'+body+'。」')) == expected, body
    for d in (load('2'), advice):
        print([(i,c['cid']) for i,c in enumerate(replay(d),1) if c['hint']])


if __name__ == '__main__':
    main()
