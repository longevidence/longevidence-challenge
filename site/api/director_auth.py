"""Director sign-in for the research director skill: GitHub device flow from the terminal, like `gh auth login`.

  POST /challenge/auth/device/start  {"label": "laptop · Claude Code"}  -> {device_id, user_code, verification_uri, interval, expires_in}
  POST /challenge/auth/device/poll   {"device_id": "..."}              -> 202 {status: "pending", interval} | 200 {status: "done", credential, ...}
  POST /challenge/account/director/revoke   (account page form, session + CSRF)

The person approves the code on GitHub; the service then issues a director credential (lcd_...) tied to their account.
Only its hash is stored. It acts with the holder's current role, read on every request, so a role change or a revoke
takes effect at once. It is sent as `Authorization: Bearer lcd_...` to /challenge/admin/api/* only.
GitHub endpoints come from accounts.GITHUB_OAUTH / GITHUB_API (LC_GITHUB_OAUTH_BASE, LC_GITHUB_API_BASE), so tests can
point them at a local server. The OAuth app (LC_GITHUB_CLIENT_ID) needs "Enable Device Flow" switched on at GitHub.
"""
import html
import json
import re
import secrets
import sys
import urllib.parse
import urllib.request

import accounts
import engine
import mission_events
import work_types as wt

E = html.escape
CRED = re.compile(r'^lcd_[A-Za-z0-9_-]{30,80}$')
DEVICE = re.compile(r'^[A-Za-z0-9_-]{20,80}$')
GRANT = 'urn:ietf:params:oauth:grant-type:device_code'


def migrate(c):
    c.execute('''CREATE TABLE IF NOT EXISTS director_devices(poll_hash TEXT PRIMARY KEY, device_code TEXT NOT NULL, user_code TEXT NOT NULL,
                 verification_uri TEXT NOT NULL, interval INTEGER NOT NULL DEFAULT 5, label TEXT, expires_at TEXT NOT NULL, created_at TEXT NOT NULL)''')
    c.execute('''CREATE TABLE IF NOT EXISTS director_credentials(id INTEGER PRIMARY KEY AUTOINCREMENT, account_id INTEGER NOT NULL REFERENCES accounts(id),
                 token_hash TEXT UNIQUE NOT NULL, hint TEXT NOT NULL, label TEXT, created_at TEXT NOT NULL, last_used_at TEXT,
                 revoked_at TEXT, revoked_by TEXT)''')
    c.execute('CREATE INDEX IF NOT EXISTS director_cred_account ON director_credentials(account_id, revoked_at)')


def _github(path, form):
    req = urllib.request.Request(accounts.GITHUB_OAUTH + path, data=urllib.parse.urlencode(form).encode(),
                                 headers={'Accept': 'application/json', 'User-Agent': 'longevidence-challenge'})
    with urllib.request.urlopen(req, timeout=10) as r:
        return json.loads(r.read().decode())


def _github_user(token):
    req = urllib.request.Request(accounts.GITHUB_API + '/user', headers={'Accept': 'application/json', 'User-Agent': 'longevidence-challenge',
                                                                       'Authorization': 'Bearer ' + token})
    with urllib.request.urlopen(req, timeout=10) as r:
        user = json.loads(r.read().decode())
    if not isinstance(user.get('id'), int) or not user.get('login'):
        raise engine.Rejected('GitHub did not return a user. Start again.', 502)
    return user['id'], user['login']


# ---------- device flow ----------

def start(db, label=None):
    """Ask GitHub for a device code. Returns what the terminal shows; the GitHub device code stays here."""
    if not accounts.GITHUB_CLIENT_ID:
        raise engine.Rejected('GitHub sign-in isn’t switched on for this service.', 503)
    label = wt.text(label, 'label', 80, False)
    try:
        r = _github('/login/device/code', {'client_id': accounts.GITHUB_CLIENT_ID, 'scope': ''})
    except (OSError, ValueError) as exc:
        sys.stderr.write(f'github device code failed {exc!r}\n')
        raise engine.Rejected('We couldn’t reach GitHub. Try again in a minute.', 502)
    if not r.get('device_code') or not r.get('user_code'):
        raise engine.Rejected('GitHub did not start the sign-in: ' + str(r.get('error_description') or r.get('error') or 'no code'), 502)
    poll = secrets.token_urlsafe(32)
    expires = max(60, min(int(r.get('expires_in') or 900), 1800))
    interval = max(1, min(int(r.get('interval') or 5), 60))
    with db() as c:
        c.execute('DELETE FROM director_devices WHERE expires_at<?', (engine.now(),))
        c.execute('INSERT INTO director_devices VALUES(?,?,?,?,?,?,?,?)', (engine.token_hash(poll), r['device_code'], r['user_code'],
                  r.get('verification_uri') or 'https://github.com/login/device', interval, label, engine.later(expires / 60), engine.now()))
    return dict(device_id=poll, user_code=r['user_code'], verification_uri=r.get('verification_uri') or 'https://github.com/login/device',
                interval=interval, expires_in=expires)


