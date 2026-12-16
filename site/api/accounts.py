"""Contributor accounts: GitHub sign-in, each with one research submission API key.
Researchers invited by link get a key-only account.

Agents send the key as `Authorization: Bearer lck_...` on /api/work/claim and /api/work/submit.
Claims and submissions need the key; the lease from a keyed claim carries the account to submit.

Config (environment):
  LC_GITHUB_CLIENT_ID, LC_GITHUB_CLIENT_SECRET   GitHub OAuth app (callback: <LC_BASE>/challenge/auth/github/callback)
  LC_ADMIN_GITHUB_IDS                            comma-separated GitHub user ids that sign in as admin (default: danduma)

One list of accounts, all signed in with GitHub. Roles:
  contributor  donates agents and researches (everyone)
  researcher   also adds questions, by form or API
  steward      steers everything inside named problem areas (account_areas): missions, priorities within the area,
               pauses, checks and decisions, from the admin desk or the research director skill
  admin        steers everything, splits agent time between areas and manages people
Research API keys (lck_) never steer; the director skill has its own sign-in (director_auth.py).
Each account either shows its handle on its work or appears as "anonymous" (the `anonymous` flag).
"""
import json, os, re, secrets, urllib.parse, urllib.request

import engine
import mission_events
import work_types as wt

GITHUB_CLIENT_ID = os.environ.get('LC_GITHUB_CLIENT_ID', '')
GITHUB_CLIENT_SECRET = os.environ.get('LC_GITHUB_CLIENT_SECRET', '')
GITHUB_OAUTH = os.environ.get('LC_GITHUB_OAUTH_BASE', 'https://github.com').rstrip('/')
GITHUB_API = os.environ.get('LC_GITHUB_API_BASE', 'https://api.github.com').rstrip('/')

HANDLE = re.compile(r'^[A-Za-z0-9_.\-]{2,40}$')
KEY = re.compile(r'^lck_[A-Za-z0-9_-]{20,60}$')
SESSION_HOURS = 24 * 30
ROLES = ('contributor', 'researcher', 'steward', 'admin')
ADMIN_GITHUB_IDS = {int(x) for x in os.environ.get('LC_ADMIN_GITHUB_IDS', '1222380').replace(' ', '').split(',') if x.isdigit()}


def github_ready():
    return bool(GITHUB_CLIENT_ID and GITHUB_CLIENT_SECRET)


