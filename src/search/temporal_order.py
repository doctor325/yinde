"""Conservative event ordering for local readings of named biographies."""
import json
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
    annals_only = not match
    if annals_only:
        verbs = '|'.join(_CONQUEST)
        match = re.fullmatch(
            rf'《(?P<book>[一-龥]{{2,12}})》(?:里|中)?[，,]?(?P<person>[一-龥]{{2,6}}?)'
            rf'(?P<first>(?:{verbs})[一-龥]{{2,6}}?)[，,]?(?:是)?在'
            rf'(?P<second>(?:{verbs})[一-龥]{{2,6}}?)(?P<order>之前|之后|以前|以后)(?:吗|么)?', text)
    if not match:
        return _parse_choices(text, question)
    plan = match.groupdict()
    plan['original_person'] = question.strip()[slice(*match.span('person'))]
    flight = re.fullmatch(r'(?:逃奔|出奔|奔往)([一-龥]{1,2}?)国?', plan['first'])
    accession = re.fullmatch(r'([一-龥]{1,5})(?:即位|登基|继位)', plan['second'])
    if flight and accession:
        plan.update(state=flight[1], ruler=accession[1])
    return dict(plan, flight=bool(flight and accession), before=plan['order'].endswith('前'),
                annals_only=annals_only)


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


_CONQUEST = ('攻克', '攻取', '攻破', '克复', '收复')
_CONQUEST_ALIASES = {'打下': '攻克', '拿下': '攻克', '攻占': '攻克',
                    '夺取': '攻取', '夺回': '收复', '收回': '收复'}
_INCOMPLETE_ATTACK = ('(?:打算|计划|准备)(?:攻打|攻克|收复|拿下)|围攻')
_VICTORY = ('平定', '击败', '打败', *_CONQUEST)
_CAMPAIGN = re.compile(
    r'(?:出兵|率军|领兵)?(' + '|'.join((*_VICTORY, '讨伐', '攻打', '征讨', '进攻', '征伐')) + r')([一-龥]{2,6})'
)
_FIELD_COMMAND = r'[一-龥]{1,7}道行军(?:大)?总管'


def _parse_choices(text, question):
    actor = r'[一-龥]{2,6}?'
    verbs = '|'.join((*_CONQUEST, *_CONQUEST_ALIASES))
    event = rf'(?:{_INCOMPLETE_ATTACK}|{verbs})[一-龥]{{2,6}}?'
    source = (rf'(?:《(?P<book>[一-龥]{{2,12}})(?:[·・](?P<chapter>{actor})(?:列传|传))?》'
              rf'(?:里|中)?[，,]?)?(?P<person>{actor})')
    formats = (
        rf'先(?P<first>{event})[，,]?还是(?:(?P<other>{actor})?先)?(?P<second>{event})',
        rf'(?P<first>{event})(?:和|与|跟)(?P<other>{actor})?(?P<second>{event})'
        rf'[，,]?(?:哪个|哪件事)(?:更早|在先|先发生)',
    )
    for form in formats:
        match = re.fullmatch(source + form, text)
        if not match:
            continue
        parts = match.groupdict()
        person = parts['person']
        other = parts['other'] or person
        original_person = question.strip()[slice(*match.span('person'))]
        original_other = question.strip()[slice(*match.span('other'))] if parts['other'] else original_person
        first, second = [re.sub(rf'^(?:{verbs})', lambda verb: _CONQUEST_ALIASES.get(verb[0], verb[0]), parts[key])
                         for key in ('first', 'second')]
        return dict(
            book=parts['book'], person=person, original_person=original_person,
            second_person=other, original_second_person=original_other,
            first=first, second=second, flight=False, before=None,
            annals_only=parts['chapter'] is None,
            mixed_biography=parts['chapter'] is not None and not parts['chapter'] == person == other,
            incomplete_attack=any(re.match(_INCOMPLETE_ATTACK, action) for action in (first, second)),
        )
    return None


def _conquest_pattern(target):
    place = re.sub('[寨砦]', '[寨砦]', re.escape(target))
    return re.compile(rf'(?:攻克|攻取|克复|收复|复取|克|拔|取|复){place}(?=[，。])')


