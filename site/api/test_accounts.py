"""Contributor accounts over real HTTP: GitHub OAuth against a fake GitHub, anonymous credit, API keys on claim/submit,
required keys, key rotation, CSRF and sign-out."""
import json
import re
import tempfile
import threading
import unittest
import urllib.error
import urllib.parse
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from unittest.mock import patch

import accounts
import fake_agent
import server

HERE = Path(__file__).resolve().parent


class FakeGitHub(BaseHTTPRequestHandler):
    users = {'good-code': {'id': 4242, 'login': 'octo-cat'}, 'admin-code': {'id': 1222380, 'login': 'danduma'}}

    def log_message(self, *a):
        pass

    def reply(self, obj):
        data = json.dumps(obj).encode()
        self.send_response(200)
        self.send_header('Content-Type', 'application/json')
        self.send_header('Content-Length', str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def do_POST(self):
        form = urllib.parse.parse_qs(self.rfile.read(int(self.headers['Content-Length'])).decode())
        code = form['code'][0]
        ok = form['client_secret'][0] == 'shh' and code in self.users
        self.reply({'access_token': 'tok-' + code} if ok else {'error': 'bad_verification_code'})

    emails = {'good-code': [{'email': 'old@example.com', 'primary': False, 'verified': True},
                            {'email': 'octo@example.com', 'primary': True, 'verified': True}]}
    profiles = {'octo-cat': {'login': 'octo-cat', 'email': 'public@example.com'}, 'quiet': {'login': 'quiet', 'email': None}}

    def do_GET(self):
        if self.path.startswith('/users/'):
            return self.reply(self.profiles[self.path.removeprefix('/users/')])
        code = self.headers['Authorization'].removeprefix('Bearer tok-')
        self.reply(self.emails.get(code, []) if self.path == '/user/emails' else self.users[code])


class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *a, **k):
        return None


