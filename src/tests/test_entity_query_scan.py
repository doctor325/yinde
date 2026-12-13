"""Check when query entity matching needs the corpus vocabulary."""
import unittest
from unittest.mock import patch

from search import entities as E


class QueryScan(unittest.TestCase):
    def test_question_needs_corpus_vocabulary_only_if_a_full_name_can_match(self):
        with patch.object(E, 'known_entities') as known:
            self.assertEqual(E.find_in_text('曹彬先拿下昇州，還是先打下昇州城南水寨？'), [])
            self.assertEqual(E.find_in_text('管仲何時出仕？'), [('管仲', '管仲', 0, 2)])
            known.assert_not_called()

        # The scan excludes this suffix when discovering names in the corpus.
        # A known name can still occur at that position in a question.
        with (patch.object(E, 'corpus_names', return_value={'秦武公': 5}),
              patch.object(E, 'known_entities', wraps=E.known_entities) as known):
            self.assertEqual(E.find_in_text('秦武公子嗣是誰？'), [('秦武公', '秦武公', 0, 3)])
            known.assert_called_once_with(None)