def _conquest_in_biography(target):
    direct = _conquest_pattern(target).pattern
    same_city = (rf'(?:抵|至){target}，(?:败|破|击败)[^，。！？；\r\n]{{1,18}}，'
                 r'(?:遂)?(?:克|拔|取)其城(?=[，。])')
    return re.compile(rf'{direct}|{same_city}')


def _command_patterns(plan, defeated, opponent):
    actor = rf'(?:{plan["person"]}|{plan["person"][1:]})'
    victory = re.compile(
        rf'{defeated}平，{actor}(?:刻石纪功|献俘|勒石)还。'
    )
    commission = re.compile(
        rf'(?:^|(?<=[。！？\n]))\s*(?P<leader>[一-龥]{{2,4}})讨{opponent}，以{actor}为'
        rf'(?P<office>{_FIELD_COMMAND})。师次[一-龥]{{1,5}}[，。]'
    )
    return victory, commission


def _single_biography_titles(book, person):
    """Accept an exact personal TOC label, excluding shared chapter names."""
    return {title for label, titles in source_catalog.chapters(book).items()
            if re.fullmatch(r'(?:列传第[一二三四五六七八九十百〇\d]+)' + person, label)
            for title in titles}


def _biography_unit(plan, unit, sources):
    if simplified(unit['heading']) == plan['person']:
        return True
    if unit['heading'] or source_catalog.normalize(unit['title']) not in _single_biography_titles(
            unit['book_id'], plan['person']):
        return False
    _, blocks = sources.page(unit['page_id'])
    block = unit['ranges'][0][0]
    if any(item['kind'] == 'heading' for item in blocks[:block + 1]):
        return False
    first = next((item['text'] for item in blocks if item['kind'] == 'body' and item['text'].strip()), '')
    return bool(re.match(rf'\s*{plan["person"]}(?:，?字|，[^。]{{0,12}}人也)', simplified(first)))


def _campaign_hit(chunks, action, target):
    # Retain the full name alongside a possible abbreviation in the same block.
    anchors = {}
    matches = []
    for chunk, text in chunks:
        block = chunk['parts'][0]['block_index']
        full = text.find(target)
        for form in (target, target[1:]):
            if action in _VICTORY:
                pattern = rf'(?:击破|破|平|克|擒|俘|斩){form}|{form}[^。！？；]{{0,24}}?(?:出降|投降|日降|败走|败绩|伏诛)'
            else:
                pattern = rf'(?:讨|伐|击|攻|征){form}|与{form}战|{form}[^。！？；]{{0,42}}?(?:东讨|西讨|南讨|北讨|出征)'
            match = _conquest_pattern(form).search(text) if action in _CONQUEST else None
            match = match or re.search(pattern, text)
            if not match:
                continue
            if form == target or 0 <= full < match.start():
                matches.append((form != target, [chunk]))
            elif block in anchors and chunk['parts'][0]['start'] - anchors[block]['parts'][0]['end'] <= 600:
                matches.append((True, [chunk, anchors[block]]))
        if full >= 0:
            anchors[block] = chunk
    return min(matches, key=lambda row: row[0])[1] if matches else []


