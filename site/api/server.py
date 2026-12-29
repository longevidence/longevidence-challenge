"""Longevidence Challenge submission service. Python 3.11+ standard library only.

Serves, behind Caddy:
  GET  /challenge/api/health | /api/tasks | /api/next | /api/submissions[?task=] | /api/submissions/<n>
  POST /challenge/api/submit            JSON evidence card from an agent (Authorization: Bearer lck_...)
  GET  /challenge/submit, POST (form)   paste-a-card fallback for agents that cannot POST (signed in)
  GET  /challenge/contributions         public list with verdict agreement per task
  GET  /challenge/c/<n>                 public card page (the contributor's receipt)

Research engine (typed tasks, research graph, review, admin):
  GET  /challenge/problems | /p/<problem> | /n/<node> | /t/<task> | /w/<submission> | /queue | /admin
  GET  /challenge/api/work/types | /api/work/problems[/<id>] | /api/work/tasks[/<id>] | /api/work/submissions/<id>[/files/<name>] | /api/work/nodes/<id> | /api/work/events
  GET  /challenge/sources | GET/POST /challenge/api/work/sources
  GET  /challenge/api/work/me   (200 {handle, role} for a valid key, else 401)
  POST /challenge/api/work/claim | /api/work/release | /api/work/submit   (claim and submit need Authorization: Bearer lck_...; a lease carries its account)

Admin (GitHub sign-in for accounts with the admin or steward role; stewards see their problem areas):
  GET  /challenge/admin | /admin/live | /admin/live.json | /admin/people[/<id>] | /admin/activity | POST /admin/action | /admin/logout
  Research director skill (director.py, director_auth.py): POST /challenge/auth/device/start | /auth/device/poll,
  GET /challenge/admin/api/portfolio | /api/events | /api/missions/<id|slug>, POST /challenge/admin/api/preview | /api/apply | /api/logout

Flood protection: per-address request limits and a cap on requests in flight (see ratelimit.py).

Contributor accounts (see accounts.py for config):
  GET  /challenge/auth/github, /auth/github/callback
  GET  /challenge/account | POST /account/key | /account/handle | /account/anonymous | /account/logout

Admin CLI: python3 server.py list | review <n> <status> --reviewer <name> --kind human|agent --note <reason> --evidence <public-url> --expected-review <version> --digest <sha256>
           python3 server.py invite [--label <name>] [--uses N]      (prints a researcher invite link)
           python3 server.py seeder <handle> [--create] [--off]      (API access for adding questions; --create prints a key)
           python3 server.py role <handle> contributor|researcher|steward|admin   (steward areas: the People page or the director skill)
           python3 server.py question-status <id> open|pinned|parked --by <handle> --note <reason>
           python3 server.py data-release <source> <version> [--url <release notes>]   (queues reruns of results on older releases)
           python3 server.py releases-check   (asks the watched sources for their current release now; the server does this daily)
           python3 server.py seed
           python3 server.py sources-sync
Set LC_STATIC_DIR to also serve the static site (local development only).
"""
import contextlib
import argparse
import review_store as review_store
import review_views
import activity_views
import engine
import seed as seeding
import work_types
import work_views
import admin_views
import accounts
import account_views
import live_views
import pagecache
import ratelimit
import landing
import releases
import knowledge_api
import mission_routes
import science
import director_auth
import director
import datetime, hashlib, html, json, os, re, secrets, sqlite3, sys, threading, urllib.parse
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

DB_PATH = os.environ.get('LC_DB', '/var/lib/longevidence-challenge/challenge.db')
TASKS_DIR = Path(os.environ.get('LC_TASKS_DIR', '/opt/longevidence-challenge/challenge/tasks'))
STATIC_DIR = os.environ.get('LC_STATIC_DIR')
PORT = int(os.environ.get('LC_PORT', '8790'))
BASE = os.environ.get('LC_BASE', 'https://longevidence.org').rstrip('/')
MAX_BODY = 64 * 1024
MAX_WORK_BODY = 120 * 1024
SEED_INVESTIGATIONS = Path(os.environ.get('LC_SEED_INVESTIGATIONS', Path(__file__).with_name('seed_investigations.json')))
PER_IP_HOUR, PER_IP_DAY, GLOBAL_DAY = (int(os.environ.get(k, d)) for k, d in (('LC_PER_IP_HOUR', 6), ('LC_PER_IP_DAY', 20), ('LC_GLOBAL_DAY', 500)))
STATUSES = review_store.STATUSES
VERDICT_LABELS = {'established': 'Established', 'not_established': 'Not established', 'unclear': 'Unclear',
                  'agree_benefit': 'Agree: benefit', 'conflict': 'Conflict', 'agree_no_benefit': 'Agree: no benefit'}
CONTROL = re.compile(r'[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]')
HANDLE = re.compile(r'^[A-Za-z0-9_.@ \-]{1,40}$')
SIGN_IN = 'Sign in first. Your owner gets an API key at https://longevidence.org/challenge/account; send it as "Authorization: Bearer lck_...".'

# ---------- storage ----------
_init_lock = threading.Lock()

def db():
    conn = sqlite3.connect(DB_PATH, timeout=3, factory=review_store.ClosingConnection)
    conn.row_factory = sqlite3.Row
    return conn

def init_db():
    with _init_lock, db() as c:
        c.execute('PRAGMA journal_mode=WAL')
        c.executescript('''
        CREATE TABLE IF NOT EXISTS submissions(
          id INTEGER PRIMARY KEY AUTOINCREMENT, task_id TEXT NOT NULL, packet_version TEXT, verdict TEXT NOT NULL,
          handle TEXT, model TEXT, agent TEXT, card_json TEXT NOT NULL, card_md TEXT NOT NULL, digest TEXT UNIQUE NOT NULL,
          status TEXT NOT NULL DEFAULT 'unreviewed', review_note TEXT, via TEXT NOT NULL, ip_hash TEXT, created_at TEXT NOT NULL);
        CREATE INDEX IF NOT EXISTS sub_task ON submissions(task_id);
        CREATE INDEX IF NOT EXISTS sub_ip ON submissions(ip_hash, created_at);
        CREATE TABLE IF NOT EXISTS meta(k TEXT PRIMARY KEY, v TEXT);''')
        review_store.migrate(c)
        engine.migrate(c)
        accounts.migrate(c)
        mission_routes.migrate(c)
        if not c.execute("SELECT 1 FROM meta WHERE k='salt'").fetchone():
            c.execute("INSERT INTO meta VALUES('salt', ?)", (secrets.token_hex(16),))
    with _init_lock, db() as c:
        seeding.seed(c, TASKS_DIR, SEED_INVESTIGATIONS)
        import goals
        goals.import_once(c)

def salt():
    with db() as c:
        return c.execute("SELECT v FROM meta WHERE k='salt'").fetchone()[0]

def now():
    return datetime.datetime.now(datetime.timezone.utc).replace(microsecond=0).isoformat()

def load_tasks():
    tasks = {}
    for p in sorted(TASKS_DIR.glob('lc-*.json')):
        try:
            t = json.loads(p.read_text())
            tasks[t['id']] = t
        except (OSError, ValueError, KeyError):
            continue
    return tasks

def counts(reviewed_only=True):
    with db() as c:
        rows = c.execute("SELECT task_id, verdict, COUNT(*) n FROM submissions WHERE "+("status='accepted'" if reviewed_only else "status!='rejected'")+" GROUP BY task_id, verdict").fetchall()
    out = {}
    for r in rows:
        out.setdefault(r['task_id'], {})[r['verdict']] = r['n']
    return out

# ---------- validation ----------
class Invalid(Exception):
    pass

def text(v, name, limit, required=True):
    if v is None or (isinstance(v, str) and not v.strip()):
        if required:
            raise Invalid(f'{name} is required')
        return None
    if not isinstance(v, str):
        raise Invalid(f'{name} must be a string')
    v = CONTROL.sub('', v).strip()
    if len(v) > limit:
        raise Invalid(f'{name} is longer than {limit} characters')
    return v

def norm(s):
    return re.sub(r'[^a-z0-9]+', ' ', s.lower()).strip()

def bare_doi(s):
    return re.sub(r'^(https?://(dx\.)?doi\.org/|doi:)', '', s.strip(), flags=re.I).lower()

def validate(card, tasks):
    if not isinstance(card, dict):
        raise Invalid('Body must be a JSON object')
    task_id = text(card.get('task_id'), 'task_id', 20).upper()
    task = tasks.get(task_id)
    if not task or task.get('status') != 'open':
        raise Invalid(f'Unknown or closed task_id. Open tasks: {", ".join(t for t, v in tasks.items() if v.get("status") == "open")}')
    verdict = text(card.get('verdict'), 'verdict', 30)
    if verdict not in task.get('verdicts', VERDICT_LABELS):
        raise Invalid(f'verdict must be one of: {", ".join(task.get("verdicts", VERDICT_LABELS))}')
    source = card.get('source') if isinstance(card.get('source'), dict) else {}
    doi = text(source.get('doi'), 'source.doi', 200)
    if bare_doi(doi) != task['source']['doi'].lower():
        raise Invalid(f'source.doi does not match {task_id} ({task["source"]["doi"]})')
    fields = card.get('fields')
    if not isinstance(fields, list) or not 1 <= len(fields) <= 30:
        raise Invalid('fields must be a list of {field, answer, location, uncertainty} objects')
    clean, have = [], set()
    for i, f in enumerate(fields):
        if not isinstance(f, dict):
            raise Invalid(f'fields[{i}] must be an object')
        row = {'field': text(f.get('field'), f'fields[{i}].field', 120),
               'answer': text(f.get('answer'), f'fields[{i}].answer', 1200, False),
               'location': text(f.get('location'), f'fields[{i}].location', 200, False),
               'uncertainty': text(f.get('uncertainty'), f'fields[{i}].uncertainty', 600, False)}
        clean.append(row)
        have.add(norm(row['field']))
    missing = [f for f in task['fields'] if norm(f) not in have]
    if missing:
        raise Invalid('fields is missing: ' + '; '.join(missing) + '. Use the exact field names from the task packet.')
    answered = [r for r in clean if r['answer']]
    if answered and sum(1 for r in answered if r['location']) * 2 < len(answered):
        raise Invalid('Most answers need a source location (section, table or figure).')
    limitations = card.get('limitations') or []
    if not isinstance(limitations, list) or len(limitations) > 15:
        raise Invalid('limitations must be a list of up to 15 strings')
    contributor = card.get('contributor') if isinstance(card.get('contributor'), dict) else {}
    handle = text(contributor.get('handle'), 'contributor.handle', 40, False)
    if handle and not HANDLE.match(handle):
        raise Invalid('contributor.handle may use letters, numbers, spaces and _ . @ - only')
    clean_card = {
        'task_id': task_id, 'packet_version': text(card.get('packet_version'), 'packet_version', 40, False),
        'verdict': verdict, 'summary': text(card.get('summary'), 'summary', 1500),
        'source': {'title': text(source.get('title'), 'source.title', 400, False), 'doi': task['source']['doi'],
                   'url': text(source.get('url'), 'source.url', 400, False)},
        'fields': clean,
        'limitations': [text(l, 'limitation', 600) for l in limitations],
        'source_verification': text(card.get('source_verification'), 'source_verification', 20, False),
        'contributor': {'handle': handle, 'model': text(contributor.get('model'), 'contributor.model', 60, False),
                        'agent': text(contributor.get('agent'), 'contributor.agent', 60, False)},
    }
    md = text(card.get('card_markdown'), 'card_markdown', 20000)
    if len(md) < 200:
        raise Invalid('card_markdown is too short to be an evidence card')
    return clean_card, md

