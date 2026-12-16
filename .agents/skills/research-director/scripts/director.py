#!/usr/bin/env python3
"""Research director client for Longevidence. Python standard library only.

  director.py login                      sign in with GitHub (device flow); stores the credential, never prints it
  director.py status                     whether this machine is signed in (exit 0) or not (exit 1)
  director.py portfolio                  missions, shares, open work and decisions in your areas
  director.py findings [--mission X] [--show checked|waiting|ruled_out]   what agents found, newest first
  director.py events [--after N] [--type mission.]
  director.py mission <id-or-slug>
  director.py preview <file.json | ->    what a batch would change; writes nothing
  director.py apply <file.json | -> [--key KEY]
  director.py logout                     revoke this sign-in on the server and forget it here

--base points at another service (local testing); each origin keeps its own sign-in.
The credential lives in the macOS Keychain (service "longevidence-director") or in a user-only file under
~/.config/longevidence/. It is only ever sent to <base>/challenge/admin/api/*, and redirects are refused.
"""
import argparse
import hashlib
import json
import os
import platform
import re
import secrets
import shutil
import subprocess
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

DEFAULT_BASE = 'https://longevidence.org'
SERVICE = 'longevidence-director'
CONFIG = Path(os.environ.get('XDG_CONFIG_HOME') or Path.home() / '.config') / 'longevidence'


class Refuse(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        raise SystemExit(f'Refusing a redirect to {newurl}. The service should answer directly at its own address.')


OPENER = urllib.request.build_opener(Refuse)


def origin(base):
    u = urllib.parse.urlsplit(base.rstrip('/'))
    if u.scheme not in ('https', 'http') or not u.hostname or u.path not in ('', '/') or u.query or u.username:
        raise SystemExit('--base must be an origin such as https://longevidence.org or http://127.0.0.1:8790')
    if u.scheme == 'http' and u.hostname not in ('127.0.0.1', 'localhost', '::1'):
        raise SystemExit('Plain http is only for a local service. Use https.')
    return f'{u.scheme}://{u.netloc}'


# ---------- credential store ----------

def _file(base):
    return CONFIG / ('director-' + hashlib.sha256(base.encode()).hexdigest()[:16] + '.json')


def _keychain():
    return platform.system() == 'Darwin' and shutil.which('security') and not os.environ.get('LONGEVIDENCE_NO_KEYCHAIN')


def save(base, token):
    if _keychain():
        # Through `security -i` on stdin, so the secret never appears in a process list.
        cmd = f'add-generic-password -U -s {SERVICE} -a {base} -w {token}\n'
        if subprocess.run(['security', '-i'], input=cmd, text=True, capture_output=True).returncode == 0:
            return 'the macOS Keychain'
    CONFIG.mkdir(parents=True, exist_ok=True)
    os.chmod(CONFIG, 0o700)
    path = _file(base)
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, 'w') as f:
        json.dump(dict(base=base, credential=token), f)
    os.chmod(path, 0o600)
    return str(path)


def load(base):
    if _keychain():
        r = subprocess.run(['security', 'find-generic-password', '-s', SERVICE, '-a', base, '-w'], capture_output=True, text=True)
        if r.returncode == 0 and r.stdout.strip():
            return r.stdout.strip()
    path = _file(base)
    if path.exists():
        if path.stat().st_mode & 0o077:
            raise SystemExit(f'{path} is readable by other users. Run logout and login again.')
        data = json.loads(path.read_text())
        if data.get('base') == base:
            return data.get('credential')
    return None


def forget(base):
    if _keychain():
        subprocess.run(['security', 'delete-generic-password', '-s', SERVICE, '-a', base], capture_output=True)
    _file(base).unlink(missing_ok=True)


# ---------- HTTP ----------

def call(base, method, path, body=None, token=None):
    headers = {'Accept': 'application/json', 'User-Agent': 'longevidence-director/1'}
    data = None
    if body is not None:
        data, headers['Content-Type'] = json.dumps(body).encode(), 'application/json'
    if token:
        if not path.startswith('/challenge/admin/api/'):
            raise SystemExit('internal: the credential only goes to /challenge/admin/api/')
        headers['Authorization'] = 'Bearer ' + token
    req = urllib.request.Request(base + path, data=data, headers=headers, method=method)
    try:
        with OPENER.open(req, timeout=60) as r:
            return r.status, json.loads(r.read().decode() or 'null')
    except urllib.error.HTTPError as e:
        with e:
            raw = e.read().decode()
        try:
            return e.code, json.loads(raw)
        except ValueError:
            return e.code, {'error': raw[:500]}
    except urllib.error.URLError as e:
        raise SystemExit(f'Could not reach {base}: {e.reason}')


def out(code, body):
    print(json.dumps(body, indent=2, ensure_ascii=False))
    if code >= 400:
        sys.exit(1 if code != 409 else 3)


def need(base):
    token = load(base)
    if not token:
        raise SystemExit(f'Not signed in to {base}. Run: python3 {sys.argv[0]} login' + ('' if base == DEFAULT_BASE else f' --base {base}'))
    return token


