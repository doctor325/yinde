"""Conservative event ordering for local readings of named biographies."""
import re

from search import source_catalog, zh
from search.event_attachment import narrative
from search.evidence_context import IDENTITY
from search.polity_evidence import era_number


def simplified(text):
    return zh.to_simplified(text).replace('呉', '吴').replace('爲', '为').replace('於', '于').replace('後', '后')


def parse(question):
    text = simplified(question).strip().rstrip('？?。')
    match = re.fullmatch(
        r'《(?P<book>[一-龥]{2,12})[·・](?P<person>[一-龥]{2,6}?)(?:列传|传)》'
        r'(?:里|中)?[，,]?(?P=person)(?P<first>[一-龥]{2,20}?)[，,]?(?:是)?在'
        r'(?P<second>[一-龥]{2,20}?)(?P<order>之前|之后|以前|以后)(?:吗|么)?', text)
    if not match:
        return None
    plan = match.groupdict()
    flight = re.fullmatch(r'(?:逃奔|出奔|奔往)([一-龥]{1,2}?)国?', plan['first'])
    accession = re.fullmatch(r'([一-龥]{1,5})(?:即位|登基|继位)', plan['second'])
    if flight and accession:
        plan.update(state=flight[1], ruler=accession[1])
    return dict(plan, flight=bool(flight and accession), before=plan['order'].endswith('前'))


def _body(plan, packet, sources):
    books = source_catalog.book_ids(plan['book'])
    for unit in packet['evidence']:
        if unit['book_id'] not in books or unit['layer'] != 'body' or len(unit['ranges']) != 1:
            continue
        sources.check(unit)
        block, start, end = unit['ranges'][0]
        page, blocks = sources.page(unit['page_id'])
        if blocks[block]['kind'] != 'body' or page['title'] != unit['title']:
            continue
        text = simplified(narrative(blocks[block]['text']))
        if len(text) == len(blocks[block]['text']):
            yield unit, text[start:end]


def _span(unit, match):
    block, start, _ = unit['ranges'][0]
    ref = {key: unit[key] for key in (*IDENTITY, 'title', 'source_url', 'heading')}
    return dict(ref, ranges=[[block, start + match.start(), start + match.end()]],
                quote=unit['quote'][match.start():match.end()])


def _succession(plan, packet, sources):
    person = plan['person']
    state = plan['state']
    names = [person]
    if len(person) == 3:
        names.append(person[0] + person[-1])
    departure = re.compile(r'(?:^|(?<=[。！？\n]))(' + '|'.join(names) +
                           r')(?:惧，)?(?:乃)?(?:与[一-龥]{1,3}俱)?(?:出)?奔于?' + state + r'[。，]')
    arrival = re.compile(r'至于?' + state + r'，(' + state + r'王[一-龥]{1,3}?)方用事，'
                         r'(公子[一-龥]{1,3})为将。')
    entries = {}
    for unit, text in _body(plan, packet, sources):
        if simplified(unit['heading']) != person:
            continue
        key = tuple(unit[k] for k in IDENTITY) + (unit['ranges'][0][0],)
        entries.setdefault(key, []).append((unit, text))
    for rows in entries.values():
        for unit, text in rows:
            for arrived in arrival.finditer(text):
                incumbent, prince = arrived.groups()
                succession = re.compile(prince + r'(?:乃|遂)?(?:令[一-龥]{1,4}袭)?(?:刺|杀|弑)' +
                                        incumbent + r'而自立，是为' + state + r'王([一-龥]{1,5})。')
                for first, prose in rows:
                    for fled in departure.finditer(prose):
                        # The arrival must resume the same named traveller's journey.
                        if not re.search(fled[1] + r'未至' + state + r'[^。]{0,24}。$', text[:arrived.start()]):
                            continue
                        for last, passage in rows:
                            for took in succession.finditer(passage):
                                refs = [_span(first, fled), _span(unit, arrived), _span(last, took)]
                                a, b, c = [r['ranges'][0][1] for r in refs]
                                if a < b < c and c - a <= 900:
                                    yield refs, incumbent, prince, took[1]


