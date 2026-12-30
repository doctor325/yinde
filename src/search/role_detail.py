"""Conservative post-ranking checks for source cards. No retrieval expansion."""
import re

from search import event_attachment, punctuated, zh
from search.polity_evidence import Sources, source_ref, wei_ruler_name

NAME = r'[\u3400-\u9fff]{2,4}?'
QUESTIONS = {
    'strike': (rf'(?P<actor>{NAME})(?:当时)?(?:拿|用|拿着|使用)(?:什么|啥|何物)(?:东西|器物|武器)?'
               rf'(?:来)?(?:打|击打|击)(?P<patient>{NAME})的?'),
    'courtesy': rf'(?P<actor>{NAME})的?(?:表字|字)(?:是什么|是啥|叫什么|为何|什么)',
    'appointment': rf'(?P<actor>{NAME})(?:任命|拜)(?P<patient>{NAME})(?:做|为|当)?(?:什么|何种)官(?:职)?',
    'office': (rf'(?P<helper>{NAME})(?:追回|追还)(?P<patient>{NAME})[之以]?[后後]，?'
               rf'(?P<actor>{NAME})(?:任命|拜|封)(?P=patient)(?:做|为|当)?(?:什么|何种)官(?:职)?'),
    'advice': (rf'(?P<actor>{NAME})(?:为什么|为何)劝(?P<recipient>{NAME})'
               rf'(?:继续|接着)?(?:攻打|攻取|进攻|围攻)(?P<place>{NAME})'),
    'combat': (rf'(?P<actor>{NAME})在(?P<place>{NAME})是?(?:如何|怎么|怎样)'
               rf'(?:杀死|击杀|斩杀)(?P<patient>{NAME})的?'),
}


def parse(query):
    text = zh.to_simplified(query.strip()).rstrip('？?')
    if re.search('并非|没有|未曾|是否|为何不|不要|不是', text):
        return None
    for kind, pattern in QUESTIONS.items():
        if match := re.fullmatch(pattern, text):
            return dict(kind=kind, **match.groupdict())


def actor_form(name):
    if len(name) == 4 or name.startswith(('司马', '诸葛', '欧阳', '皇甫', '长孙')):
        return name
    return f'(?:{name}|{name[1:]})'


# Only accept a concrete implement adjacent to the strike or carried through
# an uninterrupted sequence. The possessor of a seized object is not its user.
IMPLEMENT = r'(?:象笏|玉笏|笏|匕首|铁杖|木杖|杖|铁锤|锤|剑|刀|戟|矛|鞭|棒|槊|斧|石)'


# A possession phrase can license an otherwise unknown short object.
# Bare nouns still require a known implement; do not treat troops or orders
# as hand-held items just because they follow 以.
STRIKE_LEAD = (r'(?:是时|时|当时|其时|俄而|既而|遂即|翌日|明日)?'
               r'(?:侍医|太医|侍中|侍郎|侍卫|校尉|都尉|将军|卫士|左卫将军|右卫将军)?')
HELD = r'(?:其)?所(?:持|执|携|佩|奉|操|握)'
NON_OBJECT = re.compile(r'[之而以其所不未毋勿欲令命诏使为被者众军兵卒骑将士人部策计法谋议言请可能须当乃遂曰尝无弗莫拒止禁拟敢]|'
                        r'非|意图|准备|试图|几乎|无|难')


def struggle_context(body, start, target):
    """For polysemous 提 require the named opponent and immediate fighting."""
    # Do not infer a fight across a quote, paragraph or remote episode.
    scene = re.compile(rf'(?:^|[，。！？；])(?:以故|于是|故|会)?(?P<context>{target}(?:乃|遂)?(?:逐|追|攻|刺|袭|搏|[击撃])'
                       r'[^。！？；\s]{1,20}。[^。！？；\s]{0,30}'
                       r'(?:共搏之|与之搏|格斗|相搏|交兵|力战)。)\Z')
    m = scene.search(body, max(0, start-80), start)
    if m and not re.search('未|不|欲|罢|止|已毕|弗|勿|莫|非|无意', m['context']):
        return m.span('context')


def held_strikes(body, actor, target):
    pattern = (rf'(?:^|[。！？；\n])\s*(?P<lead>{STRIKE_LEAD})(?P<event>{actor}(?:以|用){HELD}'
               rf'(?P<tool>[\u3400-\u9fff]{{1,4}}?)(?:而)?(?P<verb>[击撃打提]){target}(?:也)?)(?=[，。；！？]|$)')
    for m in re.finditer(pattern, body):
        if NON_OBJECT.search(m['tool']) or actor in m['tool'] or target in m['tool']:
            continue
        spans = {'行动者与击打对象': m.span('event'), '所用器物': m.span('tool')}
        if m['verb'] == '提':
            context = struggle_context(body, m.start('lead'), target)
            if not context:
                continue
            spans['交手语境（提作投击解）'] = context
        yield spans


