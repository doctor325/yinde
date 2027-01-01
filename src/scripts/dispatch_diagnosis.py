"""Explain how far cited dispatch sentences support an answer, offline only."""
import re

from scripts.biography_context_probe import normalize, recipient_envoy
from search import local_rag, zh
from search.evidence_context import units, quotes_balanced


def claim_parts(text):
    """Consume only the leading book list and its optional delimiter."""
    body = text.strip().rstrip('。')
    prefix = re.match(r'《[^》]+》(?:\s*[和与、]?\s*《[^》]+》)*\s*[里中]?\s*[,，]?\s*', body)
    if not prefix:
        return [], body
    return re.findall(r'《([^》]+)》', prefix[0]), body[prefix.end():]


def count_parts(envoy):
    m = re.fullmatch(r'([^零一二两三四五六七八九十百千万0-9]+)([一二两三四五六七八九]|[1-9][0-9]*)人', envoy)
    if not m:
        return None
    number = m[2].replace('两', '二')
    return m[1], int(number) if number.isdecimal() else '一二三四五六七八九'.index(number) + 1


def action_conflict(plan, text, citations, books):
    """Only identify a conflicting cited action, not absence throughout history."""
    sender, target = plan[1]
    m = re.fullmatch(re.escape(sender) + r'派(?:弟弟|弟)?([㐀-鿿]{1,4})向'
                     + re.escape(target) + r'求[援救]', text)
    if not m:
        return None
    pattern = re.compile(r'(?:' + re.escape(sender) + '|' + re.escape(sender[1:])
                         + r')(?:乃|遂)?遣' + re.escape(m[1]) + r'[質质][于於]'
                         + re.escape(target))
    for c in citations:
        if (c['book_id'] not in books or c['layer'] != 'body'
                or normalize(c['heading']) != sender or not quotes_balanced(c['quote'])):
            continue
        for start, end in units(c['quote']):
            clause = c['quote'][start:end]
            if any(x in clause for x in '「」『』') or not clause.endswith(('。', '；')):
                continue
            first = re.split('[，。；]', clause)[0]
            if pattern.fullmatch(normalize(first)):
                return dict(id=c['id'], quote=first)
    return None


def place_details(body, place, events):
    """Keep evidence local to each edition. Never promote a name mentioned later."""
    rows = []
    for event in events:
        actor = normalize(event['heading'])
        claim = re.fullmatch(re.escape(actor) + r'(?:守([㐀-鿿]{2,4})时)?派([㐀-鿿]{2,4})去'
                             + re.escape(place) + r'求[援救]', body)
        if not claim or len(actor) < 2:
            continue
        scene, name = claim.groups()
        row = dict(book=event['book_id'], quote=event['quote'], heading=event['heading'],
                   envoy='unresolved', destination='unresolved', sender='unresolved')
        if 'ranges' in event:
            row['href'] = local_rag.reader_href(event)
        if scene:
            row.update(scene=scene, scene_status='unverified')
        rows.append(row)
        clauses = re.split('[，；。]', event['quote'])
        subjects = {actor, actor[1:]}
        assignments = [(i, m) for i, clause in enumerate(clauses)
                       if (m := re.fullmatch(r'(.{1,4}?)(?:復|复)?遣(.+)', clause))
                       and normalize(m[1]) in subjects]
        if len(assignments) != 1 or any(c in event['quote'] for c in '「」『』'):
            continue
        i, action = assignments[0]
        row['sender'] = action[1]
        row['assignment'] = clauses[i]
        move = re.search(r'(?:如|赴|往|至|到|去)' + re.escape(place)
                         + r'(?:求援|请师|乞师|告急|求救|请援)$', normalize(action[2]))
        if move:
            row['destination'] = 'explicit'
        elif i and i + 1 < len(clauses):
            post = re.fullmatch(r'(.+?)(?:以.{1,6})?(?:屯|驻|守)[於于]?' + re.escape(place),
                                normalize(clauses[i - 1]))
            appeal = re.fullmatch(r'(?:求援|请师|乞师|求救|请援)[于於](.{2,4})',
                                  normalize(clauses[i + 1]))
            if post and appeal and post[1].endswith(appeal[1]):
                row['destination'] = 'via_garrison'
                row['link'] = [clauses[i - 1], clauses[i + 1]]
        if row['destination'] == 'unresolved':
            continue
        assigned = re.fullmatch(r'(?:[帳帐账]下之士)?(.{2,4}?)(?:夜.*|出.*|往.*|赴.*|如.*)?', action[2])
        if assigned and (normalize(assigned[1]) == normalize(name)
                         or assigned[1] == zh.to_traditional(name)):
            row.update(envoy='explicit', written=assigned[1])
        elif len(name) >= 3 and any(normalize(c).startswith(normalize(name[1:]))
                                    for c in clauses[i + 1:]):
            row['envoy'] = 'later_short_form_only'
    result = 'partial' if any(r['envoy'] == 'explicit' for r in rows) else 'unparsed'
    return dict(result=result, by_source=rows)


