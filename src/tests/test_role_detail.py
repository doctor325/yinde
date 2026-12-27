import unittest

from search.role_detail import locate, parse


class Roles(unittest.TestCase):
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