class Fixture(unittest.TestCase):
    def setUp(self):
        server.ratelimit.buckets = server.ratelimit.Buckets()   # every test talks from 127.0.0.1
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        server.DB_PATH = str(Path(self.tmp.name) / 'accounts.db')
        server.TASKS_DIR = HERE.parent / 'dist/challenge/tasks'
        server.init_db()
        self.gh = ThreadingHTTPServer(('127.0.0.1', 0), FakeGitHub)
        threading.Thread(target=self.gh.serve_forever, daemon=True).start()
        gh = f'http://127.0.0.1:{self.gh.server_port}'
        patch = dict(GITHUB_CLIENT_ID='cid', GITHUB_CLIENT_SECRET='shh', GITHUB_OAUTH=gh, GITHUB_API=gh)
        for k, v in patch.items():
            old = getattr(accounts, k)
            setattr(accounts, k, v)
            self.addCleanup(setattr, accounts, k, old)
        self.http = ThreadingHTTPServer(('127.0.0.1', 0), server.Handler)
        threading.Thread(target=self.http.serve_forever, daemon=True).start()
        self.base = f'http://127.0.0.1:{self.http.server_port}'
        server.BASE = self.base
        self.addCleanup(self.stop)

    def stop(self):
        for s in (self.http, self.gh):
            s.shutdown()
            s.server_close()

    def req(self, path, data=None, form=None, cookie=None, key=None, ip='10.1.0.1'):
        headers = {'X-Forwarded-For': ip}
        raw = None
        if data is not None:
            raw, headers['Content-Type'] = json.dumps(data).encode(), 'application/json'
        if form is not None:
            raw, headers['Content-Type'] = urllib.parse.urlencode(form).encode(), 'application/x-www-form-urlencoded'
        if cookie:
            headers['Cookie'] = cookie
        if key:
            headers['Authorization'] = 'Bearer ' + key
        opener = urllib.request.build_opener(NoRedirect)
        try:
            with opener.open(urllib.request.Request(self.base + path, data=raw, headers=headers)) as r:
                return r.status, r.read().decode(), r.headers
        except urllib.error.HTTPError as e:
            with e:
                return e.code, e.read().decode(), e.headers

    @staticmethod
    def cookies(headers):
        return {c.split('=', 1)[0]: c.split(';', 1)[0].split('=', 1)[1] for c in headers.get_all('Set-Cookie') or []}

    def github_signin(self, code='good-code', nxt=None):
        status, _, h = self.req('/challenge/auth/github' + (f'?next={nxt}' if nxt else ''))
        self.assertEqual(status, 303)
        loc = urllib.parse.urlsplit(h['Location'])
        q = urllib.parse.parse_qs(loc.query)
        self.assertEqual(q['client_id'], ['cid'])
        self.assertEqual(q['redirect_uri'], [self.base + '/challenge/auth/github/callback'])
        state = self.cookies(h)['lc_oauth']
        self.assertEqual(q['state'], [state])
        jar = f'lc_oauth={state}' + (f'; lc_next={self.cookies(h)["lc_next"]}' if nxt else '')
        status, _, h = self.req(f'/challenge/auth/github/callback?code={code}&state={state}', cookie=jar)
        self.assertEqual(status, 303)
        self.assertEqual(h['Location'], nxt if nxt and nxt.startswith('/challenge/') else '/challenge/account')
        self.assertEqual(self.cookies(h)['lc_in'], '2', 'static pages read lc_in to show "Dashboard"')
        self.assertTrue(all('Path=/;' in c for c in h.get_all('Set-Cookie') if c.startswith(('lc_user=', 'lc_in='))), 'session cookies are site-wide')
        self.assertNotIn('HttpOnly', [c for c in h.get_all('Set-Cookie') if c.startswith('lc_in=')][0])
        return 'lc_user=' + self.cookies(h)['lc_user']

    def key_from(self, cookie):
        status, body, _ = self.req('/challenge/account', cookie=cookie)
        self.assertEqual(status, 200)
        m = re.search(r'lck_[A-Za-z0-9_-]{20,}', body)
        return m and m.group(0), body

    def work(self, key=None, handle=None, ip='10.1.0.9'):
        code, body, _ = self.req('/challenge/api/work/claim', dict(caps=['web'], minutes=120, types=['hypothesize'], handle=handle, model='m'), key=key, ip=ip)
        claim = json.loads(body)
        if code != 201:
            return code, claim
        env = fake_agent.envelope(claim['task'], 'pass', 1)
        env.update(lease=claim['lease'], contributor=dict(handle=handle, model='m', agent='test', effort='high'))
        code, body, _ = self.req('/challenge/api/work/submit', env, ip=ip)  # key only on claim: the lease carries the account
        return code, json.loads(body)