def paired_envoys(plan, body, citations, books):
    """Compare a single named envoy claim with a list in the recipient's biography."""
    sender, target = plan[1]
    claim = re.fullmatch(re.escape(sender) + r'派([㐀-鿿]{2,4})向' + re.escape(target) + r'求[援救]', body)
    if not claim or len(books) != 1:
        return None
    matches = []
    for ref in citations:
        head = normalize(ref['heading'].strip())
        if (ref['book_id'] not in books or ref['layer'] != 'body' or head not in (sender, target)
                or not quotes_balanced(ref['quote'])):
            continue
        actor = sender if head == target else target
        for start, end in units(ref['quote']):
            sentence = ref['quote'][start:end].strip()
            if any(ch in sentence for ch in '「」『』') or not sentence.endswith(('。', '；')):
                continue
            parts = re.split('[，。；]', sentence)
            for prev, part in zip(parts, parts[1:]):
                if not re.fullmatch(re.escape(actor) + r'(?:以.{1,5}叛|被围|危急|告急|败)?', normalize(prev)):
                    continue
                action = re.fullmatch(r'(?:潛|潜|乃|遂)?遣([㐀-鿿]{2,4}(?:、[㐀-鿿]{2,4}?)+)'
                                      r'(?:間道|间道)?求[救援][于於]([㐀-鿿]{1,5})', part)
                if not action or normalize(action[2]) not in (head, head[1:]):
                    continue
                envoys = action[1].split('、')
                if normalize(claim[1]) not in map(normalize, envoys):
                    continue
                matches.append(dict(result='partial' if actor == sender else 'role_mismatch',
                                    field='envoy_list', sender=actor, recipient=head,
                                    envoys=envoys, evidence=dict(id=ref['id'], quote=sentence)))
    return matches[0] if len(matches) == 1 else None


def sender_context(ref, sender, short, sentence):
    """Locate an earlier full name in checked prose. A link is not proof of identity."""
    text = ref['quote']
    if (ref['layer'] != 'body' or len(ref.get('ranges', [])) != 1
            or text.count(sentence) != 1 or not sentence.startswith(short)):
        return None
    block, lo, hi = ref['ranges'][0]
    if hi - lo != len(text) or not quotes_balanced(text):
        return None
    end = text.index(sentence)
    prefix = text[:end]
    start = max(prefix.rfind('\n'), prefix.rfind('\r')) + 1
    paragraph = prefix[start:]
    if any(c in paragraph for c in '「」『』“”"'):
        return None
    spans = units(paragraph)
    if not spans or not paragraph.endswith(('。', '！', '？', '；')) or not quotes_balanced(prefix):
        return None
    key = zh.to_simplified(paragraph)
    name, given = zh.to_simplified(sender), zh.to_simplified(short)
    if (len(key) != len(paragraph) or not given or not name.endswith(given)
            or len(name) - len(given) not in (1, 2) or key.count(name) != 1):
        return None
    pos = key.index(name)
    if len(spans) > 3 and pos < spans[-3][0]:
        return None
    # Reject competing occurrences. Allow a final attack on the short name
    # immediately before the defeat, but never infer identity from it alone.
    remaining = key[:pos] + ' ' + key[pos + len(name):]
    if re.fullmatch(re.escape(short) + r'大?[敗败]，.*', sentence):
        remaining = re.sub(r'(?:，|。)(?:伐|攻|围)' + re.escape(given) + r'。$', '', remaining)
    if given in remaining:
        return None
    a, b = next((a, b) for a, b in spans if a <= pos < b)
    return dict(id=ref['id'], quote=paragraph[a:b], focus=[block, lo + start + a, lo + start + b])


