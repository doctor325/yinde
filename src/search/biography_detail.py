"""Source-bound date and manner clues. Never treat sequence as causality."""
import re

from search import event_attachment, person_recall, punctuated, zh
from search.polity_evidence import source_ref, Sources


def suggestion(query, plan, extra):
    if not extra or not plan.get('subject'):
        return None
    entry = extra[0][1]
    short = plan['subject'][0]['text']
    if (short != zh.to_simplified(entry['courtesy']) or not zh.to_simplified(query).startswith(short)
            or short == zh.to_simplified(entry['name'])):
        return None
    return dict(opening=entry, query=entry['name'] + query[len(short):])


def locate(source, name, kind):
    """Return exact ranges in the original string, or abstain on ambiguous roles."""
    text = event_attachment.narrative(zh.to_simplified(source))
    if len(text) != len(source):
        return
    full = zh.to_simplified(name)
    if len(full) not in (2, 3):
        return
    actor = '(?:' + re.escape(full) + '|' + re.escape(full[1:]) + ')'
    boundary = r'(?:^|[。！？；，\n])\s*'
    if kind == 'time':
        date = r'(?!其子|之子|病逾|病历|卧病|在位|居丧|居官|凡历)[\u3400-\u9fff]{2}(?:元|[一二三四五六七八九十]+)年(?:，年[一二三四五六七八九十百]+)?'
        end = r'(?:病)?[卒薨殁崩](?=[，。；])'
        direct = re.search(boundary + rf'(?P<event>{actor}(?:以|于|於)?{date}{end})', text)
        if direct:
            return {'卒年记载': direct.span('event')}
        # Keep the actor and retrospective interval, without deriving a date.
        number = r'[一二三四五六七八九十]+'
        interval = rf'自{number}年(?:军|出征|罢兵|归来|还师)[后後]{number}[岁年]，'
        dated = re.search(boundary + rf'(?P<event>{actor}{interval}{date}{end})', text)
        if dated:
            return {'卒年记载': dated.span('event')}
        # An omitted subject needs both a prior name and a matching
        # retrospective reference to that person's fief or funeral.
        for m in re.finditer(r'(?:^|[。；\n])(?P<event>' + date + end + ')', text):
            a, b = m.span('event')
            left = text[max(0, a-72):a].split('\n')[-1]
            right = text[b:b+42].split('\n')[0]
            before = re.search(rf'(?:以|拜|封|命|召){actor}(?:为|先帝|有功|入|领)', left)
            after = re.match(rf'[^。]{{0,14}}。[帝上](?:分{actor}封|临{actor}丧|吊{actor}家)', right)
            if before and after and not re.search(r'长子|次子|其子|其弟|其父|嗣爵|[卒薨死]', left[before.end():]):
                stop = source.find('。', b+after.end(), b+75)
                start = left.rfind('。', 0, before.start())+1
                return {'人物与上下文': (a-len(left)+start, stop+1 if stop >= 0 else b+after.end()),
                        '卒年记载': (a,b)}
    if kind == 'manner':
        # Explicit subject, action and injury within one uninterrupted clause chain.
        lead = rf'{actor}(?:(?:率[众军兵]|领[兵军]|引[兵军]|出走|突围|奋战|战|跃马|退走|逃)[^，。；！？\n]{{0,10}}，)?'
        injury = r'(?:旋|遂|乃)?(?:中[矢箭]|为(?:流矢|箭|矢)所中|伤重)[，而乃遂]*[卒死](?=[，。；])'
        m = re.search(boundary + rf'(?P<event>{lead}{injury})', text)
        if m and not re.search(r'未|不|欲|恐|请|令|使|命|其[子弟父]|[「」]', m['event']):
            return {'受伤与死亡': m.span('event')}
    if kind == 'sequence':
        # A protest followed by punishment is background only.
        for m in re.finditer(r'(?:^|[。；\n])(?P<event>[^。；\n]{0,32}(?:伏阙|抗疏|上疏|力争)[^。；\n]{0,16}[，。][^。；\n]{0,5}受杖[，。])', text):
            a,b = m.span('event')
            left = text[max(0,a-110):a].split('\n')[-1]
            anchor = re.search(boundary + actor + r'(?:奉命|上疏|劾|进言)', left)
            if anchor and not re.search(r'未|不|请|欲|应|其[子弟父]', m['event']):
                stop = source.find('。', b-1, b+24)
                start = left.rfind('。', 0, anchor.end())+1
                return {'上文与受杖经过': (a-len(left)+start, stop+1 if stop >= 0 else b)}


def review(hits, plan):
    if plan.get('constraints') or plan.get('unsupported') or len(plan.get('subject', ())) != 1:
        return
    groups = frozenset(g['kind'] for g in plan['relation_groups'])
    slots = tuple(plan['answer_slots'])
    kind = {(frozenset(['death']), ('time',)): 'time',
            (frozenset(['death']), ('reason',)): 'manner',
            (frozenset(['caning','cause']), ('reason',)): 'sequence'}.get((groups, slots))
    if not kind or not any(h.get('person_opening') for h in hits):
        return
    with punctuated.connect() as library:
        sources = Sources(None, library, None)
        for h in hits:
            entry = h.get('person_opening')
            c, audit = h['chunk'], h['evidence_audit']
            if (not entry or audit['status'] != 'insufficient' or not person_recall.in_scope(c, entry)
                    or plan['subject'][0]['text'] != zh.to_simplified(entry['name'])
                    or person_recall.family_context(h, plan)):
                continue
            spans = locate(c['text_orig'], entry['name'], kind)
            if not spans:
                continue
            try:
                refs = {label: sources.check(source_ref(c, *span)) for label, span in spans.items()}
            except ValueError:
                continue
            h['biography_detail'] = dict(citations=refs, kind=kind)
            if kind != 'sequence':
                audit.update(status='clues_present', missing=[],
                             answer_slot_evidence={slots[0]: [ref['quote'] for ref in refs.values()]})
