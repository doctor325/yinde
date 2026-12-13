"""Source-local recall for compact questions about completed conquests."""
import json
import re

from search import event_attachment, zh
from search.relation_context import assess_context


_HAN = r'[\u3400-\u9fff]'
_QUERY = re.compile(rf'(?P<person>{_HAN}{{2,4}}?)(?:灭掉|攻灭|平定|平灭|灭)(?P<target>{_HAN}{{1,3}})')
_BOUNDARY = r'(?:^|(?<=[，。！？；、\n]))\s*'
_END = r'(?=$|[，。！？；、\n])'
_ACCEPTANCE = r'(?:纳降|受降|受其?降|受其之降|解其缚)'
_SURRENDER = re.compile(r'亡国之礼|肉袒面缚|面缚乞降|奉玺绶|以国请降')
_MODAL = re.compile(r'未|不|将|欲|若|愿|请(?!降)|宜|命|令|使|以待')


def parse(text):
    match = _QUERY.fullmatch(text.strip())
    if match and not re.search(r'谁|何|哪|怎样|多久|了吗|吗$|几', match['target']):
        return match.groupdict()


def _focus(chunk, start, end):
    return dict(start=start, end=end, text=chunk['text_orig'][start:end], selected=True)


def candidates(conn, frame, subject):
    """Prefer prose about the outcome. These excerpts are ranking signals only."""
    actor, target = map(re.escape, (frame['person'], frame['target']))
    verb = r'(?:攻灭|平定|平灭|灭|平)'
    direct = re.compile(rf'{_BOUNDARY}(?:既而|是岁|及|遂|乃)?(?P<actor>{actor})'
                        rf'(?:遂|乃|即|既)?(?P<event>{verb}{target}){_END}')
    passive = re.compile(rf'{_BOUNDARY}{target}为{actor}所灭{_END}')
    target_campaign = re.compile(rf'(?:征|讨|伐|攻|克){target}')
    short = re.escape(frame['person'][1:])
    acceptance = re.compile(rf'{_BOUNDARY}(?:既而|而)?(?:{actor}|{short})(?:亲|躬|乃|遂)?{_ACCEPTANCE}{_END}')
    opening = re.compile(rf'^\s*{actor}[，,]?字')
    scoped, found = set(), {}
    for hit in subject:
        c = hit['chunk']
        if c['layer'] != 'body':
            continue
        text = _prose(c)
        if text is None:
            continue
        for match in direct.finditer(text):
            context = assess_context(text, match.start('actor'), match.start('event'), match.end(),
                                     subject_end=match.end('actor'))
            if not context['qualifications']:
                found[c['chunk_id']] = dict(chunk=c, campaign_focus=_focus(c, match.start('actor'), match.end()))
                break
        if c['chunk_id'] not in found and (match := passive.search(text)):
            prefix = text[max(text.rfind('。', 0, match.start()), text.rfind('\n', 0, match.start())) + 1:match.start()]
            if not _MODAL.search(prefix) and not re.search(r'闻|传|谓|曰|云', prefix):
                found[c['chunk_id']] = dict(chunk=c, campaign_focus=_focus(c, match.start(), match.end()))
        if (zh.to_simplified(c.get('heading', '')).strip() == frame['person'] and opening.match(text)
                and c.get('revision_id') and c.get('source_sha256')):
            scoped.add((c['book_id'], c['page_id'], c['revision_id'], c['source_sha256'], c['heading']))

    for book, page, revision, sha, heading in sorted(scoped):
        rows = conn.execute('SELECT payload FROM chunks WHERE book_id=? AND page_id=?', (book, page))
        peers = {c['chunk_id']: c for row in rows if (c := json.loads(row[0]))['layer'] == 'body'
                 and (c['revision_id'], c['source_sha256'], c['heading']) == (revision, sha, heading)}
        for cid, c in peers.items():
            if cid in found or (text := _prose(c)) is None or not (surrender := _SURRENDER.search(text)):
                continue
            end = acceptance.search(text, surrender.end())
            if not end or end.start() - surrender.end() > 90:
                continue
            start = text.rfind('。', 0, surrender.start()) + 1
            if _MODAL.search(text[start:surrender.start()]):
                continue
            lead = text[start:surrender.start()]
            start += len(lead) - len(lead.lstrip())
            # Follow only consecutive chunks with verified identical source overlap.
            current, prior_text = c, text[:surrender.start()]
            for i in (cid-1, cid-2):
                if i not in peers or not (join := next(event_attachment.previous_overlap(current, [peers[i]]), None)):
                    break
                current, original, _, overlap = join
                prior_text = original[:-overlap] + prior_text
            if target_campaign.search(event_attachment.narrative(zh.to_simplified(prior_text))):
                found[cid] = dict(chunk=c, campaign_focus=_focus(c, start, end.end()))
    return list(found.values())


def _prose(chunk):
    raw = chunk['text_orig']
    converted = zh.to_simplified(raw)
    if len(raw) == len(converted):
        return event_attachment.narrative(converted)