def strike_spans(frame, body, head, *, abbreviated=False):
    if frame['actor'] == frame['patient']:
        return
    matches = []
    for reverse in (False, True):
        actor, target = frame['actor'], frame['patient']
        if reverse:
            actor, target = target, actor
        if abbreviated:
            if head != target or len(actor) != 3 or actor_form(actor) == actor:
                continue
            actor, target = actor[1:], actor_form(target)
        else:
            matches.extend((reverse, spans) for spans in held_strikes(body, actor, target))
        # A retrospective list can mention a different implement in the
        # preceding clause. Never take that earlier object as the weapon.
        lead = r'(?:，?但记其?(?:倒)?用[\u3400-\u9fff]{1,6}以?(?:追|退|拒|破)[\u3400-\u9fff]{1,5}，)?'
        direct = lead + r'(?:以|执|持|用)'
        seize = r'(?:知不可[^，。；\s]{1,6}，)?(?:遽|遂|乃)?夺(?:其|[\u3400-\u9fff]{2,3}?)??'
        for prefix, link in ((direct, r'(?:而|，遂)?'), (seize, r'，(?:挺而|遂|乃|因|即)')):
            pattern = (rf'(?:^|[。！？；\n])\s*{STRIKE_LEAD}(?P<event>{actor}{prefix}'
                       rf'(?P<tool>{IMPLEMENT}){link}[击撃打]{target})(?=[，。；！？]|$)')
            for m in re.finditer(pattern, body):
                if re.search('未|欲|将|勿|莫|令|使|不敢|不得|不能', m['event']):
                    continue
                matches.append((reverse, {'行动者与击打对象': m.span('event'), '所用器物': m.span('tool')}))
    if len(matches) == 1:
        return matches[0]


def _appointment(frame, body):
    actor, patient = frame['actor'], frame['patient']
    if actor == patient:
        return
    matches = []
    for reverse, giver, recipient in ((False, actor, patient), (True, patient, actor)):
        pattern = (rf'(?:^|[。！？；\n])\s*(?P<event>{giver}(?:乃|遂)?拜{recipient}[为爲]'
                   r'[\u3400-\u9fff]{2,8})(?=[，。；])')
        for m in re.finditer(pattern, body):
            matches.append((reverse, {'任命与官职': m.span('event')}))
    if len(matches) == 1:
        return matches[0]