def payload(src):
    text = sys.stdin.read() if src == '-' else Path(src).read_text()
    try:
        body = json.loads(text)
    except ValueError as e:
        raise SystemExit(f'The batch is not valid JSON: {e}')
    if isinstance(body, list):
        body = dict(operations=body)
    if not isinstance(body, dict):
        raise SystemExit('A batch is {"reason": ..., "base_revisions": {...}, "operations": [...]}')
    return body


# ---------- commands ----------

def login(base, label):
    code, start = call(base, 'POST', '/challenge/auth/device/start', dict(label=label))
    if code != 200:
        out(code, start)
    print(f'Open {start["verification_uri"]} and enter the code {start["user_code"]}', flush=True)
    interval, deadline = start.get('interval', 5), time.time() + start.get('expires_in', 900)
    while time.time() < deadline:
        time.sleep(interval)
        code, r = call(base, 'POST', '/challenge/auth/device/poll', dict(device_id=start['device_id']))
        if code == 202:
            interval = r.get('interval', interval)
            continue
        if code != 200:
            out(code, r)
        where = save(base, r['credential'])
        areas = 'every area' if r['role'] == 'admin' else (', '.join(r.get('areas') or []) or 'no areas yet')
        print(f'Signed in as {r["handle"]} ({r["role"]}, {areas}). Sign-in stored in {where}.')
        if r['role'] not in ('admin', 'steward'):
            print('Your account can sign in but not steer yet. An admin gives you a role on the People page.')
        return
    raise SystemExit('The code expired. Run login again.')


def main(argv=None):
    ap = argparse.ArgumentParser(description='Steer Longevidence research from your own agent.')
    ap.add_argument('--base', default=os.environ.get('LONGEVIDENCE_BASE', DEFAULT_BASE))
    sub = ap.add_subparsers(dest='cmd', required=True)
    lg = sub.add_parser('login')
    lg.add_argument('--label', default=f'{platform.node() or "this machine"} · {os.environ.get("LONGEVIDENCE_AGENT", "research director skill")}')
    sub.add_parser('logout')
    sub.add_parser('status')
    sub.add_parser('portfolio')
    ev = sub.add_parser('events')
    ev.add_argument('--after', type=int, default=0)
    ev.add_argument('--type', default='')
    ev.add_argument('--limit', type=int, default=200)
    fd = sub.add_parser('findings')
    fd.add_argument('--mission', default='')
    fd.add_argument('--show', default='all', choices=['all', 'checked', 'waiting', 'ruled_out'])
    fd.add_argument('--limit', type=int, default=40)
    mi = sub.add_parser('mission')
    mi.add_argument('ref')
    pv = sub.add_parser('preview')
    pv.add_argument('batch')
    apl = sub.add_parser('apply')
    apl.add_argument('batch')
    apl.add_argument('--key', help='idempotency key; reuse the one printed by a failed attempt to retry safely')
    a = ap.parse_args(argv)
    base = origin(a.base)

    if a.cmd == 'login':
        return login(base, a.label[:80])
    if a.cmd == 'logout':
        token = load(base)
        if token:
            code, r = call(base, 'POST', '/challenge/admin/api/logout', {}, token)
            if code not in (200, 401):
                out(code, r)
        forget(base)
        print(f'Signed out of {base}.')
        return
    if a.cmd == 'status':
        signed_in = bool(load(base))
        print(f'Signed in to {base}.' if signed_in else f'Not signed in to {base}.')
        raise SystemExit(0 if signed_in else 1)
    token = need(base)
    if a.cmd == 'portfolio':
        return out(*call(base, 'GET', '/challenge/admin/api/portfolio', token=token))
    if a.cmd == 'events':
        q = urllib.parse.urlencode({k: v for k, v in dict(after=a.after, type=a.type, limit=a.limit).items() if v != ''})
        return out(*call(base, 'GET', '/challenge/admin/api/events?' + q, token=token))
    if a.cmd == 'findings':
        q = urllib.parse.urlencode({k: v for k, v in dict(mission=a.mission, show=a.show, limit=a.limit).items() if v != ''})
        return out(*call(base, 'GET', '/challenge/admin/api/findings?' + q, token=token))
    if a.cmd == 'mission':
        if not re.fullmatch(r'[A-Za-z0-9-]{1,60}', a.ref):
            raise SystemExit('A mission is a number or a slug')
        return out(*call(base, 'GET', '/challenge/admin/api/missions/' + a.ref, token=token))
    body = payload(a.batch)
    if a.cmd == 'preview':
        body.pop('idempotency_key', None)
        return out(*call(base, 'POST', '/challenge/admin/api/preview', body, token))
    body['idempotency_key'] = a.key or body.get('idempotency_key') or 'skill-' + secrets.token_hex(12)
    print(f'idempotency key: {body["idempotency_key"]}', file=sys.stderr, flush=True)
    return out(*call(base, 'POST', '/challenge/admin/api/apply', body, token))


if __name__ == '__main__':
    main()
