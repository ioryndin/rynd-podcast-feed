import json
import tempfile
import unittest
from pathlib import Path
from update_feed import refresh
from test_service import FEED, NOW
from service import INTERVAL

class StaticFeedTest(unittest.TestCase):
    def test_persistent_daily_gate_and_failure(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / 'latest.json'
            calls = []
            def fetch():
                calls.append(True)
                return FEED
            self.assertTrue(refresh(path, NOW, fetch))
            self.assertFalse(refresh(path, NOW + INTERVAL - 1, fetch))
            previous = json.loads(path.read_text())['episode']
            def fail():
                calls.append(True)
                raise OSError('Unavailable')
            self.assertTrue(refresh(path, NOW + INTERVAL, fail))
            self.assertFalse(refresh(path, NOW + INTERVAL + 1, fail))
            current = json.loads(path.read_text())
            self.assertEqual(current['episode'], previous)
            self.assertEqual(len(calls), 2)
            self.assertTrue(refresh(path, NOW + 2 * INTERVAL, fetch))
            self.assertEqual(len(calls), 3)

if __name__ == '__main__': unittest.main()
