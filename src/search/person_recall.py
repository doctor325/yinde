"""Retrieve event leads inside an attested biography, without resolving event roles."""
import json

from search import person_index, zh


def candidates(conn, plan, book=None):
    subjects = plan.get('subject', ())
    groups = [g for g in plan.get('relation_groups', ()) if g['kind'] != 'cause']
    if len(subjects) != 1 or not groups:
        return []
    entries = person_index.lookup_people(subjects[0]['text'], book)
    # Different witnesses may agree, but a shared courtesy name does not
    # license choosing between several people. Never cross the book filter.
    pairs = {(zh.to_simplified(e['name']), zh.to_simplified(e['courtesy'])) for e in entries}
    if len(pairs) != 1:
        return []
    found = {}
    for entry in entries:
        rows = conn.execute('SELECT payload FROM chunks WHERE book_id=? AND page_id=?',
                            (entry['book_id'], entry['page_id']))
        for row in rows:
            c = json.loads(row[0])
            if not in_scope(c, entry):
                continue
            text = zh.to_simplified(c['text_orig'])
            matched = sum(any(term in text for term in g['terms']) for g in groups)
            if not matched:
                continue
            constraints = sum(any(f in text for f in clue['forms']) for clue in plan.get('constraints', ()))
            found[c['chunk_id']] = (constraints, matched, c, entry)
    ordered = sorted(found.values(), key=lambda x: (-x[0], -x[1], x[2]['chunk_id']))
    return [(c, entry) for _, _, c, entry in ordered[:6]]


def in_scope(chunk, entry):
    return (chunk.get('layer') == 'body' and chunk.get('heading', '').strip() == entry['name']
            and all(chunk.get(k) == entry[k] for k in ('book_id','page_id','revision_id','source_sha256'))
            and bool(chunk.get('parts'))
            and all(entry['parts'][0]['block_index'] <= part['block_index'] < entry['scope_end']
                    for part in chunk['parts']))


def attach(hits, extra, limit):
    existing = {h['chunk']['chunk_id']: h for h in hits}
    for rank, (chunk, entry) in enumerate(extra, 1):
        hit = existing.get(chunk['chunk_id'])
        if hit is None:
            if len(hits) >= limit:
                continue
            hit = dict(chunk=chunk, channels=[], channel_ranks={})
            hits.append(hit)
            existing[chunk['chunk_id']] = hit
        hit['channels'].append('person_opening')
        hit['channel_ranks']['person_opening'] = rank
        hit['person_opening'] = entry
