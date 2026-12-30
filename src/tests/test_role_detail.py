import unittest

from search.role_detail import linked_strike, locate, parse, strike_spans
from search.polity_evidence import Sources


class Roles(unittest.TestCase):
    def test_strike_roles(self):
        frame = parse('甲乙丙当时拿什么东西打丁戊？')
        self.assertEqual(frame, dict(kind='strike', actor='甲乙丙', patient='丁戊'))
        reverse = parse('丁戊用什么击打甲乙丙？')
        for text, tool in [('甲乙丙以木杖擊丁戊。', '木杖'),
                           ('他人取匕首。甲乙丙奪己庚玉笏，遂擊丁戊。', '玉笏')]:
            direction, refs = locate(frame, text, '')
            self.assertFalse(direction)
            self.assertEqual(text[slice(*refs['所用器物'])], tool)
            self.assertTrue(locate(reverse, text, '')[0])

    def test_strike_uncertain(self):
        frame = parse('甲乙丙用什么打丁戊？')
        for text in ('甲乙丙欲以杖擊丁戊。', '甲乙丙未以木杖擊丁戊。',
                     '甲乙丙以杖擊之。', '曰：「甲乙丙以杖擊丁戊。」',
                     '甲乙丙取匕首，己庚以杖擊丁戊。', '乙丙持劍擊戊。',
                     '甲乙丙持劍擊丁戊。丁戊持刀擊甲乙丙。'):
            self.assertIsNone(locate(frame, text, '丁戊'), text)
        short = '乙丙夺己庚玉笏，挺而击戊。'
        self.assertIsNone(strike_spans(frame, short, '他人', abbreviated=True))
        self.assertTrue(strike_spans(frame, short, '丁戊', abbreviated=True))

    def test_held_object_and_rank(self):
        frame = parse('甲乙用什么打丙丁？')
        for text, tool in [('翌日校尉甲乙以其所持銅鏡擊丙丁。', '銅鏡'),
                           ('侍中甲乙用所攜竹簡而打丙丁。', '竹簡'),
                           ('是時衛士甲乙持刀撃丙丁。', '刀')]:
            reverse, refs = locate(frame, text, '')
            self.assertFalse(reverse)
            self.assertEqual(text[slice(*refs['所用器物'])], tool)
        for text in ('甲乙以所持銅鏡欲擊丙丁。', '甲乙以所持詔令擊丙丁。',
                     '校尉令甲乙以所持銅鏡擊丙丁。', '甲乙以其所持銅鏡未擊丙丁。',
                     '曰：「甲乙以所持銅鏡擊丙丁。」'):
            self.assertIsNone(locate(frame, text, ''), text)

    def test_ambiguous_verb_needs_local_fight(self):
        frame = parse('甲乙拿什么打丙丁？')
        scene = '丙丁攻戊己。眾與之搏。'
        action = '侍衛甲乙以所執金盞提丙丁也。'
        text = scene + action
        reverse, refs = locate(frame, text, '')
        self.assertFalse(reverse)
        self.assertEqual(text[slice(*refs['交手语境（提作投击解）'])], scene)
        self.assertTrue(locate(parse('丙丁拿什么打甲乙？'), text, '')[0])
        for before in ('', '辛壬攻戊己。眾與之搏。', '丙丁攻戊己。眾未與之搏。',
                       scene + '明日。', '曰：「' + scene + '」', scene + '\\n'):
            self.assertIsNone(locate(frame, before + action, ''), before)

    def linked(self, question, text, *titles):
        page = dict(page_id=1, book_id=2, revision_id=3, source_sha256='sha')
        blocks = [dict(kind='heading', text=t) for t in titles] + [dict(kind='body', text=text)]
        sources = Sources(None, None, None)
        sources.pages[1] = page, blocks
        chunk = dict(page, title='卷一', heading=titles[-1], source_url='', text_orig=text,
                     parts=[dict(block_index=len(titles), start=0, end=len(text))])
        return linked_strike(parse(question), chunk, sources)

    def test_biography_alias(self):
        q = '甲乙拿什么打丙丁戊？'
        action = '甲乙遂持刀擊丁戊，未中。'
        refs = self.linked(q, action, '丙丁戊')[1]
        self.assertEqual(refs['原文所记结果']['quote'], '未中')
        self.assertIsNone(self.linked(q, action, '丙丁戊', '他人'))
        self.assertIsNone(self.linked(q, action, '辛丁戊', '丙丁戊'))
        self.assertIsNone(self.linked(q, '無人' + action, '丙丁戊'))
        report = '論丁戊為人，素好客。使侍者甲乙負刀而侍，乙拔刀擊丁戊，不中。'
        self.assertTrue(self.linked(q, report, '丙丁戊', '他人'))
        for changed in (report.replace('乙拔', '己拔'), report.replace('負刀', '負劍'),
                        report.replace('論丁戊', '論他人')):
            self.assertIsNone(self.linked(q, changed, '丙丁戊', '他人'))

    def test_summoned_object(self):
        q = '甲乙丙用什么打丁戊？'
        scene = '甲乙丙在城中。眾告於乙丙。乙丙怒，召丁戊於前，以所執木棍擊之，亦不能傷。'
        reverse, refs = self.linked(q, scene, '列传')
        self.assertFalse(reverse)
        self.assertEqual(refs['所用器物']['quote'], '木棍')
        self.assertEqual(refs['原文所记结果']['quote'], '亦不能傷')
        self.assertTrue(self.linked('丁戊用什么打甲乙丙？', scene, '列传')[0])
        for changed in (scene.replace('甲乙丙', '辛乙丙'), scene.replace('召丁戊', '召己庚'),
                        scene.replace('以所', '己庚以所'), scene.replace('擊之', '未擊之'),
                        scene.replace('告於乙丙', '告於他人'), '曰：「' + scene + '」'):
            self.assertIsNone(self.linked(q, changed, '列传'), changed)

    def test_summoned_full_subject_and_rival(self):
        q = '甲乙丙拿什么打丁戊？'
        action = '引丁戊於前，以木杖擊之，未中。'
        refs = self.linked(q, '甲乙丙遂' + action, '他人')[1]
        self.assertEqual(refs['所用器物']['quote'], '木杖')
        self.assertNotIn('前文简称', refs)
        for start in ('甲乙丙在城中。辛乙丙曰可。眾告於乙丙。乙丙怒，',
                      '甲乙丙命己庚', '甲乙丙欲', '甲乙丙未'):
            self.assertIsNone(self.linked(q, start + action, '列传'))
        self.assertIsNone(self.linked(q, '甲乙丙遂' + action.replace('以木杖', '他人以木杖'), '他人'))

    def test_dispute_omitted_subject(self):
        q = '甲乙用什么打丙丁戊？'
        text = '己巳，太守甲乙與侍郎丙丁戊相爭，遂持杖擊丁戊流血。'
        reverse, refs = self.linked(q, text, '本纪')
        self.assertFalse(reverse)
        self.assertEqual(refs['争执双方']['quote'], '太守甲乙與侍郎丙丁戊相爭')
        self.assertEqual(refs['后句受击对象']['quote'], '丁戊')
        self.assertEqual(refs['原文所记结果']['quote'], '流血')
        self.assertTrue(self.linked('丙丁戊用什么打甲乙？', text, '本纪')[0])
        full = '甲乙與丙丁戊爭執，以刀擊丙丁戊，未中。'
        self.assertEqual(self.linked(q, full, '本纪')[1]['原文所记结果']['quote'], '未中')

    def test_dispute_ambiguous_roles(self):
        q = '甲乙用什么打丙丁戊？'
        text = '甲乙與丙丁戊爭論，以刀擊丁戊。'
        for prefix in ('己庚', '欲', '未', '不曾', '令他人', '眾皆', '復與己庚爭，'):
            self.assertIsNone(self.linked(q, text.replace('以刀', prefix+'以刀'), '本纪'))
        for changed in ('曰：「'+text+'」', text.replace('擊丁戊', '擊之'),
                        text.replace('爭論', '同行'), text.replace('，', '。'),
                        text.replace('丁戊。', '己庚。'), text+text):
            self.assertIsNone(self.linked(q, changed, '本纪'))
        self.assertIsNone(self.linked('甲丁戊用什么打丙丁戊？',
                                      text.replace('甲乙', '甲丁戊'), '本纪'))

    def test_courtesy(self):
        q = parse('甲乙的表字叫什么？')
        self.assertTrue(locate(q, '甲乙，字仲文。', '甲乙'))
        self.assertIsNone(locate(q, '甲乙字仲文。', '丙丁'))
        self.assertIsNone(locate(q, '子丙丁字子文。', '甲乙'))

    def test_appointment(self):
        q = parse('甲乙任命丙丁做什么官？')
        self.assertTrue(locate(q, '甲乙遂拜丙丁為太守。', ''))
        for text in ('丙丁拜甲乙為太守。', '甲乙未拜丙丁為太守。', '曰：「甲乙拜丙丁為太守。」'):
            self.assertIsNone(locate(q, text, ''))
        q = parse('戊己追回丙丁后，甲乙任命丙丁做什么官？')
        lead = '丙丁為校尉，亡去，戊己追還之，薦於甲乙。'
        self.assertTrue(locate(q, lead + '甲乙拜丁為太守。', ''))
        self.assertIsNone(locate(q, lead + '甲乙拜他人為太守。', ''))
        self.assertIsNone(locate(q, '甲乙拜丙丁為太守。', ''))

    def test_appointment_direction_and_ambiguity(self):
        q = parse('甲乙任命丙丁做什么官？')
        def review(text):
            return locate(q, text, '', include_reverse_appointment=True)
        text = '先是有議。丙丁乃拜甲乙為太守。'
        reverse, refs = review(text)
        self.assertTrue(reverse)
        self.assertEqual(text[slice(*refs['任命与官职'])], '丙丁乃拜甲乙為太守')
        self.assertFalse(review('甲乙拜丙丁為太守。')[0])
        for ambiguous in ('甲乙拜丙丁為太守。丙丁拜甲乙為校尉。', '丙丁未拜甲乙為太守。',
                          '曰：「有議。丙丁拜甲乙為太守。」', '曰：「有議。丙丁拜甲乙為太守。'):
            self.assertIsNone(review(ambiguous))

    def test_combat(self):
        q = parse('甲乙在北城如何斩杀丙丁？')
        reverse = parse('丙丁在北城如何斩杀甲乙？')
        text = '甲乙於北城馳馬斬丙丁。'
        self.assertFalse(locate(q, text, '甲乙')[0])
        self.assertTrue(locate(reverse, text, '甲乙')[0])
        for wrong in ('甲乙於北城刺丙丁。', '甲乙於西城斬丙丁。', '甲乙於北城未斬丙丁。'):
            self.assertIsNone(locate(q, wrong, '甲乙'))

    def test_speech(self):
        q = parse('甲乙为何劝丙丁进攻北城？')
        text = '至北城，久攻不下，丙丁欲退。乙諫曰：「敵糧盡，宜速攻之，城可破。」'
        self.assertTrue(locate(q, text, '甲乙'))
        for wrong in (text.replace('北城', '南城'), text.replace('乙諫','戊諫'),
                      text.replace('宜速','不可'), text.replace('丙丁','戊己'),
                      text.replace('敵糧盡，','')):
            self.assertIsNone(locate(q, wrong, '甲乙'))
