"""Verify role and outcome citations without treating retrieval clues as proof."""
import re

from search import event_attachment, evidence_context, punctuated, zh
from search.polity_evidence import Sources, inside, source_ref
from search.relation_context import assess_context


_HAN = r'[\u3400-\u9fff]'
_BEGIN = r'(?:^|(?<=[，。！？；\n]))\s*'
_END = r'(?=$|[，。！？；\n])'
_QUALIFIED = re.compile(r'若|假使|未|欲|将(?!军)|命|令|使|议|谋|闻|传|曰|云')


def _direct(view, prose, chunk, actor, target):
    defeat = r'(?:攻灭|平灭|平定|灭|平)'
    patterns = (
        rf'(?P<actor>{actor})(?:遂|乃|即|既)?(?P<action>{defeat})(?P<target>{target})',
        rf'(?P<target>{target})为(?P<actor>{actor})所(?P<action>灭|平)',
    )
    for pattern in patterns:
        for match in re.finditer(rf'{_BEGIN}(?:既而|及|遂|乃)?(?P<event>{pattern}){_END}', prose):
            a, b = match.span('event')
            if not inside(chunk, source_ref(view, a, b)):
                continue
            prefix = prose[prose.rfind('。', 0, a) + 1:a]
            if _QUALIFIED.search(prefix):
                continue
            if assess_context(prose, match.start('actor'), match.start('action'), match.end('event'),
                              subject_end=match.end('actor'))['qualifications']:
                continue
            return {label: source_ref(view, *match.span(group)) for label, group in (
                ('主导征讨者', 'actor'), ('所攻对象', 'target'), ('结果原句', 'event'))}


def _opening(sources, chunk, actor, block_index):
    _, blocks = sources.page(chunk['page_id'])
    heading = next((i for i in range(block_index, -1, -1) if blocks[i]['kind'] == 'heading'), None)
    if heading is None or zh.to_simplified(blocks[heading]['text']).strip() != actor:
        return None
    i = heading + 1
    block = blocks[i]
    text = zh.to_simplified(block['text'])
    match = re.match(rf'\s*(?P<opening>{re.escape(actor)}[，,]?字[^。！？]+。)', text)
    if block['kind'] != 'body' or len(text) != len(block['text']) or not match:
        return None
    origin = dict(chunk, text_orig=block['text'], parts=[dict(block_index=i, start=0, end=len(text))])
    return source_ref(origin, *match.span('opening'))


def _capitulation(sources, view, prose, text, chunk, frame):
    if zh.to_simplified(chunk.get('heading', '')).strip() != frame['person']:
        return None
    target = re.escape(frame['target'])
    receiver = '(?:' + re.escape(frame['person']) + '|' + re.escape(frame['person'][1:]) + ')'
    # The surrender letter has to name its author, then the adjacent narrative
    # must record both the corresponding person's capitulation and its acceptance.
    letter = re.compile(rf'(?:送|奉|上)降(?:文|书|表)[于於](?P<receiver>{receiver})(?:曰|云)[：:]\s*'
                        rf'「(?P<sender>(?:{target}(?:郡|国)?)?(?P<name>{_HAN}{{2,4}}?))'
                        r'[，,]?(?:叩头|顿首|稽首)[^」]{1,460}」')
    for dispatch in letter.finditer(text):
        if dispatch['sender'] == dispatch['name'] or not prose[dispatch.start():dispatch.start()+3].strip():
            continue
        sender = re.escape(dispatch['name'][1:])
        outcome = re.compile(rf'(?P<surrender>(?:{re.escape(dispatch["name"])}|{sender})(?:乃|遂|即)?'
                             r'(?:备亡国之礼|肉袒面缚|面缚乞降)[^。！？；\n]{0,80}。)\s*'
                             rf'(?P<accepted>{receiver}(?:亲|躬|乃|遂)?(?:纳降|受降|解其缚)[^。！？；\n]{{0,45}}。)')
        landed = re.match(rf'\s*(?:{_HAN}{{2}}[，,])?{receiver}(?:入|至)(?:于|於)?{_HAN}{{1,8}}。',
                          prose[dispatch.end():])
        start = dispatch.end() + (landed.end() if landed else 0)
        if not (event := outcome.match(prose, start)):
            continue
        result = source_ref(view, event.start(), event.end())
        if not inside(chunk, result):
            continue
        # The letter's address can be geographical. Require actual military
        # action against the named target in the preceding narrative as well.
        battle = list(re.finditer(rf'(?P<action>(?:攻|克|讨|伐){target}{_HAN}{{0,8}}){_END}',
                                  prose[max(0, dispatch.start()-600):dispatch.start()]))
        if not battle:
            continue
        base = max(0, dispatch.start()-600)
        a, b = battle[-1].span('action')
        clause = prose[max(prose.rfind('。', 0, base+a), prose.rfind('，', 0, base+a)) + 1:base+a]
        identity = _opening(sources, chunk, frame['person'], result['ranges'][0][0])
        if not identity or _QUALIFIED.search(clause):
            continue
        return {'行动者姓名依据': identity, '征讨对象': source_ref(view, base+a, base+b),
                '受降方向': source_ref(view, dispatch.start(), dispatch.end('sender')),
                '受降结果': result}


def review(sources, chunk, frame):
    if chunk['layer'] != 'body':
        return None
    context = evidence_context.assemble(sources.library, chunk, max_chars=1300)
    if context['boundary_cut']:
        return None
    view = evidence_context.rule_view(chunk, context)
    text = zh.to_simplified(view['text_orig'])
    if len(text) != len(view['text_orig']):
        return None
    prose = event_attachment.narrative(text)
    actor, target = map(re.escape, (frame['person'], frame['target']))
    citations = _direct(view, prose, chunk, actor, target)
    label = '原文明载征讨结果'
    if not citations:
        citations = _capitulation(sources, view, prose, text, chunk, frame)
        label = '本传记载的进军与受降'
    if citations:
        return dict(message=label, citations={key: sources.check(ref) for key, ref in citations.items()})


def review_hits(conn, hits, frame):
    outcomes = [hit for hit in hits if 'campaign_outcome' in hit['channels']]
    if not outcomes:
        return
    with punctuated.connect() as library:
        sources = Sources(conn, library, ())
        for hit in outcomes:
            try:
                evidence = review(sources, hit['chunk'], frame)
            except ValueError:
                continue
            if evidence:
                hit['evidence_audit'].update(status='clues_present', missing=[], campaign_evidence=evidence)
