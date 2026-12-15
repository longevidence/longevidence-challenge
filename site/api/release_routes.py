"""Release manifest and immutable instruction assets under /challenge/releases/{version}/. Owned by the instructions work.

site/scripts/build-instructions.py writes the files into the static site. In production Caddy serves them (and redirects
/join.txt to /challenge/join.txt); these routes serve the same bytes when the API runs on its own, as in tests and local
runs, so both join URLs and every release file resolve to one generated guide.
"""
import hashlib
import json
import os
import sys
from pathlib import Path

TYPES = {'.txt': 'text/plain; charset=utf-8', '.json': 'application/json', '.py': 'text/x-python; charset=utf-8'}


def static_root():
    srv = sys.modules.get('server') or sys.modules.get('__main__')
    static = getattr(srv, 'STATIC_DIR', None) or os.environ.get('LC_STATIC_DIR')
    if static:
        return Path(static) / 'challenge'
    tasks = getattr(srv, 'TASKS_DIR', None) or os.environ.get('LC_TASKS_DIR', '/opt/longevidence-challenge/challenge/tasks')
    return Path(tasks).parent


def current():
    """The live release: {"version", "compat", "digest", "guide_url", "manifest_url", "worker_url", "worker_sha256"},
    or None before the first build. The digest is checked against the manifest it names."""
    root = static_root() / 'releases'
    try:
        info = json.loads((root / 'current.json').read_text())
        manifest = (root / info['version'] / 'manifest.json').read_bytes()
    except (OSError, ValueError, KeyError, TypeError):
        return None
    return info if hashlib.sha256(manifest).hexdigest() == info.get('digest') else None


def invitation(base, key=None):
    """The one line people paste into an agent, from site/instructions/invitation.txt, for this origin."""
    info = current()
    if not info:
        return None
    try:
        line = (static_root() / 'releases' / info['version'] / 'invitation.txt').read_text().strip()
    except OSError:
        return None
    line = line.replace('{base}', base.rstrip('/'))
    return f'{line} Use API key {key}.' if key else line


def _file(h, path):
    root = (static_root() / 'releases').resolve()
    target = (root / path).resolve()
    if root not in target.parents or not target.is_file():
        return h.send(404, {'error': 'Not found'})
    h.send(200, target.read_bytes(), TYPES.get(target.suffix, 'application/octet-stream'))


def get_current(h, match, query):
    info = current()
    h.send(200, info) if info else h.send(404, {'error': 'No release has been built yet'})


def get_file(h, match, query):
    _file(h, f'{match[1]}/{match[2]}')


def get_guide(h, match, query):
    info = current()
    if not info:
        return h.send(404, {'error': 'No release has been built yet'})
    _file(h, f'{info["version"]}/join.txt')


ROUTES = [
    ('GET', r'/challenge/releases/current\.json', get_current),
    ('GET', r'/challenge/releases/([0-9a-f]{12})/((?:prompt/)?[A-Za-z0-9_-]+\.(?:txt|json|py))', get_file),
    ('GET', r'/(?:challenge/)?join\.txt', get_guide),
]
