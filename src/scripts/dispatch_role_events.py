"""Offline extraction from a single cited span, independent of any question or claim."""
import re

from scripts.biography_context_probe import intent, normalize
from scripts.dispatch_diagnosis import claim_parts
from search.evidence_context import units, quotes_balanced


def _named(text, start, request, response):
    action = re.fullmatch(
        r'([㐀-鿿]{1,4})遣([㐀-鿿]{2,4}?)(?:以[㐀-鿿]{1,10})?求[救援][於于]([㐀-鿿]{2,5})(?:，且[^。遣「」]+)?。',
        request)
    relief = re.fullmatch(
        r'(?:[一二三四五六七八九十正冬臘]{1,2}月，)?([㐀-鿿]{1,4})遣[將将]([㐀-鿿]{2,4})率[眾众兵軍军]赴之(?:，[^。遣「」]+)?。',
        response)
    if not action or not relief or re.search('[質质]', request):
        return None
    actor, envoy, to = map(normalize, action.groups())
    commander, general = map(normalize, relief.groups())
    if commander not in (to, to[1:]) or envoy == general:
        return None
    # Record the abbreviation and its narrative context. Never infer a surname here.
    context = text[:start].split('\n')[-1]
    prose = ' '.join(context[x:y] for x, y in units(context)
                     if not any(ch in context[x:y] for ch in '「」『』“”'))
    return dict(actor=actor, preceding=prose, envoy=envoy, recipients=[to],
                responder=to, general=general)


def _kin(text, start, request, response):
    action = re.fullmatch(
        r'([㐀-鿿]{2,4})時為[㐀-鿿]{2,8}，([㐀-鿿]{1,2})(?:力弱食盡|被圍|危急)，'
        r'(?:使|遣)其(?P<kin>小女|長女|女|子)([㐀-鿿]{1,2})求[救援][于於]([㐀-鿿]{1,3})及'
        r'(?:[㐀-鿿]{0,5}?(?:郎將|將軍|太守|刺史))?([㐀-鿿]{2,4})。', request)
    relief = re.fullmatch(
        r'([㐀-鿿]{1,2}?)(?:即|乃|遂)?遣子([㐀-鿿]{1,2})率[兵眾軍][一二三四五六七八九十百千萬人]*'
        r'會([㐀-鿿]{2,4})，俱救([㐀-鿿]{1,2})。', response)
    opening = re.match(r'\s*([㐀-鿿]{2,4})，字', text[:start])
    if not action or not relief or not opening:
        return None
    first, actor, kin, envoy, short, second = map(normalize, action.groups())
    commander, general, joined, rescued = map(normalize, relief.groups())
    person = normalize(opening[1])
    if (first != joined or first[1:] != short or rescued != actor or general == envoy
            or actor != person[1:] or commander != second[1:] or len({actor, commander, short}) != 3):
        return None
    return dict(actor=person, kin=kin, envoy=envoy, recipients=[first, second], responder=second,
                general=general, opening=opening.span(1))


def _unnamed(request, response):
    action = re.search(r'(?:^|，)([㐀-鿿]{1,3})遣使(?:乞師|求救|求援)[於于]([㐀-鿿]{1,3})。$', request)
    if (action and response.startswith(action[2] + '遣')
            and re.search(r'率[眾众兵軍军].{0,6}救之[，。]', response)):
        return dict(actor=normalize(action[1]), preceding=request[:action.start()],
                    envoy=None, recipients=[normalize(action[2])], recipient_unverified=True)


def extract(ref):
    text = ref['quote']
    if len(ref['ranges']) != 1 or ref['layer'] != 'body' or not quotes_balanced(text):
        return []
    block, lo, hi = ref['ranges'][0]
    if hi - lo != len(text):
        return []
    spans = units(text)
    events = []
    for (a, b), (_, c) in zip(spans, spans[1:]):
        if any(ch in text[a:c].strip() for ch in '「」『』“”"\n\r未勿欲不'):
            continue
        request, response = text[a:b].strip(), text[b:c].strip()
        event = (_unnamed(request, response) or _kin(text, a, request, response)
                 or _named(text, a, request, response))
        if not event:
            continue
        if 'opening' in event:
            x, y = event.pop('opening')
            event['identity'] = [block, lo+x, lo+y]
        event.update(id=ref['id'], title=ref['title'], request=[block, lo+a, lo+b],
                     response=[block, lo+b, lo+c])
        events.append(event)
    return events


def _actor(event, name):
    short = event['actor']
    if name == short:
        return True
    context = event.get('preceding', '')
    return (name[1:] == short and len(re.findall(re.escape(name), normalize_names(context))) == 1
            and normalize(context).count(short) == 1)


def normalize_names(text):
    return ' '.join(normalize(part) for part in re.findall('[㐀-鿿]+', text))


def assess(question, claim, events):
    titles, body = claim_parts(claim)
    plan = intent(question)
    if not plan or plan[0] != 'recipient' or len(titles) != 1 or '《' + titles[0] + '》' not in question:
        return None
    sender, target = plan[1]
    stated = re.fullmatch(re.escape(sender) + r'派([㐀-鿿]{1,4})向' + re.escape(target) + r'求[援救]', body)
    if not stated or sender[1:] == target[1:]:
        return None
    matches = []
    for event in events:
        if normalize(event['title'].split('/')[0]) != normalize(titles[0]):
            continue
        if event['envoy'] is None:
            if _actor(event, sender) and target[1:] in event['recipients']:
                matches.append((event, 'unnamed_envoy'))
        elif _actor(event, sender) and target in event['recipients']:
            matches.append((event, 'envoy_supported' if normalize(stated[1]) == event['envoy'] else None))
        elif _actor(event, target) and sender == event['responder']:
            matches.append((event, 'response_as_appeal' if normalize(stated[1]) == event['general'] else None))
    if len(matches) == 1 and matches[0][1]:
        event, label = matches[0]
        return dict({k: v for k, v in event.items() if k != 'preceding'}, label=label)
