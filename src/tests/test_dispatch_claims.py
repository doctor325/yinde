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