def locate(frame, source, heading, *, include_reverse_appointment=False):
    """Return original spans and role direction. Short names require local anchors."""
    text = zh.to_simplified(source)
    if len(text) != len(source):
        return
    body = event_attachment.narrative(text)
    actor, kind = frame['actor'], frame['kind']
    head = zh.to_simplified(heading.strip())
    boundary = r'(?:^|[。！？；\n])\s*'
    if kind == 'strike':
        return strike_spans(frame, body, head)
    if kind == 'courtesy' and actor == head:
        m = re.match(rf'\s*(?P<fact>{actor}，?字{NAME})(?=[，。；])', body)
        if m:
            return False, {'姓名与表字': m.span('fact')}
    if kind == 'appointment':
        match = _appointment(frame, body)
        if match and (include_reverse_appointment or not match[0]):
            return match
    if kind == 'office':
        helper, patient = frame['helper'], frame['patient']
        if len({helper, patient, actor}) != 3:
            return
        # Link flight, pursuit and recommendation before accepting the new office.
        chain = (rf'(?P<before>{patient}[为爲]{NAME}[\u3400-\u9fff]{{0,4}}，(?:亦|遂)?亡去，'
                 rf'{helper}追还之，(?:因|遂)?荐[于於]{actor})'
                 rf'(?:，曰：\s+|。)(?:[于於]是|遂|乃)?'
                 rf'(?P<office>{actor}(?:[斋齐]戒设坛[场場]?，)?拜{actor_form(patient)}[为爲]{NAME}[\u3400-\u9fff]{{0,4}})(?=[，。；])')
        m = re.search(boundary + chain, body)
        if m:
            return False, {'追还与举荐': m.span('before'), '任命与官职': m.span('office')}
    if kind == 'combat':
        patient = frame['patient']
        if head not in (actor, patient) or actor == patient:
            return
        other = patient if head == actor else actor
        if head[1:] == other[1:]:
            return
        a, b = actor_form(head), actor_form(other)
        direct = re.search(boundary + rf'(?P<event>{head}[于於]{frame["place"]}'
                           rf'(?:策马|驰马|直往)?(?:刺{other}，斩其首|斩{other}))(?=[，。；])', body)
        if direct:
            return head != actor, {'交战地点与行动': direct.span('event')}
        scene = (rf'(?P<scene>{other}(?:攻|围)[^，。；\s]{{1,14}}[于於]{frame["place"]}，'
                 rf'[^，。；\s]{{1,12}}使(?:{NAME}及)?{a}为先锋击之。)')
        action = (rf'(?P<action>{a}(?:望见{b}麾盖，)?(?:策马|驰马|直往)?刺{b}'
                  rf'(?:[于於][^，。；\s]{{1,10}})?，斩其首(?:还)?)(?=[，。；])')
        m = re.search(scene + action, body)
        if m and not re.search(r'未|勿|不|欲|将令|莫', m.group()):
            return head != actor, {'交战双方与地点': m.span('scene'), '行动与对象': m.span('action')}
    if kind == 'advice' and head == actor:
        lead = (rf'(?P<scene>(?:至|进至|军[于於]){frame["place"]}，[^。；\n]{{0,48}}'
                rf'(?:攻之不拔|久攻不下|围之不克)[^。；\n]{{0,24}}，'
                rf'(?P<title>太祖|{frame["recipient"]})欲(?:还|退|引还)。)'
                rf'(?P<speaker>{actor_form(actor)}(?:与{NAME})?(?:説|说|谏|进言)?曰)：')
        for m in re.finditer(lead, text):
            if body[m.start():m.end()] != m.group():
                continue
            quote = re.match(r'「(?P<speech>[^「」\n]{1,220})」', text[m.end():])
            if not quote:
                continue
            speech = quote['speech']
            reason = re.search(r'战皆北|气衰|气之未复|众心离|军心动摇|粮尽', speech)
            proposal = re.search(r'(?:^|[。，；])(?:进|宜|可|当|请)?(?:急|速|进)?攻之，[^。；]{1,10}可(?:拔|克|破)', speech)
            if (reason and proposal and reason.end() <= proposal.start()
                    and not re.search(r'未必|不可|不宜|勿|莫|不应|非|岂|未尝', speech)):
                return False, {'围攻与退兵意向': m.span('scene'), '进言者': m.span('speaker'),
                               '理由与建议': (m.end(), m.end()+quote.end())}


def biography_anchor(sources, c, name, short, before):
    """Require a unique original heading. Across sections require a local retrospective."""
    _, blocks = sources.page(c['page_id'])
    first = c['parts'][0]['block_index']
    titles = [(i, zh.to_simplified(b['text'].strip())) for i, b in enumerate(blocks[:first])
              if b['kind'] == 'heading']
    candidates = [i for i, title in titles if title.endswith(short)]
    if len(candidates) != 1:
        return
    i = candidates[0]
    title = blocks[i]['text']
    if zh.to_simplified(title.strip()) != name:
        return
    topic_ref = None
    if i != titles[-1][0]:
        # Earlier biographies on the same page alone do not identify the patient.
        topic = re.search(rf'(?:^|[，。；])((?:称|论|言){short}为人|{short}传曰)', before[-140:])
        if not topic or '\n' in before[-140:][topic.end():]:
            return
        offset = max(0, len(before)-140)
        topic_ref = source_ref(c, offset+topic.start(1), offset+topic.end(1))
    window = dict(c, text_orig=title, parts=[dict(block_index=i, start=0, end=len(title))])
    refs = {'受击者全名（篇题）': source_ref(window, 0, len(title))}
    if topic_ref:
        refs['本段所论人物'] = topic_ref
    return refs


def dispute_strikes(body, actor, target):
    """An omitted subject needs two explicit participants and a repeated object."""
    from search.annal_events import DATE_UNIT, OFFICE

    # Only accept a shortened patient with a distinctive two-character name.
    # A group acting together, or an unbound 之, does not determine direction.
    patient = actor_form(target) if len(target) == 3 and not actor.endswith(target[1:]) else target
    title = rf'(?:{OFFICE}|[左右]?(?:赞善|谏议|中散|光禄)?大夫|品官|侍中|侍郎|校尉|将军|太守|刺史)?'
    pattern = (rf'(?:^|[。！？；\n])\s*(?:{DATE_UNIT}，?){{0,4}}'
               rf'(?P<event>(?P<parties>{title}{actor}与{title}{target}(?:争忿|争执|相争|争斗|争竞|争论|相斗))，'
               rf'(?:乃|遂|因)?(?:以|持|用)(?P<tool>{IMPLEMENT})[击撃打](?P<patient>{patient}))'
               r'(?P<result>，?(?:流血|出血|受伤|不中|未中|不伤|未伤))?(?=[，。；！？]|$)')
    for match in re.finditer(pattern, body):
        yield match


