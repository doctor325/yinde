"""Offline discovery of possible biography links through parallel quotations."""
import json
import re

from scripts.check_role_order import slots
from search.parallel_person import discover
from search import person_index

ATTRIBUTE = re.compile(r'(?:表字|字号|姓名|名字|本名|谥号|庙号|官职|年号|籍贯|封号|别号)')


def names(row):
    fields = slots(row)
    return {k: v for k, v in fields.items()
            if k in ('actor', 'recipient') and not ATTRIBUTE.fullmatch(v)}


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