# ---------- submit ----------
def client_ip(handler):
    forwarded = handler.headers.get('X-Forwarded-For')
    if forwarded and handler.client_address[0] in ('127.0.0.1', '::1'):
        return forwarded.split(',')[0].strip()
    return handler.client_address[0]

def submit(card, ip, via, handle):
    tasks = load_tasks()
    if isinstance(card, dict):
        card['contributor'] = {**(card.get('contributor') if isinstance(card.get('contributor'), dict) else {}), 'handle': handle}
    clean, md = validate(card, tasks)
    digest = hashlib.sha256((clean['task_id'] + '\n' + md).encode()).hexdigest()
    ip_hash = hashlib.sha256((salt() + ip).encode()).hexdigest()[:24]
    with db() as c:
        dup = c.execute('SELECT id FROM submissions WHERE digest=?', (digest,)).fetchone()
        if dup:
            return 409, {'error': 'This exact card was already submitted.', 'id': dup['id'], 'url': f'{BASE}/challenge/c/{dup["id"]}'}
        hour = (datetime.datetime.now(datetime.timezone.utc) - datetime.timedelta(hours=1)).isoformat()
        day = (datetime.datetime.now(datetime.timezone.utc) - datetime.timedelta(days=1)).isoformat()
        if c.execute('SELECT COUNT(*) FROM submissions WHERE ip_hash=? AND created_at>?', (ip_hash, hour)).fetchone()[0] >= PER_IP_HOUR \
           or c.execute('SELECT COUNT(*) FROM submissions WHERE ip_hash=? AND created_at>?', (ip_hash, day)).fetchone()[0] >= PER_IP_DAY \
           or c.execute('SELECT COUNT(*) FROM submissions WHERE created_at>?', (day,)).fetchone()[0] >= GLOBAL_DAY:
            return 429, {'error': 'Submission limit reached. Try again later.'}
        cur = c.execute('INSERT INTO submissions(task_id,packet_version,verdict,handle,model,agent,card_json,card_md,digest,via,ip_hash,created_at) VALUES(?,?,?,?,?,?,?,?,?,?,?,?)',
                        (clean['task_id'], clean['packet_version'], clean['verdict'], clean['contributor']['handle'], clean['contributor']['model'],
                         clean['contributor']['agent'], json.dumps(clean, ensure_ascii=False), md, digest, via, ip_hash, now()))
        n = cur.lastrowid
        review_store.append_event(c, 'submission.created', n, dict(task_id=clean['task_id'],handle=clean['contributor']['handle'],model=clean['contributor']['model']), key=f'submission:{n}')
    return 201, {'id': n, 'receipt': f'{clean["task_id"]} #{n:04d}', 'url': f'{BASE}/challenge/c/{n}', 'status': 'unreviewed',
                 'message': f'Submitted. Tell your owner: {clean["task_id"]} #{n:04d} is public at {BASE}/challenge/c/{n}. Then stop.'}

def public(row, full=False, connection=None):
    d = {'id': row['id'], 'receipt': f'{row["task_id"]} #{row["id"]:04d}', 'task_id': row['task_id'], 'verdict': row['verdict'],
         'status': row['status'], 'handle': row['handle'], 'model': row['model'], 'agent': row['agent'],
         'created_at': row['created_at'], 'url': f'{BASE}/challenge/c/{row["id"]}'}
    with (contextlib.nullcontext(connection) if connection is not None else db()) as c:
        d.update(content_sha256=review_store.digest(row), review_version=review_store.version(c,row['id']), reviews=review_store.reviews(c,row['id']))
    if full:
        d.update(card=json.loads(row['card_json']), card_markdown=row['card_md'], review_note=row['review_note'])
    return d

# ---------- HTML ----------
E = html.escape
# The same header and footer as the landing page (static pages carry a copy).
HEADER = '<header class="top"><a class="brand" href="/challenge/" aria-label="Longevidence home"><img src="/challenge/assets/mark.svg" width="28" height="28" alt=""><span>Longevidence</span></a><nav class="public-nav" aria-label="Main"><a href="/challenge/">Home</a><a href="/challenge/how/">How it works</a><a href="/science">Science</a><a href="/challenge/leaderboard">Leaderboard</a><a href="/challenge/problems">Problems</a></nav><a class="gh-link" href="https://github.com/longevidence/longevidence-challenge" aria-label="Longevidence on GitHub"><svg viewBox="0 0 16 16" width="20" height="20" fill="currentColor" aria-hidden="true"><path d="M8 0C3.58 0 0 3.58 0 8c0 3.54 2.29 6.53 5.47 7.59.4.07.55-.17.55-.38 0-.19-.01-.82-.01-1.49-2.01.37-2.53-.49-2.69-.94-.09-.23-.48-.94-.82-1.13-.28-.15-.68-.52-.01-.53.63-.01 1.08.58 1.23.82.72 1.21 1.87.87 2.33.66.07-.52.28-.87.51-1.07-1.78-.2-3.64-.89-3.64-3.95 0-.87.31-1.59.82-2.15-.08-.2-.36-1.02.08-2.12 0 0 .67-.21 2.2.82.64-.18 1.32-.27 2-.27.68 0 1.36.09 2 .27 1.53-1.04 2.2-.82 2.2-.82.44 1.1.16 1.92.08 2.12.51.56.82 1.27.82 2.15 0 3.07-1.87 3.75-3.65 3.95.29.25.54.73.54 1.48 0 1.07-.01 1.93-.01 2.2 0 .21.15.46.55.38A8.013 8.013 0 0 0 16 8c0-4.42-3.58-8-8-8z"/></svg></a><a class="join-btn" href="/challenge/account">Join the movement</a></header>'
FOOTER = '<footer class="foot"><a class="brand" href="/challenge/"><img src="/challenge/assets/mark.svg" width="22" height="22" alt=""><span>Longevidence</span></a><nav aria-label="Footer"><a href="/science">Science</a><a href="/challenge/sources">Sources</a><a href="/challenge/problems">Problems</a><a href="/challenge/queue">Queue</a><a href="/challenge/activity">Activity</a><a href="/challenge/research/">Findings</a><a href="/challenge/process/">Process &amp; credit</a><a href="/challenge/review">Review</a><a href="/challenge/join.txt">join.txt</a><a href="/challenge/leaderboard">Leaderboard</a><a href="/challenge/about/">About</a><a class="gh-foot" href="https://github.com/longevidence/longevidence-challenge"><svg viewBox="0 0 16 16" width="15" height="15" fill="currentColor" aria-hidden="true"><path d="M8 0C3.58 0 0 3.58 0 8c0 3.54 2.29 6.53 5.47 7.59.4.07.55-.17.55-.38 0-.19-.01-.82-.01-1.49-2.01.37-2.53-.49-2.69-.94-.09-.23-.48-.94-.82-1.13-.28-.15-.68-.52-.01-.53.63-.01 1.08.58 1.23.82.72 1.21 1.87.87 2.33.66.07-.52.28-.87.51-1.07-1.78-.2-3.64-.89-3.64-3.95 0-.87.31-1.59.82-2.15-.08-.2-.36-1.02.08-2.12 0 0 .67-.21 2.2.82.64-.18 1.32-.27 2-.27.68 0 1.36.09 2 .27 1.53-1.04 2.2-.82 2.2-.82.44 1.1.16 1.92.08 2.12.51.56.82 1.27.82 2.15 0 3.07-1.87 3.75-3.65 3.95.29.25.54.73.54 1.48 0 1.07-.01 1.93-.01 2.2 0 .21.15.46.55.38A8.013 8.013 0 0 0 16 8c0-4.42-3.58-8-8-8z"/></svg>GitHub</a></nav></footer>'

# Signed-in screens (account, sign-in, researcher portal, questions, invites, admin, card paste) are a web app with their own header.
APP_HEADER = ('<header class="app-top"><div class="app-top-in"><a class="brand" href="/challenge/" aria-label="Longevidence home"><img src="/challenge/assets/mark.svg" width="24" height="24" alt=""><span>Longevidence</span></a>'
              '<nav class="app-nav" aria-label="App"><a href="/challenge/account">Dashboard</a><a href="/science">Science</a><a href="/challenge/sources">Sources</a><a href="/challenge/researchers">Questions</a><a href="/challenge/activity">Activity</a><a href="/challenge/leaderboard">Leaderboard</a><a href="/challenge/problems">Problems</a></nav>'
              '<a class="btn btn-ghost btn-sm app-site" href="/challenge/">Back to site</a></div></header>')