def campaign_candidates(conn, question, book):
    """Reserve both requested campaigns within one unambiguous biography heading."""
    plan = parse(question)
    if not plan or plan['annals_only'] or plan.get('mixed_biography') or plan.get('incomplete_attack'):
        return []
    events = [_CAMPAIGN.fullmatch(plan[key]) for key in ('first', 'second')]
    if not all(events) or events[0][2] == events[1][2]:
        return []
    books = [key for key in source_catalog.book_ids(plan['book']) if not book or key == book]
    if len(books) != 1:
        return []
    # Simplification can collapse distinct names. Preserve the spelling the
    # reader supplied in the title as well as both derived lookup forms.
    headings = (plan['original_person'], plan['person'], zh.to_traditional(plan['person']))
    rows = conn.execute(
        "SELECT payload FROM chunks WHERE book_id=? AND json_extract(payload,'$.heading') IN (?,?,?) "
        "AND json_extract(payload,'$.layer')='body' ORDER BY chunk_id LIMIT 201",
        (books[0], *headings)).fetchall()
    if not rows and all(event[1] in _CONQUEST for event in events):
        titles = _single_biography_titles(books[0], plan['person'])
        pages = source_catalog.page_ids(conn, books[0], titles)
        if len(pages) == 1:
            rows = conn.execute(
                "SELECT payload FROM chunks WHERE book_id=? AND page_id=? AND json_extract(payload,'$.heading')='' "
                "AND json_extract(payload,'$.layer')='body' ORDER BY chunk_id LIMIT 201", (books[0], pages[0])
            ).fetchall()
    chunks = [json.loads(row[0]) for row in rows]
    if len(chunks) > 200 or len({c['page_id'] for c in chunks}) != 1:
        return []
    prose = [(c, simplified(narrative(c['text_orig']))) for c in chunks if len(c['parts']) == 1]
    hits = [_campaign_hit(prose, *event.groups()) for event in events]
    if events[0][1] in _VICTORY and events[1][1] not in _VICTORY:
        for index, pattern in enumerate(_command_patterns(plan, events[0][2], events[1][2])):
            matches = [chunk for chunk, text in prose if pattern.search(text)]
            if matches:
                hits[index] = matches[:1]
    if not all(hits):
        return []
    selected = {}
    for group in hits:
        for chunk in group:
            selected[chunk['chunk_id']] = dict(chunk=chunk, named_chapter=plan['person'])
    return list(selected.values())


_ANNAL_YEAR = re.compile(
    r'^\s*(?P<era>[一-龥]{2,4}?)?(?P<year>元|[一二三四五六七八九]?十[一二三四五六七八九]?|'
    r'[一二三四五六七八九])年(?=[春夏秋冬]?(?:闰)?[正一二三四五六七八九十冬腊]+月)'
)
_MONTH_NUMBER = r'十[一二]?|[正一二三四五六七八九冬腊]'
_ANNAL_MONTH = re.compile(rf'[春夏秋冬]?(?:(?P<leap>闰)(?P<leap_month>{_MONTH_NUMBER})?|'
                          rf'(?P<month>{_MONTH_NUMBER}))月')
_INLINE_MONTH = re.compile(r'(?:^|[。；\r\n])\s*' + _ANNAL_MONTH.pattern)
_CYCLICAL_DAY = r'[甲乙丙丁戊己庚辛壬癸][子丑寅卯辰巳午未申酉戌亥]'
_DAY_INDEX = {('甲乙丙丁戊己庚辛壬癸'[i % 10] + '子丑寅卯辰巳午未申酉戌亥'[i % 12]): i
              for i in range(60)}
_YEAR_HEADING = re.compile(rf'{_ANNAL_YEAR.pattern.split("(?=")[0]}$')
_CHRONOLOGY_LABELS = ('平定事件的传记原文', '对手全名', '出兵事件的传记原文',
                      '平定事件的本纪纪年', '出兵事件的本纪纪年')


