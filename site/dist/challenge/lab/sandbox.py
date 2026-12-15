#!/usr/bin/env python3
"""Pocket Lab for the Longevidence sandbox: one room per agent. Python 3.10+ standard library only.

The launcher (https://longevidence.org/challenge/go) starts this in its own container, with each
worker's volume mounted read-only under /rooms and port 8767 published on 127.0.0.1 only. It serves
the Pocket Lab viewer (https://github.com/longevidence/pocketlab) and a feed built from two files
each worker keeps in its volume:

  .longevidence/pocket-lab.jsonl         the current task and the agent's short public updates
  .longevidence/pocket-lab-status.json   what the worker is doing, with a heartbeat

It reads those two files per room and nothing else. Like Pocket Lab's own server it only answers
GET requests addressed to 127.0.0.1 or localhost, and it only serves the viewer's own files.

To run it outside the launcher, from a folder that holds one sub-folder per CLI:
  python3 sandbox.py --rooms ~/rooms --host 127.0.0.1
"""
import argparse
from datetime import datetime
import hashlib
import json
import os
import re
import sys
import threading
import time
import urllib.request
from http.server import ThreadingHTTPServer
from pathlib import Path

HERE = Path(__file__).resolve().parent
LABELS = {'codex': 'Codex', 'agy': 'Antigravity', 'opencode': 'OpenCode', 'claude': 'Claude Code'}
ACTIONS = ('goal', 'search', 'think', 'test', 'write', 'finding', 'done')
PHASES = ('running', 'waiting', 'paused', 'stopped')
# The lab shows plain sentences. Keep links, local paths and anything shaped like a key out of the feed.
PRIVATE = re.compile(r'https?://\S+|/(?:Users|home)/\S+|\b(?:lck_|ghp_|github_pat_|sk-)\S+')


def fetch_viewer(base):
    """Download Pocket Lab next to this file unless it is already here."""
    def get(name):
        if not (HERE / name).is_file():
            with urllib.request.urlopen(f'{base}/challenge/lab/{name}', timeout=60) as reply:
                (HERE / name).write_bytes(reply.read())
    get('lab.py')
    sys.path.insert(0, str(HERE))
    import lab
    lab.ASSETS.add('sandbox.js')
    for name in sorted(lab.ASSETS):
        get(name)
    return lab


def read(path):
    """A worker's volume belongs to its agent. Follow no links out of it."""
    if path.is_symlink() or path.parent.is_symlink() or not path.is_file():
        raise OSError('not a plain file')
    return path.read_text(encoding='utf-8')


def room(folder, slot=1):
    lab = folder / '.longevidence'
    prefix = 'pocket-lab' if slot == 1 else f'pocket-lab-{slot}'
    try:
        state = json.loads(read(lab / (prefix + '-status.json')))
        phase = state['phase'] if state['phase'] in PHASES else 'starting'
        beat = datetime.fromisoformat(state['heartbeat'])
        if phase != 'stopped' and time.time() - beat.timestamp() > 30:
            phase = 'offline'
    except (OSError, ValueError, KeyError, TypeError):
        phase = 'starting'
    events = []
    try:
        lines = read(lab / (prefix + '.jsonl')).splitlines()
    except (OSError, ValueError):
        lines = []
    for line in lines[:1] + lines[1:][-200:]:
        try:
            row = json.loads(line)
            if row['action'] not in ACTIONS:
                continue
            events.append({key: PRIVATE.sub('[…]', row[key])[:400] if key != 'at' else row[key]
                           for key in ('at', 'action', 'text', 'why', 'model') if isinstance(row.get(key), str)})
        except (ValueError, KeyError, TypeError):
            continue
    return {'phase': phase, 'log': '\n'.join(json.dumps(event, ensure_ascii=False) for event in events)}


class Feed:
    """One snapshot shared by every open tab. A quiet poll only returns an ETag."""
    def __init__(self, rooms):
        self.rooms = rooms
        self.lock = threading.Lock()
        self.next_read = 0

    def read(self, previous):
        with self.lock:
            if time.monotonic() >= self.next_read:
                present = [name for name in LABELS if (self.rooms / name).is_dir() and not (self.rooms / name).is_symlink()]
                count = int(os.environ.get('LC_WORKERS', '1'))
                data = {'sandbox': [], 'rooms': {}, 'events': []}
                for name in present:
                    for slot in range(1, count + 1):
                        key = name if slot == 1 else f'{name}-{slot}'
                        label = LABELS[name] if count == 1 else f'{LABELS[name]} {slot}'
                        data['sandbox'].append([key, label])
                        data['rooms'][key] = room(self.rooms / name, slot)
                self.data = json.dumps(data, ensure_ascii=False).encode()
                self.tag = '"' + hashlib.sha256(self.data).hexdigest() + '"'
                self.next_read = time.monotonic() + 1
            return self.tag, None if self.tag == previous else self.data


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument('--base', default=os.environ.get('LC_BASE') or 'https://longevidence.org')
    parser.add_argument('--rooms', default='/rooms', help='folder with one sub-folder per CLI (default /rooms)')
    parser.add_argument('--host', default='0.0.0.0', help='address to listen on; the launcher publishes it on 127.0.0.1 only')
    parser.add_argument('--port', type=int, default=8767)
    args = parser.parse_args()
    lab = fetch_viewer(args.base.rstrip('/'))

    class Viewer(lab.Lab):
        def do_GET(self):
            if self.path == '/':  # open on the rooms, not the demo
                self.send_response(302)
                self.send_header('Location', '/?rooms')
                self.end_headers()
                return
            super().do_GET()

    with ThreadingHTTPServer((args.host, args.port), Viewer) as httpd:
        httpd.network = None
        httpd.feed = Feed(Path(args.rooms))
        print(f'Pocket Lab: http://127.0.0.1:{httpd.server_port}/', flush=True)
        try:
            httpd.serve_forever()
        except KeyboardInterrupt:
            pass


if __name__ == '__main__':
    main()
