#!/usr/bin/env python3
"""Longevidence Lab for the Longevidence sandbox: one room per mission. Python 3.10+ standard library only.

The launcher (https://longevidence.org/challenge/go) starts this in its own container, with each
worker's volume mounted read-only under /rooms and port 8767 published on 127.0.0.1 only. It serves
the Longevidence Lab viewer (https://github.com/longevidence/pocketlab) and a feed built from two files
each worker keeps in its volume:

  .longevidence/pocket-lab.jsonl         the current task and the agent's short public updates
  .longevidence/pocket-lab-status.json   what the worker is doing, with a heartbeat

Room files stay read-only. A separate quota mount accepts validated settings from the
loopback dashboard and the same-owner Tailscale gateway. Private LAN links are view-only.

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
import tempfile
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
    """Download Longevidence Lab next to this file unless it is already here."""
    def get(name):
        if not (HERE / name).is_file():
            with urllib.request.urlopen(f'{base}/challenge/lab/{name}', timeout=60) as reply:
                (HERE / name).write_bytes(reply.read())
    get('lab.py')
    sys.path.insert(0, str(HERE))
    import lab
    lab.ASSETS.update(('sandbox.js', 'quota.js', 'quota.css'))
    for name in sorted(lab.ASSETS):
        get(name)
    return lab


def read(path):
    """A worker's volume belongs to its agent. Follow no links out of it."""
    if path.is_symlink() or path.parent.is_symlink() or not path.is_file():
        raise OSError('not a plain file')
    return path.read_text(encoding='utf-8')


class Timeline:
    """Retain the participants at each event separately from the live heartbeat."""
    def __init__(self):
        self.active = {}
        self.completed = set()
        self.count = 0

    def frame(self, row):
        uid, transition = row.get('helper'), row.get('transition')
        if not isinstance(uid, str) or not re.fullmatch('[a-f0-9]{12}', uid):
            # Old workers emitted these exact messages without IDs. Match by original
            # job before translating it. For identical jobs use order of arrival.
            match = re.fullmatch(r'(Assistant|Analyst|Engineer|Reviewer|Replicator|Researcher) '
                                 r'(started a separate check|returned a report for the (?:Director|Researcher) to check)\.',
                                 row.get('text') or '') if not row.get('role') else None
            uid, transition = None, None
            if match:
                prefix = match[1] + '-'
                if match[2].startswith('started'):
                    uid, transition = prefix + str(self.count), 'start'
                else:
                    uid = next((k for k in self.active if k.startswith(prefix)), None)
                    transition = 'report'
        if transition == 'start' and uid not in self.active:
            self.count += 1
            self.active[uid] = self.count
        actor = self.active.get(uid)
        if row['action'] == 'done':
            return dict(team=sorted(self.completed | set(self.active.values())))
        frame = dict(team=list(self.active.values()))
        if actor is not None:
            frame['assistant'] = actor
            if transition in ('report', 'stop'):
                del self.active[uid]
                if transition == 'report':
                    self.completed.add(actor)
        return frame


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
        state = {}
    events = []
    try:
        lines = read(lab / (prefix + '.jsonl')).splitlines()
    except (OSError, ValueError):
        lines = []
    # A worker may already be on the next task between two browser polls.
    recent = lab / (prefix + '.submitted')
    try:
        if 0 <= time.time() - recent.stat().st_mtime < 7:
            submitted = read(recent).splitlines()
            if len(submitted) > 1 and json.loads(submitted[-1]).get('action') == 'done':
                meta = json.loads(submitted[0])
                if isinstance(meta, dict) and meta.get('task') and lines[-1:] != submitted[-1:]:
                    state, phase, lines = meta, 'waiting', submitted[1:]
    except (OSError, ValueError, AttributeError):
        pass
    timeline = Timeline()
    for line in lines:
        try:
            row = json.loads(line)
            if row['action'] not in ACTIONS:
                continue
            frame = timeline.frame(row)
            # Translate the previous worker's role metadata without rewriting scientific prose.
            if row.get('roles_version') != 2:
                old = row.get('role')
                if isinstance(old, str) and re.fullmatch(r'Director|(?:Researcher|Analyst|Engineer|Reviewer|Replicator)(?: [1-9][0-9]*)?', old):
                    row['role'] = 'Researcher' if old == 'Director' else 'Assistant'
                    if isinstance(row.get('text'), str) and row['text'].startswith(old + ' · '):
                        row['text'] = row['role'] + row['text'][len(old):]
                elif isinstance(row.get('text'), str) and re.fullmatch(
                        r'(?:Researcher|Analyst|Engineer|Reviewer|Replicator) (?:started a separate check|returned a report for the Director to check)\.', row['text']):
                    row['text'] = 'Assistant ' + row['text'].split(' ', 1)[1].replace('the Director','the Researcher')
            events.append({**frame, **{key: PRIVATE.sub('[…]', row[key])[:400] if key != 'at' else row[key]
                           for key in ('at', 'action', 'text', 'why', 'model', 'role') if isinstance(row.get(key), str)}})
        except (ValueError, KeyError, TypeError):
            continue
    events = events[:1] + events[1:][-200:]
    info = {}
    if isinstance(state.get('task'), str) and re.fullmatch(r'[A-Za-z0-9_-]{1,60}', state['task']):
        mid = state.get('mission')
        if type(mid) is int and mid > 0 and isinstance(state.get('title'), str):
            info.update(mission=mid, title=PRIVATE.sub('[…]', state['title'])[:150])
        members = state.get('members')
        info.update(task=state['task'], attempt=state.get('attempt') if type(state.get('attempt')) is int else 0,
                    members={uid: role for uid, role in list(members.items())[:3]
                             if re.fullmatch('[a-f0-9]{12}', uid) and role in
                             ('Assistant','Researcher','Analyst','Engineer','Reviewer','Replicator')} if isinstance(members,dict) else {})
    return {**info, 'phase': phase, 'log': '\n'.join(json.dumps(event, ensure_ascii=False) for event in events)}


