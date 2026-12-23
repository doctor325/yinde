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
