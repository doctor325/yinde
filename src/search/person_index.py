"""Source-local biography links. Never merge identities or expand event claims."""
from functools import lru_cache
import json
import logging
import re
import sqlite3

from search import punctuated
from search.variants import term_variants

NAME = re.compile(r'[\u3400-\u9fff]{2,4}')
OPENING = re.compile(r'[\s，,]*字([\u3400-\u9fff]{1,3})[，,。；]')
PAGES = """SELECT page_id,title,book_id,revision_id,source_sha256,blocks_json
           FROM chapters WHERE status IN ('readable','partial_render','insufficient_punctuation')"""


NATIVE = re.compile(r'[，,]\s*[\u3400-\u9fff]{2,10}人也?。')


KIN_OPENING = re.compile(r'[，,]\s*[\u3400-\u9fff]{2,12}(?:子|弟|孫|孙)也。')


def openings(row, *, include_native=False, include_kin=False):
    if not row['source_sha256'] or not row['revision_id']:
        return
    blocks = json.loads(row['blocks_json'])
    for i, block in enumerate(blocks):
        if block.get('kind') != 'heading' or i+1 == len(blocks):
            continue
        name = block.get('text', '').strip()
        body = blocks[i+1]
        if not NAME.fullmatch(name) or body.get('kind') != 'body':
            continue
        text = body.get('text', '')
        start = len(text)-len(text.lstrip())
        if not text.startswith(name, start):
            continue
        match = OPENING.match(text, start+len(name))
        if not match and include_native:
            match = NATIVE.match(text, start+len(name))
        if not match and include_kin:
            match = KIN_OPENING.match(text, start+len(name))
        if not match:
            continue
        stop = text.find('。', match.end()-1, start+100)
        end = stop+1 if stop >= 0 else match.end()-1
        scope_end = next((j for j in range(i+2, len(blocks))
                          if blocks[j].get('kind') == 'heading'), len(blocks))
        yield dict(scope_end=scope_end, name=name, courtesy=match[1] if match.re is OPENING else '', quote=text[start:end],
                   parts=[dict(block_index=i+1, start=start, end=end)],
                   **{k: row[k] for k in ('page_id','title','book_id','revision_id','source_sha256')})


def index_file():
    return punctuated.index_path().parent / 'person-openings-v1.json'


def signature():
    stat = punctuated.index_path().stat()
    return [stat.st_size, stat.st_mtime_ns]


@lru_cache(maxsize=1)
def _read(path, size, modified, library):
    data = json.loads(path.read_text(encoding='utf8'))
    return data if data['library'] == list(library) else {}


def lookup_people(query, book=None):
    key = query.strip()
    path = index_file()
    if not NAME.fullmatch(key) or not path.is_file():
        return []
    try:
        stat = path.stat()
        keys = _read(path, stat.st_size, stat.st_mtime_ns, tuple(signature())).get("keys", {})
        forms = set(term_variants(key))
        pages = sorted({pid for form in forms for pid in keys.get(form, ())})
        if not pages:
            return []
        # The cache only locates pages. Always reproduce the source spans live.
        result = []
        with punctuated.connect() as db:
            for pid in pages:
                row = db.execute(PAGES+' AND page_id=?', (pid,)).fetchone()
                if not row or (book and row['book_id'] != book):
                    continue
                for entry in openings(row):
                    if forms.intersection((entry['name'], entry['courtesy'])):
                        result.append(entry)
        return result
    except (OSError, ValueError, KeyError, TypeError, AttributeError, sqlite3.Error):
        logging.getLogger(__name__).warning('列传索引不可用，保留原检索结果', exc_info=True)
        return []

def verify_names(mentions):
    """Verify (book, full name) pairs using the current library."""
    path = index_file()
    if not path.is_file() or not mentions:
        return {}
    try:
        stat = path.stat()
        index = _read(path, stat.st_size, stat.st_mtime_ns, tuple(signature())).get('full_names', {})
        pages = {pid for book, name in mentions for pid in index.get(name, ())}
        verified = {}
        if pages:
            with punctuated.connect() as db:
                for pid in sorted(pages):
                    row = db.execute(PAGES+' AND page_id=?', (pid,)).fetchone()
                    if row:
                        for entry in openings(row, include_native=True):
                            key = (entry['book_id'], entry['name'])
                            if key in mentions:
                                verified.setdefault(key, entry)
        return verified
    except (OSError, ValueError, KeyError, TypeError, AttributeError, sqlite3.Error):
        logging.getLogger(__name__).warning('完整姓名核对不可用', exc_info=True)
        return {}