def poll(db, device_id):
    """(code, body): 202 while the person hasn't approved yet, 200 with the credential once they have."""
    if not isinstance(device_id, str) or not DEVICE.match(device_id):
        raise wt.Invalid('device_id is required')
    with db() as c:
        row = c.execute('SELECT * FROM director_devices WHERE poll_hash=? AND expires_at>?', (engine.token_hash(device_id), engine.now())).fetchone()
    if not row:
        raise engine.Rejected('This sign-in code expired or was already used. Start again.', 410)
    try:
        r = _github('/login/oauth/access_token', {'client_id': accounts.GITHUB_CLIENT_ID, 'device_code': row['device_code'], 'grant_type': GRANT})
        if r.get('access_token'):
            gh_id, login = _github_user(r['access_token'])
    except (OSError, ValueError) as exc:
        sys.stderr.write(f'github device poll failed {exc!r}\n')
        raise engine.Rejected('We couldn’t reach GitHub. Keep polling.', 502)
    error = r.get('error')
    if error in ('authorization_pending', 'slow_down'):
        interval = row['interval'] + (5 if error == 'slow_down' else 0)
        if error == 'slow_down':
            with db() as c:
                c.execute('UPDATE director_devices SET interval=? WHERE poll_hash=?', (interval, row['poll_hash']))
        return 202, dict(status='pending', interval=interval)
    with db() as c:
        c.execute('DELETE FROM director_devices WHERE poll_hash=?', (row['poll_hash'],))
    if error == 'access_denied':
        raise engine.Rejected('The sign-in was declined on GitHub.', 403)
    if error or not r.get('access_token'):
        raise engine.Rejected('GitHub did not confirm the sign-in (' + str(error or 'no token') + '). Start again.', 410)
    with db() as c:
        c.execute('BEGIN IMMEDIATE')
        account, _ = accounts.github_account(c, gh_id, login)
        token = issue(c, account['id'], row['label'])
        account = c.execute('SELECT * FROM accounts WHERE id=?', (account['id'],)).fetchone()
        out = dict(status='done', credential=token, handle=account['handle'], role=account['role'], areas=accounts.areas(c, account['id']))
    return 200, out


def issue(c, account_id, label=None, actor=None):
    token = 'lcd_' + secrets.token_urlsafe(36)
    hint = token[:8] + '…' + token[-4:]
    cur = c.execute('INSERT INTO director_credentials(account_id,token_hash,hint,label,created_at) VALUES(?,?,?,?,?)',
                    (account_id, engine.token_hash(token), hint, label, engine.now()))
    handle = c.execute('SELECT handle FROM accounts WHERE id=?', (account_id,)).fetchone()[0]
    mission_events.record(c, 'director.signin', actor or handle, account_id=account_id, channel='skill', entity=('account', account_id),
                          after=dict(credential=cur.lastrowid, hint=hint, label=label))
    return token


# ---------- use ----------

def authenticate(c, header):
    """(account, credential) for `Authorization: Bearer lcd_...`. The account row is read fresh, so the current role applies."""
    scheme, _, token = (header or '').strip().partition(' ')
    token = token.strip()
    if scheme.lower() != 'bearer' or not token:
        raise engine.Rejected('Sign in with the research director skill first: python3 scripts/director.py login', 401)
    if token.startswith('lck_'):
        raise engine.Rejected('Research API keys can’t steer. Sign in with the research director skill: python3 scripts/director.py login', 403)
    if not CRED.match(token):
        raise engine.Rejected('That sign-in is not valid. Run: python3 scripts/director.py login', 401)
    cred = c.execute('SELECT * FROM director_credentials WHERE token_hash=?', (engine.token_hash(token),)).fetchone()
    if not cred:
        raise engine.Rejected('That sign-in is not valid. Run: python3 scripts/director.py login', 401)
    if cred['revoked_at']:
        raise engine.Rejected('This sign-in was revoked. Run: python3 scripts/director.py login', 401)
    account = c.execute('SELECT * FROM accounts WHERE id=?', (cred['account_id'],)).fetchone()
    if not account:
        raise engine.Rejected('This sign-in has no account any more.', 401)
    c.execute('UPDATE director_credentials SET last_used_at=? WHERE id=?', (engine.now(), cred['id']))
    return account, cred


