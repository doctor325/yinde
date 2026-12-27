"""Retrieve event leads inside an attested biography, without resolving event roles."""
import json
import re

from search import event_attachment, person_index, zh


# Prefer locally dated or explained events to loose occurrences such as 士卒.
# These are selection signals only. A biographical heading cannot prove a role.
_DEATH = r'(?:卒|薨|崩|殁|死)(?=[，。；！？、\n]|$)'
_DATED = re.compile(r'(?:元|[一二三四五六七八九十百〇零\d]+)年'
                    r'(?:[，、]?(?:年[一二三四五六七八九十百]+|[正一二三四五六七八九十冬腊]+月|[春夏秋冬]))*'
                    r'[，、]?(?:病|遂|乃)?' + _DEATH)
_MANNER = re.compile(r'(?:中[箭矢]|为[^。，；]{1,8}所[中杀害]|病|伤重|遇害|自缢|饮鸩|战)'
                     r'[，而乃遂]*' + _DEATH)


def event_detail(source, plan):
    kinds = {g['kind'] for g in plan['relation_groups']} - {'cause'}
    slots = plan.get('answer_slots', ())
    if kinds != {'death'} or plan.get('constraints'):
        return None
    pattern = _DATED if slots == ['time'] else _MANNER if slots == ['reason'] else None
    if not pattern:
        return None
    text = event_attachment.narrative(zh.to_simplified(source))
    if len(text) != len(source):
        return None
    for sentence in re.finditer(r'[^。！？；\n]+[。！？；]?', source):
        if pattern.search(text, sentence.start(), sentence.end()):
            return dict(start=sentence.start(), end=sentence.end(), text=sentence.group(), selected=True)
    return None


def _heading_entry(subject_hits, name, book):
    """Verify the heading and opening on the same source revision as the hit."""
    from search import punctuated
    pages = {}
    for hit in subject_hits:
        c = hit['chunk']
        if (c.get('layer') == 'body' and (not book or book == c['book_id'])
                and zh.to_simplified(c.get('heading', '').strip()) == name):
            pages.setdefault(c['page_id'], []).append(c)
    if not pages:
        return []
    matches = []
    with punctuated.connect() as db:
        for pid, chunks in pages.items():
            row = db.execute(person_index.PAGES + ' AND page_id=?', (pid,)).fetchone()
            if not row:
                continue
            for entry in person_index.openings(row, include_native=True, include_kin=True):
                if (zh.to_simplified(entry['name']) == name
                        and any(in_scope(c, entry) for c in chunks)):
                    matches.append(entry)
                    if len(matches) > 1:
                        return []
    return matches


def candidates(conn, plan, book=None, *, subject_hits=()):
    subjects = plan.get('subject', ())
    groups = [g for g in plan.get('relation_groups', ()) if g['kind'] != 'cause']
    if len(subjects) != 1 or not groups:
        return []
    entries = person_index.lookup_people(subjects[0]['text'], book)
    if (not entries and len(groups) == 1 and groups[0]['kind'] == 'death'
            and plan.get('answer_slots') == ['time'] and not plan.get('constraints')
            and not plan.get('unsupported')):
        entries = _heading_entry(subject_hits, subjects[0]['text'], book)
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
            detailed = event_detail(c['text_orig'], plan) is not None
            found[c['chunk_id']] = (constraints, matched, detailed, c, entry)
    ordered = sorted(found.values(), key=lambda x: (-x[0], -x[1], -x[2], x[3]['chunk_id']))
    return [(c, entry) for _, _, _, c, entry in ordered[:6]]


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


def named_patient(hit, plan):
    """Locate a named demotion recipient for ordering, never infer the cause."""
    entry = hit.get('person_opening')
    if not entry or plan.get('constraints') or plan.get('unsupported'):
        return None
    if {g['kind'] for g in plan['relation_groups']} - {'cause'} != {'demotion'}:
        return None
    chunk = hit['chunk']
    if not in_scope(chunk, entry):
        return None
    source = chunk['text_orig']
    text = zh.to_simplified(event_attachment.narrative(source))
    if len(text) != len(source):
        return None
    name = zh.to_simplified(entry['name'])
    names = [name]
    if len(name) == 3 and not name.startswith(('司马', '诸葛', '欧阳', '上官', '皇甫', '长孙', '宇文', '独孤')):
        names.append(name[1:])
    # Require an affirmative clause and a direct object. Do not accept a
    # request, a negation, a quoted claim or a relative of the subject.
    pattern = (r'(?:^|[，。；！？\n])\s*(?P<event>(?:乃|遂|而|诏|又|因)?'
               r'(?:贬|谪|左迁)(?P<patient>' + '|'.join(map(re.escape, names)) +
               r')(?!之|其|父|母|子|弟|兄|孙|侄)[^。；！？\n，]{0,30})(?=[，。；！？\n]|$)')
    for match in re.finditer(pattern, text):
        start, end = match.span('event')
        if source[start:end].strip() and not any(c in source[start:end] for c in '「」『』“”'):
            return dict(start=start, end=end, text=source[start:end], selected=True,
                        patient_span=list(match.span('patient')))
    return None