class Accounts(Fixture):
    def test_github_signin_keeps_key_visible_and_credits_work(self):
        cookie = self.github_signin()
        key, body = self.key_from(cookie)
        self.assertTrue(key and 'octo-cat' in body)
        again, body = self.key_from(cookie)
        self.assertEqual(again, key, 'the full key remains visible after refresh')
        self.assertIn(key[:8], body)
        code, res = self.work(key=key, handle='someone-else')
        self.assertEqual(code, 201, res)
        with server.db() as c:
            row = c.execute('SELECT handle, account_id FROM work_submissions WHERE id=?', (res['id'],)).fetchone()
        self.assertEqual(row['handle'], 'octo-cat')
        self.assertIsNotNone(row['account_id'])
        # signing in again keeps the same account and key
        self.assertEqual(self.key_from(self.github_signin())[0], key)
        with server.db() as c:
            self.assertEqual(c.execute('SELECT COUNT(*) FROM accounts').fetchone()[0], 1)

    def test_signin_asks_for_email_and_stores_the_primary_verified_one(self):
        status, _, h = self.req('/challenge/auth/github')
        self.assertEqual(urllib.parse.parse_qs(urllib.parse.urlsplit(h['Location']).query)['scope'], ['user:email'])
        self.github_signin()
        self.github_signin('admin-code')   # no emails returned: stays empty
        with server.db() as c:
            got = dict(c.execute('SELECT github_login, email FROM accounts').fetchall())
        self.assertEqual(got, {'octo-cat': 'octo@example.com', 'danduma': None})

    def test_emails_cli_fills_gaps_from_public_profiles(self):
        with server.db() as c:
            for login in ('octo-cat', 'quiet'):
                accounts.github_account(c, hash(login) % 10**6, login)
        import contextlib, io
        out = io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(io.StringIO()):
            server.cli(['emails'])
        self.assertEqual(out.getvalue(), 'octo-cat\tpublic@example.com\n')

    def test_account_offers_one_continuous_invitation_with_the_key(self):
        import html
        import release_routes
        key, body = self.key_from(self.github_signin())
        page = html.unescape(body)
        line = release_routes.invitation(self.base, key)
        self.assertTrue(line.startswith(f'Read {self.base}/join.txt and contribute continuously'))
        self.assertIn(f'data-any="{line}"', page)
        self.assertEqual(re.findall(r'data-mode="(\w+)"', body), ['run', 'any'])
        for old in ('keep-going', 'Keep going', 'claim one', 'Quickstart', 'data-keep'):
            self.assertNotIn(old, page)
        status, guide, headers = self.req('/join.txt')
        self.assertEqual(status, 200)
        self.assertEqual(self.req('/challenge/join.txt')[1], guide)
        self.assertEqual(guide.encode(), (HERE.parent / 'dist/challenge/join.txt').read_bytes())
        self.assertNotIn(key, guide)

    def test_existing_hash_only_key_keeps_working_after_migration(self):
        cookie = self.github_signin()
        original, _ = self.key_from(cookie)
        with server.db() as c:
            c.execute('UPDATE accounts SET key_value=NULL')
            c.execute('UPDATE account_sessions SET new_key=NULL')
        visible, body = self.key_from(cookie)
        self.assertTrue(visible)
        self.assertEqual(self.key_from(cookie)[0], visible)
        self.assertIn('data-copy="1"', body)
        self.assertEqual(self.work(key=original)[0], 201)
        self.assertEqual(self.work(key=visible, ip='10.1.0.10')[0], 201)
        csrf = re.search(r'name="csrf" value="([^"]+)"', body).group(1)
        self.req('/challenge/account/key', form={'csrf': csrf}, cookie=cookie)
        self.assertEqual(self.work(key=original)[0], 401)
        self.assertEqual(self.work(key=visible)[0], 401)

    def test_oauth_state_and_bad_code_are_rejected(self):
        status, body, _ = self.req('/challenge/auth/github/callback?code=good-code&state=forged', cookie='lc_oauth=other')
        self.assertEqual(status, 400)
        _, _, h = self.req('/challenge/auth/github')
        state = self.cookies(h)['lc_oauth']
        status, body, _ = self.req(f'/challenge/auth/github/callback?code=nope&state={state}', cookie=f'lc_oauth={state}')
        self.assertEqual(status, 400)
        self.assertIn('GitHub did not confirm', body)

    def test_missing_and_bad_keys(self):
        self.github_signin()
        code, res = self.work(handle='Octo-Cat', ip='10.1.0.20')
        self.assertEqual(code, 401, res)
        code, res = self.work(key='lck_' + 'x' * 30, ip='10.1.0.21')
        self.assertEqual(code, 401, res)
        code, res = self.work(key='not-a-key', ip='10.1.0.22')
        self.assertEqual(code, 401, res)
        code, res = self.work(handle='anon-person', ip='10.1.0.23')
        self.assertEqual(code, 401, res)

    def test_account_changes_are_saved_before_the_reply(self):
        cookie = self.github_signin()
        key, body = self.key_from(cookie)
        csrf = re.search(r'name="csrf" value="([^"]+)"', body).group(1)
        seen, redirect = [], server.Handler.redirect

        def look(handler, location, cookies=()):
            with server.db() as c:   # what the browser's next request would find
                seen.append(tuple(c.execute('SELECT key_value, anonymous FROM accounts WHERE key_value IS NOT NULL').fetchone()))
            return redirect(handler, location, cookies)
        with patch.object(server.Handler, 'redirect', look):
            self.req('/challenge/account/key', form={'csrf': csrf}, cookie=cookie)
            self.req('/challenge/account/anonymous', form={'csrf': csrf, 'anonymous': '1'}, cookie=cookie)
        self.assertNotEqual(seen[0][0], key)
        self.assertEqual(seen[1][1], 1)

    def test_anonymous_credit_key_rotation_and_logout(self):
        cookie = self.github_signin()
        key, body = self.key_from(cookie)
        self.assertIn('Submit as anonymous', body)
        self.assertNotIn('name="handle"', body, 'GitHub accounts keep their GitHub username')
        csrf = re.search(r'name="csrf" value="([^"]+)"', body).group(1)
        self.assertEqual(self.req('/challenge/account/handle', form={'csrf': csrf, 'handle': 'someone-else'}, cookie=cookie)[0], 400)
        code, res = self.work(key=key)
        self.assertEqual(code, 201, res)
        self.req('/challenge/account/anonymous', form={'csrf': csrf, 'anonymous': '1'}, cookie=cookie)
        self.assertIn('Show octo-cat instead', self.key_from(cookie)[1])
        self.assertTrue(json.loads(self.req('/challenge/api/work/me', key=key)[1])['anonymous'])
        code, anon = self.work(key=key)
        self.assertEqual(code, 201, anon)
        with server.db() as c:
            handles = [c.execute('SELECT handle FROM work_submissions WHERE id=?', (i,)).fetchone()[0] for i in (res['id'], anon['id'])]
        self.assertEqual(handles, ['octo-cat', None])
        self.assertNotIn('octo-cat', self.req(f'/science/W-{anon["id"]:06d}')[1].split('<main', 1)[1])
        board = self.req('/challenge/leaderboard')[1]
        self.assertIn('<th scope="row">Anonymous</th>', board, 'anonymous work gets its own row')
        joins = self.req('/challenge/activity?type=people')[1].split('<table', 1)[1]
        self.assertNotIn('octo-cat', joins)
        self.assertIn('anonymous', joins)
        self.assertNotIn('People <b>', self.req('/challenge/activity?who=octo-cat')[1])
        self.req('/challenge/account/anonymous', form={'csrf': csrf, 'anonymous': '0'}, cookie=cookie)
        self.assertIn('Submit as anonymous', self.key_from(cookie)[1])
        self.assertNotIn('inbox', self.req('/challenge/auth/email', form={'email': 'a@b.co'})[1], 'email sign-in is gone')
        status, _, _ = self.req('/challenge/account/key', form={'csrf': 'wrong'}, cookie=cookie)
        self.assertEqual(self.key_from(cookie)[0], key, 'no rotation without CSRF')
        self.req('/challenge/account/key', form={'csrf': csrf}, cookie=cookie)
        new, _ = self.key_from(cookie)
        self.assertTrue(new and new != key)
        self.assertEqual(self.work(key=key)[0], 401, 'old key stops working')
        status, _, h = self.req('/challenge/account/logout', form={'csrf': csrf}, cookie=cookie)
        self.assertEqual(status, 303)
        self.assertEqual(self.cookies(h)['lc_in'], '')
        status, body, _ = self.req('/challenge/account', cookie=cookie)
        self.assertIn('Continue with GitHub', body)