def credentials(c, account_id, include_revoked=False):
    """Director sign-ins of one account, newest first (for the People page and the account page)."""
    return [dict(r) for r in c.execute('SELECT id, hint, label, created_at, last_used_at, revoked_at, revoked_by FROM director_credentials '
                                        'WHERE account_id=? AND (? OR revoked_at IS NULL) ORDER BY id DESC', (account_id, int(include_revoked)))]


def revoke(c, credential_id, actor, *, account_id=None, channel='web', reason=None, holder=None):
    """Revoke one sign-in. holder limits it to that account's own sign-ins (the account page and logout)."""
    row = c.execute('SELECT * FROM director_credentials WHERE id=?', (int(credential_id),)).fetchone()
    if not row or (holder is not None and row['account_id'] != holder):
        raise engine.Rejected('No such sign-in', 404)
    if row['revoked_at']:
        return row['account_id']
    c.execute('UPDATE director_credentials SET revoked_at=?, revoked_by=? WHERE id=?', (engine.now(), actor, row['id']))
    mission_events.record(c, 'director.revoked', actor, account_id=account_id, channel=channel, entity=('account', row['account_id']),
                          reason=reason, before=dict(credential=row['id'], hint=row['hint'], label=row['label']), after=dict(revoked=True))
    return row['account_id']


def account_section(c, sess):
    """'Research director sign-ins' for the account page: each sign-in with last use and a revoke button (empty when there are none)."""
    rows = credentials(c, sess['id'])
    if not rows:
        return ''
    items = ''.join(f'''<li><span class="mono">{E(r['hint'])}</span> {E(r['label'] or '')} · signed in {E(r['created_at'][:10])} ·
last used {E((r['last_used_at'] or 'never')[:16].replace('T', ' '))}
<form method="post" action="/challenge/account/director/revoke"><input type="hidden" name="csrf" value="{E(sess['csrf'])}">
<input type="hidden" name="credential" value="{r['id']}"><button class="btn btn-sm btn-outline" type="submit">Revoke</button></form></li>''' for r in rows)
    return f'<section class="ui-card" id="director-signins"><div class="ui-card-head"><h2 class="ui-card-title">Research director sign-ins</h2></div><div class="ui-card-body"><ul class="admin-list">{items}</ul></div></section>'


# ---------- routes ----------

def _server(h):
    return sys.modules[type(h).__module__]


def _start(h, match, query):
    body = h.json_body(4096) or {}
    if not isinstance(body, dict):
        raise wt.Invalid('Send a JSON object')
    h.send(200, start(_server(h).db, body.get('label')))


def _poll(h, match, query):
    body = h.json_body(4096) or {}
    code, out = poll(_server(h).db, body.get('device_id') if isinstance(body, dict) else None)
    h.send(code, out)


def _revoke_own(h, match, query):
    srv = _server(h)
    form = urllib.parse.parse_qs(h.read_body(4096).decode('utf-8', 'replace'))
    with srv.db() as c:
        sess = accounts.session(c, h.cookie('lc_user'))
        if not sess or not secrets.compare_digest((form.get('csrf') or [''])[0], sess['csrf']):
            return h.redirect('/challenge/account')
        try:
            revoke(c, int((form.get('credential') or ['0'])[0] or 0), sess['handle'], account_id=sess['id'], holder=sess['id'], reason='revoked from the account page')
        except (ValueError, engine.Rejected):
            return h.redirect('/challenge/account?msg=No+such+sign-in.')
    h.redirect('/challenge/account?msg=Sign-in+revoked.')


ROUTES = [
    ('POST', r'/challenge/auth/device/start', _start),
    ('POST', r'/challenge/auth/device/poll', _poll),
    ('POST', r'/challenge/account/director/revoke', _revoke_own),
]
