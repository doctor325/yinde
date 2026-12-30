"""Small offline contract test. Uses local semantic dependencies without weights."""
from collections import OrderedDict
from pathlib import Path
import sys
import unittest
from unittest.mock import Mock

from search.semantic_reranker import Reranker


class Reuse(unittest.TestCase):
    def test_batch_layout(self):
        from search.semantic_reranker import _batch_sizes
        self.assertEqual(_batch_sizes([], 4), ())
        self.assertEqual(_batch_sizes([10]*6, 4), (4, 2))
        self.assertEqual(_batch_sizes([1, 1, 50, 50, 50, 50], 4), (2, 4))
        self.assertEqual(_batch_sizes([1, 1, 1, 50, 50, 50], 4), (3, 3))
        self.assertEqual(_batch_sizes([1, 2, 3, 4, 5], 2), (2, 2, 1))


    def test_exact_batches_only(self):
        deps = str(Path(__file__).resolve().parents[1] / 'data/semantic/deps')
        sys.path.insert(0, deps)
        self.addCleanup(sys.path.remove, deps)
        try:
            import numpy as np
            from tokenizers import Tokenizer, models, pre_tokenizers
        except ImportError:
            self.skipTest('local semantic dependencies unavailable')
        r = Reranker.__new__(Reranker)
        r.np = np
        r.tokenizer = Tokenizer(models.WordLevel({'a': 2, 'b': 3, '?': 0}, unk_token='?'))
        r.tokenizer.pre_tokenizer = pre_tokenizers.Whitespace()
        r.inputs = {'input_ids', 'attention_mask'}
        r._batches = OrderedDict()
        r.model = Mock()
        r.model.run.side_effect = lambda _, x: [
            (x['input_ids'] * x['attention_mask']).sum(axis=1)]
        texts = ['a b', 'b', 'a', 'a a a', 'a ' * 300 + 'b ' * 180]
        first = r.score('a', texts)
        self.assertEqual(first['scores'], [7, 5, 4, 8, 1142])
        repeat = r.score('a', texts)
        self.assertEqual(repeat['reused_rows'], 5)
        self.assertEqual(repeat['inference_ms'], 0)
        self.assertLessEqual(first['inference_ms'] + first['tokenize_ms'], first['ms'] + 0.01)
        self.assertEqual(r.model.run.call_count, 2)
        texts[1] = 'a'
        changed = r.score('a', texts)
        self.assertEqual(changed['reused_rows'], 1)
        self.assertEqual(changed['scores'][1], 4)
        self.assertEqual(r.score('b', texts)['reused_rows'], 0)
        self.assertEqual(r.score('a ' * 40, texts)['truncated_indices'], [4])
        smaller = r.score('a', texts, batch_size=2)
        self.assertEqual(smaller['reused_rows'], 1)  # unchanged trailing singleton
        self.assertEqual(smaller['scores'], changed['scores'])
        self.assertEqual(r.score('a', texts, batch_size=2)['reused_rows'], len(texts))
        self.assertEqual(r.score('a', texts)['reused_rows'], len(texts))
        with self.assertRaises(ValueError):
            r.score('a', texts, batch_size=0)