def _campaign_pair(plan, packet, sources):
    first, second = [_CAMPAIGN.fullmatch(plan[key]) for key in ('first', 'second')]
    if not first or not second:
        return
    if first[1] not in _VICTORY or second[1] in _VICTORY:
        return
    defeated, opponent = first[2], second[2]
    actor = plan['person'][-1]
    victory = re.compile(
        rf'(?:^|(?<=[。！，、\n]))(?:{plan["person"]}|{actor})[^。！？；]{{0,16}}?(?:破|克)[^。]{{0,45}}。'
        rf'(?:[^。]{{0,40}}。){{0,2}}(?P<leader>[一-龥]{{2,3}})军继进，(?:{defeated}|{defeated[1:]})'
        r'[^。！？；]{0,24}?(?:明日降|出降|投降)。'
    )
    expedition = re.compile(
        rf'{opponent}[^。！？；]{{0,10}}?反，诏(?P<leader>[一-龥]{{2,3}})为帅，'
        rf'召(?:{plan["person"]}|{actor})[^。！？；]{{1,12}}?，副(?P=leader)[东西南北]?讨'
    )
    identity = re.compile(rf'{defeated}[^。！？；]{{0,20}}?，诏(?:{plan["person"]}|{actor})')
    groups = {}
    for unit, prose in _body(plan, packet, sources):
        if simplified(unit['heading']) == plan['person']:
            key = tuple(unit[k] for k in IDENTITY) + (unit['ranges'][0][0],)
            groups.setdefault(key, []).append((unit, prose))
    pairs = {}
    for witnesses in groups.values():
        victories, identities, expeditions = [
            [_span(unit, match) | {'leader': match.groupdict().get('leader')}
             for unit, prose in witnesses for match in pattern.finditer(prose)]
            for pattern in (victory, identity, expedition)
        ]
        for won in victories:
            for named in identities:
                if not 0 < won['ranges'][0][1] - named['ranges'][0][1] <= 700:
                    continue
                for sent in expeditions:
                    if won['leader'] == sent['leader'] and sent['ranges'] != won['ranges']:
                        refs = (won, named, sent)
                        key = tuple((r['page_id'], *r['ranges'][0]) for r in refs)
                        pairs[key] = refs, defeated, opponent, won['leader']
    if len(pairs) == 1:
        return next(iter(pairs.values()))


def _annal_pages(book, sources):
    titles = {title for label, pages in source_catalog.chapters(book).items()
              if label.startswith('本纪') or label.endswith('本纪') for title in pages}
    return [row[0] for row in sources.library.execute(
        'SELECT page_id,title FROM chapters WHERE book_id=? ORDER BY sort_number,page_id', (book,))
        if source_catalog.normalize(row[1]) in titles]


def _annal_matches(page_id, pair, sources):
    _, defeated, opponent, leader = pair
    # Match the same commander, opponent, and stage of the engagement.
    patterns = (
        re.compile(rf'{_CYCLICAL_DAY}，[^。！？；]{{0,10}}?王{leader}(?:败|破|克){defeated}'
                   r'[^。！？；]{0,16}?(?:执之|降之|来降)。'),
        re.compile(rf'{opponent}反。{_CYCLICAL_DAY}，[^。！？；]{{0,12}}?王{leader}讨之。'),
    )
    yield from _dated_annal_matches(page_id, patterns, sources)


def _entry_day(prose, month_end, start):
    """Resolve a direct day tag or a single continuation of a dated entry."""
    opening = re.match(rf'({_CYCLICAL_DAY})朔(?=[，。])', prose[month_end:])
    if not opening:
        return None
    first = _DAY_INDEX.get(opening[1])
    if first is None:
        return None
    dates = list(re.finditer(rf'(?<=[。；])\s*({_CYCLICAL_DAY})，', prose[month_end:start + 3]))
    if not dates:
        return None
    ordinals = [_DAY_INDEX.get(date[1]) for date in dates]
    if any(day is None for day in ordinals):
        return None
    numbers = [(day - first) % 60 + 1 for day in ordinals]
    if numbers[-1] > 30 or any(b <= a for a, b in zip(numbers, numbers[1:])):
        return None
    last = dates[-1]
    tag = month_end + last.start(1)
    if tag != start:
        between = prose[month_end + last.end():start]
        if between.count('。') != 1 or not between.rstrip().endswith('。'):
            return None
        if re.search(r'先是|初[，。]|是月|明日|翌日|前日|越[一二三四五六七八九十]日', between):
            return None
    return numbers[-1], last[1], tag, month_end + opening.end()


def _month_number(text):
    if text in ('正', '冬', '腊'):
        return {'正': 1, '冬': 11, '腊': 12}[text]
    return era_number(text)


