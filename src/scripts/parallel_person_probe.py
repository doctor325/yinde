"""Offline discovery of possible biography links through parallel quotations."""
import json
import re

from scripts.check_role_order import S, slots
from search import person_index

ATTRIBUTE = re.compile(r'(?:表字|字号|姓名|名字|本名|谥号|庙号|官职|年号|籍贯|封号|别号)')
QUOTED = re.compile(r'[「“‘『]([^「」“”‘’『』]{18,160})[」”’』]')


def names(row):
    fields = slots(row)
    return {k: v for k, v in fields.items()
            if k in ('actor', 'recipient') and not ATTRIBUTE.fullmatch(v)}


def tails(text, name):
    for match in QUOTED.finditer(text):
        body = match[1]
        if not body.startswith(('曰', '云')) and '曰' not in text[max(0, match.start()-3):match.start()]:
            continue
        for i in range(min(10, len(body))):
            if S.normalize(body[i:i+len(name)]) != S.normalize(name):
                continue
            tail = S.normalize(body[i+len(name):])
            if len(tail) >= 16:
                yield tail[:16], dict(start=match.start(1), end=match.end(1), quote=body)


def ref(c, span):
    return {**{k: c[k] for k in ('book_id', 'page_id', 'revision_id', 'source_sha256', 'chunk_id')}, **span}


def discover(conn, name):
    """Short surname-preserving alternatives only. Never assert equivalence."""
    if len(name) != 2:
        return
    literal = S.lexical(conn, name, page_size=12)
    if literal['total'] > 12:
        return
    tried = set()
    for hit in literal['hits']:
        src = hit['chunk']
        for tail, span in tails(src['text_orig'], name):
            if tail in tried or len(tried) >= 4:
                continue
            tried.add(tail)
            for other in S.lexical(conn, tail)['hits']:
                c = other['chunk']
                heading = c.get('heading', '').strip()
                if (len(heading) != 2 or S.normalize(heading[0]) != S.normalize(name[0])
                        or S.normalize(heading) == S.normalize(name) or c['book_id'] == src['book_id']):
                    continue
                for key, match in tails(c['text_orig'], heading[1:]):
                    if key != tail:
                        continue
                    for e in person_index.lookup_people(heading, c['book_id']):
                        if (e['name'] != heading or c.get('layer') != 'body'
                                or any(e[k] != c[k] for k in ('page_id','revision_id','source_sha256'))
                                or not c.get('parts') or not all(e['parts'][0]['block_index'] <= part['block_index']
                                    < e['scope_end'] for part in c['parts'])):
                            continue
                        yield dict(source=ref(src, span), parallel=ref(c, match), opening=e,
                                   status='possible_parallel_only')


def attribute_owner(row):
    """Only accept an explicit possessor among the verbatim model mentions."""
    matches = {name for name in names(row).values()
               if re.search(re.escape(name) + r'的?(?:表字|字叫什么|字是什么)', row['query'])}
    return next(iter(matches)) if len(matches) == 1 else None


def candidates(conn, row):
    """Attribute questions use a source opening, never an attribute as a person."""
    name = attribute_owner(row)
    if not name:
        return []
    direct = person_index.lookup_people(name)
    links = [dict(opening=e, status='indexed_opening') for e in direct]
    if not links:
        links = list(discover(conn, name))
    for link in links:
        e = link['opening']
        link['chunks'] = []
        for r in conn.execute('SELECT payload FROM chunks WHERE book_id=? AND page_id=?',
                              (e['book_id'], e['page_id'])):
            c = json.loads(r[0])
            if (c['revision_id'] == e['revision_id'] and c['source_sha256'] == e['source_sha256']
                    and c.get('heading') == e['name'] and e['quote'] in c['text_orig']):
                link['chunks'].append(c['chunk_id'])
    return links