def family_appeal(plan, text, citations, books):
    """Check kinship and destination in one cited paragraph, not short-name identity."""
    sender, target = plan[1]
    if len(books) != 1 or sender == target:
        return None
    claim = re.fullmatch(r'(?:根据史料，)?' + re.escape(sender) + r'向' + re.escape(target)
                         + r'求[援救]的是(?:他的)?儿子([㐀-鿿]{1,2})', text.rstrip('。'))
    if not claim:
        return None

    def same_name(original, modern):
        return normalize(original) == normalize(modern) or original == zh.to_traditional(modern)

    matches = []
    for ref in citations:
        if ref['book_id'] not in books or ref['layer'] != 'body':
            continue
        for paragraph in ref['quote'].splitlines():
            if any(c in paragraph for c in '「」『』“”"') or not quotes_balanced(paragraph):
                continue
            spans = units(paragraph)
            for i, (a, b) in enumerate(spans):
                sentence = paragraph[a:b].strip()
                action = re.fullmatch(r'([㐀-鿿]{1,2}?)(?:大[敗败]|[敗败]|危急|被[圍围])，'
                                      r'(?:入城固守，)?遣子([㐀-鿿]{1,2})求[救援][於于]([㐀-鿿]{2,5})。', sentence)
                if not action or not same_name(action[1], sender[1:]) or not same_name(action[3], target):
                    continue
                if not same_name(action[2], claim[1]):
                    continue
                if sender not in normalize(paragraph[:a]) and zh.to_traditional(sender) not in paragraph[:a]:
                    continue
                # Keep the response visible without treating its general as the envoy.
                if i + 1 < len(spans):
                    c, d = spans[i + 1]
                    response = paragraph[c:d].strip()
                    if re.fullmatch(re.escape(action[3][1:]) + r'使其[將将][㐀-鿿]{2,4}救之。', response):
                        sentence += response
                evidence = dict(id=ref['id'], quote=sentence)
                # Only narrow links within one checked range, in source code points.
                if len(ref.get('ranges', [])) == 1 and ref['quote'].count(sentence) == 1:
                    block, lo, hi = ref['ranges'][0]
                    start = lo + ref['quote'].index(sentence)
                    if start + len(sentence) <= hi:
                        evidence['focus'] = [block, start, start + len(sentence)]
                matches.append(dict(result='partial', field='family_appeal', short=action[1],
                                    sender=sender, envoy=action[2], recipient=action[3],
                                    identity=sender_context(ref, sender, action[1], sentence),
                                    evidence=evidence))
    return matches[0] if len(matches) == 1 else None


def explain(plan, text, events, citations, books, check):
    if check == 'question_echo':
        return dict(result='echo')
    _, body = claim_parts(text)
    if not events:
        if plan[0] == 'recipient':
            family = family_appeal(plan, text, citations, books)
            if family:
                return family
            pair = paired_envoys(plan, body, citations, books)
            if pair:
                return pair
            mismatch = action_conflict(plan, body, citations, books)
            if mismatch:
                return dict(result='action_conflict', evidence=mismatch)
        return dict(result='insufficient')
    if check == 'literal_match':
        return dict(result='literal_match')
    if check in ('role_mismatch', 'book_mismatch'):
        return dict(result=check)
    if plan[0] == 'dispatch':
        return place_details(body, plan[1], events)
    sender, target = plan[1]
    originals = {recipient_envoy(sender, target, e['quote']) for e in events}
    if len(originals) != 1 or None in originals:
        return dict(result='insufficient')
    original = originals.pop()
    if check == 'count_unconfirmed':
        m = re.fullmatch(re.escape(sender) + r'(?:派遣|派|遣)了?(.+?)(?:去)?向'
                         + re.escape(target) + r'求[援救]', body)
        expected, actual = count_parts(original), count_parts(m[1]) if m else None
        if expected and actual and expected[0] == actual[0]:
            return dict(result='equivalent' if actual == expected else 'count_conflict',
                        stated=actual[1], cited=expected[1])
    if original.startswith('弟') and len(original) > 1:
        name = re.escape(sender[0] + original[1:])
        actor = re.escape(sender)
        if re.fullmatch(actor + r'派的是(?:他的)?弟弟' + name + '|' + name + '是' + actor + '的弟弟', body):
            return dict(result='partial', field='kinship', value=original, unresolved='full_name')
    return dict(result='unparsed' if check == 'unsupported_form' else 'insufficient')