def _paragraph_month(paragraphs, index, year):
    paragraph = paragraphs[index]
    offset = year.end() if year else 0
    marker = _ANNAL_MONTH.match(paragraph[0], offset)
    if not marker:
        return None, None, ()
    name = marker['month'] or marker['leap_month']
    if name:
        return (_month_number(name), bool(marker['leap'])), marker, ()
    if year or not 0 < index < len(paragraphs) - 1:
        return None, marker, ()
    previous, following = paragraphs[index - 1], paragraphs[index + 1]
    left = _ANNAL_MONTH.match(previous[0])
    right = _ANNAL_MONTH.match(following[0])
    if not left or not right or not left['month'] or not right['month']:
        return None, marker, ()
    month = _month_number(left['month'])
    if _month_number(right['month']) != month + 1:
        return None, marker, ()
    # Carry both shorthand boundaries into the same citation as the event.
    day = re.match(_CYCLICAL_DAY, following[0][right.end():])
    right_end = right.end() + (day.end() if day else 0)
    return (month, True), marker, ((previous.start(), previous.start() + left.end()),
                                  (following.start(), following.start() + right_end))


def _dated_annal_matches(page_id, patterns, sources, *, include_month=False, include_day=False):
    page, blocks = sources.page(page_id)
    era = None
    number = 0
    heading = None
    for index, block in enumerate(blocks):
        if include_month and block['kind'] == 'heading':
            heading = _YEAR_HEADING.fullmatch(simplified(block['text']).strip())
            heading_block = index
        if block['kind'] != 'body':
            continue
        original = block['text']
        prose = simplified(narrative(original))
        if len(prose) != len(original):
            return
        paragraphs = list(re.finditer(r'\S[^\r\n]*(?:\r?\n(?!\r?\n)[^\r\n]+)*', prose))
        for para_index, paragraph in enumerate(paragraphs):
            text = paragraph[0]
            start = paragraph.start()
            year = _ANNAL_YEAR.match(text)
            if year:
                current = era_number(year['year'])
                marker = [index, start + year.start(), start + year.end()]
                if year['era']:
                    era, era_anchor = year['era'], marker
                elif heading and heading['era'] and era_number(heading['year']) == current:
                    era = heading['era']
                    head_text = blocks[heading_block]['text']
                    era_anchor = [heading_block, 0, len(head_text)]
                elif current != number + 1:
                    era = None
                number, year_anchor = current, marker
            if not era:
                continue
            month = None
            month_range = []
            boundaries = ()
            if include_month:
                month, marker, boundaries = _paragraph_month(paragraphs, para_index, year)
                if month:
                    month_range = [[index, start + marker.start(), start + marker.end()]]
            end = paragraphs[min(para_index + 1, len(paragraphs) - 1)].end()
            for event, pattern in enumerate(patterns):
                for match in pattern.finditer(prose, start, end):
                    if match.start() >= paragraph.end():
                        break
                    month_end = month_range[0][2] if month_range else None
                    has_month = (month_end is not None and month_end <= match.start()
                                 and not _INLINE_MONTH.search(prose, month_end, match.start()))
                    day = _entry_day(prose, month_end, match.start()) if include_day and has_month else None
                    begin = day[2] if day else match.start()
                    ranges = [era_anchor, year_anchor, [index, begin, match.end()]]
                    if has_month:
                        ranges.insert(2, [index, month_range[0][1], day[3] if day else month_end])
                        ranges.extend([index, lo, hi] for lo, hi in boundaries)
                    ranges = sorted({tuple(r) for r in ranges})
                    ref = {k: page[k] for k in (*IDENTITY, 'title', 'source_url')}
                    quotes = [blocks[b]['text'][lo:hi] for b, lo, hi in ranges]
                    ref.update(heading='本纪', ranges=[list(r) for r in ranges],
                               quote=''.join(quotes), display_quote='……'.join(quotes), side_evidence=True)
                    if day:
                        ref['entry_day'] = day[1]
                    stamp = (era, number, month if has_month else None) if include_month else (era, number)
                    if include_day:
                        stamp += (day[0] if day else None,)
                    yield event, stamp, sources.check(ref)


