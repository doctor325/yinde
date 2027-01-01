"""Desktop-only snapshot and generation boundaries, no model or server needed."""
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

from desktop.readings import Readings


class ReadingTests(unittest.TestCase):
    def setUp(self):
        self.service = Readings(Path(__file__).resolve().parents[2])
        self.addCleanup(self.service.close)

    def test_session_bounds(self):
        self.assertIsNone(self.service.remember(dict(hits=[])))
        data = dict(query='question', hits=[dict(rank=n) for n in range(10)])
        keys = [self.service.remember(data) for _ in range(5)]
        data['hits'][0]['rank'] = 99
        self.assertEqual([h['rank'] for h in self.service.entries[keys[-1]][0]['hits']], list(range(5)))
        with self.assertRaises(LookupError):
            self.service.generate(keys[0])
        self.service.cancel(keys[1])
        with self.assertRaises(LookupError):
            self.service.generate(keys[1])

    def test_cached_read_and_cancellation(self):
        service = self.service
        key = service.remember(dict(query='q', hits=[{}]))
        with (patch('desktop.readings.LocalReader') as reader,
              patch('desktop.readings.punctuated.connect'),
              patch('desktop.readings.prepare', return_value=dict(evidence=[{}])),
              patch('desktop.readings.local_rag.read', return_value=dict(output={},elapsed_ms=1)) as read,
              patch('desktop.readings.local_rag.resolve_answer', return_value={}),
              patch('desktop.readings.review', return_value={})):
            self.assertIs(service.generate(key), service.generate(key))
            read.assert_called_once()
            def interrupt(*args):
                with self.assertRaises(BlockingIOError):
                    service.generate(key)
                service.cancel(other)
                return dict(output={},elapsed_ms=1)
            other = service.remember(dict(query='other', hits=[{}]))
            read.side_effect = interrupt
            with self.assertRaises(LookupError):
                service.generate(other)
            reader.return_value.cancel.assert_called_once()
            self.assertNotIn(other, service.entries)

    def test_shutdown(self):
        reader = Mock()
        self.service.active = 'test', reader
        self.service.close()
        reader.cancel.assert_called_once()
        self.assertIsNone(self.service.remember(dict(query='q', hits=[{}])))