def mark_name_overlap(hits, plan, extra):
    """Downrank a competing full name only when the requested action is absent."""
    if not extra or len(plan.get('subject', ())) != 1:
        return
    short = plan['subject'][0]['text']
    entry = extra[0][1]
    if zh.to_simplified(entry['courtesy']) != short or len(short) != 2:
        return
    terms = {t for g in plan['relation_groups'] if g['kind'] != 'cause' for t in g['terms']}
    if not terms:
        return
    wanted = zh.to_simplified(entry['name'])
    pending = []
    for hit in hits:
        c = hit['chunk']
        if ('person_opening' in hit or c.get('layer') != 'body'
                or hit['evidence_audit']['status'] != 'insufficient'):
            continue
        raw = c['text_orig']
        text = zh.to_simplified(raw)
        if (len(text) != len(raw) or wanted in text or wanted == zh.to_simplified(c.get('heading',''))
                or any(term in text for term in terms)):
            continue
        heading = c.get('heading', '').strip()
        if len(heading) == 3 and zh.to_simplified(heading[1:]) == short:
            pending.append((hit, (c['book_id'], heading)))
        for m in re.finditer(r'[\u3400-\u9fff]' + re.escape(short), text):
            pending.append((hit, (c['book_id'], raw[m.start():m.end()])))
    verified = person_index.verify_names({key for _, key in pending})
    for hit, key in pending:
        if key in verified and (key[1] in hit['chunk']['text_orig'] or in_scope(hit['chunk'], verified[key])):
            hit['name_overlap'] = verified[key]


_KIN = re.compile(r'(?:^|[。；！？\n])\s*(?P<label>(?:长子|次子|少子|幼子|其子|长孙|其弟|其兄)'
                  r'(?P<relative>[\u3400-\u9fff]{1,2}))(?=[，,])')


def family_context(hit, plan):
    """Only demote an unresolved lead when every event follows a kinship shift."""
    entry = hit.get('person_opening')
    if (not entry or hit.get('named_patient') or plan.get('constraints') or plan.get('unsupported')
            or hit['evidence_audit']['status'] != 'insufficient' or not in_scope(hit['chunk'], entry)):
        return None
    groups = [g for g in plan['relation_groups'] if g['kind'] != 'cause']
    if len(groups) != 1 or groups[0]['kind'] not in ('death', 'demotion'):
        return None
    source = hit['chunk']['text_orig']
    text = zh.to_simplified(source)
    narration = event_attachment.narrative(text)
    if len(narration) != len(source):
        return None
    names = {zh.to_simplified(entry[k]) for k in ('name', 'courtesy') if entry[k]}
    names.add(zh.to_simplified(entry['name'])[1:])
    terms = '|'.join(map(re.escape, groups[0]['terms']))
    shifts = list(_KIN.finditer(narration))
    if not shifts or not terms:
        return None
    result = []
    for event in re.finditer(terms, text):
        at = event.start()
        if narration[at:event.end()] != event.group():
            return None
        intro = next((m for m in reversed(shifts) if m.end() < at), None)
        if not intro or at - intro.end() > 140 or '\n' in text[intro.end():at]:
            return None
        relative = intro['relative']
        if relative in names or relative in ('先死', '尚幼', '早夭', '早卒', '无后'):
            return None
        # A repeated relative can re-anchor the passage after a parent
        # recommends them. A later return to the subject cancels that anchor.
        anchor = narration.rfind(relative, intro.end(), at)
        if anchor >= 0 and narration[anchor-1] not in '。；，,！？诏命荐召授拜以使遣擢':
            return None
        if anchor < 0:
            if not re.fullmatch(r'[，,](?:早|寻|遂|病|坐罪|以罪)?', narration[intro.end():at]):
                return None
            anchor = intro.start('relative')
        if any(name in narration[anchor:event.end()+len(name)] for name in names):
            return None
        if re.search(r'初，|其父|其母|其子|之子|其弟|其兄', narration[anchor:at]):
            return None
        result.append(dict(kin_span=list(intro.span('label')), event_span=list(event.span()),
                           anchor_span=[anchor, anchor+len(relative)],
                           kin=source[slice(*intro.span('label'))], event=source[at:event.end()]))
    return result or None