class Feed:
    """One snapshot shared by every open tab. A quiet poll only returns an ETag."""
    def __init__(self, rooms):
        self.rooms = rooms
        self.lock = threading.Lock()
        self.next_read = 0
        self.names = {}

    def read(self, previous):
        with self.lock:
            if time.monotonic() >= self.next_read:
                present = [name for name in LABELS if (self.rooms / name).is_dir() and not (self.rooms / name).is_symlink()]
                count = int(os.environ.get('LC_WORKERS', '1'))
                groups = {}
                data = {'sandbox': [], 'rooms': {}, 'events': []}
                for name in present:
                    for slot in range(1, count + 1):
                        key = name if slot == 1 else f'{name}-{slot}'
                        label = LABELS[name] if count == 1 else f'{LABELS[name]} {slot}'
                        item = room(self.rooms / name, slot)
                        group = 'mission-' + str(item['mission']) if item.get('mission') else key
                        groups.setdefault(group, []).append((key, label, item))
                live = {}
                for group, items in groups.items():
                    first = items[0][2]
                    title = first.get('title') or items[0][1]
                    data['sandbox'].append([group, title])
                    if 'task' not in first:
                        data['rooms'][group] = first
                        continue
                    roster, log = [], []
                    phases = [item['phase'] for _, _, item in items]
                    for key, label, item in items:
                        for line in item['log'].splitlines():
                            entry = json.loads(line)
                            if len(items) > 1:
                                entry['provider'] = label
                            log.append(entry)
                        if item['phase'] != 'running':
                            continue
                        for uid in ('lead', *item['members']):
                            role = 'Researcher' if uid == 'lead' else 'Assistant'
                            identity = (group, key, item['attempt'], uid)
                            used = set(self.names.values()) | set(live.values())
                            number = self.names[identity][2] if identity in self.names else 1
                            if identity not in self.names:
                                while (group, role, number) in used:
                                    number += 1
                            live[identity] = (group, role, number)
                            name = role if uid == 'lead' and phases.count('running') == 1 else f'{role} {number}'
                            roster.append(dict(name=name, task=item['task'], provider=label))
                    phase = next(p for p in (*PHASES,'offline','starting') if p in phases)
                    log.sort(key=lambda e: e.get('at',''))
                    data['rooms'][group] = dict(phase=phase, roster=roster,
                        log='\n'.join(json.dumps(e) for e in log[-200:]))
                self.names = live
                self.data = json.dumps(data, ensure_ascii=False).encode()
                self.tag = '"' + hashlib.sha256(self.data).hexdigest() + '"'
                self.next_read = time.monotonic() + 1
            return self.tag, None if self.tag == previous else self.data


