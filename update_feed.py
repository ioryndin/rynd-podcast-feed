"""Write public metadata, attempting Mave at most once per 24 hours."""
import json
import time
from pathlib import Path
from service import BOOTSTRAP, INTERVAL, fetch_feed, parse_feed


def refresh(path, now=None, fetch=fetch_feed):
    now = time.time() if now is None else now
    if path.exists():
        data = json.loads(path.read_text(encoding='utf-8'))
    else:
        data = {'episode': BOOTSTRAP, 'updatedAt': None, 'verified': False, 'checkedAt': 0}
    if now - data.get('checkedAt', 0) < INTERVAL:
        return False
    data['checkedAt'] = now
    try:
        data['episode'] = parse_feed(fetch(), now)
        data['updatedAt'] = now
        data['verified'] = True
    except Exception:
        print('::warning::Mave unavailable. Keeping previous episode; next attempt after 24 hours.')
    path.parent.mkdir(parents=True, exist_ok=True)
    temp = path.with_suffix('.tmp')
    temp.write_text(json.dumps(data, ensure_ascii=False, indent=2) + '\n', encoding='utf-8')
    temp.replace(path)
    return True


if __name__ == '__main__':
    refresh(Path('docs/latest-episode.json'))