def migrate(c):
    c.executescript('''
    CREATE TABLE IF NOT EXISTS accounts(id INTEGER PRIMARY KEY AUTOINCREMENT, handle TEXT NOT NULL UNIQUE COLLATE NOCASE,
      github_id INTEGER UNIQUE, github_login TEXT, email TEXT UNIQUE COLLATE NOCASE, key_hash TEXT UNIQUE, key_hint TEXT,
      created_at TEXT NOT NULL, last_used_at TEXT);
    CREATE TABLE IF NOT EXISTS account_sessions(id_hash TEXT PRIMARY KEY, account_id INTEGER NOT NULL, csrf TEXT NOT NULL,
      new_key TEXT, expires_at TEXT NOT NULL);
    DROP TABLE IF EXISTS email_links;
    ''')
    for table in ('leases', 'work_submissions'):
        cols = {r[1] for r in c.execute(f'PRAGMA table_info({table})')}
        if 'account_id' not in cols:
            c.execute(f'ALTER TABLE {table} ADD COLUMN account_id INTEGER')
    c.execute('''CREATE TABLE IF NOT EXISTS invites(token_hash TEXT PRIMARY KEY, label TEXT, uses_left INTEGER NOT NULL, created_by TEXT,
                 created_at TEXT NOT NULL)''')
    if 'seeder' not in {r[1] for r in c.execute('PRAGMA table_info(accounts)')}:
        c.execute('ALTER TABLE accounts ADD COLUMN seeder INTEGER NOT NULL DEFAULT 0')   # may add questions through the API
    cols = {r[1] for r in c.execute('PRAGMA table_info(accounts)')}
    for column in ('key_value', 'legacy_key_hash'):
        if column not in cols:
            c.execute(f'ALTER TABLE accounts ADD COLUMN {column} TEXT')
    if 'anonymous' not in cols:
        c.execute('ALTER TABLE accounts ADD COLUMN anonymous INTEGER NOT NULL DEFAULT 0')   # credit work to "anonymous" instead of the handle
    if 'role' not in cols:
        c.execute("ALTER TABLE accounts ADD COLUMN role TEXT NOT NULL DEFAULT 'contributor'")
        c.execute("UPDATE accounts SET role='researcher' WHERE seeder=1")
    # GitHub accounts are credited under their GitHub username (or as anonymous).
    c.execute('''UPDATE accounts SET handle=github_login WHERE github_login IS NOT NULL AND handle<>github_login
                 AND NOT EXISTS(SELECT 1 FROM accounts b WHERE b.handle=accounts.github_login COLLATE NOCASE AND b.id<>accounts.id)''')
    if ADMIN_GITHUB_IDS:
        q = ','.join('?' * len(ADMIN_GITHUB_IDS))
        c.execute(f"UPDATE accounts SET role='admin', seeder=1 WHERE github_id IN ({q}) AND role<>'admin'", sorted(ADMIN_GITHUB_IDS))
    c.execute('''CREATE TABLE IF NOT EXISTS account_areas(account_id INTEGER NOT NULL REFERENCES accounts(id), problem_id TEXT NOT NULL,
                 granted_by TEXT, created_at TEXT NOT NULL, PRIMARY KEY(account_id, problem_id))''')
    c.execute('''CREATE TABLE IF NOT EXISTS steward_requests(id INTEGER PRIMARY KEY AUTOINCREMENT, account_id INTEGER NOT NULL REFERENCES accounts(id),
                 problem_id TEXT NOT NULL, note TEXT NOT NULL DEFAULT '', status TEXT NOT NULL DEFAULT 'pending', decided_by TEXT,
                 decision_note TEXT, created_at TEXT NOT NULL, decided_at TEXT)''')
    c.execute("CREATE INDEX IF NOT EXISTS steward_request_status ON steward_requests(status, problem_id)")
    mission_events.migrate(c)
    _fold_admins(c)


def _fold_admins(c):
    """The old admins table (pasted lca_ tokens) folds into accounts. A row whose handle matches an account's GitHub login
    (or handle) gives that account the admin or steward role and its problem areas, then leaves the table. Rows with no
    matching account stay listed on the People page until that person signs in. Token sessions end."""
    tables = {r[0] for r in c.execute("SELECT name FROM sqlite_master WHERE type='table' AND name IN ('admins','admin_sessions')")}
    if 'admin_sessions' in tables:
        c.execute('DELETE FROM admin_sessions')
    if 'admins' not in tables:
        return
    for a in c.execute('SELECT * FROM admins WHERE disabled=0').fetchall():
        acct = (c.execute('SELECT * FROM accounts WHERE github_login=? COLLATE NOCASE', (a['handle'],)).fetchone()
                or c.execute('SELECT * FROM accounts WHERE handle=?', (a['handle'],)).fetchone())
        if not acct:
            continue
        role = 'admin' if a['role'] == 'owner' else 'steward'
        if acct['role'] not in ('admin', role):
            c.execute('UPDATE accounts SET role=?, seeder=1 WHERE id=?', (role, acct['id']))
            mission_events.record(c, 'account.role', 'system', entity=('account', acct['id']), reason='moved from the old maintainer list',
                                  before=dict(role=acct['role']), after=dict(role=role))
        scopes = [s for s in json.loads(a['scopes_json'] or '[]') if s != '*']
        if role == 'steward' and scopes:
            before = areas(c, acct['id'])
            for pid in scopes:
                c.execute('INSERT OR IGNORE INTO account_areas(account_id,problem_id,granted_by,created_at) VALUES(?,?,?,?)',
                          (acct['id'], pid, 'system', engine.now()))
            mission_events.record(c, 'account.areas', 'system', entity=('account', acct['id']), reason='moved from the old maintainer list',
                                  before=dict(areas=before), after=dict(areas=areas(c, acct['id'])))
        c.execute('DELETE FROM admins WHERE handle=?', (a['handle'],))


def legacy_admins(c):
    """Rows left in the old maintainer list that matched no account yet."""
    if not c.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='admins'").fetchone():
        return []
    return c.execute('SELECT handle, role, scopes_json FROM admins WHERE disabled=0 ORDER BY handle').fetchall()


# ---------- roles ----------

