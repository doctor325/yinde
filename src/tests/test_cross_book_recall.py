"""Synthetic controls for the offline nomination step, without corpus access."""
import unittest
from unittest.mock import patch

from scripts import audit_cross_book_recall as audit


def hit(cid, book, text, layer='body'):
    return dict(chunk=dict(chunk_id=cid, book_id=book, text_orig=text, layer=layer))


class FollowUpTest(unittest.TestCase):
    def setUp(self):
        catalog = patch.object(audit.source_catalog, 'book_ids',
                               side_effect=lambda name: {'甲史': ('a',), '乙史': ('b',)}.get(name, ()))
        catalog.start()
        self.addCleanup(catalog.stop)
        self.q = '《甲史》和《乙史》里林舟为什么要修桥？'
        self.hits = [hit(1, 'a', '林舟，尝请修桥。'), hit(2, 'b', '林舟渡江。'),
                     hit(3, 'b', '林舟修桥。', 'annotation')]

    def test_no_probe_when_both_present_or_anchor_missing(self):
        with patch.object(audit.search, 'lexical') as probe:
            for hits in [self.hits + [hit(4, 'b', '林舟奉命修桥。')],
                         [hit(5, 'a', '甲史乙史林舟。')]]:
                self.assertNotIn('arms', audit.follow_up(None, self.q, hits))
            probe.assert_not_called()

    def test_gap_excludes_other_books_and_duplicates(self):
        def lookup(db, term, book, page_size):
            self.assertEqual(term, '林舟 修桥')
            self.assertEqual(page_size, 20)
            good = hit(6, 'b', '林舟请修桥。')
            return dict(hits=[hit(4, 'c', '林舟修桥。'), good, good])
        with patch.object(audit.search, 'lexical', side_effect=lookup):
            trial = audit.follow_up(None, self.q, self.hits)
        self.assertEqual(trial['missing'], '乙史')
        for _, rows in trial['arms'].values():
            self.assertEqual([h['chunk']['chunk_id'] for h in rows], [1, 2, 3, 6])
