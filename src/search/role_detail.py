"""Conservative post-ranking checks for source cards. No retrieval expansion."""
import re

from search import event_attachment, punctuated, zh
from search.polity_evidence import Sources, source_ref, wei_ruler_name

NAME = r'[\u3400-\u9fff]{2,4}?'
QUESTIONS = {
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


def locate(frame, source, heading):
    """Return original spans and role direction. Short names require local anchors."""
    text = zh.to_simplified(source)
    if len(text) != len(source):
        return
    body = event_attachment.narrative(text)
    actor, kind = frame['actor'], frame['kind']
    head = zh.to_simplified(heading.strip())
    boundary = r'(?:^|[。！？；\n])\s*'
    if kind == 'courtesy' and actor == head:
        m = re.match(rf'\s*(?P<fact>{actor}，?字{NAME})(?=[，。；])', body)
        if m:
            return False, {'姓名与表字': m.span('fact')}
    if kind == 'appointment' and actor != frame['patient']:
        m = re.search(boundary + rf'(?P<event>{actor}(?:乃|遂)?拜{frame["patient"]}[为爲]'
                      r'[\u3400-\u9fff]{2,8})(?=[，。；])', body)
        if m:
            return False, {'任命与官职': m.span('event')}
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


def review(query, hits):
    frame = parse(query)
    if not frame:
        return
    with punctuated.connect() as library:
        sources = Sources(None, library, None)
        for hit in hits:
            c = hit['chunk']
            if c['layer'] != 'body' or hit.get('advice_evidence') or hit.get('polity_evidence'):
                continue
            match = locate(frame, c['text_orig'], c.get('heading', ''))
            if not match:
                continue
            reversed_roles, spans = match
            try:
                refs = {label: sources.check(source_ref(c, *span)) for label, span in spans.items()}
                if frame['kind'] not in ('office', 'appointment'):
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
            hit['role_detail'] = dict(citations=refs, reversed=reversed_roles)
            audit = hit['evidence_audit']
            if reversed_roles:
                audit.update(status='insufficient', missing=['原文行动方向与问句相反'])
            else:
                audit.update(status='clues_present', missing=[])
