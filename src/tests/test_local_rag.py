import json
import sqlite3
import sys
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from search import evidence_pipeline as E, local_rag


class Sources:
    """Minimal source witness with real slice verification."""

    def __init__(self, blocks, **page):
        self.blocks = blocks
        self.meta = dict(page_id=1, book_id='a', revision_id=1, source_sha256='source',
                         title='甲史/卷1', source_url='https://example.invalid', **page)

    def page(self, page_id):
        return dict(self.meta, page_id=page_id), self.blocks

    def check(self, ref):
        block, lo, hi = ref['ranges'][0]
        if self.blocks[block]['text'][lo:hi] != ref['quote']:
            raise ValueError('citation differs from source')
        return ref


class Lenient:
    def check(self, ref):
        return ref


def chunk(text, *, chunk_id=1, page_id=1, book_id='a', title='甲史/卷1',
          block=0, start=0, end=None, heading='甲'):
    return dict(chunk_id=chunk_id, page_id=page_id, book_id=book_id, book_title='甲史',
                revision_id=1, source_sha256='source', title=title,
                source_url='https://example.invalid', heading=heading, layer='body',
                text_orig=text, parts=[dict(block_index=block, start=start,
                                            end=len(text) if end is None else end)])


class LocalRag(unittest.TestCase):
    def test_direct_order_requires_a_named_book_and_complete_annal_citations(self):
        from search import temporal_order

        question = '《明史》里，赵甲先攻克东城还是先攻克西城？'
        source = Sources([dict(kind='body', text='克東城。克西城。')])
        with patch.object(temporal_order, 'campaign_chronology') as chronology:
            self.assertIsNone(local_rag.direct_order('赵甲先攻克东城还是先攻克西城？', source))
            self.assertIsNone(local_rag.direct_order('《明史·赵甲传》里，赵甲先攻克东城还是先攻克西城？', source))
            chronology.assert_not_called()
            chronology.return_value = None
            self.assertIsNone(local_rag.direct_order(question, source))

            first = dict(source.meta, heading='', ranges=[[0, 0, 4]], quote='克東城。', side_evidence=True)
            second = dict(source.meta, heading='', ranges=[[0, 4, 8]], quote='克西城。', side_evidence=True)
            refs = dict(first=first, second=second)
            chronology.return_value = refs, (True, '先克东城，后克西城。')
            packet, answer = local_rag.direct_order(question, source)
            self.assertEqual(answer['status'], 'answer')
            self.assertEqual(answer['claims'][0]['evidence_ids'], ['E1', 'E2'])
            self.assertEqual(packet['hit_ids'], [])

            chronology.return_value = {**refs, 'second': dict(second, side_evidence=False)}, (True, '同一顺序。')
            self.assertIsNone(local_rag.direct_order(question, source))

    def test_colloquial_conquest_keeps_place_and_event_stage(self):
        from search import temporal_order

        plan = temporal_order.parse('曹彬先拿下昇州，还是先打下昇州城南水寨？')
        self.assertEqual((plan['first'], plan['second']), ('攻克昇州', '攻克昇州城南水寨'))
        self.assertFalse(plan['incomplete_attack'])
        self.assertIsNone(temporal_order._conquest_pattern('昇州').search('拔昇州城南水砦。'))
        self.assertIsNotNone(temporal_order._conquest_pattern('昇州城南水寨').search('拔昇州城南水砦。'))
        raw = dict(status='answer', claims=[dict(text='已攻克。', evidence_ids=['E1'])])
        for action in ('打算攻打', '围攻'):
            q = f'曹彬先{action}昇州，还是先打下昇州城南水寨？'
            with self.subTest(action=action):
                self.assertTrue(temporal_order.parse(q)['incomplete_attack'])
                packet = dict(evidence=[dict(id='E1', quote='曹彬克昇州。')])
                result = local_rag.resolve_answer(raw, q, packet, Lenient())
                self.assertEqual(result['status'], 'insufficient')

    def test_chronology_infers_scope_only_from_ranked_sources_with_consistent_order(self):
        from search import temporal_order

        plan = temporal_order.parse('赵甲攻克东城和赵乙攻克西城，哪件事在先？')
        source = Sources([])
        source.library = object()
        packet = dict(evidence=[
            dict(book_id='a', ranks=[1]),
            dict(book_id='b', ranks=[2]),
            dict(book_id='extra', ranks=[], side_evidence=True),
        ])
        first = ((1, '永安', 1, None), {'title': '甲史/卷1'})
        second = ((1, '永安', 2, None), {'title': '甲史/卷1'})
        agrees = (True, False, False, first, second)
        conflicts = (False, False, False, second, first)
        with patch.object(temporal_order, '_ordered_conquests', side_effect=[agrees, conflicts]) as review:
            self.assertIsNone(temporal_order.campaign_chronology(plan, packet, source))
            self.assertEqual([call.args[0] for call in review.call_args_list], ['a', 'b'])
        with patch.object(temporal_order, '_ordered_conquests', side_effect=[agrees, None]):
            _, (before, statement) = temporal_order.campaign_chronology(plan, packet, source)
            self.assertTrue(before)
            self.assertIn('据《甲史》', statement)

    def test_chronology_questions_keep_each_actions_subject(self):
        from search import temporal_order

        for question in (
            '《明史》里，赵甲先攻克东城，还是赵乙先攻克西城？',
            '《明史》里，赵甲攻克东城和赵乙攻克西城，哪件事在先？',
        ):
            with self.subTest(question=question):
                plan = temporal_order.parse(question)
                self.assertEqual((plan['person'], plan['first']), ('赵甲', '攻克东城'))
                self.assertEqual((plan['second_person'], plan['second']), ('赵乙', '攻克西城'))
                self.assertTrue(plan['annals_only'])
                self.assertFalse(plan['mixed_biography'])
        shared = temporal_order.parse('《明史》里，赵甲先攻克东城还是先攻克西城？')
        self.assertEqual(shared['second_person'], '赵甲')
        scoped = temporal_order.parse('《明史·赵甲传》里，赵甲先攻克东城还是赵乙先攻克西城？')
        self.assertTrue(scoped['mixed_biography'])

    def test_leap_month_is_distinct_and_shorthand_requires_adjacent_months(self):
        import re
        from search.temporal_order import _paragraph_month

        def paragraphs(text):
            return list(re.finditer(r'[^\n]+', text))

        named = paragraphs('七月庚戌，赦。\n闰七月甲子，出兵。\n八月乙丑，归。')
        regular = _paragraph_month(named, 0, None)[0]
        leap = _paragraph_month(named, 1, None)[0]
        following = _paragraph_month(named, 2, None)[0]
        self.assertLess(regular, leap)
        self.assertLess(leap, following)
        for text, expected in (
            ('七月庚戌，赦。\n闰月甲子，出兵。\n八月乙丑，归。', (7, True)),
            ('七月庚戌，赦。\n闰月甲子，出兵。\n九月乙丑，归。', None),
            ('七月庚戌，赦。\n闰月甲子，出兵。', None),
        ):
            with self.subTest(text=text):
                self.assertEqual(_paragraph_month(paragraphs(text), 1, None)[0], expected)

    def test_victory_bound_requires_a_dated_death_and_linked_succession(self):
        from search import temporal_order

        question = '《史记·赵甲列传》里，赵甲平定陈乙，是在讨伐丁国之后吗？'
        biography = '又從破陳乙，累遷左將軍。\n\n建安三年，為通漠道行軍總管，出雲中，與丁國戰，走之。'
        source = Sources([dict(kind='body', text=biography)])
        source.library = object()
        source.meta['book_id'] = 'KR2a0001'
        packet = local_rag.evidence_packet(dict(query='', hits=[dict(
            chunk=chunk(biography, book_id='KR2a0001', heading='趙甲'))]), source)
        plan = temporal_order.parse(question)
        original_page = source.page
        cases = (
            (True, '乙巳，陳乙伏誅。', '建安', True),
            (True, '乙巳，詔誅陳乙。', '建安', False),
            (True, '乙巳，陳乙伏誅。', '太康', False),
            (False, '乙巳，陳乙伏誅。', '建安', False),
        )
        for has_era, fight, next_era, expected in cases:
            anchor = '永安元年正月，赦。\n\n' if has_era else ''
            annal = anchor + f'二年正月，{fight}\n\n三年正月，皇太子即皇帝位。\n\n{next_era}元年，太上皇徙居。'

            def page(page_id):
                if page_id == 1:
                    return original_page(page_id)
                return dict(source.meta, page_id=2), [dict(kind='body', text=annal)]

            def check(ref):
                _, blocks = page(ref['page_id'])
                self.assertEqual(ref['quote'], ''.join(blocks[b]['text'][lo:hi] for b, lo, hi in ref['ranges']))
                return ref

            with (patch.object(source, 'page', side_effect=page),
                  patch.object(source, 'check', side_effect=check),
                  patch.object(temporal_order, '_annal_pages', return_value=[2])):
                result = temporal_order.campaign_chronology(plan, packet, source)
                self.assertEqual(result is not None, expected)

    def test_annal_years_follow_the_same_campaign_and_stage(self):
        from search.temporal_order import _annal_matches

        blocks = [
            dict(kind='body', text='武德三年正月甲子，即位。\n\n四年正月乙丑，赦。\n\n'
                 '二月甲辰，赵郡王孝恭败萧铣于荆州，执之。'),
            dict(kind='annotation', text='六年正月，传称武德。'),
            dict(kind='body', text='三月甲子，辅公祏反。乙丑，赵郡王孝恭败之。\n\n'
                 '六年正月乙丑，赦。\n\n三月甲子，辅公祏反。乙丑，赵郡王孝恭讨之。'),
        ]
        pair = (), '萧铣', '辅公祏', '孝恭'
        source = Sources(blocks)
        checked = []
        with patch.object(source, 'check', side_effect=lambda ref: checked.append(ref) or ref):
            hits = list(_annal_matches(1, pair, source))
        self.assertEqual([(event, date) for event, date, _ in hits], [(0, ('武德', 4))])
        ref, = checked
        self.assertIn('武德三年……四年', ref['display_quote'])
        self.assertEqual(ref['quote'], ''.join(blocks[b]['text'][lo:hi] for b, lo, hi in ref['ranges']))

    def test_campaign_pair_requires_one_biography_and_a_local_name_anchor(self):
        question = '《新唐书·李勣传》里，李勣平定赵甲，是在出兵讨伐乙国之后吗？'
        db = sqlite3.connect(':memory:')
        self.addCleanup(db.close)
        db.execute('CREATE TABLE chunks(chunk_id INTEGER, book_id TEXT, payload TEXT)')

        def add(cid, text, **kwargs):
            item = chunk(text, chunk_id=cid, book_id='KR2a0027', heading='李勣', **kwargs)
            db.execute('INSERT INTO chunks VALUES(?,?,?)', (cid, item['book_id'], json.dumps(item)))

        def ids(book=None):
            hits = E.named_chapter_candidates(db, question, {}, book, ())
            return {hit['chunk']['chunk_id'] for hit in hits}

        add(2, '甲大懼，明日降。', start=20, end=28)
        add(3, '與乙國戰。', start=40, end=45)
        self.assertEqual(ids(), set())
        add(1, '趙甲據城。')
        self.assertEqual(ids(), {1, 2, 3})
        self.assertEqual(ids('KR2a0001'), set())
        add(4, '趙甲據城。', page_id=2)
        self.assertEqual(ids(), set())

    def test_event_years_override_the_draft_only_with_comparable_dates(self):
        question = '《史记·赵甲列传》里，赵甲入秦，是在出使齐国之后吗？'
        raw = dict(status='answer', claims=[dict(text='入秦在后。', evidence_ids=['E1'])])
        for text, status in (
            ('永安三年，赵甲出使齐国。永安元年，赵甲入秦。', 'correction'),
            ('永安元年，赵甲出使齐国。永安三年，赵甲入秦。', 'answer'),
            ('永安元年，赵甲出使齐国。建元三年，赵甲入秦。', 'insufficient'),
            ('永安元年，赵甲出使齐国。永安元年，赵甲入秦。', 'insufficient'),
            ('永安元年，赵甲出使齐国。永安三年，赵乙入秦。', 'insufficient'),
            ('永安元年，赵甲出使齐国。某曰：「永安三年，赵甲入秦。」', 'insufficient'),
            ('永安元年，赵甲出使齐国。永安三年，赵甲入秦。永安五年，赵甲入秦。', 'insufficient'),
        ):
            with self.subTest(text=text):
                source = Sources([dict(kind='body', text=text)])
                source.meta['book_id'] = 'KR2a0001'
                item = chunk(text, book_id='KR2a0001', heading='赵甲')
                packet = local_rag.evidence_packet(dict(query=question, hits=[dict(chunk=item)]), source)
                answer = local_rag.resolve_answer(raw, question, packet, source)
                self.assertEqual(answer['status'], status)
                self.assertEqual(bool(answer['claims']), status != 'insufficient')
                if answer['claims']:
                    self.assertEqual(len(answer['verified_support']), 2)

    def test_long_unbalanced_quote_keeps_a_bounded_excerpt(self):
        text = '甲' * 300 + '「' + '乙' * 3000 + '。' + '丙' * 300
        focus = '乙' * 80
        start = text.index(focus, 1000)
        item = chunk(focus, start=start, end=start + len(focus))
        packet = local_rag.evidence_packet(dict(query='某问题', hits=[dict(chunk=item)]),
                                           Sources([dict(kind='body', text=text)]))
        self.assertEqual(len(packet['evidence']), 1)
        evidence = packet['evidence'][0]
        self.assertTrue(evidence.get('excerpt'))
        self.assertLessEqual(len(evidence['quote']), local_rag.MAX_EXCERPT_CHARS)
        self.assertIn(focus, evidence['quote'])
        self.assertTrue(evidence['truncated_before'])
        self.assertTrue(evidence['truncated_after'])

    def test_quantity_guard_rejects_an_unstated_count(self):
        quote = '廣出獵，見草中石，以爲虎而射之，中石沒鏃，視之石也。因復更射之，終不能復入石矣。'
        packet = dict(evidence=[dict(id='E1', quote=quote, ranges=[[0, 0, len(quote)]],
                                     page_id=1, book_id='a', revision_id=1,
                                     source_sha256='source', title='甲史/卷1',
                                     source_url='', heading='甲', layer='body')])
        source = Sources([dict(kind='body', text=quote)])
        raw = dict(status='answer', claims=[dict(text='李广一共用了两支箭。', evidence_ids=['E1'])])
        answer = local_rag.validate_answer(raw, packet, source)
        self.assertEqual(answer['status'], 'insufficient')
        self.assertEqual(answer['claims'], [])
        self.assertEqual(answer['rejected_claims'][0]['unsupported_quantities'], ['两支'])

        raw = dict(status='answer', claims=[dict(text='李广把草中石当成老虎射击。', evidence_ids=['E1'])])
        self.assertEqual(local_rag.validate_answer(raw, packet, source)['status'], 'answer')

    def test_quantity_guard_accepts_an_exact_original_count(self):
        quote = '夜擊阬秦軍二十餘萬人。'
        packet = dict(evidence=[dict(id='E1', quote=quote, ranges=[[0, 0, len(quote)]],
                                     page_id=1, book_id='a', revision_id=1,
                                     source_sha256='source', title='甲史/卷1',
                                     source_url='', heading='甲', layer='body')])
        source = Sources([dict(kind='body', text=quote)])
        raw = dict(status='answer', claims=[dict(text='坑杀秦军二十余万人。', evidence_ids=['E1'])])
        self.assertEqual(local_rag.validate_answer(raw, packet, source)['status'], 'answer')

    def test_quoted_page_uses_the_upstream_book_title(self):
        question = '《汉书》里“人固有一死，或重于泰山，或轻于鸿毛”是谁说的？'
        hit = dict(chunk=dict(book_id='KR2a0007', page_id=19688, book_title='前漢書',
                              text_orig='人固有一死，或重于泰山，或轻于鸿毛'))
        with patch('search.source_catalog.book_ids',
                   side_effect=lambda name: ('KR2a0007',) if name == '汉书' else ()):
            self.assertEqual(local_rag._quoted_page(question, [hit]), ('KR2a0007', 19688))

    def test_quoted_page_accepts_a_variant_quotation(self):
        question = '《汉书》里“人固有一死，或重于泰山，或轻于鸿毛”是谁说的？'
        hit = dict(chunk=dict(book_id='KR2a0007', page_id=19688, book_title='前漢書',
                              text_orig='人固有一死，死有重於泰山，或輕於鴻毛。'))
        with patch('search.source_catalog.book_ids',
                   side_effect=lambda name: ('KR2a0007',) if name == '汉书' else ()):
            self.assertEqual(local_rag._quoted_page(question, [hit]), ('KR2a0007', 19688))

    def test_person_support_adds_a_missing_actor(self):
        quote = '趙高乃與公子胡亥、丞相斯陰謀立子胡亥為太子。'
        packet = dict(evidence=[dict(id='E1', quote=quote, ranges=[[0, 0, len(quote)]],
                                     page_id=1, book_id='a', revision_id=1,
                                     source_sha256='source', title='甲史/卷1',
                                     source_url='', heading='趙高', layer='body')])
        raw = dict(status='answer', claims=[dict(text='两篇记载一致。', evidence_ids=['E1'])],
                   persons=[dict(name='赵高', role='主持'), dict(name='胡亥', role='参与')])
        answer = local_rag.validate_answer(
            raw, packet, Lenient(), '两篇对由谁主持立胡亥的记载是否一致？')
        self.assertEqual(answer['status'], 'answer')
        self.assertEqual(len(answer['claims']), 2)
        self.assertIn('赵高', answer['claims'][1]['text'])
        self.assertEqual(answer['claims'][1]['derived_from'], 'persons')
        self.assertEqual([person['name'] for person in answer['person_support']],
                         ['赵高', '胡亥'])

    def test_person_support_drops_a_name_not_in_the_evidence(self):
        quote = '趙高乃與公子胡亥、丞相斯陰謀立子胡亥為太子。'
        packet = dict(evidence=[dict(id='E1', quote=quote, ranges=[[0, 0, len(quote)]],
                                     page_id=1, book_id='a', revision_id=1,
                                     source_sha256='source', title='甲史/卷1',
                                     source_url='', heading='趙高', layer='body')])
        raw = dict(status='answer', claims=[dict(text='两篇记载一致。', evidence_ids=['E1'])],
                   persons=[dict(name='王五', role='主持')])
        answer = local_rag.validate_answer(
            raw, packet, Lenient(), '两篇对由谁主持立胡亥的记载是否一致？')
        self.assertNotIn('person_support', answer)
        self.assertEqual(len(answer['claims']), 1)

    def test_book_scope_requires_each_cited_work(self):
        packet = dict(evidence=[dict(id='E1', book_id='a', quote='甲一人'),
                                dict(id='E2', book_id='b', quote='乙二人')])
        books = {'甲史': ('a',), '甲书': ('a',), '乙史': ('b',)}
        question = '《甲史》和《乙史》怎么记载？'

        def judge(text, ids, q=question):
            raw = dict(status='answer', claims=[dict(text=text, evidence_ids=ids)])
            return local_rag.validate_answer(raw, packet, Lenient(), q)

        with patch('search.source_catalog.book_ids', side_effect=lambda n: books.get(n, ())):
            for text in ('两书均未记日期。', '《甲史》和《乙史》均未记日期。'):
                rejected = judge(text, ['E1'])
                self.assertEqual(rejected['status'], 'insufficient')
                self.assertEqual(rejected['rejected_claims'][0]['missing_books'], ['乙史'])
            self.assertEqual(judge('两书各有记载。', ['E1', 'E2'])['status'], 'answer')
            partial = judge('《甲书》记甲一人。', ['E1', 'E2'])
            self.assertEqual(partial['status'], 'partial')
            self.assertEqual(partial['claims'][0]['evidence_ids'], ['E1'])
            self.assertIn('乙史', partial['missing_support'][0])
            single = judge('记甲一人。', ['E1', 'E2'], '只看《甲史》')
            self.assertEqual(single['status'], 'answer')
            self.assertEqual(single['excluded_citations'][0]['evidence_ids'], ['E2'])
            wrong = judge('记甲二人。', ['E1', 'E2'], '只看《甲史》')
            self.assertEqual(wrong['rejected_claims'][0]['unsupported_quantities'], ['二人'])
            self.assertEqual(judge('《乙史》记乙二人。', ['E2'], '只看《甲史》')['status'],
                             'insufficient')

    def test_multi_chapter_claim_must_cite_both_chapters(self):
        packet = dict(evidence=[
            dict(id='E1', book_id='a', title='甲史/卷1', quote='甲', ranges=[[0, 0, 1]],
                 page_id=1, revision_id=1, source_sha256='source', source_url='', heading='甲', layer='body'),
            dict(id='E2', book_id='a', title='甲史/卷2', quote='乙', ranges=[[0, 0, 1]],
                 page_id=2, revision_id=1, source_sha256='source', source_url='', heading='乙', layer='body'),
        ])
        question = '《甲史》的《甲本纪》和《乙列传》都写到这件事。两篇是否一致？'
        scopes = {'甲本纪': frozenset({'甲史卷1'}), '乙列传': frozenset({'甲史卷2'})}
        patches = (
            patch('search.source_catalog.mentions', return_value=(['甲史'], ['甲本纪', '乙列传'])),
            patch('search.source_catalog.book_ids', return_value=('a',)),
            patch('search.source_catalog.chapter_targets',
                  side_effect=lambda book_id, label: scopes[label]),
        )
        with patches[0], patches[1], patches[2]:
            one = dict(status='answer', claims=[dict(text='两篇都记载同一件事。', evidence_ids=['E1'])])
            answer = local_rag.resolve_answer(one, question, packet, Lenient())
            self.assertEqual(answer['status'], 'insufficient')
            self.assertIn('乙列传', answer['rejected_claims'][0]['missing_chapters'])

            both = dict(status='answer', claims=[dict(text='两篇都记载同一件事。', evidence_ids=['E1', 'E2'])])
            answer = local_rag.resolve_answer(both, question, packet, Lenient())
            self.assertEqual(answer['status'], 'answer')
            self.assertEqual(answer['claims'][0]['evidence_ids'], ['E1', 'E2'])

    def test_quoted_context_finds_the_speaker_introduction(self):
        db = sqlite3.connect(':memory:')
        self.addCleanup(db.close)
        db.execute('CREATE TABLE chunks(chunk_id INTEGER PRIMARY KEY, book_id TEXT, '
                   'page_id INTEGER, payload TEXT)')
        quote = '人固有一死，死有重於泰山，或輕於鴻毛。'
        intro = ('而十篇缺，有錄無書。\n\n遷既被刑之後，為中書令，尊寵任職。'
                 '故人益州刺史任安予遷書，責以古賢臣之義。遷報之曰：\n\n少卿足下：')
        rows = [(9, intro), (10, '固主上所戲弄，' + quote),
                (11, '責以古賢臣之義。遷報之曰：\n\n少卿足下：')]
        chunks = {}
        for cid, text in rows:
            payload = chunk(text, chunk_id=cid, page_id=5, book_id='a',
                            title='甲史/卷1', heading='談子 司馬遷')
            chunks[cid] = payload
            db.execute('INSERT INTO chunks VALUES(?,?,?,?)',
                       (cid, 'a', 5, json.dumps(payload, ensure_ascii=False)))
        question = '《汉书》里“人固有一死，或重于泰山，或轻于鸿毛”是谁说的？'
        with patch('search.source_catalog.book_ids',
                   side_effect=lambda name: ('a',) if name == '汉书' else ()):
            selected = E.quoted_context_candidates(
                db, question, (('pool', [dict(chunk=chunks[10])]),))
        self.assertEqual([hit['chunk']['chunk_id'] for hit in selected], [9])

    def test_named_chapter_channel_uses_pooled_and_fallback_chunks(self):
        db = sqlite3.connect(':memory:')
        self.addCleanup(db.close)
        db.execute('CREATE TABLE chunks(chunk_id INTEGER PRIMARY KEY, book_id TEXT, '
                   'page_id INTEGER, payload TEXT)')
        rows = [(1, 'a', 10, '甲史/卷1', '沙丘之谋出于此。'),
                (2, 'a', 11, '甲史/卷2', '沙丘之谋又见于此。'),
                (3, 'a', 12, '甲史/卷3', '无关文字。')]
        chunks = {}
        for cid, book_id, page_id, title, text in rows:
            payload = chunk(text, chunk_id=cid, page_id=page_id, book_id=book_id, title=title)
            chunks[cid] = payload
            db.execute('INSERT INTO chunks VALUES(?,?,?,?)',
                       (cid, book_id, page_id, json.dumps(payload, ensure_ascii=False)))
        scopes = {'甲本纪': frozenset({'甲史卷1'}), '乙列传': frozenset({'甲史卷2'})}
        with patch('search.source_catalog.mentions', return_value=(['甲史'], ['甲本纪', '乙列传'])), \
             patch('search.source_catalog.book_ids', return_value=('a',)), \
             patch('search.source_catalog.chapter_targets', side_effect=lambda book_id, label: scopes[label]):
            plan = dict(clues=[dict(text='沙丘之谋', forms=[])])
            selected = E.named_chapter_candidates(
                db, '《甲史》的《甲本纪》和《乙列传》', plan, None,
                (('pool', [dict(chunk=chunks[3]), dict(chunk=chunks[1])]),))
        self.assertEqual([(h['named_chapter'], h['chunk']['chunk_id']) for h in selected],
                         [('甲本纪', 1), ('乙列传', 2)])


if __name__ == '__main__':
    unittest.main(verbosity=2)
