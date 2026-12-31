"""Book-title matching must not change chapter or source normalization."""
import unittest
from unittest.mock import patch

from search import source_catalog as catalog


class BookTitleTest(unittest.TestCase):
    def test_book_or_chapter(self):
        with patch.object(catalog, 'books', return_value={'後汉书': ('A',), '汉书': ('B',)}):
            for title in ('后汉书', '後漢書', '後汉书', '后漢書'):
                self.assertEqual(catalog.book_ids(title), ('A',))
                self.assertEqual(catalog.mentions(f'《{title}》里谁求救？'), ([catalog.normalize(title)], []))
            self.assertEqual(catalog.book_ids('汉书'), ('B',))
            self.assertEqual(catalog.mentions('《皇后纪》'), ([], ['皇后纪']))
            self.assertEqual(catalog.normalize('後漢書'), '後汉书')

    def test_exact_wins_and_fallback_preserves_ambiguity(self):
        books = {'後编': ('A', 'C'), '后编': ('B',)}
        with patch.object(catalog, 'books', return_value=books):
            self.assertEqual(catalog.book_ids('后编'), ('B',))
            self.assertEqual(catalog.book_ids('後编'), ('A', 'C'))
            del books['后编']
            self.assertEqual(catalog.book_ids('后编'), ('A', 'C'))
            self.assertEqual(catalog.book_ids('后'), ())
