import json
import unittest
from search.person_index import openings


class OpeningTests(unittest.TestCase):
    def rows(self, text, kind='body', revision=12):
        row = dict(page_id=1, book_id='test', title='卷一', revision_id=revision,
                   source_sha256='x', blocks_json=json.dumps([
                       dict(kind='heading', text='甲乙'), dict(kind=kind, text=text)]))
        return list(openings(row))

    def test_exact_source(self):
        text = '  甲乙，字子明，某郡人也。后出仕。'
        entry, = self.rows(text)
        part, = entry['parts']
        self.assertEqual(part['block_index'], 1)
        self.assertEqual(entry['courtesy'], '子明')
        self.assertEqual(text[part['start']:part['end']], entry['quote'])

    def test_reject_unbound(self):
        text = '甲乙字子明。'
        self.assertFalse(self.rows(text, 'annotation'))
        self.assertFalse(self.rows(text, revision=None))
        self.assertFalse(self.rows('甲丙字子明。'))
        self.assertFalse(self.rows('甲乙之子丁字子明。'))

    def test_recall_scope_and_role_boundary(self):
        from search import person_recall as R
        entry, = self.rows('甲乙字子明。')
        chunk = dict(entry, heading='甲乙', layer='body', chunk_id=42, text_orig='甲乙貶丁丙。')
        self.assertTrue(R.in_scope(chunk, entry))
        for change in [dict(heading='丁丙'), dict(revision_id=13), dict(layer='annotation'),
                       dict(parts=[dict(block_index=entry['scope_end'])])]:
            self.assertFalse(R.in_scope(dict(chunk, **change), entry))
        audit = dict(status='unconfirmed')
        hits = [dict(chunk=chunk, channels=['semantic'], channel_ranks={}, evidence_audit=audit)]
        R.attach(hits, [(chunk, entry), (dict(chunk, chunk_id=43), entry)], 1)
        self.assertEqual(len(hits), 1)
        self.assertEqual(hits[0]['evidence_audit'], {'status':'unconfirmed'})
        self.assertEqual(hits[0]['person_opening'], entry)

    def test_demotion_patient_is_only_a_ranking_clue(self):
        from search.person_recall import named_patient
        entry, = self.rows('甲乙字子明。')
        entry['name'] = '甲乙丙'
        plan = dict(relation_groups=[dict(kind='cause'), dict(kind='demotion')])
        def locate(text, **changes):
            chunk = dict(entry, heading='甲乙丙', layer='body', text_orig=text)
            return named_patient(dict(person_opening=entry, chunk=chunk), {**plan, **changes})
        text = '詔下，乃貶乙丙某州刺史。'
        result = locate(text)
        self.assertEqual(result['text'], '乃貶乙丙某州刺史')
        self.assertEqual(text[slice(*result['patient_span'])], '乙丙')
        self.assertIsNone(locate(text, constraints=[dict(text='他州')]))
        for t in ['乙丙貶丁戊。', '乃貶乙丙之子。', '未貶乙丙。', '請貶乙丙。',
                  '詔曰：「貶乙丙。」', '貶某州刺史。', '乙丙卒。']:
            self.assertIsNone(locate(t), t)

    def test_name_overlap_requires_a_source_and_missing_action(self):
        from unittest.mock import patch
        from search.person_recall import mark_name_overlap
        def hit(text, status='insufficient'):
            return dict(chunk=dict(layer='body', text_orig=text, book_id='a'),
                        evidence_audit=dict(status=status))
        plan = dict(subject=[dict(text='子明')], relation_groups=[dict(kind='death', terms=['卒'])])
        extra = [({},dict(name='甲乙', courtesy='子明'))]
        rows = [hit('丁子明出行。'), hit('丁子明卒。'), hit('甲乙與丁子明出行。'),
                hit('丙子明出行。'), hit('丁子明出行。','clues_present')]
        with patch('search.person_index.verify_names',return_value={('a','丁子明'):dict(name='丁子明')}):
            mark_name_overlap(rows, plan, extra)
        self.assertEqual([i for i,h in enumerate(rows) if 'name_overlap' in h], [0])
        self.assertEqual(rows[0]['evidence_audit']['status'], 'insufficient')

    def test_family_shift_keeps_subject_return_and_mixed_passages(self):
        from search.person_recall import family_context
        entry, = self.rows('甲乙字子明。')
        plan = dict(relation_groups=[dict(kind='death', terms=['卒'])])
        def inspect(text, status='insufficient'):
            chunk = dict(entry, heading='甲乙', layer='body', text_orig=text)
            return family_context(dict(chunk=chunk, person_opening=entry,
                                       evidence_audit=dict(status=status)), plan)
        for text in ['長子丙，早卒。', '次子丙丁，拜太守。丙丁卒。']:
            clue, = inspect(text)
            self.assertEqual(text[slice(*clue['kin_span'])], clue['kin'])
            self.assertEqual(text[slice(*clue['event_span'])], '卒')
        for text in ['甲乙卒。長子丙，早卒。', '長子丙，拜太守。乙卒。',
                     '長子丙，拜太守。丙歸，甲乙卒。', '長子丙，拜太守。丙歸。\n卒。',
                     '曰：「長子丙，早卒。」', '長子丙，拜太守。丙歸。其父卒。']:
            self.assertIsNone(inspect(text), text)
        self.assertIsNone(inspect('長子丙，早卒。', 'clues_present'))

    def test_question_boundaries_and_event_detail(self):
        from search.evidence_pipeline import parse
        from search.person_recall import event_detail
        for question, kind, slot in [('郑和是在哪一年去世的', 'death', 'time'),
                                     ('郑和是怎么死的', 'death', 'reason'),
                                     ('郑和为何被廷杖', 'caning', 'reason')]:
            plan = parse(question)
            self.assertEqual(plan['subject'][0]['text'], '郑和')
            self.assertIn(kind, [g['kind'] for g in plan['relation_groups']])
            self.assertEqual(plan['answer_slots'], [slot])
        plan = parse('郑和哪年去世')
        self.assertIsNone(event_detail('三年，領士卒。次歲卒。', plan))
        self.assertIsNone(event_detail('答曰：「元年薨。」', plan))
        self.assertEqual(event_detail('出征。三年，年六十薨。', plan)['text'], '三年，年六十薨。')
        self.assertTrue(event_detail('戰中箭而死。', parse('郑和如何死的')))

    def test_source_bound_death_details(self):
        from search.biography_detail import locate
        self.assertTrue(locate('乙以永興二年卒。','甲乙','time'))
        self.assertTrue(locate('乙領軍出戰，中矢而死。','甲乙','manner'))
        for text in ('乙曰：「乙中矢死。」','乙之子丙中矢死。','乙率眾退走，丙中矢死。',
                     '乙中矢，未死。','乙欲出戰，為流矢所中，卒。'):
            self.assertIsNone(locate(text,'甲乙','manner'), text)
        for text in ('丙以永興二年卒。','乙臥病三年卒。','永興二年卒。','其子以永興二年卒。'):
            self.assertIsNone(locate(text,'甲乙','time'), text)

    def test_heading_without_courtesy_and_retrospective_year(self):
        from search.biography_detail import locate
        from search.person_recall import in_scope
        row = dict(page_id=2, book_id='test', title='卷二', revision_id=3, source_sha256='q',
                   blocks_json=json.dumps([dict(kind='heading', text='甲乙丙'),
                       dict(kind='body', text='甲乙丙，太守丁之子也。'),
                       dict(kind='heading', text='甲乙丁')]))
        self.assertFalse(list(openings(row)))
        entry, = openings(row, include_kin=True)
        self.assertEqual(entry['courtesy'], '')
        self.assertEqual(entry['quote'], '甲乙丙，太守丁之子也。')
        chunk = dict(entry, heading='甲乙丙', layer='body')
        self.assertTrue(in_scope(chunk, entry))
        self.assertFalse(in_scope(dict(chunk, revision_id=4), entry))
        self.assertFalse(in_scope(dict(chunk, parts=[dict(block_index=2)]), entry))
        text = '乙丙自三年出征後二歲，永興五年薨。'
        spans = locate(text, entry['name'], 'time')
        self.assertEqual(text[slice(*spans['卒年记载'])], text[:-1])
        for other in ('其子' + text, '曰：「' + text + '」', text.replace('，', '，弟丁'),
                      text.replace('永興五年', '')):
            self.assertIsNone(locate(other, entry['name'], 'time'), other)

    def test_courtesy_option_only_changes_initial_name(self):
        from search.biography_detail import suggestion
        entry, = self.rows('甲乙字子明。')
        plan = dict(subject=[dict(text='子明')])
        extra = [({},entry)]
        self.assertEqual(suggestion('子明何時卒於子明山', plan, extra)['query'], '甲乙何時卒於子明山')
        self.assertIsNone(suggestion('某年子明何時卒', plan, extra))
        self.assertIsNone(suggestion('子明何時卒', plan, []))