def _bound_witnesses(plan, packet, sources, opponent, enemy):
    """Read a campaign credited to the biography subject and a dated sortie."""
    victory = re.compile(rf'(?:^|(?<=[。\n]))\s*又?从(?:破|平){opponent}'
                         r'(?:、[一-龥]{2,6})?，累?(?:迁|授|拜)[^。！？；]{1,14}。')
    sortie = re.compile(
        rf'(?:^|(?<=[。\n]))\s*(?P<era>[一-龥]{{2,4}}?)(?P<year>元|[一二三四五六七八九十]{{1,3}})年，'
        rf'为[^。，]{{2,16}}总管，出[^。，]{{1,7}}，与{enemy}战，(?:走之|破之|败之)。'
    )
    for unit, text in _body(plan, packet, sources):
        if simplified(unit['heading']) != plan['person']:
            continue
        for won in victory.finditer(text):
            for fought in sortie.finditer(text):
                year = fought['year']
                if not re.fullmatch(r'元|[一二三四五六七八九]|[一二三四五六七八九]?十[一二三四五六七八九]?', year):
                    continue
                yield (_span(unit, won), _span(unit, fought)), (fought['era'], era_number(year))


def _campaign_upper_bound(plan, packet, sources):
    first, second = (_CAMPAIGN.fullmatch(plan[key]) for key in ('first', 'second'))
    if not first or not second or first[1] not in _VICTORY or second[1] in _VICTORY or first[2] == second[2]:
        return None
    opponent, enemy = first[2], second[2]
    witnesses = list(_bound_witnesses(plan, packet, sources, opponent, enemy))
    if len(witnesses) != 1:
        return None
    biography, (later_era, later_year) = witnesses[0]
    # A terminal event bounds the earlier victory. The succession account
    # explicitly links the old era to the new one, independently of page order.
    death = re.compile(rf'(?<=[，。]){opponent}伏诛。')
    succession = re.compile(
        rf'皇太子即皇帝位。\s*{later_era}(?:元|[一二三四五六七八九十]{{1,3}})年，太上皇[^。！？；]{{1,30}}。'
    )
    # Succession and the new era may straddle adjacent paragraphs.
    matches = [[], []]
    for page_id in _annal_pages(biography[0]['book_id'], sources):
        for event, date, ref in _dated_annal_matches(page_id, (death, succession), sources):
            matches[event].append(((page_id, *date), ref))
    if any(len(event) != 1 for event in matches):
        return None
    (last_possible, death_ref), (transition, transition_ref) = [event[0] for event in matches]
    if (last_possible[:2] != transition[:2] or last_possible[2] >= transition[2]
            or transition[1] == later_era):
        return None
    labels = ('随军击破对手', '后一次出兵纪年', '对手伏诛的纪年', '两年号之间的即位记载')
    statement = (f'{plan["original_person"]}随军击破{opponent}的战事不晚于'
                 f'{last_possible[1]}{last_possible[2]}年。本纪记{opponent}在该年伏诛。'
                 f'这次作战早于传中{later_era}{later_year}年与{enemy}交战的记载。')
    return dict(zip(labels, (*biography, death_ref, transition_ref))), (True, statement)


def campaign_chronology(plan, packet, sources):
    if (plan.get('mixed_biography') or plan.get('incomplete_attack')
            or getattr(sources, 'library', None) is None):
        return None
    if plan['annals_only'] or plan.get('second_person', plan['person']) != plan['person']:
        return _conquest_chronology(plan, packet, sources)
    pair = _campaign_pair(plan, packet, sources)
    if not pair:
        return (_conquest_chronology(plan, packet, sources)
                or _commission_chronology(plan, packet, sources)
                or _campaign_upper_bound(plan, packet, sources))
    biography = pair[0]
    matches = [[], []]
    for pid in _annal_pages(biography[0]['book_id'], sources):
        for event, date, ref in _annal_matches(pid, pair, sources):
            matches[event].append(((pid, *date), ref))
    if any(len(event) != 1 for event in matches):
        return None
    (first, first_ref), (second, second_ref) = [event[0] for event in matches]
    if first[:2] != second[:2] or first[2] == second[2]:
        return None
    before = first[2] < second[2]
    direction = '之前' if before else '之后'
    person = plan['original_person']
    statement = (f'本纪把两场战事分别系于{first[1]}{first[2]}年和{second[1]}{second[2]}年。'
                 f'{person}{plan["first"]}在{plan["second"]}{direction}。')
    return dict(zip(_CHRONOLOGY_LABELS, (*biography, first_ref, second_ref))), (before, statement)


