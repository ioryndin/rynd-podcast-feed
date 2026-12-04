"""Public, fixed-source RSS -> JSON adapter. Python 3.9+, no dependencies."""
import json
import os
import re
import sqlite3
import time
import urllib.request
import xml.etree.ElementTree as ET
from datetime import timezone
from email.utils import parsedate_to_datetime
from html.parser import HTMLParser
from pathlib import Path
from urllib.parse import urlparse
from wsgiref.simple_server import make_server

RSS_URL = 'https://cloud.mave.digital/34702'
INTERVAL = 86400
NS = 'http://www.itunes.com/dtds/podcast-1.0.dtd'
BOOTSTRAP = {
    'title': 'Ирина Виторт — о семейном бизнесе, передаче управления и выходе из операционки',
    'description': 'Разговор о семейном бизнесе, преемственности и готовности собственника выйти из операционки.',
    'url': 'https://trajectory10x.mave.digital/ep-92',
    'image': 'https://static.tildacdn.com/tila3437-6139-4261-a132-633765396662/7f9bb93f-7e49-4c13-a.webp',
    'durationSeconds': 3778,
    'publishedAt': '2026-12-03T17:10:31+00:00',
}

class Text(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.parts = []
        self.hidden = 0
    def handle_starttag(self, tag, attrs):
        if tag in ('script', 'style'):
            self.hidden += 1
    def handle_endtag(self, tag):
        if tag in ('script', 'style'):
            self.hidden = max(0, self.hidden - 1)
        if tag in ('p', 'li', 'br'):
            self.parts.append(' ')
    def handle_data(self, data):
        if not self.hidden:
            self.parts.append(data)

def summary(value):
    # Use the first paragraph, avoiding episode lists and promotional footers.
    first = re.search(r'<p(?:\s[^>]*)?>([\s\S]*?)</p>', value, re.I)
    parser = Text()
    parser.feed(first.group(1) if first else value)
    text = ' '.join(''.join(parser.parts).split())
    return text if len(text) <= 220 else text[:217].rsplit(' ', 1)[0].rstrip('.,;:') + '…'

def duration(value):
    try:
        result = 0
        for part in value.split(':'):
            result = result * 60 + int(part)
        return max(0, result)
    except (ValueError, AttributeError):
        return 0

def allowed_url(value, hosts):
    p = urlparse(value)
    return p.scheme == 'https' and p.hostname in hosts and not p.username and not p.password

def parse_feed(body, now):
    if len(body) > 2_000_000 or b'<!DOCTYPE' in body.upper() or b'<!ENTITY' in body.upper():
        raise ValueError('Unsafe or oversized RSS')
    root = ET.fromstring(body)
    channel = root.find('channel')
    if channel is None:
        raise ValueError('Missing channel')
    episodes = []
    for item in channel.findall('item'):
        try:
            published = parsedate_to_datetime(item.findtext('pubDate') or '')
            if published.tzinfo is None:
                published = published.replace(tzinfo=timezone.utc)
            if published.timestamp() > now:
                continue
            url = item.findtext('link') or ''
            if not allowed_url(url, {'trajectory10x.mave.digital', 'mave.stream'}):
                continue
            title = (item.findtext('title') or '').strip()
            if not title:
                continue
            img = item.find('{%s}image' % NS)
            if img is None:
                img = channel.find('{%s}image' % NS)
            image = img.get('href', '') if img is not None else ''
            if not allowed_url(image, {'cdn.mave.digital', 'static.tildacdn.com'}):
                image = ''
            episodes.append((published.timestamp(), {
                'title': title[:500], 'description': summary(item.findtext('description') or ''),
                'url': url, 'image': image, 'publishedAt': published.isoformat(),
                'durationSeconds': duration(item.findtext('{%s}duration' % NS) or ''),
            }))
        except (ValueError, TypeError, OverflowError):
            continue
    if not episodes:
        raise ValueError('No valid published episodes')
    return max(episodes, key=lambda x: x[0])[1]

def fetch_feed():
    request = urllib.request.Request(RSS_URL, headers={'User-Agent': 'rynd.in-podcast/1.0', 'Accept': 'application/rss+xml'})
    with urllib.request.urlopen(request, timeout=12) as response:
        body = response.read(2_000_001)
    return body

class Store:
    def __init__(self, path):
        self.path = str(path)
        Path(self.path).parent.mkdir(parents=True, exist_ok=True)
        with self.connect() as db:
            db.execute('CREATE TABLE IF NOT EXISTS cache (id INTEGER PRIMARY KEY CHECK(id=1), checked REAL NOT NULL, updated REAL, payload TEXT NOT NULL)')
            db.execute('INSERT OR IGNORE INTO cache VALUES (1, ?, NULL, ?)', (-INTERVAL, json.dumps(BOOTSTRAP, ensure_ascii=False)))
    def connect(self):
        return sqlite3.connect(self.path, timeout=15)
    def get(self, now=None, fetch=fetch_feed):
        now = time.time() if now is None else now
        with self.connect() as db:
            db.execute('BEGIN IMMEDIATE')
            checked, updated, raw = db.execute('SELECT checked, updated, payload FROM cache WHERE id=1').fetchone()
            due = now - checked >= INTERVAL
            if due:
                # Commit the attempt BEFORE networking. Failures/restarts cannot cause retries within 24h.
                db.execute('UPDATE cache SET checked=? WHERE id=1', (now,))
            db.commit()
        if due:
            try:
                episode = parse_feed(fetch(), now)
                raw = json.dumps(episode, ensure_ascii=False)
                updated = now
                with self.connect() as db:
                    db.execute('UPDATE cache SET payload=?, updated=? WHERE id=1', (raw, updated))
            except Exception:
                # Keep the last known good data, including after process restart.
                pass
        return {'episode': json.loads(raw), 'updatedAt': updated, 'verified': updated is not None}

def create_app(store):
    origins = {'https://rynd.in', 'https://www.rynd.in'}
    def app(env, start_response):
        if env.get('PATH_INFO') != '/latest-episode.json':
            start_response('404 Not Found', [('Content-Type', 'text/plain')])
            return [b'Not found']
        headers = [('Content-Type', 'application/json; charset=utf-8'), ('Cache-Control', 'no-store'), ('Vary', 'Origin'), ('X-Content-Type-Options', 'nosniff')]
        origin = env.get('HTTP_ORIGIN', '')
        if origin in origins:
            headers.append(('Access-Control-Allow-Origin', origin))
        if env.get('REQUEST_METHOD') not in ('GET', 'HEAD'):
            start_response('405 Method Not Allowed', headers + [('Allow', 'GET, HEAD')])
            return [b'']
        result = store.get()
        start_response('200 OK', headers)
        return [] if env.get('REQUEST_METHOD') == 'HEAD' else [json.dumps(result, ensure_ascii=False).encode('utf-8')]
    return app

if __name__ == '__main__':
    store = Store(os.environ.get('PODCAST_CACHE_DB', 'state/podcast.sqlite3'))
    app = create_app(store)
    with make_server('127.0.0.1', int(os.environ.get('PODCAST_PORT', '8091')), app) as httpd:
        httpd.serve_forever()
