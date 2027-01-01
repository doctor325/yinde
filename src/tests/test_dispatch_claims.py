import unittest

from scripts.review_dispatch_pair import check_claim


class DispatchClaimTest(unittest.TestCase):
    def test_change_one_detail(self):
        plan = ('recipient', ('臧洪', '吕布'))
        refs = [dict(quote='先是洪遣司馬二人出，求救於呂布。')]
        for text, outcome in [
            ('臧洪派司马二人向吕布求救。', 'literal_match'),
            ('臧洪派司马五人向吕布求救。', 'count_unconfirmed'),
            ('臧洪派士卒二人向吕布求救。', 'envoy_unconfirmed'),
            ('吕布派司马二人向臧洪求救。', 'role_mismatch'),
            ('臧洪派司马二人向袁绍求救。', 'role_mismatch'),
            ('臧洪派司马二人向吕布求救，获援。', 'unsupported_form'),
            ('臧洪派司马二人向吕布投降。', 'unsupported_form'),
        ]:
            with self.subTest(text=text):
                self.assertEqual(check_claim(text, plan, refs), outcome)

    def test_abbreviated_name(self):
        plan = ('recipient', ('郭默', '刘琨'))
        refs = [dict(quote='默遣弟芝求救于劉琨。')]
        self.assertEqual(check_claim('郭默派弟芝向刘琨求救', plan, refs), 'literal_match')
        self.assertEqual(check_claim('郭默派弟郭芝向刘琨求救', plan, refs), 'envoy_unconfirmed')
        self.assertEqual(check_claim('郭默派弟芝向刘琨求救', plan, []), 'missing_event')


class DispatchDiagnosisTest(unittest.TestCase):
    def test_quantities(self):
        from scripts.dispatch_diagnosis import explain
        plan = ('recipient', ('臧洪', '吕布'))
        refs = [dict(quote='先是洪遣司馬二人出，求救於呂布。')]
        for number, result in [('2', 'equivalent'), ('两', 'equivalent'), ('五', 'count_conflict')]:
            text = f'臧洪派司马{number}人向吕布求救'
            self.assertEqual(explain(plan, text, refs, [], set(), check_claim(text, plan, refs))['result'], result)

    def test_distinguish_quotation(self):
        from scripts.dispatch_diagnosis import action_conflict
        citation = dict(id='E1', heading='郭默', layer='body', book_id='B')
        plan = ('recipient', ('郭默', '石勒'))
        text = '郭默派弟弟芝向石勒求救'
        for quote, expected in [('默乃遣芝質于石勒。後曰：「另事。」', True),
                                ('曰：「默乃遣芝質于石勒。」', False),
                                ('默乃遣芝質于他人。', False)]:
            self.assertEqual(bool(action_conflict(plan, text, [dict(citation, quote=quote)], {'B'})), expected)

    def test_only_envoy(self):
        from scripts.dispatch_diagnosis import explain
        event = dict(heading='張巡', book_id='B', quote='時賀蘭進明以重兵守臨淮，巡遣帳下之士南霽雲夜縋出城，求援於進明。')
        for name, result in [('南霁云', 'partial'), ('雷万春', 'unparsed')]:
            text = f'《旧唐书》和《新唐书》里，张巡守睢阳时派{name}去临淮求援。'
            self.assertEqual(explain(('dispatch', '临淮'), text, [event], [], {'B'}, 'unsupported_form')['result'], result)

    def test_book_delimiters(self):
        from scripts.dispatch_diagnosis import claim_parts
        body = '甲乙派使者向丙丁求援，获援'
        for separator in ('里，', '中, ', '，', '里', ''):
            with self.subTest(separator=separator):
                self.assertEqual(claim_parts('《甲书》和《乙书》' + separator + body),
                                 (['甲书', '乙书'], body))
        self.assertEqual(claim_parts('，' + body), ([], '，' + body))

    def test_mismatched_title(self):
        from unittest.mock import patch
        with patch('scripts.review_dispatch_pair.source_catalog.book_ids', return_value=('other',)):
            self.assertEqual(check_claim('《甲书》中，甲乙派使者向丙丁求援',
                                         ('recipient', ('甲乙', '丙丁')), [dict(book_id='B')]),
                             'book_mismatch')

    def test_each_edition_keeps_its_own_evidence(self):
        from scripts.dispatch_diagnosis import place_details
        a = dict(heading='甲乙', book_id='A', quote='丙丁守江州，乙遣王大郎夜出，求援於丙丁。')
        b = dict(heading='甲乙', book_id='B', quote='乙復遣如江州告急，大郎先行。')
        body = '甲乙守北城时派王大郎去江州求援'
        for events in ([a, b], [b, a]):
            details = place_details(body, '江州', events)
            rows = {r['book']: r for r in details['by_source']}
            self.assertEqual(rows['A']['destination'], 'via_garrison')
            self.assertEqual(rows['A']['envoy'], 'explicit')
            self.assertEqual(rows['B']['destination'], 'explicit')
            self.assertEqual(rows['B']['envoy'], 'later_short_form_only')
            self.assertNotIn('written', rows['B'])
            self.assertTrue(all(r['scene_status'] == 'unverified' for r in rows.values()))
        self.assertEqual(place_details(body, '江州', [b])['result'], 'unparsed')

    def test_garrison_cannot_transfer_between_people(self):
        from scripts.dispatch_diagnosis import place_details
        for quote in ['丙丁守江州，乙遣王大郎出，求援於戊己。',
                      '丙丁守江州，戊遣王大郎出，求援於丙丁。',
                      '丙丁守江州，乙未遣王大郎出，求援於丙丁。']:
            event = dict(heading='甲乙', book_id='B', quote=quote)
            result = place_details('甲乙派王大郎去江州求援', '江州', [event])
            self.assertEqual(result['result'], 'unparsed')