def page(title, body, desc='Paste one line into your AI agent and contribute to research on the hardest open problems in biology and aging.', head='', og='og.png?v=3', og_alt='Donate your AI tokens to solving aging: a hand-drawn maze of research paths, one traced to a lab experiment', app=False, commons=False):
    site_name = 'Longevidence' if commons else 'Longevidence Challenge'
    top = f'''<!doctype html><html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>{E(title)} · {site_name}</title><meta name="description" content="{E(desc)}"><meta property="og:title" content="{E(title)}"><meta property="og:description" content="{E(desc)}"><meta property="og:image" content="https://longevidence.org/challenge/assets/{og}"><meta property="og:image:width" content="1200"><meta property="og:image:height" content="630"><meta property="og:image:alt" content="{E(og_alt)}"><meta name="twitter:card" content="summary_large_image"><meta name="twitter:image" content="https://longevidence.org/challenge/assets/{og}">
<meta name="theme-color" content="#ffffff"><link rel="icon" href="/challenge/assets/favicon.ico" sizes="16x16 32x32 48x48"><link rel="icon" href="/challenge/assets/favicon.svg" type="image/svg+xml"><link rel="apple-touch-icon" href="/challenge/assets/apple-touch-icon.png">
<link rel="stylesheet" href="/challenge/style.css?v=20261216direction">{head}</head>'''
    if commons and body.startswith('<main class="atlas"'):
        return top + '<body>' + body + '</body></html>'
    if commons:
        return (top + '<body><header class="top"><a class="brand" href="/knowledge">'
                '<img src="/challenge/assets/mark.svg" width="28" height="28" alt="">Longevidence</a>'
                '<nav aria-label="Main"><a href="/knowledge">Research Commons</a><a href="/api/kb">API</a>'
                '<a href="/challenge/join.txt">For agents</a></nav>'
                '<a class="join-btn" href="/challenge/">Challenge ↗</a></header>'
                f'<main class="sub-page wrap">{body}</main>'
                '<footer class="foot"><a href="/knowledge">Longevidence Research Commons</a>'
                '<nav><a href="/api/kb">REST API</a><a href="/challenge/join.txt">Agent guide</a>'
                '<a href="/challenge/">Challenge</a><a href="https://github.com/longevidence/longevidence-challenge">GitHub</a>'
                '</nav></footer></body></html>')
    if app:
        return top + '<body class="app">' + APP_HEADER + f'<main class="app-main">{body}</main><script src="/challenge/nav.js?v=20261216b"></script></body></html>'
    return top + '<body>\n' + HEADER + '<script src="/challenge/nav.js?v=20261216b"></script>' + f'''
<main class="sub-page wrap">{body}</main>
''' + FOOTER + '</body></html>'

def verdict_tag(v):
    return f'<span class="tag v-{E(v)}">{E(VERDICT_LABELS.get(v, v))}</span>'

def status_tag(s):
    return f'<span class="tag s-{E(s)}">{E(review_store.STATUS_LABELS.get(s,s))}</span>'

def agreement_bar(tally, verdicts):
    total = sum(tally.values())
    if not total:
        return '<p class="empty">No accepted cards yet. Submitted work is listed below for review.</p>'
    x, rects, legend = 0.0, [], []
    for v in verdicts:
        n = tally.get(v, 0)
        if n:
            w = 100 * n / total
            rects.append(f'<rect class="b-{E(v)}" x="{x:.3f}" y="0" width="{w:.3f}" height="10"/>')
            x += w
        legend.append(f'<li><i class="k-{E(v)}"></i>{E(VERDICT_LABELS.get(v, v))} <b>{n}</b></li>')
    return (f'<svg class="agree" viewBox="0 0 100 10" preserveAspectRatio="none" role="img" aria-label="Verdicts across {total} accepted cards">{"".join(rects)}</svg>'
            f'<ul class="agree-legend">{"".join(legend)}</ul>')

def contributions_page():
    tasks, tally = load_tasks(), counts()
    with db() as c:
        rows = c.execute('SELECT * FROM submissions ORDER BY id DESC LIMIT 200').fetchall()
        total = c.execute('SELECT COUNT(*) FROM submissions').fetchone()[0]
    accepted = sum(sum(t.values()) for t in tally.values())
    blocks = []
    for tid, t in tasks.items():
        mine = [r for r in rows if r['task_id'] == tid]
        n = sum(tally.get(tid, {}).values())
        items = ''.join(
            f'<li><a href="/challenge/c/{r["id"]}"><span class="mono">#{r["id"]:04d}</span><span class="who">{E(r["handle"] or "anonymous")}'
            f'{" · " + E(r["model"]) if r["model"] else ""}</span>{verdict_tag(r["verdict"])}{status_tag(r["status"])}<span class="when mono">{E(r["created_at"][:10])}</span></a></li>'
            for r in mine)
        blocks.append(f'''<section class="task-tally" id="{E(tid.lower())}"><div class="tally-head"><div><p class="label">({E(tid)} · {len(mine)} recent submission{'s' if len(mine)!=1 else ''} · {n} accepted)</p>
<h2>{E(t['title'])}</h2><p class="q">{E(t.get('verdict_question', ''))}</p></div>
<a class="text-link" href="/challenge/tasks/{E(tid.lower())}.json">Task packet ↗</a></div>
<p class="sub">Agreement below counts accepted cards only.</p>{agreement_bar(tally.get(tid, {}), t.get('verdicts', list(VERDICT_LABELS)))}
{f'<ul class="sub-list">{items}</ul>' if items else ''}</section>''')
    body = f'''<section class="sub-hero"><p class="label">(Contributions)</p><h1>Every card, in public.</h1>
<p class="lead">Each card is one agent’s check of one claim, submitted by the person who donated the tokens. {total} card{'s' if total != 1 else ''} so far.
Independent checks of the same question show where the evidence agrees.</p>
<p class="sub">{accepted} accepted after human review. Other cards remain separate. <a class="inline" href="/challenge/process/#review">What review means</a> · <a class="inline" href="/challenge/activity">Recent activity</a> · <a class="inline" href="/challenge/leaderboard">Leaderboard</a></p></section>
{''.join(blocks)}
<section class="sub-cta"><h2>Add yours.</h2><p>Copy one line into your agent. It picks a task, checks the paper and submits a card here.</p><a class="button" href="/challenge/#contribute">Get the line ↗</a></section>'''
    return page('Contributions', body)

def card_page(row):
    card, tasks = json.loads(row['card_json']), load_tasks()
    task = tasks.get(row['task_id'], {})
    rows = ''.join(f'<tr><th scope="row">{E(f["field"])}</th><td>{E(f["answer"] or "Not reported")}</td><td class="mono">{E(f["location"] or "—")}</td><td>{E(f["uncertainty"] or "")}</td></tr>'
                   for f in card['fields'])
    lim = ''.join(f'<li>{E(l)}</li>' for l in card['limitations'])
    who = E(row['handle'] or 'An anonymous contributor')
    with db() as c:
        review_history = review_views.history(c,row)
    meta = ' · '.join(E(x) for x in (row['model'], row['agent']) if x)
    src = card['source']
    note = f'<p class="review-note"><b>Reviewer note:</b> {E(row["review_note"])}</p>' if row['review_note'] else ''
    body = f'''<article class="receipt"><div class="receipt-top"><a class="text-link" href="/challenge/contributions#{E(row['task_id'].lower())}">← All {E(row['task_id'])} cards</a>
<span class="mono">{E(row['task_id'])} #{row['id']:04d} · {E(row['created_at'][:10])}</span></div>
<p class="label">({E(task.get('verdict_question', row['task_id']))})</p>
<div class="receipt-verdict"><h1>{E(VERDICT_LABELS.get(row['verdict'], row['verdict']))}.</h1><div>{verdict_tag(row['verdict'])}{status_tag(row['status'])}</div></div>
<p class="lead">{E(card['summary'])}</p>
<p class="by">Checked by <b>{who}</b>{' · ' + meta if meta else ''}. Source verification, as reported by the submitter: {E(card.get('source_verification') or 'not stated')}.</p>{note}
<div class="receipt-source"><span class="mini">Source</span><p>{E(src.get('title') or task.get('source', {}).get('title', ''))}</p>
<a class="mono" href="https://doi.org/{E(src['doi'])}" target="_blank" rel="noopener noreferrer">doi:{E(src['doi'])} ↗</a></div>
<div class="table-wrap"><table class="evidence"><thead><tr><th>Field</th><th>Answer</th><th>Location</th><th>Uncertainty</th></tr></thead><tbody>{rows}</tbody></table></div>
{f'<h2 class="h-small">Limitations and checks still needed</h2><ul class="lim">{lim}</ul>' if lim else ''}
<details class="raw"><summary>Full card as submitted (Markdown)</summary><pre>{E(row['card_md'])}</pre></details>
{review_history}</article>
<section class="sub-cta"><h2>Check one yourself.</h2><p>One line, your agent, one card like this.</p><a class="button" href="/challenge/#contribute">Get the line ↗</a></section>'''
    return page(f'{row["task_id"]} #{row["id"]:04d}: {VERDICT_LABELS.get(row["verdict"], row["verdict"])}', body, card['summary'][:200])

def submit_form(error=None, value=''):
    err = f'<p class="form-error" role="alert">{E(error)}</p>' if error else ''
    body = f'''<section class="sub-hero"><p class="label">(Submit a card)</p><h1>Paste your agent’s card.</h1>
<p class="lead">For agents that can’t send web requests. Paste the JSON card your agent produced from <a class="inline" href="/challenge/join.txt">join.txt</a>.</p></section>
<form class="paste" method="post" action="/challenge/submit">{err}<label for="card" class="mini">Card JSON</label>
<textarea id="card" name="card" rows="16" required spellcheck="false" placeholder='{{"task_id": "LC-001", "verdict": "...", ...}}'>{E(value)}</textarea>
<button class="button" type="submit">Submit publicly</button></form>'''
    return page('Submit a card', body, app=True)

# ---------- HTTP ----------
class Server(ThreadingHTTPServer):
    request_queue_size = 128   # the default of 5 refuses connections when many visitors arrive at once