def linked_strike(frame, c, sources):
    """Resolve short names and an immediate object pronoun only within a bounded chain."""
    text = zh.to_simplified(c['text_orig'])
    if len(text) != len(c['text_orig']) or frame['actor'] == frame['patient']:
        return
    body = event_attachment.narrative(text)
    # Preserve a boundary after closed direct speech, without matching its content.
    body = ''.join('。' if ch == ' ' and orig in '」』”' else ch
                   for ch, orig in zip(body, text))
    matches = []
    for reverse in (False, True):
        actor, target = frame['actor'], frame['patient']
        if reverse:
            actor, target = target, actor
        if actor[-2:] == target[-2:]:
            continue
        for m in dispute_strikes(body, actor, target):
            refs = {'争执双方': source_ref(c, *m.span('parties')),
                    '后句受击对象': source_ref(c, *m.span('patient'))}
            matches.append((reverse, m, refs))
        boundary = r'(?:^|[。！？；\n])\s*'
        if len(target) == 3 and actor_form(target) != target:
            short = target[1:]
            # A one-character actor is allowed only after the full name in
            # the same uninterrupted clause, never from the question alone.
            start = rf'(?:[\u3400-\u9fff]{{1,2}}人)?{actor}(?:因|乃|遂)?(?:以|持|用|拔)'
            if len(actor) in (2, 3) and actor_form(actor) != actor:
                start += (rf'|(?:尝)?使(?:从者|侍者|左右){actor}负(?P<carried>{IMPLEMENT})而侍，'
                          rf'{actor[1:]}(?:拔|举|持)(?=(?P=carried))')
            pattern = (boundary + rf'(?P<event>(?:{start})(?P<tool>{IMPLEMENT})[击撃打]{short})'
                       r'(?P<result>，(?:不中|未中|不伤|未伤|中其臂))?(?=[，。；]|$)')
            for m in re.finditer(pattern, body):
                if re.search('欲|令|未|勿|莫|使人|无|非|不|禁止|遣人|命人', m['event']):
                    continue
                refs = biography_anchor(sources, c, target, short, body[:m.start('event')])
                if refs:
                    matches.append((reverse, m, refs))
        short = actor[-2:]
        subject = rf'(?:{actor}|{short})' if len(actor) >= 3 else actor
        # Do not skip intervening clauses, e.g. a third person giving orders.
        chain = (boundary + rf'(?P<event>(?P<subject>{subject})(?:大怒|怒|遂|乃)?，?'
                 rf'(?P<call>(?:召|引){target}[于於]前)，(?:以|用)(?P<held>{HELD})?'
                 rf'(?P<tool>{IMPLEMENT}|[\u3400-\u9fff]{{1,4}})[击撃打]之)'
                 r'(?P<result>，(?:又|亦)?(?:不能害|不能伤|不中|未中|不伤|未伤))?(?=[，。；]|$)')
        for m in re.finditer(chain, body):
            if NON_OBJECT.search(m['tool']) or (not m['held'] and not re.fullmatch(IMPLEMENT, m['tool'])):
                continue
            refs = {'“之”所指（前置对象）': source_ref(c, *m.span('call'))}
            if m['subject'] != actor:
                prior = body[:m.start('event')]
                at = prior.rfind(actor, max(0, len(prior)-100))
                if at < 0 or '\n' in prior[at:] or (at and prior[at-1] not in '，。！？；\n'):
                    continue
                bridge = re.search(rf'(?:言|告|诉|报|白)[于於]{short}。$', prior)
                rival = rf'(?:^|[，。；])(?!{actor})[\u3400-\u9fff]{{1,2}}{short}(?:曰|怒|遂|亦|乃|追)'
                if not bridge or re.search(rival, prior[at:]):
                    continue
                refs['行动者全名'] = source_ref(c, at, at+len(actor))
                refs['前文简称'] = source_ref(c, *bridge.span())
            matches.append((reverse, m, refs))
    if len(matches) != 1:
        return
    reverse, m, refs = matches[0]
    refs['行动者与击打对象'] = source_ref(c, *m.span('event'))
    refs['所用器物'] = source_ref(c, *m.span('tool'))
    if m['result']:
        start = m.start('result') + int(m['result'].startswith('，'))
        refs['原文所记结果'] = source_ref(c, start, m.end('result'))
    return reverse, {label: sources.check(ref) for label, ref in refs.items()}


