"""Offline sentence recovery within a retrieved biography. Never assert an answer."""
import re

from search import punctuated_search, source_catalog
from search.evidence_context import IDENTITY, quotes_balanced, units
from search.polity_evidence import source_ref

WINDOW = 480
normalize = punctuated_search.normalize


def intent(question):
    text = normalize(question)
    appeal = re.fullmatch(r'(?:里|中|记载的)?([㐀-鿿]{2,5})(?:派|遣)谁(?:向|找|去向)([㐀-鿿]{2,5})(?:求救|求援|请援)',
                          normalize(re.sub(r'《[^》]+》', '', question)))
    if appeal:
        return 'recipient', appeal.groups()
    dispatch = re.search(r'(?:派|遣)(?:谁|何人)(?:去|往|到|赴)(.{2,6}?)(?:求援|求救|请援)', text)
    if dispatch:
        return 'dispatch', dispatch[1]
    acquire = re.search(r'(?:弄到|得到|取得|获得)(.{1,4}?)(?:的|了)?$', text)
    if acquire:
        return 'acquire', acquire[1]
    return None


def recipient_envoy(sender, recipient, sentence):
    """Locate a reported appeal, never infer the recipient from a nearby name."""
    if any(ch in sentence for ch in '「」『』'):
        return None
    clauses = [normalize(c) for c in re.split(r'[，。；：]', sentence)]
    # A shortened name is only used inside the corresponding biography.
    subject = rf'(?:{re.escape(sender)}|{re.escape(sender[1:])})'
    for i, clause in enumerate(clauses):
        action = re.fullmatch(r'(.*?)(?:遣|派)(.{1,12}?)(?:(?:求援|求救|请援)[于於](.+))?', clause)
        if not action or re.search('遣|求救|求援|请援|未|勿|欲|不|质', action[2]):
            continue
        prefix = action[1]
        if prefix in ('', '乃', '遂', '因') and i:
            prefix = clauses[i - 1]
        if not re.fullmatch(rf'(?:先是|时|初)?{subject}(?:逼急|大急|急|乃|遂|因|复)?', prefix):
            continue
        address = action[3]
        if not address and i + 1 < len(clauses):
            appeal = re.fullmatch(r'(?:求援|求救|请援)[于於](.+)', clauses[i + 1])
            address = appeal[1] if appeal else None
        if address and address.endswith(recipient):
            title = address[:-len(recipient)]
            if not title or re.fullmatch(r'.{0,4}(?:相|太守|刺史|将军|王|公|侯)', title):
                return action[2].removesuffix('出')
    return None


def recipient_match(sender, recipient, sentence):
    return bool(recipient_envoy(sender, recipient, sentence))


def matches(plan, sentence):
    kind, target = plan
    text = normalize(sentence)
    if kind == 'recipient':
        return recipient_match(*target, sentence)
    if kind == 'dispatch':
        if re.search(r'(?:未|不|勿|欲|拟)(?:遣|派|使)', text):
            return False
        # A place can name the garrison of the person appealed to. Require
        # the appeal to refer back to that person's full name or given name.
        clauses = re.split(r'[，。；：]', sentence)
        stationed = None
        for i, clause in enumerate(clauses):
            current = normalize(clause)
            move = re.search(r'(?:遣|使|派)(?:.{0,16}?)(?:如|赴|往|至|到|去)'
                             + re.escape(target) + r'(?:求援|请师|乞师|告急|求救|请援)', current)
            if move:
                return True
            if stationed and re.search(r'(遣|派)', current) and i + 1 < len(clauses):
                appeal = re.fullmatch(r'(?:求援|请师|乞师|求救|请援)[於于](.{2,4})',
                                      normalize(clauses[i + 1]))
                if appeal and stationed.endswith(appeal[1]):
                    return True
            post = re.search(r'([^以]{2,4})(?:以.{1,6})?(?:屯|驻|守)[於于]?'
                             + re.escape(target) + r'$', current)
            stationed = post[1] if post else None
        return False
    return bool(re.search(r'(?<![未不欲难])(?:得|获|取)' + re.escape(target), text))


def supplement(question, hits, sources, mode):
    """Return up to one bounded excerpt per requested book, with source offsets."""
    if mode not in ('previous', 'event'):
        raise ValueError(mode)
    plan = intent(question)
    if not plan:
        return []
    books = {bid for name in source_catalog.mentions(question)[0]
             for bid in source_catalog.book_ids(name)}
    selected = {}
    seen = set()
    for hit in hits[:5]:
        chunk = hit['chunk']
        book = chunk['book_id']
        heading = chunk.get('heading', '')
        if (book not in books or book in selected or chunk['layer'] != 'body'
                or not heading or normalize(heading) not in normalize(question)):
            continue
        if plan[0] == 'recipient' and normalize(heading) != plan[1][0]:
            continue
        sources.check(source_ref(chunk, 0, len(chunk['text_orig'])))
        page, blocks = sources.page(chunk['page_id'])
        for part in chunk['parts']:
            index = part['block_index']
            if (page['page_id'], index) in seen:
                continue
            seen.add((page['page_id'], index))
            title = next((b['text'] for b in reversed(blocks[:index])
                          if b['kind'] == 'heading'), '')
            if title != heading or blocks[index]['kind'] != 'body':
                continue
            text = blocks[index]['text']
            spans = units(text)
            if mode == 'previous':
                end = next(a for a, b in spans if a <= part['start'] < b)
                start = next(a for a, b in spans if a >= end - WINDOW)
            else:
                candidates = [(a, b) for a, b in spans if matches(plan, text[a:b])]
                if not candidates and plan[0] == 'dispatch':
                    # Recover preceding context for review only when the appeal
                    # and destination occur together but attribution is unresolved.
                    candidates = [(a, b) for a, b in spans if b <= part['start']
                                  and part['start'] - a <= WINDOW
                                  and plan[1] in normalize(text[a:b])
                                  and re.search(r'(遣|派).{1,24}(求援|请师|乞师|求救|请援)',
                                                normalize(text[a:b]))]
                    method = 'unresolved-context'
                else:
                    method = 'event'
                if len(candidates) != 1:
                    continue
                start, end = candidates[0]
                # Keep the preceding sentence for an abbreviated subject or method.
                previous = next((a for a, b in spans if b == start), None)
                if plan[0] == 'acquire' and previous is not None and end - previous <= WINDOW:
                    start = previous
            quote = text[start:end]
            if not quote.strip() or len(quote) > WINDOW or not quotes_balanced(quote):
                continue
            ref = {key: page[key] for key in IDENTITY}
            ref.update(method=mode if mode == 'previous' else method, quote=quote, ranges=[[index, start, end]], heading=heading,
                       layer='body', chunk_id=chunk['chunk_id'], title=page['title'])
            selected[book] = sources.check(ref)
            break
    return list(selected.values())