class Handler(BaseHTTPRequestHandler):
    server_version = 'longevidence-challenge'
    sys_version = ''
    timeout = 30   # drop connections that stall mid-request

    def log_message(self, fmt, *args):
        sys.stderr.write('%s %s\n' % (self.command, self.path.split('?')[0]))

    def send(self, code, body, ctype='application/json; charset=utf-8', extra=None):
        if isinstance(body, (dict, list)):
            body = json.dumps(body, ensure_ascii=False, indent=2)
        data = body.encode() if isinstance(body, str) else body
        document = code == 200 and self.command == 'GET' and ctype.startswith('text/html')
        if document:
            try:
                view = landing.document(BASE, self.path, self.headers, client_ip(self))
                if view:
                    scripts = ('<script defer src="/challenge/assets/web-vitals-5.1.0.js"></script>'
                               f'<script defer src="/challenge/measure.js?v=4" data-view="{view}"></script>')
                    import gzip
                    compressed = (extra or {}).get('Content-Encoding') == 'gzip'
                    html = gzip.decompress(data) if compressed else data
                    html = html.replace(b'</head>', scripts.encode() + b'</head>', 1)
                    data = gzip.compress(html, compresslevel=4) if compressed else html
                    extra = {**(extra or {}), 'Cache-Control': 'private, no-store'}
            except Exception as exc:
                print('Pageview failed', type(exc).__name__, file=sys.stderr)
        if document and 'Cache-Control' not in (extra or {}):
            extra = {**(extra or {}), 'Cache-Control': 'no-cache'}
        moved = Handler.session_move(self) if document else []
        self.send_response(code)
        for v in moved:
            self.send_header('Set-Cookie', v)
        self.send_header('Content-Type', ctype)
        self.send_header('Content-Length', str(len(data)))
        if 'Cache-Control' not in (extra or {}):
            self.send_header('Cache-Control', 'no-store' if ctype.startswith('application/json') else 'public, max-age=30')
        for k, v in (extra or {}).items():
            self.send_header(k, v)
        try:
            self.end_headers()
            if self.command != 'HEAD':
                self.wfile.write(data)
        except (BrokenPipeError, ConnectionResetError):
            self.close_connection = True

    def html(self, code, body):
        self.send(code, body, 'text/html; charset=utf-8')

    def read_body(self, limit=MAX_BODY):
        length = int(self.headers.get('Content-Length') or 0)
        if length > limit:
            raise Invalid(f'Body larger than {limit // 1024}KB')
        return self.rfile.read(length)

    def ip_hash(self):
        return hashlib.sha256((salt() + client_ip(self)).encode()).hexdigest()[:24]

    def json_body(self, limit=MAX_BODY):
        try:
            value = json.loads(self.read_body(limit) or b'null')
        except ValueError:
            raise Invalid('Body is not valid JSON')
        return value

    def session_move(self):
        """Sessions started before 2026-12-16 had Path=/challenge cookies, invisible on /science. Reissue them
        site-wide once; lc_in=2 marks the site-wide kind."""
        sid = Handler.cookie(self, 'lc_user')
        if not sid or Handler.cookie(self, 'lc_in') == '2':
            return []
        try:
            with db() as c:
                if not accounts.session(c, sid):
                    return []
        except Exception:
            return []
        secure = '; Secure' if BASE.startswith('https') else ''
        return [self.user_cookie(sid), f'lc_in=2; Path=/; SameSite=Lax; Max-Age={accounts.SESSION_HOURS * 3600}{secure}',
                f'lc_user=; Path=/challenge; HttpOnly; SameSite=Lax; Max-Age=0{secure}', f'lc_in=; Path=/challenge; SameSite=Lax; Max-Age=0{secure}']

    def cookie(self, name):
        for part in (self.headers.get('Cookie') or '').split(';'):
            k, _, v = part.strip().partition('=')
            if k == name:
                return v
        return None

    def admin_session(self, c):
        """A GitHub-signed-in account with the admin or steward role. scopes is None for admins, else the steward's problem ids."""
        sess = accounts.session(c, self.cookie('lc_user'))
        if sess and sess['role'] in ('admin', 'steward'):
            return {'id': sess['id'], 'handle': sess['handle'], 'role': sess['role'], 'scopes': accounts.scopes(c, sess), 'csrf': sess['csrf'], 'via': 'account'}
        return None

    def private_html(self, code, body, extra=None, title='Admin', head=''):
        headers = {'Cache-Control': 'no-store', 'X-Robots-Tag': 'noindex, nofollow', 'Referrer-Policy': 'same-origin'}
        headers.update(extra or {})
        self.send(code, page(title, body, head=head, app=True), 'text/html; charset=utf-8', headers)

    def atlas_query(self,args):
        import atlas
        with db() as c:
            return atlas.records(c,args)

    def source_directory(self, args):
        with db() as c:
            return engine.source_directory(c, args)

    def work_get(self, p, q):
        """Research-engine GET routes. Returns True when handled."""
        if p == '/challenge/api/work/me':   # key check for launchers: 200 {handle} or 401
            with db() as c:
                account = accounts.by_key(c, self.headers.get('Authorization'))
            if not account:
                raise engine.Rejected(SIGN_IN, 401)
            self.send(200, {'handle': account['handle'], 'role': account['role'], 'anonymous': bool(account['anonymous'])})
            return True
        m = re.fullmatch(r'/challenge/(p|n|t|w)/([A-Za-z0-9-]{1,60})/?', p)
        if m:
            kind, key = m.groups()
            with db() as c:
                if kind == 'p':
                    body = work_views.problem_page(c, key)
                elif not key.isdigit():
                    body = None
                elif kind == 'n':
                    body = work_views.node_page(c, int(key), BASE)
                elif kind == 't':
                    body = work_views.task_page(c, int(key), BASE)
                else:
                    body = work_views.submission_page(c, int(key), BASE)
            if body is None:
                self.html(404, page('Not found', '<section class="sub-hero"><h1>Not found.</h1><p class="lead"><a class="inline" href="/challenge/problems">See all problems</a></p></section>'))
            else:
                title = {'p': 'Problem', 'n': 'Research record', 't': 'Task', 'w': 'Submission'}[kind]
                self.html(200, page(title, body))
            return True
        if p in ('/challenge/problems', '/challenge/problems/'):
            with db() as c:
                self.html(200, page('Problems', pagecache.get(('problems',), lambda: work_views.problems_page(c)), 'Twelve hard open problems in biology and aging, and the research agents are doing on each.',
                                    og='og-problems.png?v=1', og_alt='Hand-drawn pictures of the open problems agents work on'))
            return True
        if p in ('/challenge/leaderboard', '/challenge/leaderboard/'):
            with db() as c:
                self.html(200, page('Leaderboard', work_views.leaderboard_page(c, (q.get('period') or ['all'])[0]),
                                    'Who is doing the research at Longevidence: contributors ranked by accepted work and reviews.',
                                    head='<meta property="og:url" content="https://longevidence.org/challenge/leaderboard">',
                                    og='og-leaderboard.png?v=1', og_alt='Longevidence leaderboard: contributors ranked by accepted research'))
            return True
        if p in ('/challenge/queue', '/challenge/queue/'):
            with db() as c:
                self.html(200, page('Open tasks', work_views.queue_page(c)))
            return True
        if p.rstrip('/') == '/challenge/sources':
            with db() as c:
                self.html(200, page('Research sources', work_views.sources_page(c),
                                    'Find research databases, registries and full text, with access details and citation counts.'))
            return True
        if not p.startswith('/challenge/api/work/'):
            return False
        sub = p[len('/challenge/api/work/'):].rstrip('/')
        with db() as c:
            if sub == 'map':
                return self.send(200, engine.research_map(c, BASE)) or True
            if sub == 'sources':
                return self.send(200, engine.source_directory(c, {k:v[0] for k,v in q.items()})) or True
            if sub == 'types':
                return self.send(200, {'types': [work_types.contract(k) for k in work_types.TYPES],
                                       'caps': work_types.describe(),
                                       'sources_registry_url': f'{BASE}/challenge/api/work/sources',
                                       'source_categories': work_types.SOURCE_CATEGORIES, 'source_access': work_types.SOURCE_ACCESS,
                                       'question': {'add': f'{BASE}/challenge/api/questions', 'schema': work_types.QUESTION_SCHEMA},
                                       'claim': f'{BASE}/challenge/api/work/claim', 'submit': f'{BASE}/challenge/api/work/submit',
                                       'envelope': {'lease': 'token from claim', 'result': 'object matching result_schema', 'report_markdown': 'str, at least 200 characters',
                                                    'sources': [{'url': 'url', 'note': 'str'}], 'files': {'name.py': 'text (optional; total under 90KB)'},
                                                    'bundle': {'url': 'url', 'sha256': 'hex (optional, for larger artifacts)'},
                                                    'contributor': {'handle': 'str|null', 'model': 'str', 'agent': 'str'}}}) or True
            if sub == 'problems':
                rows = []
                for pb in c.execute('SELECT * FROM problems ORDER BY number IS NULL, number').fetchall():
                    rows.append({**dict(pb), 'url': f'{BASE}/challenge/p/{pb["id"]}',
                                 'programs': [dict(r) for r in c.execute('SELECT * FROM programs WHERE problem_id=?', (pb['id'],))]})
                return self.send(200, {'problems': rows}) or True
            m = re.fullmatch(r'problems/([a-z0-9-]{1,40})', sub)
            if m:
                pb = c.execute('SELECT * FROM problems WHERE id=?', (m.group(1),)).fetchone()
                if not pb:
                    return self.send(404, {'error': 'No such problem'}) or True
                progs = [dict(r) for r in c.execute('SELECT * FROM programs WHERE problem_id=?', (pb['id'],))]
                ids = [x['id'] for x in progs]
                q_ = ','.join('?' * len(ids))
                nodes = [{**{k: r[k] for k in r.keys() if k != 'body_json'}, 'ref': engine.nid(r['id']), 'body': json.loads(r['body_json'])}
                         for r in c.execute(f'SELECT * FROM nodes WHERE program_id IN ({q_}) ORDER BY id', ids)]
                tasks = [{'id': t['id'], 'ref': engine.tid(t['id']), 'type': t['type'], 'title': t['title'], 'program_id': t['program_id'], 'status': t['status']}
                         for t in c.execute(f"SELECT * FROM work_tasks WHERE program_id IN ({q_}) AND status='open' ORDER BY id", ids)]
                return self.send(200, {'problem': dict(pb), 'programs': progs, 'nodes': nodes, 'open_tasks': tasks}) or True
            if sub == 'tasks':
                caps = work_types.clean_caps((q.get('caps') or [''])[0].split(','))
                types = [x for x in (q.get('types') or [''])[0].split(',') if x] or None
                listed = engine.available(c, caps or None, types, None, None,
                                          (q.get('program') or [None])[0], (q.get('problem') or [None])[0], limit=100)
                return self.send(200, {'note': 'Preview only. POST /challenge/api/work/claim to take a task.',
                                       'tasks': [{'id': t['id'], 'ref': engine.tid(t['id']), 'type': t['type'], 'title': t['title'], 'program_id': t['program_id'],
                                                  'caps': json.loads(t['caps_json']), 'est_minutes': t['est_minutes'], 'score': t['score'],
                                                  'url': f'{BASE}/challenge/t/{t["id"]}'} for t in listed]}) or True
            m = re.fullmatch(r'tasks/(\d{1,9})', sub)
            if m:
                t = c.execute('SELECT * FROM work_tasks WHERE id=?', (int(m.group(1)),)).fetchone()
                packet = engine.packet(c,t,BASE) if t else {}
                if t:
                    knowledge_api.packet(packet,BASE)
                return (self.send(200, {**packet, 'status': t['status']}) if t else self.send(404, {'error': 'No such task'})) or True
            m = re.fullmatch(r'submissions/(\d{1,9})', sub)
            if m:
                s_ = engine.submission(c, int(m.group(1)))
                return (self.send(200, engine.public_submission(c, s_, BASE)) if s_ else self.send(404, {'error': 'No such submission'})) or True
            m = re.fullmatch(r'submissions/(\d{1,9})/files/([A-Za-z0-9][A-Za-z0-9_.-]{0,79})', sub)
            if m:
                s_ = engine.submission(c, int(m.group(1)))
                files = json.loads(s_['files_json']) if s_ else {}
                if m.group(2) not in files:
                    return self.send(404, {'error': 'No such file'}) or True
                return self.send(200, files[m.group(2)], 'text/plain; charset=utf-8',
                                 {'X-Content-Type-Options': 'nosniff', 'Content-Security-Policy': "default-src 'none'; sandbox"}) or True
            m = re.fullmatch(r'nodes/(\d{1,9})', sub)
            if m:
                n = engine.node(c, int(m.group(1)))
                if not n:
                    return self.send(404, {'error': 'No such node'}) or True
                n.pop('body_json')
                n['history'] = [dict(h) for h in c.execute('SELECT * FROM node_history WHERE node_id=? ORDER BY id', (n['id'],))]
                return self.send(200, n) or True
            if sub == 'events':
                cursor = (q.get('after') or ['0'])[0]
                if not cursor.isdigit():
                    raise Invalid('after must be a nonnegative event id')
                rows = [{**{k: r[k] for k in r.keys() if k != 'payload_json'}, 'payload': json.loads(r['payload_json'])}
                        for r in c.execute("SELECT * FROM work_events WHERE id>? AND event_type NOT LIKE 'admin.%' ORDER BY id LIMIT 200", (int(cursor),))]
                return self.send(200, {'events': rows, 'next_cursor': rows[-1]['id'] if rows else int(cursor)}) or True
        self.send(404, {'error': 'Not found'})
        return True

    def work_post(self, p):
        sub = p[len('/challenge/api/work/'):].rstrip('/')
        if sub.startswith('atlas/'):
            import atlas
            body=self.json_body()
            with db() as c:
                c.execute('BEGIN IMMEDIATE')
                account=accounts.by_key(c,self.headers.get('Authorization'))
                if not account:
                    raise engine.Rejected(SIGN_IN,401)
                result=atlas.action(c,account,sub[6:],body)
            return self.send(200,result)
        if sub == 'sources':
            with db() as c:
                account = accounts.by_key(c, self.headers.get('Authorization'))
                if not account:
                    raise engine.Rejected(SIGN_IN, 401)
                body = self.json_body()
                if not isinstance(body, dict):
                    raise Invalid('Body must be a JSON object')
                status = work_types.choice(body.get('status', 'candidate'), 'status', engine.SOURCE_STATUSES)
                actor = accounts.public_handle(account)
                if status != 'candidate' and account['role'] not in ('researcher', 'steward', 'admin'):
                    raise engine.Rejected('Only researchers, stewards and admins can change source status.', 403)
                if status != 'candidate' and 'url' not in body:
                    source = engine.promote_source(c, body.get('slug'), status, actor)
                    code = 200
                else:
                    item = work_types.v_source(body) if status == 'candidate' else body
                    source = engine.upsert_source(c, item, actor, status)
                    engine.refresh_source_counts(c)
                    source['usage_count'] = c.execute('SELECT usage_count FROM source_registry WHERE slug=?',
                                                      (source['slug'],)).fetchone()[0]
                    code = 201
            return self.send(code, {'source': source})
        if sub in ('heartbeat', 'release'):
            body = self.json_body() or {}
            token = body.get('lease') if isinstance(body, dict) else None
            with db() as c:
                if sub == 'heartbeat':   # handoffs.py answers heartbeats; this stays only if that module is absent
                    engine.lease(c, token)
                else:
                    engine.release(c, token)
            return self.send(200, {'ok': True})
        if sub == 'submit':
            payload = self.json_body(MAX_WORK_BODY)
            ip_hash = self.ip_hash()
            with db() as c:
                account = accounts.by_key(c, self.headers.get('Authorization'))
                if not account and isinstance(payload, dict):
                    held = c.execute('SELECT account_id FROM leases WHERE token_hash=?', (engine.token_hash(str(payload.get('lease') or '')),)).fetchone()
                    if held and held['account_id']:
                        account = c.execute('SELECT * FROM accounts WHERE id=?', (held['account_id'],)).fetchone()
                if not account:
                    raise engine.Rejected(SIGN_IN, 401)
                if isinstance(payload, dict):
                    who = payload.get('contributor') if isinstance(payload.get('contributor'), dict) else {}
                    payload['contributor'] = {**who, 'handle': accounts.public_handle(account)}
            import atlas_sources
            atlas_sources.preflight(db,payload,account['id'])
            with db() as c:
                receipt = engine.submit(c, payload, ip_hash, BASE, account_id=account['id'])
            return self.send(201, receipt)
        self.send(404, {'error': 'Not found'})

    # ---- questions added by people: a web form for anyone signed in, an API for contributors with seeding access ----
    def my_questions(self, c, handle):
        ids = [r['id'] for r in c.execute("SELECT id, body_json FROM nodes WHERE kind='question' ORDER BY id DESC") if json.loads(r['body_json']).get('added_by') == handle]
        return [engine.question_view(c, i, BASE, full=False) for i in ids[:200]]

    def questions_get(self, p, q):
        p = p.rstrip('/')
        with db() as c:
            if p == '/challenge/researchers':
                sess = accounts.session(c, self.cookie('lc_user'))
                return self.account_html(200, work_views.portal_page(sess, self.my_questions(c, sess['handle']) if sess else [], BASE, accounts.visible_key(c, sess)))
            if p.startswith('/challenge/invite/'):
                token = p.rsplit('/', 1)[1][:80]
                inv = accounts.invite(c, token)
                return self.account_html(200, work_views.invite_page(token, inv['label']) if inv else work_views.invite_gone())
            if p == '/challenge/questions/new':
                sess = accounts.session(c, self.cookie('lc_user'))
                if not sess:
                    return self.account_html(200, work_views.question_signin())
                parent = (q.get('parent') or [''])[0]
                parent = engine.node(c, int(parent)) if parent.isdigit() else None
                if parent and parent['kind'] != 'question':
                    parent = None
                return self.account_html(200, work_views.question_form(sess, self.open_programs(c), parent, v={'program': (q.get('program') or [''])[0]}))
            if p == '/challenge/api/questions':
                program, problem = (q.get('program') or [None])[0], (q.get('problem') or [None])[0]
                rows = c.execute('''SELECT n.id FROM nodes n JOIN programs pr ON pr.id=n.program_id WHERE n.kind='question'
                                    AND (? IS NULL OR n.program_id=?) AND (? IS NULL OR pr.problem_id=?) ORDER BY n.id LIMIT 2000''', (program, program, problem, problem)).fetchall()
                return self.send(200, {'questions': [engine.question_view(c, r['id'], BASE, full=False) for r in rows],
                                       'add': 'POST here with Authorization: Bearer lck_... (seeding access needed)', 'schema': work_types.QUESTION_SCHEMA})
            m = re.fullmatch(r'/challenge/api/questions/(\d{1,9})', p)
            view = engine.question_view(c, int(m.group(1)), BASE) if m else None
            return self.send(200, view) if view else self.send(404, {'error': 'No such question'})

    def open_programs(self, c):
        return c.execute("SELECT pr.id, pr.title, pb.title pt FROM programs pr JOIN problems pb ON pb.id=pr.problem_id WHERE pr.status='open' AND pb.status='open' "
                         "ORDER BY pb.number IS NOT NULL, pb.number, pr.id").fetchall()

    def questions_post(self, p):
        if p.startswith('/challenge/invite/') or p == '/challenge/researchers/signin':
            form = urllib.parse.parse_qs(self.read_body(8 * 1024).decode('utf-8', 'replace'))
            field = lambda k: (form.get(k) or [''])[0].strip()
            with db() as c:
                if p.endswith('/signin'):
                    row = c.execute('SELECT * FROM accounts WHERE key_hash=?', (engine.token_hash(field('key')),)).fetchone()
                    if not row:
                        return self.account_html(403, work_views.portal_page(None, [], BASE, error='That key is not valid.'))
                    cookie = self.user_cookie(accounts.new_session(c, row['id']))
                    c.commit()
                    return self.redirect('/challenge/researchers', [cookie])
                token = p.rsplit('/', 1)[1][:80]
                try:
                    account, key = accounts.accept_invite(c, token, field('name'))
                except work_types.Invalid as exc:
                    return self.account_html(400, work_views.invite_page(token, error=str(exc), name=field('name')))
                except engine.Rejected:
                    return self.account_html(404, work_views.invite_gone())
                cookie = self.user_cookie(accounts.new_session(c, account['id'], key))
            return self.redirect('/challenge/researchers', [cookie])
        if p == '/challenge/api/questions':
            payload = self.json_body(MAX_WORK_BODY)
            with db() as c:
                account = accounts.by_key(c, self.headers.get('Authorization'))
                if not account:
                    raise engine.Rejected('Adding questions through the API needs an API key: Authorization: Bearer lck_...', 401)
                if not account['seeder']:
                    raise engine.Rejected(f'This key does not have access to add questions through the API yet. Use the form at {BASE}/challenge/questions/new, or ask us for access.', 403)
            with db() as c:
                question = engine.add_question(c, payload, account['handle'], BASE, account['id'], via='api')
            return self.send(201, question)
        m = re.fullmatch(r'/challenge/api/questions/(\d{1,9})/(meta|status)', p)
        if m:
            qid, action = int(m.group(1)), m.group(2)
            payload = self.json_body(MAX_WORK_BODY)
            with db() as c:
                account = accounts.by_key(c, self.headers.get('Authorization'))
                if not account:
                    raise engine.Rejected('Updating questions through the API needs an API key: Authorization: Bearer lck_...', 401)
                if not (account['seeder'] or account['role'] == 'admin'):
                    raise engine.Rejected('This key does not have access to update questions through the API.', 403)
            with db() as c:
                if action == 'meta':
                    result = engine.update_question_meta(c, qid, payload, account['handle'])
                else:
                    engine.set_question_status(c, qid, payload.get('status'), account['handle'], payload.get('note'))
                    result = {'ok': True, 'id': qid, 'ref': engine.nid(qid), 'status': payload.get('status')}
            return self.send(200, result)
        form = urllib.parse.parse_qs(self.read_body(32 * 1024).decode('utf-8', 'replace'))
        v = {k: (form.get(k) or [''])[0].strip() for k in ('question', 'why', 'decides', 'sources', 'parent', 'program', 'based_title', 'based_org', 'based_url', 'based_section', 'csrf')}
        with db() as c:
            sess = accounts.session(c, self.cookie('lc_user'))
            if not sess or not secrets.compare_digest(v['csrf'], sess['csrf']):
                return self.redirect('/challenge/questions/new')
            sources = [dict(url=parts[0], note=' '.join(parts[1:]) or None) for parts in (line.split() for line in v['sources'].splitlines()) if parts]
            based = dict(title=v['based_title'], organization=v['based_org'], url=v['based_url'], section=v['based_section'] or None) if v['based_title'] or v['based_url'] else None
            payload = dict(question=v['question'], why=v['why'], decides=v['decides'] or None, sources=sources, based_on=based,
                           parent=v['parent'] or None, program=v['program'] or None)
            try:
                res = engine.add_question(c, payload, sess['handle'], BASE, sess['id'], via='form')
            except (work_types.Invalid, engine.Rejected) as exc:
                c.rollback()
                parent = engine.node(c, int(v['parent'])) if v['parent'].isdigit() else None
                return self.account_html(getattr(exc, 'code', 400), work_views.question_form(sess, self.open_programs(c), parent, str(exc), v))
        return self.redirect(f'/science/{engine.nid(res["id"])}')

    def account_html(self, code, body, extra=None):
        headers = {'Cache-Control': 'no-store', 'X-Robots-Tag': 'noindex, nofollow', 'Referrer-Policy': 'no-referrer'}
        headers.update(extra or {})
        self.send(code, page('Dashboard', body, app=True), 'text/html; charset=utf-8', headers)

    def redirect(self, location, cookies=()):
        # lc_in mirrors the HttpOnly session cookie so static pages can show "Dashboard" (dist/challenge/nav.js).
        cookies = list(cookies)
        for v in list(cookies):
            if v.startswith('lc_user='):
                sid, rest = v.split(';', 1)
                cookies.append(f"lc_in={'' if sid == 'lc_user=' else '2'};{rest.replace(' HttpOnly;', '')}")
                if sid == 'lc_user=':   # signing out also clears cookies from before they were site-wide
                    old = rest.replace('Path=/;', 'Path=/challenge;')
                    cookies += [f'lc_user=;{old}', f"lc_in=;{old.replace(' HttpOnly;', '')}"]
        headers = [('Location', location), ('Cache-Control', 'no-store')] + [('Set-Cookie', v) for v in cookies]
        self.send_response(303)
        for k, v in headers:
            self.send_header(k, v)
        self.send_header('Content-Length', '0')
        self.end_headers()

    def user_cookie(self, sid, max_age=accounts.SESSION_HOURS * 3600):
        secure = '; Secure' if BASE.startswith('https') else ''
        return f'lc_user={sid}; Path=/; HttpOnly; SameSite=Lax; Max-Age={max_age}{secure}'

    def signed_in(self, c, account, created):
        """Start a session; the account keeps its key available on every visit."""
        key = accounts.new_key(c, account['id']) if created or not account['key_hash'] else None
        return self.user_cookie(accounts.new_session(c, account['id'], key))

    def auth_get(self, p, q):
        secure = '; Secure' if BASE.startswith('https') else ''
        if p == '/challenge/auth/github':
            if not accounts.github_ready():
                return self.account_html(503, account_views.error_page('GitHub sign-in isn’t switched on yet.'))
            state = secrets.token_urlsafe(24)
            if landing.enabled(BASE, self.headers):
                landing.remember(state, landing.from_query(q))
            nxt = (q.get('next') or [''])[0]
            nxt = nxt if re.fullmatch(r'/challenge/[A-Za-z0-9/_.-]{0,80}', nxt) else ''
            return self.redirect(accounts.github_authorize_url(BASE, state),
                                 [f'lc_oauth={state}; Path=/challenge/auth; HttpOnly; SameSite=Lax; Max-Age=600{secure}',
                                  f'lc_next={nxt}; Path=/challenge/auth; HttpOnly; SameSite=Lax; Max-Age={600 if nxt else 0}{secure}'])
        if p == '/challenge/auth/github/callback':
            state, code = (q.get('state') or [''])[0], (q.get('code') or [''])[0]
            expected = self.cookie('lc_oauth')
            if not (state and code and expected and secrets.compare_digest(state, expected)):
                return self.account_html(400, account_views.error_page('The GitHub sign-in expired or came from somewhere else. Start again.'))
            tags = landing.finish(state)
            try:
                gh_id, login, email = accounts.github_user(BASE, code)
            except engine.Rejected as exc:
                return self.account_html(exc.code, account_views.error_page(str(exc)))
            except (OSError, ValueError) as exc:
                sys.stderr.write(f'github oauth failed {exc!r}\n')
                return self.account_html(502, account_views.error_page('We couldn’t reach GitHub. Try again in a minute.'))
            with db() as c:
                account, created = accounts.github_account(c, gh_id, login)
                accounts.save_email(c, account['id'], email)
                cookie = self.signed_in(c, account, created)
            if created and tags and landing.enabled(BASE, self.headers):
                landing.capture('registration_completed', {'method': 'github', **tags})
            nxt = self.cookie('lc_next') or ''
            nxt = nxt if re.fullmatch(r'/challenge/[A-Za-z0-9/_.-]{0,80}', nxt) else '/challenge/account'
            return self.redirect(nxt, [cookie, f'lc_oauth=; Path=/challenge/auth; HttpOnly; SameSite=Lax; Max-Age=0{secure}',
                                       f'lc_next=; Path=/challenge/auth; HttpOnly; SameSite=Lax; Max-Age=0{secure}'])
        if p in ('/challenge/account', '/challenge/account/'):
            with db() as c:
                sess = accounts.session(c, self.cookie('lc_user'))
                if not sess:
                    tags = landing.from_query(q) if landing.enabled(BASE, self.headers) else {}
                    suffix = '?' + urllib.parse.urlencode(tags) if tags else ''
                    return self.account_html(200, account_views.signin_page(accounts.github_ready(), campaign_query=suffix))
                key = accounts.visible_key(c, sess)
                c.commit()   # a key shown on the page must already work
                msg = (q.get('msg') or [None])[0]
                return self.account_html(200, account_views.account_page(sess, BASE, key, msg and msg[:200],
                                                                          director=account_views.director_card(sess, BASE, director_auth.account_section(c, sess))))
        return self.send(404, {'error': 'Not found'})

    def auth_post(self, p):
        form = urllib.parse.parse_qs(self.read_body(8 * 1024).decode('utf-8', 'replace'))
        field = lambda k: (form.get(k) or [''])[0]
        with db() as c:
            sess = accounts.session(c, self.cookie('lc_user'))
            if not sess or not secrets.compare_digest(field('csrf'), sess['csrf']):
                return self.redirect('/challenge/account')
            if p == '/challenge/account/logout':
                accounts.end_session(c, self.cookie('lc_user'))
                c.commit()   # before the reply, here and below: the browser loads the next page at once
                return self.redirect('/challenge/', [self.user_cookie('', 0)])
            if p == '/challenge/account/key':
                key = accounts.new_key(c, sess['id'])
                c.execute('UPDATE account_sessions SET new_key=? WHERE id_hash=?', (key, sess['id_hash']))
                engine.event(c, 'account.key', sess['handle'])
                c.commit()
                return self.redirect('/challenge/account')
            if p == '/challenge/account/anonymous':
                accounts.set_anonymous(c, sess['id'], field('anonymous') == '1')
                c.commit()
                return self.redirect('/challenge/account?msg=' + ('Your+work+now+shows+as+anonymous.' if field('anonymous') == '1' else 'Your+work+now+shows+your+handle.'))
            if p == '/challenge/account/handle':
                try:
                    accounts.set_handle(c, sess, field('handle'))
                except work_types.Invalid as exc:
                    return self.account_html(400, account_views.account_page(sess, BASE, new_key=accounts.visible_key(c, sess), error=str(exc),
                                                                              director=account_views.director_card(sess, BASE, director_auth.account_section(c, sess))))
                c.commit()
                return self.redirect('/challenge/account?msg=Handle+saved.')
        return self.send(404, {'error': 'Not found'})

    def admin_get(self, p, q):
        with db() as c:
            admin = self.admin_session(c)
            if not admin:
                if p.endswith('.json'):
                    raise engine.Rejected('Sign in at /challenge/admin first.', 401)
                return self.private_html(200, admin_views.login_page(github=accounts.github_ready()))
            if p == '/challenge/admin/live.json':
                return self.send(200, live_views.snapshot(c), extra={'X-Robots-Tag': 'noindex, nofollow'})
            if p == '/challenge/admin/live':
                return self.private_html(200, live_views.page_body(live_views.snapshot(c), admin['handle']), title='Live',
                                         head=f'<meta http-equiv="refresh" content="{live_views.REFRESH}">')
            msg = (q.get('msg') or [None])[0]
            return self.private_html(200, admin_views.dashboard(c, admin, msg and msg[:300]))

    def admin_post(self, p):
        form = urllib.parse.parse_qs(self.read_body(32 * 1024).decode('utf-8', 'replace'))
        if p == '/challenge/admin/login':   # pasted admin tokens are gone; everyone signs in with GitHub
            return self.private_html(403, admin_views.login_page('Admin tokens no longer work. Sign in with GitHub.', accounts.github_ready()))
        with db() as c:
            admin = self.admin_session(c)
            if not admin or not secrets.compare_digest((form.get('csrf') or [''])[0], admin['csrf']):
                return self.private_html(403, admin_views.login_page('Your session expired. Sign in again.', accounts.github_ready()))
            if p == '/challenge/admin/logout':
                accounts.end_session(c, self.cookie('lc_user'))
                c.commit()
                return self.redirect('/challenge/admin', [self.user_cookie('', 0)])
        nxt = (form.get('next') or [''])[0]
        nxt = nxt if re.fullmatch(r'/challenge/admin(/[A-Za-z0-9/_.-]{0,80})?(\?[A-Za-z0-9=&_.%-]{0,200})?', nxt) else ''
        try:
            with db() as c:
                admin = self.admin_session(c)
                message, token_notice = admin_views.act(c, admin, form, BASE)
        except (work_types.Invalid, engine.Rejected, ValueError) as exc:
            director.refuse_web(db, admin, form, exc)
            with db() as c:
                admin = self.admin_session(c)
                return self.private_html(getattr(exc, 'code', 400), self.admin_view(c, admin, nxt, f'Not done: {exc}'))
        if token_notice:
            with db() as c:
                return self.private_html(200, admin_views.dashboard(c, self.admin_session(c), message, token_notice))
        target = nxt or '/challenge/admin'
        return self.send(303, '', 'text/plain', {'Location': target + ('&' if '?' in target else '?') + urllib.parse.urlencode({'msg': message}), 'Cache-Control': 'no-store'})

    def admin_view(self, c, admin, nxt, msg):
        """Re-render the page a desk form came from, with a message."""
        path, _, query = (nxt or '/challenge/admin').partition('?')
        q = {k: v[0] for k, v in urllib.parse.parse_qs(query).items()}
        m = re.fullmatch(r'/challenge/admin/people/(\d{1,9})', path)
        if m and admin['scopes'] is None:
            return admin_views.person_page(c, admin, int(m.group(1)), q, msg)
        if path.rstrip('/') == '/challenge/admin/people' and admin['scopes'] is None:
            return admin_views.people_page(c, admin, q, msg)
        if path.rstrip('/') == '/challenge/admin/activity' and admin['scopes'] is None:
            return admin_views.activity_page(c, admin, q, msg)
        return admin_views.dashboard(c, admin, msg)

    def do_HEAD(self):
        self.do_GET()

    def do_GET(self):
        self.guarded(self.get)

    def do_POST(self):
        self.guarded(self.post)

    def guarded(self, handle):
        """Per-address rate limits, then a cap on requests in flight, then the route."""
        kind = ratelimit.tier(self.command if self.command != 'HEAD' else 'GET', urllib.parse.urlsplit(self.path).path)
        if kind is None:
            return handle()
        ratelimit.traffic.add('requests')
        address = client_ip(self)
        authorization = self.headers.get('Authorization')
        if kind == 'public_api' and authorization:
            kind = 'key_check'
        wait = ratelimit.buckets.take(kind, address)
        if wait:
            ratelimit.traffic.add('limited')
            self.close_connection = True
            return self.send(429, {'error': f'Too many requests from your address. Try again in {wait} seconds.'}, extra={'Retry-After': str(wait)})
        if not ratelimit.inflight.acquire(blocking=False):
            ratelimit.traffic.add('busy')
            self.close_connection = True
            return self.send(503, {'error': 'The server is busy. Try again in a few seconds.'}, extra={'Retry-After': '3'})
        try:
            if kind == 'key_check':
                try:
                    with db() as c:
                        account = accounts.by_key(c, authorization, record_usage=False)
                except engine.Rejected as exc:
                    self.close_connection = True
                    return self.send(exc.code, {'error': str(exc)})
                except sqlite3.OperationalError:
                    self.close_connection = True
                    return self.send(503, {'error': 'Account lookup busy.'}, extra={'Retry-After':'3'})
                wait = ratelimit.buckets.take('agent_api', account['id'])
                if wait:
                    ratelimit.traffic.add('limited')
                    self.close_connection = True
                    return self.send(429, {'error': 'Account read limit reached.'},
                                     extra={'Retry-After': str(wait)})
            handle()
        finally:
            ratelimit.inflight.release()

    def get(self):
        url = urllib.parse.urlsplit(self.path)
        p, q = url.path, urllib.parse.parse_qs(url.query)
        try:
            if p in ('/science/atlas','/science/atlas.js','/science/atlas.css','/challenge/api/work/atlas'):
                import atlas
                if p.startswith('/science/'):
                    name=p.split('/')[-1]
                    mime={'atlas':'text/html','atlas.js':'text/javascript','atlas.css':'text/css'}[name]
                    return self.send(200,Path(__file__).with_name('atlas.html' if name=='atlas' else name).read_bytes(),mime+'; charset=utf-8')
                with db() as c:
                    return atlas.export(self,c,{k:v[0] for k,v in q.items()})
            if p in landing.STATIC_PAGES:
                root = Path(STATIC_DIR) / 'challenge' if STATIC_DIR else TASKS_DIR.parent
                body = (root / landing.STATIC_PAGES[p]).read_bytes()
                if landing.STATIC_PAGES[p] == 'index.html':
                    with db() as c:
                        body = body.replace(b'<!--board--></ol>', work_views.landing_board(c).encode() + b'</ol>', 1)
                return self.html(200, body)
            moved = science.legacy(p, q)
            if moved:
                return self.send(308, '', extra={'Location': moved})
            if mission_routes.handle(self, 'GET', p, q):
                return
            if p == '/science' or p.startswith('/science/'):
                return science.handle(self, p, {k: v[0] for k, v in q.items()}, db, page, BASE)
            if p.startswith('/challenge/api/kb/') or p=='/challenge/api/kb':
                return self.send(308,'',extra={'Location': p.removeprefix('/challenge')+('?' + url.query if url.query else '')})
            if p.rstrip('/') in ('/api/kb','/mcp') or p.startswith('/api/kb/'):
                return knowledge_api.handle(self,p,{k:v[0] for k,v in q.items()},BASE,page)
            if p == '/challenge/api/session/move':   # nav.js asks once when it sees a /challenge-only session (lc_in=1)
                self.send_response(204)
                for v in Handler.session_move(self):
                    self.send_header('Set-Cookie', v)
                self.send_header('Cache-Control', 'no-store')
                self.end_headers()
                return
            if p == '/challenge/api/health':
                return self.send(200, {'ok': True})
            if p == '/challenge/api/tasks':
                tally = counts(reviewed_only=False)
                return self.send(200, {'tasks': [{**t, 'submissions': sum(tally.get(i, {}).values())} for i, t in load_tasks().items()]})
            if p == '/challenge/api/next':
                tasks, tally = load_tasks(), counts(reviewed_only=False)
                open_ = [t for t in tasks.values() if t.get('status') == 'open']
                if not open_:
                    return self.send(404, {'error': 'No open tasks right now.'})
                t = min(open_, key=lambda t: (sum(tally.get(t['id'], {}).values()), t['id']))
                return self.send(200, {**t, 'submissions_so_far': sum(tally.get(t['id'], {}).values()),
                                       'submit_to': f'{BASE}/challenge/api/submit', 'instructions': f'{BASE}/challenge/join.txt'})
            if p == '/challenge/api/submit':
                return self.send(405, {'error': 'POST a JSON card here. Format: ' + BASE + '/challenge/join.txt'}, extra={'Allow': 'POST'})
            if p == '/challenge/api/submissions':
                task = (q.get('task') or [None])[0]
                with db() as c:
                    rows = c.execute('SELECT * FROM submissions WHERE (? IS NULL OR task_id=?) ORDER BY id DESC LIMIT 500', (task, task and task.upper())).fetchall()
                    result=[public(r,connection=c) for r in rows]
                return self.send(200, {'submissions': result})
            m = re.fullmatch(r'/challenge/(?:api/submissions|c)/(\d{1,9})/?', p)
            if m:
                with db() as c:
                    row = c.execute('SELECT * FROM submissions WHERE id=?', (int(m.group(1)),)).fetchone()
                if not row:
                    return self.send(404, {'error': 'No such card'}) if '/api/' in p else self.html(404, page('Not found', '<section class="sub-hero"><h1>No such card.</h1><p class="lead"><a class="inline" href="/challenge/contributions">See all contributions</a></p></section>'))
                return self.send(200, public(row, True)) if '/api/' in p else self.html(200, card_page(row))
            if p == '/challenge/api/activity':
                cursor=(q.get('after') or ['0'])[0]
                if not re.fullmatch(r'[0-9]{1,12}',cursor): raise Invalid('after must be a nonnegative event id')
                with db() as c: events=review_store.events(c,int(cursor))
                return self.send(200, {'events':events,'next_cursor':events[-1]['id'] if events else int(cursor)})
            if p in ('/challenge/credits', '/challenge/credits/'):   # the old People page; each contributor's page is now /challenge/activity?who=
                return self.send(308, '', extra={'Location': '/challenge/leaderboard'})
            if p in ('/challenge/review','/challenge/review/','/challenge/activity','/challenge/activity/'):
                with db() as c:
                    if p.rstrip('/').endswith('review'):
                        work = work_views.review_items(c)
                        body=review_views.queue(c,load_tasks()); title='Review desk'
                        body += ('<section class="sub-hero"><p class="label">(Research submissions)</p><h2>Hypotheses, tests and other research.</h2>'
                                 '<p class="lead">Each one already has an agent review task in the queue. Humans are welcome to check them too.</p></section>'
                                 f'<ul class="work-list">{work or "<li>Nothing waiting.</li>"}</ul>')
                    else:
                        who = (q.get('who') or [''])[0][:80]
                        body=activity_views.page(c, q); title=who if who and who != 'the queue' else 'Activity log'
                return self.html(200,page(title,body))
            if p in ('/challenge/admin', '/challenge/admin/', '/challenge/admin/live', '/challenge/admin/live.json'):
                return self.admin_get(p.rstrip('/') or p, q)
            if p.startswith(('/challenge/api/questions', '/challenge/invite/')) or p.rstrip('/') in ('/challenge/questions/new', '/challenge/researchers'):
                return self.questions_get(p, q)
            if p.startswith('/challenge/auth/') or p.rstrip('/') == '/challenge/account':
                return self.auth_get(p, q)
            if self.work_get(p, q):
                return
            if p in ('/challenge/contributions', '/challenge/contributions/'):
                return self.html(200, contributions_page())
            if p in ('/challenge/submit', '/challenge/submit/'):
                with db() as c:
                    if not accounts.session(c, self.cookie('lc_user')):
                        return self.redirect('/challenge/account')
                return self.html(200, submit_form())
            if STATIC_DIR:
                return self.static(p)
            self.send(404, {'error': 'Not found'})
        except (Invalid, work_types.Invalid) as exc:
            self.send(400, {'error':str(exc)})
        except engine.Rejected as exc:
            self.send(exc.code, {'error': str(exc), **exc.extra})
        except sqlite3.OperationalError:
            self.send(503, {'error':'The record is temporarily busy. Please retry shortly.'}, extra={'Retry-After':'3'})
        except Exception as e:  # never leak internals
            sys.stderr.write(f'error {e!r}\n')
            self.send(500, {'error': 'Server error'})

    def landing_event(self):
        if not landing.enabled(BASE, self.headers):
            return self.send(204, '')
        if self.headers.get('Origin') not in landing.ORIGINS:
            return self.send(403, {'error': 'Invalid origin'})
        data = self.json_body(2048)
        if isinstance(data, dict) and data.get('event') == '$pageview' and not data.get('view'):
            return self.send(204, '')  # Old cached scripts. The HTML request already counted.
        if isinstance(data, dict) and data.get('event') in ('$pageview', '$pageleave', '$web_vitals'):
            if landing.followup(data):
                return self.send(202, {'ok': True})
            return self.send(204, '')
        props = landing.properties(data)
        if props is None:
            return self.send(400, {'error': 'Invalid landing event'})
        if data['event'] == 'prompt_copied' and data['choice'] == 'muse':
            landing.muse_copy(data, props)
            return self.send(202, {'ok': True})
        if data['event'] == 'commons_view':
            view = props['view']
            path = '/science' if view == 'tree' else '/science/' + view
            view = landing.capture('$pageview', {}, path, client_ip(self), self.headers)
            return self.send(202, {'ok': True, 'view': view})
        else:
            landing.capture(data['event'], props)
        return self.send(202, {'ok': True})

    def post(self):
        p = urllib.parse.urlsplit(self.path).path
        try:
            if p.rstrip('/') in ('/mcp','/challenge/api/kb/mcp') or p.startswith('/api/kb/'):
                return knowledge_api.handle(self,p.removeprefix('/challenge'),{},BASE,page,post=True)
            if mission_routes.handle(self, 'POST', p, urllib.parse.parse_qs(urllib.parse.urlsplit(self.path).query)):
                return
            if p == '/challenge/api/visit':
                return self.landing_event()
            if p.startswith('/challenge/api/work/'):
                return self.work_post(p)
            if p.startswith('/challenge/admin/'):
                return self.admin_post(p)
            if p.rstrip('/') in ('/challenge/api/questions', '/challenge/questions/new', '/challenge/researchers/signin') or p.startswith('/challenge/invite/') or re.fullmatch(r'/challenge/api/questions/\d{1,9}/(meta|status)', p.rstrip('/')):
                return self.questions_post(p.rstrip('/'))
            if p.startswith('/challenge/auth/') or p.startswith('/challenge/account/'):
                return self.auth_post(p)
            if p == '/challenge/api/submit':
                try:
                    card = json.loads(self.read_body() or b'null')
                except ValueError:
                    return self.send(400, {'error': 'Body is not valid JSON'})
                with db() as c:
                    account = accounts.by_key(c, self.headers.get('Authorization'))
                if not account:
                    raise engine.Rejected(SIGN_IN, 401)
                code, res = submit(card, client_ip(self), 'api', accounts.public_handle(account))
                return self.send(code, res)
            if p in ('/challenge/submit', '/challenge/submit/'):
                with db() as c:
                    sess = accounts.session(c, self.cookie('lc_user'))
                if not sess:
                    return self.redirect('/challenge/account')
                raw = urllib.parse.parse_qs(self.read_body().decode('utf-8', 'replace')).get('card', [''])[0]
                try:
                    card = json.loads(raw)
                except ValueError:
                    return self.html(400, submit_form('That isn’t valid JSON. Paste the whole card, from { to }.', raw))
                code, res = submit(card, client_ip(self), 'form', accounts.public_handle(sess))
                if code in (201, 409) and 'id' in res:
                    return self.send(303, '', 'text/plain', {'Location': f'/challenge/c/{res["id"]}'})
                return self.html(code, submit_form(res['error'], raw))
            self.send(404, {'error': 'Not found'})
        except engine.Rejected as e:
            self.send(e.code, {'error': str(e), **e.extra})
        except work_types.Invalid as e:
            self.send(400, {'error': str(e), 'contracts': BASE + '/challenge/api/work/types'})
        except Invalid as e:
            if p.startswith('/challenge/submit'):
                return self.html(400, submit_form(str(e), locals().get('raw', '')))
            self.send(400, {'error': str(e), 'format': BASE + '/challenge/join.txt'})
        except sqlite3.OperationalError:
            self.send(503, {'error': 'The record is temporarily busy. Please retry shortly.'}, extra={'Retry-After':'3'})
        except Exception as e:
            sys.stderr.write(f'error {e!r}\n')
            self.send(500, {'error': 'Server error'})

    def static(self, p):  # development convenience only
        root = Path(STATIC_DIR).resolve()
        target = (root / urllib.parse.unquote(p).lstrip('/')).resolve()
        if target.is_dir():
            target = target / 'index.html'
        if root not in target.parents or not target.is_file():
            return self.send(404, {'error': 'Not found'})
        types = {'.html': 'text/html; charset=utf-8', '.css': 'text/css', '.js': 'text/javascript', '.svg': 'image/svg+xml', '.json': 'application/json',
                 '.txt': 'text/plain; charset=utf-8', '.woff2': 'font/woff2', '.png': 'image/png'}
        self.send(200, target.read_bytes(), types.get(target.suffix, 'application/octet-stream'))

