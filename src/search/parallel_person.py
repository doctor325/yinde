"""Optional navigation for unqualified courtesy questions. No ranking or claims."""
import json
import re

from search import person_index, punctuated_search as S
from search.polity_evidence import source_ref

QUOTED = re.compile(r'[「“‘『]([^「」“”‘’『』]{18,160})[」”’』]')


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


def discover(conn, name, *, short_probes=None):
    """Short surname-preserving alternatives only. Never assert equivalence."""
    if len(name) != 2:
        return
    # Only the current unfiltered query supplies these first-20 pages.
    # Above 12 hits we discard the whole probe, below it both pages are complete.
    literal = (short_probes or {}).get(S.tokens(name)[0])
    if literal is None:
        literal = S.lexical(conn, name, page_size=12)
    if literal['total'] > 12:
        return
    tried = set()
    for hit in literal['hits']:
        src = hit['chunk']
        if src['layer'] != 'body':
            continue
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



def citation(conn, ref):
    row = conn.execute('SELECT payload FROM chunks WHERE chunk_id=?', (ref['chunk_id'],)).fetchone()
    if not row:
        return None
    chunk = json.loads(row[0])
    if any(chunk[k] != ref[k] for k in ('page_id', 'book_id', 'revision_id', 'source_sha256')):
        return None
    span = source_ref(chunk, ref['start'], ref['end'])
    if span['quote'] != ref['quote'] or not span['ranges']:
        return None
    span['parts'] = [dict(block_index=i, start=a, end=b) for i, a, b in span.pop('ranges')]
    return span


def suggestion(conn, query, *, short_probes=None):
    match = re.fullmatch(r'([一-鿿]{2})的?(?:表字|字)(?:叫什么|是什么|叫什麼|是什麼)[？?]?', query.strip())
    if not match or person_index.lookup_people(match[1]):
        return None
    links = list(discover(conn, match[1], short_probes=short_probes))
    if len(links) != 1:
        return None
    link = links[0]
    refs = [citation(conn, link[k]) for k in ('source', 'parallel')]
    if not all(refs):
        return None
    return dict(name=match[1], opening=link['opening'], witnesses=refs)