def _alias_match(plan, incumbent, prince, text, block):
    # Require both political identities in this source before resolving 王某.
    state = plan['state']
    full = simplified(narrative(block))
    if incumbent not in full or state + prince not in full:
        return None
    old_king = f"(?:{state})?" + incumbent[len(state):]
    return re.search(prince + r'(?:出其伏甲以攻|攻|杀|刺)' + old_king +
                     r'(?:之徒，尽灭之)?，遂自立为王，是为' + plan['ruler'] + r'。', text)


def find_alias(plan, packet, sources):
    """Look up the same succession under the queried name in the same book."""
    if getattr(sources, 'library', None) is None:
        return None
    for refs, incumbent, prince, name in _succession(plan, packet, sources):
        if name == plan['ruler']:
            continue
        rows = sources.library.execute(
            'SELECT page_id FROM chapters WHERE book_id=? AND instr(blocks_json,?)>0 ORDER BY page_id',
            (refs[0]['book_id'], zh.to_traditional(plan['ruler'])))
        for row in rows:
            page, blocks = sources.page(row[0])
            heading = ''
            for index, block in enumerate(blocks):
                if block['kind'] == 'heading':
                    heading = block['text']
                if block['kind'] != 'body':
                    continue
                text = block['text']
                match = _alias_match(plan, incumbent, prince, simplified(narrative(text)), text)
                if match:
                    ref = {k: page[k] for k in (*IDENTITY, 'title', 'source_url')}
                    ref.update(heading=heading, ranges=[[index, *match.span()]], quote=text[match.start():match.end()],
                               layer='body', edition=packet['evidence'][0]['edition'], ranks=[], side_evidence=True)
                    return sources.check(ref)


def review(plan, packet, sources):
    labels = ('出奔', '抵达时的在位者', '继位', '君主称谓')
    if plan['flight']:
        for refs, incumbent, prince, name in _succession(plan, packet, sources):
            found = dict(zip(labels, refs))
            if name == plan['ruler']:
                found[labels[-1]] = refs[-1]
            else:
                for unit, text in _body(plan, packet, sources):
                    _, blocks = sources.page(unit['page_id'])
                    block = blocks[unit['ranges'][0][0]]['text']
                    if match := _alias_match(plan, incumbent, prince, text, block):
                        found[labels[-1]] = _span(unit, match)
                        break
            if name != plan['ruler']:
                name += f"（同书另作{plan['ruler']}）"
            text = (f"{plan['person']}奔{plan['state']}时，{incumbent}仍在位，{prince}尚为将。"
                    f"{prince}后来自立为{plan['state']}王{name}，故出奔在即位之前。")
            return found, labels, (True, text)
        return {}, labels, None
    return _dated_events(plan, packet, sources)


def _dated_events(plan, packet, sources):
    labels = ('第一件事的纪年', '第二件事的纪年', '同一纪年下可比较的年份')
    dates = {}
    for unit, text in _body(plan, packet, sources):
        if simplified(unit['heading']) != plan['person']:
            continue
        for label, event in zip(labels, (plan['first'], plan['second'])):
            pattern = (r'(?:^|(?<=[。\n]))([一-龥]{2,4}?)(元|[一二三四五六七八九]?十[一二三四五六七八九]?|'
                       r'[一二三四五六七八九])年，' + plan['person'] + event + '。')
            for match in re.finditer(pattern, text):
                stamp = (unit['page_id'], match[1], era_number(match[2]))
                dates.setdefault(label, {})[stamp] = _span(unit, match)
    found = {label: next(iter(values.values())) for label, values in dates.items() if len(values) == 1}
    if len(found) == 2:
        first, second = [next(iter(dates[label])) for label in labels[:2]]
        if first[:2] == second[:2] and first[2] != second[2]:
            direction = '之前' if first[2] < second[2] else '之后'
            text = (f"{plan['person']}{plan['first']}在{plan['second']}{direction}。"
                    + ' '.join(found[label]['quote'] for label in labels[:2]))
            return found, labels[:2], (first[2] < second[2], text)
    return found, labels, None