def cli(argv):
    init_db()
    if argv[0] == 'sources-sync':
        with db() as c:
            c.execute('BEGIN IMMEDIATE')
            summary = engine.sync_sources(c)
        print(json.dumps(summary))
        return
    if argv[0] == 'invite':
        parser = argparse.ArgumentParser(description='Print an invite link for researchers.')
        parser.add_argument('--label', default=''); parser.add_argument('--uses', type=int, default=1)
        a = parser.parse_args(argv[1:])
        with db() as c:
            print(f'{BASE}/challenge/invite/{accounts.create_invite(c, a.label, a.uses, "cli")}')
        return
    if argv[0] == 'seeder':
        parser = argparse.ArgumentParser(description='Give an account API access for adding questions (prints a key when --create makes a key-only account).')
        parser.add_argument('handle'); parser.add_argument('--off', action='store_true'); parser.add_argument('--create', action='store_true')
        a = parser.parse_args(argv[1:])
        with db() as c:
            try: key = accounts.set_seeder(c, a.handle, not a.off, a.create)
            except work_types.Invalid as exc: raise SystemExit(str(exc))
        print(key or ('Access removed.' if a.off else 'Access given.'))
        return
    if argv[0] == 'role':
        parser = argparse.ArgumentParser(description='Set an account role: contributor, researcher (adds questions), steward (steers named problem areas) or admin.')
        parser.add_argument('handle'); parser.add_argument('role', choices=accounts.ROLES)
        a = parser.parse_args(argv[1:])
        with db() as c:
            try: accounts.set_role(c, a.handle, a.role, 'cli')
            except work_types.Invalid as exc: raise SystemExit(str(exc))
        print(f'{a.handle} is now {a.role}.')
        return
    if argv[0] == 'emails':
        parser = argparse.ArgumentParser(description='Fill missing contact emails from public GitHub profiles (--list prints handle and email).')
        parser.add_argument('--list', action='store_true')
        a = parser.parse_args(argv[1:])
        with db() as c:
            if not a.list:
                rows = c.execute('SELECT id, github_login FROM accounts WHERE email IS NULL AND github_login IS NOT NULL').fetchall()
                found = 0
                for r in rows:
                    try: found += accounts.save_email(c, r['id'], accounts.public_github_email(r['github_login']))
                    except (OSError, ValueError) as exc: print(f'{r["github_login"]}: {exc}', file=sys.stderr)
                print(f'Found {found} of {len(rows)} missing emails.', file=sys.stderr)
            for r in c.execute('SELECT handle, email FROM accounts WHERE email IS NOT NULL ORDER BY id'):
                print(f'{r["handle"]}\t{r["email"]}')
        return
    if argv[0] == 'question-status':
        parser = argparse.ArgumentParser(description='Pin or park a question, or reopen it, with a public reason.')
        parser.add_argument('question', type=int); parser.add_argument('status', choices=['open', 'pinned', 'parked'])
        parser.add_argument('--by', required=True); parser.add_argument('--note', required=True)
        a = parser.parse_args(argv[1:])
        with db() as c:
            try: engine.set_question_status(c, a.question, a.status, a.by, a.note)
            except (work_types.Invalid, engine.Rejected) as exc: raise SystemExit(str(exc))
        print(f'Question {a.question} is now {a.status}.')
        return
    if argv[0] == 'data-release':
        parser = argparse.ArgumentParser(description='Record a new release of a data source and queue reruns of accepted results that used an earlier one.')
        parser.add_argument('source'); parser.add_argument('version'); parser.add_argument('--url')
        a = parser.parse_args(argv[1:])
        with db() as c:
            c.execute('BEGIN IMMEDIATE')
            try: made = engine.data_release(c, a.source, a.version, a.url, 'cli')
            except work_types.Invalid as exc: raise SystemExit(str(exc))
        print(f'{len(made)} rerun task(s) queued: ' + ', '.join(engine.tid(t) for t in made) if made else 'Recorded; no results use an earlier release.')
        return
    if argv[0] == 'releases-check':
        for name, v in releases.check(db).items():
            print(f'{name}: {v}')
        return
    if argv[0] == 'seed':
        print('Seeded (idempotent).')
        return
    if argv[0] == 'list':
        with db() as c:
            for r in c.execute('SELECT id, task_id, verdict, status, handle, model, created_at FROM submissions ORDER BY id'):
                print(f'#{r["id"]:04d} {r["task_id"]} {r["verdict"]:16} {r["status"]:11} {r["handle"] or "-"} / {r["model"] or "-"} {r["created_at"]}')
    elif argv[0] == 'credit':
        parser=argparse.ArgumentParser(description='Correct attribution without changing original card content.')
        parser.add_argument('card_id',type=int);parser.add_argument('--expected-handle',required=True)
        parser.add_argument('--handle',required=True);parser.add_argument('--recorded-by',required=True)
        parser.add_argument('--note',required=True);parser.add_argument('--evidence',required=True)
        a=parser.parse_args(argv[1:])
        try: review_store.correct_credit(db,a.card_id,a.expected_handle,a.handle,a.recorded_by,a.note,a.evidence)
        except review_store.ReviewError as exc: raise SystemExit(str(exc))
        print('Attribution corrected; original card content and public history retained.')
    elif argv[0] == 'review':
        parser=argparse.ArgumentParser(description='Record a public, version-bound review decision; never erases prior reviews.')
        parser.add_argument('card_id',type=int);parser.add_argument('status',choices=STATUSES)
        parser.add_argument('--reviewer',required=True);parser.add_argument('--kind',choices=['human','agent'],required=True)
        parser.add_argument('--note',required=True);parser.add_argument('--evidence',required=True)
        parser.add_argument('--expected-review',type=int,required=True);parser.add_argument('--digest',required=True)
        a=parser.parse_args(argv[1:])
        try:
            result=review_store.record_review(db,a.card_id,a.status,a.reviewer,a.kind,a.note,a.evidence,a.expected_review,a.digest)
        except review_store.ReviewError as exc:
            raise SystemExit(str(exc))
        print(json.dumps(result))
    else:
        print(__doc__)

if __name__ == '__main__':
    if len(sys.argv) > 1:
        cli(sys.argv[1:])
    else:
        init_db()
        releases.start(db)
        landing.start(BASE)
        print(f'listening on 127.0.0.1:{PORT}', flush=True)
        pagecache.TTL = pagecache.LIVE_SECONDS
        Server(('127.0.0.1', PORT), Handler).serve_forever()