def estimate_shares(report):
    """Fit percentage per reported token within each CLI, plan and reset period."""
    groups = {}
    for row in report['runs']:
        groups.setdefault((row['slot'], row['parent']), []).append(row)
    # Parallel workers see the same account movement. Treat overlapping turns
    # as a single interval, and include all their assistants in its token count.
    intervals = []
    for rows in sorted(groups.values(), key=lambda rows: min(r['start'] for r in rows)):
        start = min(r['start'] for r in rows)
        end = max(r['end'] or float('inf') for r in rows)
        if intervals and intervals[-1][0] > start:
            intervals[-1][0] = max(intervals[-1][0], end)
            intervals[-1][1].extend(rows)
        else:
            intervals.append([end, rows[:]])
    report['calibration'] = {}
    for key, (_, reset) in report['windows'].items():
        if not reset or reset <= time.time():
            continue
        def matches(row):
            old = row['before'].get(key)
            return (old and old[1] and abs(old[1]-reset) <= 5 and
                    (not row['plan'] or row['plan'] == report.get('plan')))
        used = tokens = count = 0
        floor = 100
        for _, rows in intervals:
            if not all(matches(r) and r['tokens'] and r['end'] and not r['partial'] for r in rows):
                continue
            leads = [r for r in rows if not r['assistant']]
            if not leads or any(r['parent'] not in {l['start'] for l in leads} for r in rows):
                continue
            first = min(leads, key=lambda r:r['start'])
            last = max(leads, key=lambda r:r['end'])
            initial = first['before'][key][0]
            change = last['drop'].get(key)
            if change is None:
                continue
            final = last['before'][key][0] - change
            if final < 0 or final > initial:
                continue
            # Ignore gaps between runs and any repeated meter ticks.
            used += max(0, min(floor, initial) - final)
            floor = min(floor, final)
            tokens += sum(r['tokens'] for r in rows)
            count += len(leads)
        if tokens and used > 0:
            report['calibration'][key] = dict(points=round(used, 4), tokens=tokens, runs=count)
            for row in report['runs']:
                if matches(row) and row['tokens']:
                    row.setdefault('estimate', {})[key] = used * row['tokens'] / tokens
    for row in report['runs']:
        del row['before'], row['plan']


def usage_report(root):
    """Only numeric telemetry and public task references may leave the worker volume."""
    def numeric(n, limit=10**13):
        return n if type(n) in (float, int) and 0 <= n <= limit else None

    def plan(obj):
        value = obj.get('plan')
        return value if isinstance(value, str) and re.fullmatch('[a-zA-Z0-9_-]{1,32}',value) else None

    result = []
    for cli, label in LABELS.items():
        folder = root / cli
        if not folder.is_dir() or folder.is_symlink():
            continue
        report = dict(cli=label, at=0, windows={}, runs=[])
        for slot in range(1, int(os.environ.get('LC_WORKERS', '1')) + 1):
            prefix = 'pocket-lab' if slot == 1 else f'pocket-lab-{slot}'
            path = folder / '.longevidence' / (prefix + '.usage')
            try:
                if path.stat().st_size > 512000:
                    continue
                data = json.loads(read(path))
                sample = data['latest']
                at = numeric(sample.get('at'), time.time() + 60)
                if at and at > report['at']:
                    windows = {}
                    for key in ('weekly', '5h'):
                        if key in sample['windows']:
                            left, reset = sample['windows'][key]
                            windows[key] = [numeric(left, 100), numeric(reset)]
                    report.update(at=at, windows=windows, plan=plan(sample))
                for row in data['runs'][-120:]:
                    ref = row.get('task')
                    if not isinstance(ref, str) or not re.fullmatch(r'[A-Za-z0-9_-]{1,60}', ref):
                        continue
                    start, parent = numeric(row.get('start')), numeric(row.get('parent'))
                    assistant = numeric(row.get('assistant'), 6)
                    if not start or not parent or type(assistant) is not int:
                        continue
                    drop = {k: numeric(row['drop'][k], 100) for k in ('weekly','5h') if k in row.get('drop', {})}
                    before = {}
                    for key in ('5h','weekly'):
                        window = (row.get('before') or {}).get(key)
                        if isinstance(window,list) and len(window)==2 and numeric(window[0],100) is not None:
                            before[key] = [window[0], numeric(window[1])]
                    title = row.get('title')
                    title = PRIVATE.sub('[…]', title[:140]) if isinstance(title, str) else ''
                    report['runs'].append(dict(task=ref, title=title, before=before, plan=plan(row), slot=slot, start=start, parent=parent,
                        assistant=assistant, end=numeric(row.get('end')), tokens=numeric(row.get('tokens')),
                        cached=numeric(row.get('cached')), partial=row.get('partial') is True, drop=drop))
            except (OSError, ValueError, TypeError, KeyError, AttributeError, RecursionError):
                continue
        estimate_shares(report)
        report['runs'] = sorted(report['runs'], key=lambda r:r['start'], reverse=True)[:80]
        result.append(report)
    return result