def corroborated_strike(frame, c, sources, anchors):
    text = zh.to_simplified(c['text_orig'])
    if len(text) != len(c['text_orig']):
        return
    match = strike_spans(frame, event_attachment.narrative(text),
                         zh.to_simplified(c.get('heading', '').strip()), abbreviated=True)
    if not match:
        return
    reverse, spans = match
    tool = text[slice(*spans['所用器物'])]
    evidence = anchors.get((reverse, tool))
    if not evidence or (not reverse, tool) in anchors:
        return
    _, blocks = sources.page(c['page_id'])
    start = c['parts'][0]['block_index']
    title = next((b for b in reversed(blocks[:start]) if b['kind'] == 'heading'), None)
    if not title or title['text'].strip() != c['heading'].strip():
        return
    refs = {label: sources.check(source_ref(c, *span)) for label, span in spans.items()}
    refs['双方全名与同一器物旁证'] = evidence
    return reverse, refs


def _parallel_appointments(hits, frame, sources):
    """An unclosed quote cannot establish narration. Link exact parallels only."""
    verified = [h['role_detail']['citations']['任命与官职'] for h in hits
                if '任命与官职' in h.get('role_detail', {}).get('citations', {})]
    if not verified:
        return
    for hit in hits:
        c = hit['chunk']
        if (c['layer'] != 'body' or hit.get('role_detail') or hit.get('advice_evidence')
                or hit.get('polity_evidence') or hit['evidence_audit'].get('status') != 'insufficient'):
            continue
        text = zh.to_simplified(c['text_orig'])
        match = _appointment(frame, text)
        if not match or len(text) != len(c['text_orig']):
            continue
        start, end = match[1]['任命与官职']
        # Only a masked span without any closing quote from that span
        # onward can be inside an unfinished speech. Never unmask it.
        if (any(ch in event_attachment._CLOSE_QUOTE for ch in text[start:])
                or event_attachment.narrative(text)[start:end].strip()):
            continue
        try:
            local = sources.check(source_ref(c, start, end))
        except ValueError:
            continue
        citations = {'本段（引语边界未明）': local}
        for ref in verified:
            if ref['book_id'] != c['book_id'] and ref['quote'] == local['quote']:
                citations.setdefault(ref['title'], ref)
        if len(citations) > 1:
            hit['appointment_parallel'] = citations


def review(query, hits, *, frame=None):
    frame = frame or parse(query)
    if not frame:
        return
    with punctuated.connect() as library:
        sources = Sources(None, library, None)
        anchors = {}
        pending = []
        for hit in hits:
            c = hit['chunk']
            if c['layer'] != 'body' or hit.get('advice_evidence') or hit.get('polity_evidence'):
                continue
            match = locate(frame, c['text_orig'], c.get('heading', ''), include_reverse_appointment=True)
            if not match:
                if frame['kind'] == 'strike':
                    pending.append(hit)
                continue
            reversed_roles, spans = match
            try:
                refs = {label: sources.check(source_ref(c, *span)) for label, span in spans.items()}
                if frame['kind'] not in ('office', 'appointment', 'strike'):
                    _, blocks = sources.page(c['page_id'])
                    start = c['parts'][0]['block_index']
                    title = next((b for b in reversed(blocks[:start]) if b['kind'] == 'heading'), None)
                    if not title or title['text'].strip() != c['heading'].strip():
                        continue
                if frame['kind'] == 'advice' and '太祖欲' in refs['围攻与退兵意向']['quote']:
                    identity = wei_ruler_name(sources, c['book_id'], '太祖')
                    if not identity or identity[0] != frame['recipient']:
                        continue
                    refs['称谓依据'] = sources.check(identity[1][-1][1])
            except ValueError:
                continue
            if frame['kind'] == 'strike':
                tool = zh.to_simplified(refs['所用器物']['quote'])
                anchors.setdefault((reversed_roles, tool), refs['行动者与击打对象'])
            mark(hit, reversed_roles, refs)
        if frame['kind'] == 'appointment':
            _parallel_appointments(hits, frame, sources)
        for hit in pending:
            try:
                result = linked_strike(frame, hit['chunk'], sources)
                if not result and anchors:
                    result = corroborated_strike(frame, hit['chunk'], sources, anchors)
            except ValueError:
                continue
            if result:
                mark(hit, *result)


def mark(hit, reversed_roles, refs):
    hit['role_detail'] = dict(citations=refs, reversed=reversed_roles)
    audit = hit['evidence_audit']
    if reversed_roles:
        audit.update(status='insufficient', missing=['原文行动方向与问句相反'])
    else:
        audit.update(status='clues_present', missing=[])
