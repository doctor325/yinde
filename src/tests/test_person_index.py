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