def is_admin(account):
    return bool(account) and account['role'] == 'admin'


def areas(c, account_id):
    """Problem ids a steward looks after."""
    return [r[0] for r in c.execute('SELECT problem_id FROM account_areas WHERE account_id=? ORDER BY problem_id', (account_id,))]


def scopes(c, account):
    """None means every problem (admins); otherwise the set of problem ids this account can steer (empty for most people)."""
    if is_admin(account):
        return None
    if account and account['role'] == 'steward':
        return set(areas(c, account['id']))
    return set()


def can_steer(c, account, problem_id):
    if is_admin(account):
        return True
    return (bool(account) and account['role'] == 'steward' and problem_id is not None and
            c.execute('SELECT 1 FROM account_areas WHERE account_id=? AND problem_id=?', (account['id'], problem_id)).fetchone() is not None)


def find(c, who):
    """An account by id or handle (a leading @ is fine)."""
    if isinstance(who, int) or (isinstance(who, str) and who.strip().isdigit()):
        return c.execute('SELECT * FROM accounts WHERE id=?', (int(who),)).fetchone()
    return c.execute('SELECT * FROM accounts WHERE handle=?', ((who or '').strip().lstrip('@'),)).fetchone()


def set_role(c, handle, role, actor, *, account_id=None, channel='cli', reason=None):
    """Researchers, stewards and admins can add questions through the API too (the seeder flag follows the role)."""
    if role not in ROLES:
        raise wt.Invalid('Role must be one of: ' + ', '.join(ROLES))
    row = find(c, handle)
    if not row:
        raise wt.Invalid('No account with that handle. They sign in once first.')
    if row['role'] == 'admin' and role != 'admin' and not c.execute("SELECT 1 FROM accounts WHERE role='admin' AND id<>?", (row['id'],)).fetchone():
        raise wt.Invalid('This is the last admin. Make someone else an admin first.')
    c.execute('UPDATE accounts SET role=?, seeder=? WHERE id=?', (role, int(role != 'contributor'), row['id']))
    if row['role'] != role:
        mission_events.record(c, 'account.role', actor, account_id=account_id, channel=channel, entity=('account', row['id']), reason=reason,
                              before=dict(role=row['role']), after=dict(role=role), public=True, handle=row['handle'], role=role)
    return row['id']


def set_areas(c, who, problem_ids, actor, *, account_id=None, channel='web', reason=None):
    """Replace the problem areas a steward looks after. Returns the new list."""
    row = find(c, who)
    if not row:
        raise wt.Invalid('No such account')
    wanted = sorted({p.strip() for p in problem_ids if p and p.strip()})
    known = {r[0] for r in c.execute('SELECT id FROM problems')}
    unknown = [p for p in wanted if p not in known]
    if unknown:
        raise wt.Invalid('No problem area ' + ', '.join(unknown))
    before = areas(c, row['id'])
    if before == wanted:
        return before
    c.execute('DELETE FROM account_areas WHERE account_id=?', (row['id'],))
    for pid in wanted:
        c.execute('INSERT INTO account_areas(account_id,problem_id,granted_by,created_at) VALUES(?,?,?,?)', (row['id'], pid, actor, engine.now()))
    mission_events.record(c, 'account.areas', actor, account_id=account_id, channel=channel, entity=('account', row['id']), reason=reason,
                          before=dict(areas=before), after=dict(areas=wanted))
    return wanted


def add_area(c, account_id, problem_id, actor, *, channel='skill', request_id=None, reason=None):
    """Add a problem area to someone's stewardship and make them a steward if they weren't one. Used when someone creates
    an area and when an admin approves a steward request."""
    row = c.execute('SELECT * FROM accounts WHERE id=?', (account_id,)).fetchone()
    if not row or row['role'] == 'admin':
        return
    before = areas(c, account_id)
    c.execute('INSERT OR IGNORE INTO account_areas(account_id,problem_id,granted_by,created_at) VALUES(?,?,?,?)', (account_id, problem_id, actor, engine.now()))
    mission_events.record(c, 'account.areas', actor, account_id=account_id, channel=channel, scope=problem_id, entity=('account', account_id),
                          request_id=request_id, reason=reason, before=dict(areas=before), after=dict(areas=areas(c, account_id)))
    if row['role'] != 'steward':
        c.execute("UPDATE accounts SET role='steward', seeder=1 WHERE id=?", (account_id,))
        mission_events.record(c, 'account.role', actor, account_id=account_id, channel=channel, scope=problem_id, entity=('account', account_id),
                              request_id=request_id, reason=reason, before=dict(role=row['role']), after=dict(role='steward'),
                              public=True, handle=row['handle'], role='steward')