def _conquest_chronology(plan, packet, sources):
    events = [_CAMPAIGN.fullmatch(plan[key]) for key in ('first', 'second')]
    if not all(event and event[1] in _CONQUEST for event in events):
        return None
    targets = [event[2] for event in events]
    if targets[0] == targets[1]:
        return None
    biography = []
    labels = []
    if plan['annals_only'] and not plan['book']:
        books = tuple(dict.fromkeys(unit['book_id'] for unit in packet['evidence']
                                    if unit.get('ranks') and not unit.get('side_evidence')))
    elif plan['annals_only']:
        books = source_catalog.book_ids(plan['book'])
        if len(books) != 1:
            return None
    else:
        prose = [(unit, text) for unit, text in _body(plan, packet, sources)
                 if _biography_unit(plan, unit, sources)]
        for target in targets:
            pattern = _conquest_in_biography(target)
            matches = {(unit['page_id'], *ref['ranges'][0]): ref
                       for unit, text in prose for match in pattern.finditer(text)
                       for ref in (_span(unit, match),)}
            if len(matches) != 1:
                return None
            biography.append(next(iter(matches.values())))
        if any(biography[0][key] != biography[1][key] for key in IDENTITY):
            return None
        books = (biography[0]['book_id'],)
        labels.extend(('第一处攻克原文', '第二处攻克原文'))
    day_dates = all(event[1] == '收复' for event in events)
    people = (plan['person'], plan.get('second_person', plan['person']))
    patterns = []
    for person, target in zip(people, targets):
        action = rf'{person}{_conquest_pattern(target).pattern}[^。！？；\r\n]{{0,64}}。'
        variants = [rf'{_CYCLICAL_DAY}，{action}']
        if day_dates:
            variants.extend((
                rf'(?<=。){action}',
                rf'{_CYCLICAL_DAY}，[一-龥]{{2,5}}弃{target}(?:而?去|走|遁)，{person}复取之。',
            ))
        patterns.append(re.compile('|'.join(variants)))
    matches = [result for book in books
               if (result := _ordered_conquests(book, patterns, sources, day_dates)) is not None]
    if len({result[0] for result in matches}) != 1:
        return None
    before, same_year, same_month, (first, first_ref), (second, second_ref) = matches[0]
    direction = '之前' if before else '之后'
    person = plan['original_person']
    first_date, second_date = (
        f'{date[1]}{date[2]}年' + (
            f'{"闰" if date[3][1] else ""}{date[3][0]}月' if same_year else '')
        + (f'{ref["entry_day"]}条' if same_month else '')
        for date, ref in ((first, first_ref), (second, second_ref))
    )
    if people[0] != people[1]:
        earlier, later = (
            (date, plan[name], plan[event]) for date, name, event in (
                (first_date, 'original_person', 'first'),
                (second_date, 'original_second_person', 'second'),
            )
        )
        if not before:
            earlier, later = later, earlier
        statement = f'本纪先记{earlier[0]}{earlier[1]}{earlier[2]}，后记{later[0]}{later[1]}{later[2]}。'
    elif same_month:
        statement = (f'本纪在{first_date}记{person}收复{targets[0]}，'
                     f'在{second_date}记收复{targets[1]}。'
                     f'收复{targets[0]}在收复{targets[1]}{direction}。')
    elif plan['before'] is None:
        earlier, later = ((first_date, plan['first']), (second_date, plan['second']))
        if not before:
            earlier, later = later, earlier
        statement = f'本纪记{person}先于{earlier[0]}{earlier[1]}，后于{later[0]}{later[1]}。'
    else:
        statement = (f'本纪记{person}于{first_date}{plan["first"]}，'
                     f'{second_date}{plan["second"]}。'
                     f'{plan["first"]}在{plan["second"]}{direction}。')
    if not plan['book']:
        title = first_ref['title'].split('/', 1)[0]
        statement = f'据《{title}》{statement}'
    labels.extend(('第一处攻克纪年', '第二处攻克纪年'))
    return dict(zip(labels, (*biography, first_ref, second_ref))), (before, statement)