class Roles(Fixture):
    """Roles, GitHub admin sign-in, the live dashboard and flood limits."""

    def test_admin_github_id_gets_admin_desk_and_live_dashboard(self):
        status, body, _ = self.req('/challenge/admin')
        self.assertIn('/challenge/auth/github?next=/challenge/admin', body)
        self.assertEqual(self.req('/challenge/admin/live.json')[0], 401)
        contributor = self.github_signin()
        self.assertIn('Maintainer sign-in', self.req('/challenge/admin', cookie=contributor)[1])
        self.assertEqual(self.req('/challenge/admin/live', cookie=contributor)[0], 200)   # the login page, not the dashboard
        self.assertNotIn('Tasks requested', self.req('/challenge/admin/live', cookie=contributor)[1])

        admin = self.github_signin('admin-code', nxt='/challenge/admin')
        status, desk, _ = self.req('/challenge/admin', cookie=admin)
        self.assertIn('Maintainer desk', desk)
        self.assertIn('/challenge/admin/live', desk)
        key, _ = self.key_from(self.github_signin())
        self.work(key=key, handle='octo-cat')
        status, body, h = self.req('/challenge/admin/live', cookie=admin)
        self.assertEqual(status, 200)
        self.assertIn('http-equiv="refresh"', body)
        self.assertIn('Tasks requested', body)
        self.assertIn('octo-cat', body)
        self.assertEqual(h['X-Robots-Tag'], 'noindex, nofollow')
        snap = json.loads(self.req('/challenge/admin/live.json', cookie=admin)[1])
        self.assertGreaterEqual(snap['totals']['claims']['day'], 1)
        self.assertGreaterEqual(snap['totals']['submissions']['day'], 1)
        self.assertEqual(len(snap['hourly']), 48)
        self.assertNotIn('ip_hash', json.dumps(snap))

        # Owner actions work with the account session's CSRF token, and roles can be changed.
        csrf = re.search(r'name="csrf" value="([^"]+)"', desk).group(1)
        status, _, h = self.req('/challenge/admin/action', form=dict(csrf=csrf, do='set_role', handle='octo-cat', role='researcher'), cookie=admin)
        self.assertEqual(status, 303, h)
        with server.db() as c:
            row = c.execute("SELECT role, seeder FROM accounts WHERE handle='octo-cat'").fetchone()
        self.assertEqual((row['role'], row['seeder']), ('researcher', 1))
        self.assertEqual(json.loads(self.req('/challenge/api/work/me', key=key)[1])['role'], 'researcher')
        self.assertEqual(self.req('/challenge/admin/action', form=dict(csrf='wrong', do='set_role', handle='octo-cat', role='admin'), cookie=admin)[0], 403)
        status, _, h = self.req('/challenge/admin/logout', form=dict(csrf=csrf), cookie=admin)
        self.assertEqual(status, 303)
        self.assertIn('Maintainer sign-in', self.req('/challenge/admin', cookie=admin)[1])

    def test_next_only_goes_to_challenge_pages(self):
        status, _, h = self.req('/challenge/auth/github?next=https://evil.example/')
        self.assertIn('lc_next=;', h.get_all('Set-Cookie')[1])

    def test_invites_and_seeder_flag_map_to_researcher(self):
        with server.db() as c:
            token = accounts.create_invite(c, 'Dr R', 1, 'cli')
            acct, _ = accounts.accept_invite(c, token, 'Dr R')
            self.assertEqual(acct['role'], 'researcher')
            accounts.set_seeder(c, 'Dr-R', on=False)
            self.assertEqual(c.execute("SELECT role FROM accounts WHERE handle='Dr-R'").fetchone()[0], 'contributor')
            self.assertRaises(accounts.wt.Invalid, accounts.set_role, c, 'Dr-R', 'superuser', 'cli')

    def test_rate_limits_answer_429_with_retry_after(self):
        server.ratelimit.buckets = server.ratelimit.Buckets({'read': (60, 3), 'write': (60, 2), 'auth': (60, 1)})
        codes = [self.req('/challenge/problems', ip='10.9.9.9')[0] for _ in range(4)]
        self.assertEqual(codes[:3], [200, 200, 200])
        status, body, h = self.req('/challenge/problems', ip='10.9.9.9')
        self.assertEqual(status, 429)
        self.assertGreaterEqual(int(h['Retry-After']), 1)
        self.assertEqual(self.req('/challenge/problems', ip='10.9.9.10')[0], 200)   # other addresses are unaffected
        self.assertEqual(self.req('/challenge/api/health', ip='10.9.9.9')[0], 200)  # health checks are never limited
        self.assertEqual(self.req('/challenge/admin/login', form=dict(token='x'), ip='10.9.9.11')[0], 403)
        self.assertEqual(self.req('/challenge/admin/login', form=dict(token='x'), ip='10.9.9.11')[0], 429)
        self.assertGreaterEqual(server.ratelimit.traffic.total('limited'), 2)