adopt_problem = add_area


def steward_requests(c, status='pending', account_id=None):
    rows = c.execute('''SELECT r.*, a.handle, a.anonymous, p.title problem_title FROM steward_requests r JOIN accounts a ON a.id=r.account_id
                        LEFT JOIN problems p ON p.id=r.problem_id WHERE (? IS NULL OR r.status=?) AND (? IS NULL OR r.account_id=?)
                        ORDER BY r.id DESC LIMIT 200''', (status, status, account_id, account_id)).fetchall()
    return [dict(id=r['id'], handle=r['handle'], shown_as='anonymous' if r['anonymous'] else r['handle'], problem=r['problem_id'],
                 problem_title=r['problem_title'], note=r['note'], status=r['status'], decided_by=r['decided_by'],
                 decision_note=r['decision_note'], created_at=r['created_at'], decided_at=r['decided_at']) for r in rows]


# ---------- keys ----------

def new_key(c, account_id):
    """Issue a fresh, retrievable key and revoke all previously issued keys."""
    key = 'lck_' + secrets.token_urlsafe(30)
    c.execute('UPDATE accounts SET key_hash=?, key_hint=?, key_value=?, legacy_key_hash=NULL WHERE id=?',
              (engine.token_hash(key), key[:8] + '…' + key[-4:], key, account_id))
    return key


def by_key(c, header, *, record_usage=True):
    """Resolve an Authorization header. None when absent; Rejected when present but wrong."""
    if not header:
        return None
    scheme, _, key = header.strip().partition(' ')
    key = key.strip()
    if scheme.lower() != 'bearer' or not KEY.match(key):
        raise engine.Rejected('Authorization must be "Bearer lck_..." with your API key from https://longevidence.org/challenge/account', 401)
    hashed = engine.token_hash(key)
    row = c.execute('SELECT * FROM accounts WHERE key_hash=? OR legacy_key_hash=?', (hashed, hashed)).fetchone()
    if not row:
        raise engine.Rejected('That API key is not valid. Get a new one at https://longevidence.org/challenge/account', 401)
    if not record_usage:
        return row
    c.execute('UPDATE accounts SET last_used_at=? WHERE id=?', (engine.now(), row['id']))
    if not row['key_value'] and row['key_hash'] == hashed:
        c.execute('UPDATE accounts SET key_value=? WHERE id=? AND key_value IS NULL', (key, row['id']))
    return row


def set_seeder(c, handle, on=True, create=False):
    """Give or remove API access for adding questions. With create, make a key-only account (for an organization) first.
    Returns the plaintext key when one was issued."""
    handle = (handle or '').strip().lstrip('@')
    row = c.execute('SELECT * FROM accounts WHERE handle=?', (handle,)).fetchone()
    key = None
    if not row:
        if not create:
            raise wt.Invalid('No account with that handle. They sign in once first, or pass --create for a key-only account.')
        if not HANDLE.match(handle):
            raise wt.Invalid('Handles use 2–40 letters, numbers, _ . or -')
        cur = c.execute('INSERT INTO accounts(handle,created_at) VALUES(?,?)', (handle, engine.now()))
        key = new_key(c, cur.lastrowid)
        engine.event(c, 'account.created', handle, via='operator')
    if c.execute('SELECT role FROM accounts WHERE handle=?', (handle,)).fetchone()['role'] in ('contributor', 'researcher'):
        set_role(c, handle, 'researcher' if on else 'contributor', 'operator')
    return key


# ---------- researcher invites ----------

def create_invite(c, label, uses, by):
    """An invite link for researchers. Whoever opens it picks a name and gets an account that can add questions, by form or API."""
    token = 'lci_' + secrets.token_urlsafe(18)
    c.execute('INSERT INTO invites VALUES(?,?,?,?,?)', (engine.token_hash(token), (label or '').strip()[:80] or None, max(1, min(500, int(uses or 1))), by, engine.now()))
    engine.event(c, 'invite.created', by, label=label, uses=uses)
    return token