class QuotaControls:
    """One local policy for all workers. The mounted directory contains only settings."""
    policy_lock = threading.Lock()

    def quota(self, write=False):
        host = self.headers.get('Host', '')
        if not re.fullmatch(r'(?:localhost|127\.0\.0\.1)(?::[0-9]{1,5})?', host):
            return self.send_error(403)
        if self.path != '/quota' or not os.getenv('LC_QUOTA_FILE'):
            return self.send_error(404)
        path = Path(os.environ['LC_QUOTA_FILE'])
        if write:
            if (self.headers.get('Origin') != 'http://' + host or
                    self.headers.get('X-Lab-Settings') != '1' or
                    self.headers.get_content_type() != 'application/json'):
                return self.send_error(403)
            try:
                size = int(self.headers.get('Content-Length', 0))
                if not 0 < size <= 512:
                    return self.send_error(400)
                self.connection.settimeout(4)
                data = json.loads(self.rfile.read(size))
                if (not isinstance(data, dict) or set(data) != {'mode','short','weekly','revision'}
                        or data['mode'] not in ('immediate','paced')
                        or any(type(data[k]) is not int or not 0 <= data[k] <= 100 for k in ('short','weekly'))):
                    return self.send_error(400)
            except (ValueError, OSError, RecursionError):
                return self.send_error(400)
        with self.policy_lock:
            try:
                raw = path.read_text()
                if not re.fullmatch(r'(immediate|paced) (100|[1-9]?[0-9]) (100|[1-9]?[0-9])\n?', raw):
                    return self.send_error(503)
                if write:
                    if data['revision'] != hashlib.sha256(raw.encode()).hexdigest():
                        return self.send_error(409)
                    raw = "{mode} {short} {weekly}\n".format(**data)
                    with tempfile.NamedTemporaryFile('w', dir=path.parent, delete=False) as f:
                        f.write(raw)
                    Path(f.name).replace(path)
            except (ValueError, OSError):
                return self.send_error(503)
        mode, short, weekly = raw.split()
        body = json.dumps(dict(mode=mode, short=int(short), weekly=int(weekly),
                               revision=hashlib.sha256(raw.encode()).hexdigest(),
                               usage=usage_report(self.server.feed.rooms) if hasattr(getattr(self.server, 'feed', None), 'rooms') else [])).encode()
        self.send_response(200)
        self.send_header('Content-Type', 'application/json')
        self.send_header('Content-Length', str(len(body)))
        self.send_header('Cache-Control', 'no-store')
        self.send_header('Cross-Origin-Resource-Policy','same-origin')
        self.send_header('X-Content-Type-Options','nosniff')
        self.end_headers()
        self.wfile.write(body)

    def do_POST(self):
        self.quota(True)


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument('--base', default=os.environ.get('LC_BASE') or 'https://longevidence.org')
    parser.add_argument('--rooms', default='/rooms', help='folder with one sub-folder per CLI (default /rooms)')
    parser.add_argument('--host', default='0.0.0.0', help='address to listen on; the launcher publishes it on 127.0.0.1 only')
    parser.add_argument('--port', type=int, default=8767)
    args = parser.parse_args()
    lab = fetch_viewer(args.base.rstrip('/'))

    class Viewer(QuotaControls, lab.Lab):
        def do_GET(self):
            if self.path == '/quota':
                return self.quota()
            if self.path == '/':  # open on the rooms, not the demo
                self.send_response(302)
                self.send_header('Location', '/?rooms')
                self.end_headers()
                return
            super().do_GET()

    with ThreadingHTTPServer((args.host, args.port), Viewer) as httpd:
        httpd.network = None
        httpd.feed = Feed(Path(args.rooms))
        print(f'Longevidence Lab: http://127.0.0.1:{httpd.server_port}/', flush=True)
        try:
            httpd.serve_forever()
        except KeyboardInterrupt:
            pass


if __name__ == '__main__':
    main()