class Limits(unittest.TestCase):
    def test_bucket_refills_over_time(self):
        t = [0.0]
        b = server.ratelimit.Buckets({'read': (60, 2)}, clock=lambda: t[0])
        self.assertEqual([b.take('read', 'a') for _ in range(3)], [0, 0, 1])
        t[0] += 1.0
        self.assertEqual(b.take('read', 'a'), 0)
        t[0] += 120
        b.take('read', 'b')
        self.assertNotIn(('read', 'a'), b.state)   # full buckets are swept

    def test_tiers(self):
        tier = server.ratelimit.tier
        self.assertIsNone(tier('GET', '/challenge/api/health'))
        self.assertEqual(tier('POST', '/challenge/api/work/claim'), 'write')
        self.assertEqual(tier('POST', '/challenge/admin/login'), 'auth')
        self.assertEqual(tier('GET', '/challenge/auth/github'), 'auth')
        self.assertEqual(tier('GET', '/challenge/auth/email/verify'), 'read')
        self.assertEqual(tier('GET', '/challenge/queue'), 'read')

class AgentLimits(Fixture):
    def test_api_allowances(self):
        with server.db() as c:
            key = accounts.set_seeder(c, 'agent-test', create=True)
            account = accounts.by_key(c, 'Bearer ' + key)
        limits = dict(server.ratelimit.TIERS, public_api=(60,1), agent_api=(60,2))
        server.ratelimit.buckets = server.ratelimit.Buckets(limits, clock=lambda: 0)
        url = '/challenge/api/work/types'
        self.assertEqual(self.req(url)[0], 200)
        self.assertEqual(self.req(url)[0], 429)
        self.assertEqual(self.req('/challenge/problems')[0], 200)
        self.assertEqual(self.req(url, key=key)[0], 200)
        self.assertEqual(self.req(url, key=key, ip='10.1.0.2')[0], 200)
        with server.db() as c:
            new = accounts.new_key(c, account['id'])
        self.assertEqual(self.req(url, key=key)[0], 401)
        status, _, headers = self.req(url, key=new)
        self.assertEqual(status, 429)
        self.assertEqual(headers['Retry-After'], '1')
        self.assertEqual(self.req('/mcp',data={})[0],429)
        self.assertEqual(self.req('/api/kb/stats')[0],429)
        self.assertEqual(self.req('/challenge/api/work/claim',data={})[0],401)
        self.assertNotIn(key, repr(server.ratelimit.buckets.state))

    def test_account_read_scope(self):
        with server.db() as c:
            key = accounts.set_seeder(c, 'api-reader', create=True)
            c.execute("UPDATE accounts SET role='contributor' WHERE handle='api-reader'")
        for url in ('/challenge/api/work/types','/challenge/api/work/me'):
            self.assertEqual(self.req(url, key=key)[0], 200)
        self.assertEqual(self.req('/challenge/api/work/me')[0], 401)
        self.assertEqual(self.req('/api/kb/stats', key='lck_'+'z'*32)[0], 401)
        self.assertEqual(self.req('/mcp', key='bad', data={})[0], 401)
        self.assertEqual(self.req('/challenge/api/work/types',key='bad')[0],401)
        with server.db() as c:
            self.assertEqual(accounts.by_key(c,'Bearer '+key)['role'], 'contributor')
