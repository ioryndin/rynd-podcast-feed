import concurrent.futures
import tempfile
import unittest
from pathlib import Path
from service import Store, parse_feed, create_app, INTERVAL

NOW = 1_800_000_000
FEED = b'''<rss xmlns:itunes="http://www.itunes.com/dtds/podcast-1.0.dtd"><channel><title>Test</title>
<item><title>Future</title><link>https://trajectory10x.mave.digital/ep-future</link><pubDate>Sat, 01 Jan 2050 00:00:00 GMT</pubDate></item>
<item><title>Older</title><link>https://trajectory10x.mave.digital/ep-old</link><pubDate>Thu, 26 Nov 2026 17:41:24 GMT</pubDate></item>
<item><title>Newest</title><link>https://trajectory10x.mave.digital/ep-new</link><pubDate>Thu, 03 Dec 2026 17:10:31 GMT</pubDate><description>&lt;p&gt;First paragraph.&lt;/p&gt;&lt;p&gt;Do not include footer.&lt;/p&gt;</description><itunes:duration>1:02:58</itunes:duration><itunes:image href="https://cdn.mave.digital/real.jpg"/></item></channel></rss>'''

class DailyCacheTest(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.path = Path(self.temp.name) / 'state.sqlite3'
        self.store = Store(self.path)
        self.calls = 0
    def tearDown(self): self.temp.cleanup()
    def fetch(self):
        self.calls += 1
        return FEED
    def test_select_latest_published_not_feed_order(self):
        item = parse_feed(FEED, NOW)
        self.assertEqual(item['title'], 'Newest')
        self.assertEqual(item['durationSeconds'], 3778)
        self.assertEqual(item['description'], 'First paragraph.')
    def test_24_hour_limit_survives_restart(self):
        self.store.get(NOW, self.fetch)
        restarted = Store(self.path)
        restarted.get(NOW + INTERVAL - 1, self.fetch)
        self.assertEqual(self.calls, 1)
        restarted.get(NOW + INTERVAL, self.fetch)
        self.assertEqual(self.calls, 2)
    def test_failure_retains_last_success_and_does_not_retry(self):
        good = self.store.get(NOW, self.fetch)
        def fail():
            self.calls += 1
            raise OSError('Unavailable')
        failed = self.store.get(NOW + INTERVAL, fail)
        later = Store(self.path).get(NOW + INTERVAL + 3600, fail)
        self.assertEqual(good['episode'], failed['episode'])
        self.assertEqual(failed, later)
        self.assertEqual(self.calls, 2)
    def test_concurrent_requests_fetch_once(self):
        with concurrent.futures.ThreadPoolExecutor(max_workers=8) as pool:
            list(pool.map(lambda _: self.store.get(NOW, self.fetch), range(20)))
        self.assertEqual(self.calls, 1)
    def test_failure_on_first_request_has_fallback(self):
        def fail(): raise OSError('Unavailable')
        result = self.store.get(NOW, fail)
        self.assertFalse(result['verified'])
        self.assertIn('Ирина Виторт', result['episode']['title'])
    def test_reject_unsafe_feed(self):
        with self.assertRaises(ValueError):
            parse_feed(b'<!DOCTYPE rss [<!ENTITY x "bad">]><rss/>', NOW)
    def test_public_read_only_endpoint(self):
        self.store.get(NOW, self.fetch)
        app = create_app(self.store)
        captured = {}
        def start(status, headers): captured.update(status=status, headers=dict(headers))
        body = app({'PATH_INFO':'/latest-episode.json','REQUEST_METHOD':'GET','HTTP_ORIGIN':'https://rynd.in'}, start)
        self.assertEqual(captured['status'], '200 OK')
        self.assertEqual(captured['headers']['Access-Control-Allow-Origin'], 'https://rynd.in')
        self.assertIn(b'Newest', b''.join(body))
        app({'PATH_INFO':'/latest-episode.json','REQUEST_METHOD':'POST'}, start)
        self.assertEqual(captured['status'], '405 Method Not Allowed')

if __name__ == '__main__': unittest.main()