def invite(c, token):
    return c.execute('SELECT * FROM invites WHERE token_hash=? AND uses_left>0', (engine.token_hash(token or ''),)).fetchone()


def accept_invite(c, token, name):
    """Returns (account row, plaintext key). The key signs them back in later and works with the API."""
    inv = invite(c, token)
    if not inv:
        raise engine.Rejected('This invite link has been used or is not valid. Ask for a new one.', 404)
    handle = re.sub(r'\s+', '-', (name or '').strip().lstrip('@'))
    if not HANDLE.match(handle):
        raise wt.Invalid('Use 2–40 letters, numbers, spaces, _ . or - for your name')
    if c.execute('SELECT 1 FROM accounts WHERE handle=?', (handle,)).fetchone():
        raise wt.Invalid('That name is taken. Add an initial or your lab.')
    cur = c.execute("INSERT INTO accounts(handle,seeder,role,created_at) VALUES(?,1,'researcher',?)", (handle, engine.now()))
    key = new_key(c, cur.lastrowid)
    c.execute('UPDATE invites SET uses_left=uses_left-1 WHERE token_hash=?', (inv['token_hash'],))
    engine.event(c, 'account.created', handle, via='invite', invite=inv['label'])
    return c.execute('SELECT * FROM accounts WHERE id=?', (cur.lastrowid,)).fetchone(), key


# ---------- accounts ----------

def _free_handle(c, wanted):
    base = re.sub(r'[^A-Za-z0-9_.\-]', '', wanted)[:32] or 'contributor'
    if len(base) < 2:
        base = 'contributor'
    handle, n = base, 1
    while c.execute('SELECT 1 FROM accounts WHERE handle=?', (handle,)).fetchone():
        n += 1
        handle = f'{base}-{n}'
    return handle


def github_account(c, gh_id, login):
    """Find or create the account for a GitHub user. Returns (row, created)."""
    row = c.execute('SELECT * FROM accounts WHERE github_id=?', (gh_id,)).fetchone()
    created = row is None
    if row:
        if row['github_login'] != login:   # renamed on GitHub: the handle follows when the new name is free
            c.execute('UPDATE accounts SET github_login=? WHERE id=?', (login, row['id']))
            if not c.execute('SELECT 1 FROM accounts WHERE handle=? AND id<>?', (login, row['id'])).fetchone():
                c.execute('UPDATE accounts SET handle=? WHERE id=?', (login, row['id']))
    else:
        cur = c.execute('INSERT INTO accounts(handle,github_id,github_login,created_at) VALUES(?,?,?,?)',
                        (_free_handle(c, login), gh_id, login, engine.now()))
        engine.event(c, 'account.created', login, via='github')
        row = c.execute('SELECT * FROM accounts WHERE id=?', (cur.lastrowid,)).fetchone()
    if gh_id in ADMIN_GITHUB_IDS and row['role'] != 'admin':
        c.execute("UPDATE accounts SET role='admin', seeder=1 WHERE id=?", (row['id'],))
    return c.execute('SELECT * FROM accounts WHERE id=?', (row['id'],)).fetchone(), created


def public_handle(account):
    """The name work is credited to: the handle, or None (shown as anonymous)."""
    return None if account['anonymous'] else account['handle']


def set_anonymous(c, account_id, on):
    c.execute('UPDATE accounts SET anonymous=? WHERE id=?', (1 if on else 0, account_id))


def set_handle(c, account, handle):
    handle = (handle or '').strip().lstrip('@')
    if not HANDLE.match(handle):
        raise wt.Invalid('Handles use 2–40 letters, numbers, _ . or -')
    if account['github_login']:
        raise wt.Invalid('GitHub accounts use their GitHub username. To hide it, choose anonymous.')
    taken = c.execute('SELECT id FROM accounts WHERE handle=? AND id<>?', (handle, account['id'])).fetchone()
    if taken:
        raise wt.Invalid('That handle is taken')
    c.execute('UPDATE accounts SET handle=? WHERE id=?', (handle, account['id']))


# ---------- sessions ----------

def new_session(c, account_id, key=None):
    sid = secrets.token_urlsafe(32)
    c.execute('INSERT INTO account_sessions(id_hash,account_id,csrf,new_key,expires_at) VALUES(?,?,?,?,?)',
              (engine.token_hash(sid), account_id, secrets.token_urlsafe(18), key, engine.later(SESSION_HOURS * 60)))
    return sid