def _ordered_conquests(book, patterns, sources, day_dates):
    dates = [[], []]
    for page_id in _annal_pages(book, sources):
        for event, stamp, ref in _dated_annal_matches(
                page_id, patterns, sources, include_month=True, include_day=day_dates):
            dates[event].append(((page_id, *stamp), ref))
    if any(len(found) != 1 for found in dates):
        return None
    (first, first_ref), (second, second_ref) = [found[0] for found in dates]
    if first[:2] != second[:2]:
        return None
    same_year = first[2] == second[2]
    if same_year and (first[3] is None or second[3] is None):
        return None
    same_month = same_year and first[3] == second[3]
    if same_month:
        if not day_dates or first[4] is None or second[4] is None or first[4] == second[4]:
            return None
        before = first[4] < second[4]
    else:
        before = first[3] < second[3] if same_year else first[2] < second[2]
    return before, same_year, same_month, (first, first_ref), (second, second_ref)


def _commission_chronology(plan, packet, sources):
    first, second = (_CAMPAIGN.fullmatch(plan[key]) for key in ('first', 'second'))
    if not first or not second or first[1] not in _VICTORY or second[1] in _VICTORY or first[2] == second[2]:
        return None
    defeated, opponent = first[2], second[2]
    victory, commission = _command_patterns(plan, defeated, opponent)
    prose = [(unit, text) for unit, text in _body(plan, packet, sources)
             if simplified(unit['heading']) == plan['person']]
    episodes = [{(unit['page_id'], *ref['ranges'][0]): (ref, match)
                 for unit, text in prose for match in pattern.finditer(text)
                 for ref in (_span(unit, match),)}
                for pattern in (victory, commission)]
    if any(len(found) != 1 for found in episodes):
        return None
    (won, _), (appointed, match) = [next(iter(found.values())) for found in episodes]
    if any(won[key] != appointed[key] for key in IDENTITY):
        return None
    person = plan['person']
    office = match['office']
    leader = match['leader']
    patterns = (
        re.compile(rf'{_CYCLICAL_DAY}，{person}(?:克|平){defeated}。'),
        re.compile(rf'{leader}为{_FIELD_COMMAND}，{person}为{office}，'
                   rf'(?:[一-龥]{{2,18}}为{_FIELD_COMMAND}，){{0,6}}以伐{opponent}。'),
        re.compile(rf'{_CYCLICAL_DAY}，{leader}及{opponent}战，败之。'),
    )
    dates = [[], [], []]
    for page_id in _annal_pages(won['book_id'], sources):
        for event, stamp, ref in _dated_annal_matches(page_id, patterns, sources):
            dates[event].append(((page_id, *stamp), ref))
    if any(len(found) != 1 for found in dates):
        return None
    (won_date, won_ref), (appointed_date, appointed_ref), (battle_date, battle_ref) = [
        found[0] for found in dates
    ]
    if won_date[:2] != appointed_date[:2] or battle_date[:2] != appointed_date[:2]:
        return None
    if not appointed_date[2] <= battle_date[2] <= appointed_date[2] + 1:
        return None
    if appointed_date[2] <= won_date[2] <= battle_date[2]:
        return None
    before = won_date[2] < appointed_date[2]
    direction = '之前' if before else '之后'
    statement = (f'{plan["original_person"]}在{appointed_date[1]}{appointed_date[2]}年'
                 f'获任{office}，参与讨伐{opponent}。'
                 f'本纪记{leader}于{battle_date[1]}{battle_date[2]}年击败{opponent}。'
                 f'{won_date[1]}{won_date[2]}年攻克{defeated}。'
                 f'攻克{defeated}在这次讨伐{opponent}{direction}。')
    labels = ('平定事件的传记原文', '出兵任命的传记原文', '攻克纪年', '出兵任命纪年', '同次作战纪年')
    return dict(zip(labels, (won, appointed, won_ref, appointed_ref, battle_ref))), (before, statement)
