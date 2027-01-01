"""Explain how far cited dispatch sentences support an answer, offline only."""
import re

from scripts.biography_context_probe import normalize, recipient_envoy
from search import zh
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


def explain(plan, text, events, citations, books, check):
    if check == 'question_echo':
        return dict(result='echo')
    _, body = claim_parts(text)
    if not events:
        if plan[0] == 'recipient':
            mismatch = action_conflict(plan, body, citations, books)
            if mismatch:
                return dict(result='action_conflict', evidence=mismatch)
        return dict(result='insufficient')
    if check == 'literal_match':
        return dict(result='literal_match')
    if check in ('role_mismatch', 'book_mismatch'):
        return dict(result=check)
    if plan[0] == 'dispatch':
        place = plan[1]
        # Report only the envoy field. A second book may use an abbreviated
        # name, and surrounding circumstances require separate evidence.
        for e in events:
            actor = normalize(e['heading'])
            m = re.fullmatch(re.escape(actor) + r'(?:守[㐀-鿿]{2,4}时)?派([㐀-鿿]{2,4})去'
                             + re.escape(place) + r'求[援救]', body)
            if not actor or not m:
                continue
            name = m[1]
            for part in e['quote'].split('，'):
                assignment = re.fullmatch(r'(.{1,4}?)遣(?:[帳帐账]下之士)?(.{2,4}?)(?:夜.*|出.*|往.*|赴.*)?', part)
                if not assignment or normalize(assignment[1]) not in (actor, actor[1:]):
                    continue
                written = assignment[2]
                if normalize(written) == normalize(name) or written == zh.to_traditional(name):
                    return dict(result='partial', field='envoy', value=written, source=e['book_id'])
        return dict(result='unparsed')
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
