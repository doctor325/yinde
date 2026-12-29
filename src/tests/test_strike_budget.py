import unittest
from unittest.mock import patch

from search import punctuated_search, role_detail
from search.strike_budget import filter_hits


QUESTION = '甲乙用什么打丙丁？'


def pool():
    return [dict(chunk=dict(chunk_id=i), channel_ranks={'semantic': i}) for i in range(1, 41)]


class StrikeBudget(unittest.TestCase):
    def test_keep_both_directions_and_specialized_sources(self):
        hits = pool()
        hits[-3]['channel_ranks']['person_opening'] = 25
        hits[-4]['channel_ranks']['lexical'] = 1

        def review(query, probes, *, frame):
            probes[-1]['role_detail'] = dict(reversed=False)
            probes[-2]['role_detail'] = dict(reversed=True)

        with patch.object(role_detail, 'review', side_effect=review):
            selected, info = filter_hits(QUESTION, hits)
        self.assertEqual(info['role_ids'], [39, 40])
        self.assertEqual(selected, hits[:26] + hits[-4:])
        self.assertTrue(all('role_detail' not in h and 'evidence_audit' not in h for h in hits))

    def test_fallback(self):
        hits = pool()
        for effect, reason in ((None, 'no_role_evidence'), (OSError(), 'review_unavailable')):
            with patch.object(role_detail, 'review', side_effect=effect):
                result, info = filter_hits(QUESTION, hits)
                self.assertIs(result, hits)
                self.assertEqual(info['reason'], reason)
        with patch.object(role_detail, 'review', side_effect=AssertionError):
            self.assertIs(filter_hits('甲乙的表字是什么？', hits)[0], hits)
            self.assertEqual(filter_hits(QUESTION, hits[:20])[1]['reason'], 'small_pool')
            hits[0]['channel_ranks'] = {}
            self.assertIs(filter_hits(QUESTION, hits)[0], hits)

    def test_opt_in_only_for_evidence(self):
        with self.assertRaises(ValueError):
            punctuated_search.run(QUESTION, mode='keyword', strike_budget=True)
        with self.assertRaises(ValueError):
            punctuated_search.run(QUESTION, mode='evidence', strike_budget='false')
