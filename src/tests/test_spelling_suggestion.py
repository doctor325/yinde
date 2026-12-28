import json
import unittest
from unittest.mock import patch

from search import evidence_pipeline, parallel_person, punctuated_search
from search.semantic_bridge import worker


class SpellingSuggestionTest(unittest.TestCase):
    def test_supplement_never_changes_hits_or_crosses_book_scope(self):
        hits = [{'chunk': {'chunk_id': 1, 'page_id': 1, 'revision_id': 1}}]
        evidence = dict(hits=hits, pipeline={'elapsed_ms': 1}, query_plan={}, candidate_ids=[1])
        with (patch.object(punctuated_search, 'connect') as connect,
              patch.object(punctuated_search, 'lexical', return_value=dict(total=1, hits=[], book_available=True)),
              patch.object(worker, 'query', return_value={'hits': []}),
              patch.object(evidence_pipeline, 'evaluate', return_value=evidence),
              patch.object(parallel_person, 'suggestion', return_value={'name':'甲乙'}) as suggest,
              patch('search.biography_lookup.resolved', return_value=[]),
              patch('logging.getLogger') as logger):
            query = '甲乙的表字叫什么？'
            result = punctuated_search.run(query, mode='evidence')
            self.assertEqual(result['spelling_suggestion'], {'name':'甲乙'})
            self.assertIs(result['hits'], hits)
            self.assertNotIn('spelling_suggestion', json.loads(logger.return_value.info.call_args.args[0]))
            scoped = punctuated_search.run(query, mode='evidence', book='limited')
            self.assertNotIn('spelling_suggestion', scoped)
            suggest.assert_called_once_with(connect.return_value.__enter__.return_value, query, short_probes={})

    def test_complete_name_probe_is_reused_within_request(self):
        c = {'layer': 'body', 'text_orig': '未引述'}
        found = {'total': 1, 'hits': [{'chunk': c}]}
        key = punctuated_search.tokens('李績')[0]
        with patch.object(punctuated_search, 'lexical') as lookup:
            self.assertEqual(list(parallel_person.discover(None, '李绩', short_probes={key: found})), [])
            lookup.assert_not_called()
            lookup.return_value = found
            self.assertEqual(list(parallel_person.discover(None, '李绩', short_probes={'他人': found})), [])
            lookup.assert_called_once_with(None, '李绩', page_size=12)
