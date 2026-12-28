"""Offline startup contracts without reading actual model weights."""
from pathlib import Path
import unittest
from unittest.mock import Mock

from search.semantic_reranker import _verified_tokenizer


class Startup(unittest.TestCase):
    files = [{'file': name, 'sha256': name} for name in
             ('tokenizer.json', 'config.json', 'onnx/model.onnx')]

    def test_bad_assets_fail_before_tokenizer_and_bad_weights_never_return(self):
        for parallel in (False, True):
            for bad in self.files:
                with self.subTest(parallel=parallel, name=bad['file']):
                    loader = Mock()
                    def digest(path):
                        return 'mismatch' if path.as_posix() == bad['file'] else path.as_posix()
                    with self.assertRaisesRegex(ValueError, 'digest mismatch'):
                        _verified_tokenizer(Path('.'), self.files, digest, loader, parallel)
                    if bad['file'] != 'onnx/model.onnx' or not parallel:
                        loader.assert_not_called()

    def test_missing_or_duplicate_entry(self):
        for entries in (self.files[1:], self.files[:-1], self.files + self.files[:1]):
            loader = Mock()
            with self.assertRaisesRegex(ValueError, 'receipt'):
                _verified_tokenizer(Path('.'), entries, Mock(), loader, True)
            loader.assert_not_called()