def session(c, sid):
    if not sid:
        return None
    return c.execute('''SELECT s.id_hash, s.csrf, s.new_key, a.* FROM account_sessions s JOIN accounts a ON a.id=s.account_id
                        WHERE s.id_hash=? AND s.expires_at>?''', (engine.token_hash(sid), engine.now())).fetchone()


def visible_key(c, sess):
    """Return the account's key on every visit, including across sign-ins.

    Recover older keys from a pending session when possible. For hash-only accounts,
    create a visible key while accepting the old key until the owner explicitly rotates it.
    """
    if not sess:
        return None
    row = c.execute('SELECT * FROM accounts WHERE id=?', (sess['id'],)).fetchone()
    if row['key_value']:
        return row['key_value']
    key = sess['new_key']
    if not key or engine.token_hash(key) != row['key_hash']:
        key = 'lck_' + secrets.token_urlsafe(30)
    hashed = engine.token_hash(key)
    c.execute('''UPDATE accounts SET key_value=?, key_hint=?,
                 legacy_key_hash=CASE WHEN key_hash=? THEN legacy_key_hash ELSE key_hash END,
                 key_hash=? WHERE id=? AND key_value IS NULL''',
              (key, key[:8] + '…' + key[-4:], hashed, hashed, sess['id']))
    return c.execute('SELECT key_value FROM accounts WHERE id=?', (sess['id'],)).fetchone()[0]


def end_session(c, sid):
    if sid:
        c.execute('DELETE FROM account_sessions WHERE id_hash=?', (engine.token_hash(sid),))


# ---------- GitHub OAuth ----------

def github_authorize_url(base, state):
    return f'{GITHUB_OAUTH}/login/oauth/authorize?' + urllib.parse.urlencode({
        'client_id': GITHUB_CLIENT_ID, 'redirect_uri': f'{base}/challenge/auth/github/callback', 'state': state,
        'scope': 'user:email', 'allow_signup': 'true'})


def _http_json(url, data=None, headers=None):
    req = urllib.request.Request(url, data=data, headers={'Accept': 'application/json', 'User-Agent': 'longevidence-challenge', **(headers or {})})
    with urllib.request.urlopen(req, timeout=10) as r:
        return json.loads(r.read().decode())


def github_user(base, code):
    """Exchange an OAuth code for the user's numeric id, login and primary verified email (or None)."""
    token = _http_json(f'{GITHUB_OAUTH}/login/oauth/access_token', urllib.parse.urlencode({
        'client_id': GITHUB_CLIENT_ID, 'client_secret': GITHUB_CLIENT_SECRET, 'code': code,
        'redirect_uri': f'{base}/challenge/auth/github/callback'}).encode())
    if not token.get('access_token'):
        raise engine.Rejected('GitHub did not confirm the sign-in. Try again.', 400)
    user = _http_json(f'{GITHUB_API}/user', headers={'Authorization': 'Bearer ' + token['access_token']})
    if not isinstance(user.get('id'), int) or not user.get('login'):
        raise engine.Rejected('GitHub did not return a user. Try again.', 400)
    return user['id'], user['login'], _primary_email(token['access_token']) or user.get('email')


def _primary_email(access_token):
    try:
        emails = _http_json(f'{GITHUB_API}/user/emails', headers={'Authorization': 'Bearer ' + access_token})
    except (OSError, ValueError):
        return None
    return next((e['email'] for e in emails if isinstance(e, dict) and e.get('primary') and e.get('verified')), None)


def public_github_email(login):
    """The email a GitHub user shows on their public profile, or None."""
    token = os.environ.get('GITHUB_TOKEN')
    user = _http_json(f'{GITHUB_API}/users/{urllib.parse.quote(login)}', headers={'Authorization': 'Bearer ' + token} if token else None)
    return user.get('email') or None


def save_email(c, account_id, email):
    """Store an account's contact email. Skips it if another account already has that address."""
    if not email or c.execute('SELECT 1 FROM accounts WHERE email=? AND id<>?', (email, account_id)).fetchone():
        return False
    c.execute('UPDATE accounts SET email=? WHERE id=?', (email, account_id))
    return True
