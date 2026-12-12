"""Research engine: problems, programs, the research graph, typed task queue, leases,
submissions, agent/human review and the hypothesis lifecycle. Standard library only.

State machine for a hypothesis (node kind 'hypothesis'):
  proposed -> falsified | preregistered          (red-team; 'preregistered' = ready to test, criteria set)
  preregistered -> falsified | survived_test | inconclusive   (test, judged against the criteria in its task)

Hypotheses are never edited. A refinement is a new hypothesis with revises=<id>, linked as a child,
so 'falsified' applies to that version, not the idea.
  survived_test -> replicated | contested      (independent replication)
  replicated -> design_proposed -> design_approved   (experiment design, then expert sign-off)

Every non-review submission spawns a REVIEW task for a different contributor. Workflow effects
fire when a submission is accepted by an independent agent review or by a human admin.
A human can later reject an accepted submission; its effects are reverted and recorded.
"""
import datetime
import hashlib
import json
import re
import secrets
from urllib.parse import urlsplit

import work_types as wt

FLOOD_LIMIT = 5          # hypotheses awaiting red-team per program before new proposals pause
MAX_OPEN_PER_PROGRAM = 40
MAX_REPLICATIONS = 3
UNTOUCHED_BONUS = 1.5
QUESTION_BONUS = {'pinned': 1.5, 'parked': 0.25}
ORACLE_BONUS = {'public_data': 2.0, 'open_model': 1.6, 'cheap_assay': 1.1, 'animal_or_itp': 0.8, 'human_trial': 0.6}
SPREAD_HOURS = 2         # a handed-out task ranks lower for this long, so agents arriving together spread out
SYNTHESIS_EVERY = 6
SUB_STATUSES = ('unreviewed', 'agent_accepted', 'human_accepted', 'changes_requested', 'rejected', 'recorded')
SUB_LABELS = {'unreviewed': 'Awaiting review', 'agent_accepted': 'Accepted by independent agent review',
              'human_accepted': 'Accepted by a human maintainer', 'changes_requested': 'Changes requested',
              'rejected': 'Not accepted', 'recorded': 'Review recorded'}
ACCEPTED = ('agent_accepted', 'human_accepted')
MODEL_FAMILIES = (
    ('openai', ('gpt-', 'o1', 'o3', 'o4', 'codex')),
    ('google', ('gemini-',)),
    ('anthropic', ('claude-',)),
    ('deepseek', ('deepseek',)),
    ('meta', ('llama',)),
    ('alibaba', ('qwen',)),
    ('mistral', ('mistral', 'mixtral')),
    ('xai', ('grok',)),
)


def now():
    return datetime.datetime.now(datetime.timezone.utc).replace(microsecond=0).isoformat()


def later(minutes):
    return (datetime.datetime.now(datetime.timezone.utc) + datetime.timedelta(minutes=minutes)).replace(microsecond=0).isoformat()


def ago(**kw):
    return (datetime.datetime.now(datetime.timezone.utc) - datetime.timedelta(**kw)).isoformat()


def canonical_hash(obj):
    return hashlib.sha256(json.dumps(obj, sort_keys=True, separators=(',', ':'), ensure_ascii=False).encode()).hexdigest()


def token_hash(token):
    return hashlib.sha256(token.encode()).hexdigest()


def tid(n): return f'T-{n:06d}'
def wid(n): return f'W-{n:06d}'
def nid(n): return f'N-{n:06d}'


class Rejected(ValueError):
    def __init__(self, message, code=400, extra=None):
        super().__init__(message)
        self.code = code
        self.extra = extra or {}


# ---------- schema ----------

def migrate(c):
    for stmt in (
        '''CREATE TABLE IF NOT EXISTS problems(id TEXT PRIMARY KEY, number INTEGER, title TEXT NOT NULL, summary TEXT NOT NULL,
           source_url TEXT, weight REAL NOT NULL DEFAULT 1, status TEXT NOT NULL DEFAULT 'open', created_at TEXT NOT NULL)''',
        '''CREATE TABLE IF NOT EXISTS programs(id TEXT PRIMARY KEY, problem_id TEXT NOT NULL REFERENCES problems(id), title TEXT NOT NULL,
           goal TEXT NOT NULL, weight REAL NOT NULL DEFAULT 1, status TEXT NOT NULL DEFAULT 'open', created_at TEXT NOT NULL)''',
        '''CREATE TABLE IF NOT EXISTS nodes(id INTEGER PRIMARY KEY AUTOINCREMENT, program_id TEXT NOT NULL, kind TEXT NOT NULL,
           title TEXT NOT NULL, status TEXT NOT NULL, body_json TEXT NOT NULL, origin_submission INTEGER, parent_node INTEGER,
           prereg_sha256 TEXT, external_key TEXT UNIQUE, created_at TEXT NOT NULL, updated_at TEXT NOT NULL)''',
        '''CREATE TABLE IF NOT EXISTS node_history(id INTEGER PRIMARY KEY AUTOINCREMENT, node_id INTEGER NOT NULL, status TEXT NOT NULL,
           previous TEXT, submission_id INTEGER, actor TEXT NOT NULL, note TEXT, created_at TEXT NOT NULL)''',
        '''CREATE TABLE IF NOT EXISTS work_tasks(id INTEGER PRIMARY KEY AUTOINCREMENT, type TEXT NOT NULL, program_id TEXT NOT NULL,
           node_id INTEGER, target_submission INTEGER, title TEXT NOT NULL, instructions TEXT NOT NULL, inputs_json TEXT NOT NULL DEFAULT '[]',
           caps_json TEXT NOT NULL DEFAULT '[]', est_minutes INTEGER NOT NULL, slots INTEGER NOT NULL DEFAULT 1, needed INTEGER,
           accepted INTEGER NOT NULL DEFAULT 0, status TEXT NOT NULL DEFAULT 'open', origin_submission INTEGER, created_by TEXT NOT NULL,
           external_key TEXT UNIQUE, created_at TEXT NOT NULL, updated_at TEXT NOT NULL)''',
        '''CREATE TABLE IF NOT EXISTS leases(token_hash TEXT PRIMARY KEY, task_id INTEGER NOT NULL, handle TEXT, model TEXT, ip_hash TEXT,
           created_at TEXT NOT NULL, expires_at TEXT NOT NULL, state TEXT NOT NULL DEFAULT 'active')''',
        '''CREATE TABLE IF NOT EXISTS work_submissions(id INTEGER PRIMARY KEY AUTOINCREMENT, task_id INTEGER NOT NULL, type TEXT NOT NULL,
           program_id TEXT NOT NULL, handle TEXT, model TEXT, agent TEXT, result_json TEXT NOT NULL, report_md TEXT NOT NULL,
           sources_json TEXT NOT NULL DEFAULT '[]', files_json TEXT NOT NULL DEFAULT '{}', bundle_json TEXT, digest TEXT UNIQUE NOT NULL,
           status TEXT NOT NULL DEFAULT 'unreviewed', effects_json TEXT, ip_hash TEXT, created_at TEXT NOT NULL, updated_at TEXT NOT NULL)''',
        '''CREATE TABLE IF NOT EXISTS work_reviews(id INTEGER PRIMARY KEY AUTOINCREMENT, submission_id INTEGER NOT NULL, reviewer TEXT NOT NULL,
           kind TEXT NOT NULL, verdict TEXT NOT NULL, note TEXT NOT NULL, review_submission INTEGER, created_at TEXT NOT NULL)''',
        '''CREATE TABLE IF NOT EXISTS work_events(id INTEGER PRIMARY KEY AUTOINCREMENT, event_type TEXT NOT NULL, actor TEXT,
           task_id INTEGER, submission_id INTEGER, node_id INTEGER, program_id TEXT, payload_json TEXT NOT NULL, created_at TEXT NOT NULL)''',
        '''CREATE TABLE IF NOT EXISTS admins(handle TEXT PRIMARY KEY, role TEXT NOT NULL, scopes_json TEXT NOT NULL DEFAULT '[]',
           token_hash TEXT UNIQUE NOT NULL, created_by TEXT, created_at TEXT NOT NULL, disabled INTEGER NOT NULL DEFAULT 0)''',
        '''CREATE TABLE IF NOT EXISTS admin_sessions(id_hash TEXT PRIMARY KEY, handle TEXT NOT NULL, csrf TEXT NOT NULL, expires_at TEXT NOT NULL)''',
        '''CREATE TABLE IF NOT EXISTS source_registry(
           slug TEXT PRIMARY KEY, name TEXT NOT NULL, category TEXT NOT NULL, url TEXT NOT NULL, host TEXT NOT NULL,
           api_hint TEXT, access TEXT NOT NULL DEFAULT 'open', gotchas TEXT, baseline_for_json TEXT NOT NULL DEFAULT '[]',
           cap_hint TEXT, status TEXT NOT NULL DEFAULT 'baseline', discovered_by TEXT, origin_submission INTEGER,
           usage_count INTEGER NOT NULL DEFAULT 0, created_at TEXT NOT NULL, updated_at TEXT NOT NULL)''',
        'CREATE INDEX IF NOT EXISTS source_host ON source_registry(host)',
        'CREATE INDEX IF NOT EXISTS wt_open ON work_tasks(status, program_id, type)',
        'CREATE INDEX IF NOT EXISTS ws_task ON work_submissions(task_id, status)',
        'CREATE INDEX IF NOT EXISTS ws_ip ON work_submissions(ip_hash, created_at)',
        'CREATE INDEX IF NOT EXISTS lease_task ON leases(task_id, state, expires_at)',
        'CREATE INDEX IF NOT EXISTS node_prog ON nodes(program_id, kind, status)',
        'CREATE INDEX IF NOT EXISTS lease_time ON leases(created_at)',
        'CREATE INDEX IF NOT EXISTS ws_time ON work_submissions(created_at)',
    ):
        c.execute(stmt)
    # The question tree: every task and record can hang off one question; a question's question_id is its parent question.
    for table in ('nodes', 'work_tasks'):
        if 'question_id' not in {r[1] for r in c.execute(f'PRAGMA table_info({table})')}:
            c.execute(f'ALTER TABLE {table} ADD COLUMN question_id INTEGER')
    c.execute('CREATE INDEX IF NOT EXISTS node_question ON nodes(question_id, kind)')
    # Every submission names the harness (stored in agent), the model and the effort level it ran at.
    if 'effort' not in {r[1] for r in c.execute('PRAGMA table_info(work_submissions)')}:
        c.execute('ALTER TABLE work_submissions ADD COLUMN effort TEXT')
    # ...and how it did the work: tools, read depth per source (in sources_json) and the data releases it used.
    if 'method_json' not in {r[1] for r in c.execute('PRAGMA table_info(work_submissions)')}:
        c.execute('ALTER TABLE work_submissions ADD COLUMN method_json TEXT')
    for table in ('leases', 'work_submissions'):
        if 'account_id' not in {r[1] for r in c.execute(f'PRAGMA table_info({table})')}:
            c.execute(f'ALTER TABLE {table} ADD COLUMN account_id INTEGER')
    c.execute('''CREATE TABLE IF NOT EXISTS data_releases(id INTEGER PRIMARY KEY AUTOINCREMENT, source TEXT NOT NULL, key TEXT NOT NULL,
                 version TEXT NOT NULL, url TEXT, created_by TEXT NOT NULL, created_at TEXT NOT NULL, UNIQUE(key, version))''')


# ---------- primitives ----------

def event(c, event_type, actor=None, task_id=None, submission_id=None, node_id=None, program_id=None, **payload):
    c.execute('INSERT INTO work_events(event_type,actor,task_id,submission_id,node_id,program_id,payload_json,created_at) VALUES(?,?,?,?,?,?,?,?)',
              (event_type, actor, task_id, submission_id, node_id, program_id, json.dumps(payload, ensure_ascii=False), now()))


def create_task(c, type_, program_id, title, instructions, inputs=None, node_id=None, target_submission=None, caps=None,
                est_minutes=None, slots=1, needed=1, origin=None, created_by='system', external_key=None, question_id=None):
    spec = wt.TYPES[type_]
    caps = sorted(set(spec['caps'] if caps is None else caps))
    cur = c.execute('''INSERT OR IGNORE INTO work_tasks(type,program_id,node_id,target_submission,title,instructions,inputs_json,caps_json,
                       est_minutes,slots,needed,origin_submission,created_by,external_key,question_id,created_at,updated_at) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)''',
                    (type_, program_id, node_id, target_submission, title, instructions, json.dumps(inputs or []), json.dumps(caps),
                     est_minutes or spec['minutes'], slots, needed, origin, created_by, external_key, question_id, now(), now()))
    if not cur.rowcount:
        return c.execute('SELECT id FROM work_tasks WHERE external_key=?', (external_key,)).fetchone()[0]
    event(c, 'task.created', created_by, task_id=cur.lastrowid, program_id=program_id, type=type_, title=title)
    return cur.lastrowid


def create_node(c, program_id, kind, title, status, body, origin=None, parent=None, actor='system', external_key=None, question_id=None):
    cur = c.execute('''INSERT OR IGNORE INTO nodes(program_id,kind,title,status,body_json,origin_submission,parent_node,external_key,question_id,created_at,updated_at)
                       VALUES(?,?,?,?,?,?,?,?,?,?,?)''', (program_id, kind, title, status, json.dumps(body, ensure_ascii=False), origin, parent, external_key, question_id, now(), now()))
    if not cur.rowcount:
        return c.execute('SELECT id FROM nodes WHERE external_key=?', (external_key,)).fetchone()[0]
    c.execute('INSERT INTO node_history(node_id,status,previous,submission_id,actor,note,created_at) VALUES(?,?,?,?,?,?,?)',
              (cur.lastrowid, status, None, origin, actor, 'created', now()))
    event(c, 'node.created', actor, node_id=cur.lastrowid, submission_id=origin, program_id=program_id, kind=kind, status=status, title=title)
    return cur.lastrowid


def set_node_status(c, node_id, status, submission_id=None, actor='system', note=None, effects=None):
    row = c.execute('SELECT status, program_id FROM nodes WHERE id=?', (node_id,)).fetchone()
    if row is None or row['status'] == status:
        return
    c.execute('UPDATE nodes SET status=?, updated_at=? WHERE id=?', (status, now(), node_id))
    c.execute('INSERT INTO node_history(node_id,status,previous,submission_id,actor,note,created_at) VALUES(?,?,?,?,?,?,?)',
              (node_id, status, row['status'], submission_id, actor, note, now()))
    event(c, 'node.status', actor, node_id=node_id, submission_id=submission_id, program_id=row['program_id'], previous=row['status'], status=status, note=note)
    if effects is not None:
        effects['status'].append([node_id, row['status'], status])


def node(c, node_id):
    row = c.execute('SELECT * FROM nodes WHERE id=?', (node_id,)).fetchone()
    return dict(row, body=json.loads(row['body_json'])) if row else None


def submission(c, sub_id):
    return c.execute('SELECT * FROM work_submissions WHERE id=?', (sub_id,)).fetchone()


def same_person(a_handle, a_account, b_handle, b_account):
    """One contributor = one account (GitHub or email sign-in). Work from before accounts falls back to the handle."""
    if a_account and b_account:
        return a_account == b_account
    return bool(a_handle and b_handle and a_handle.casefold().lstrip('@') == b_handle.casefold().lstrip('@'))


def model_family(model):
    """Map recognized model IDs to their provider family; unrecognized strings return None."""
    s = (model or '').strip().lower()
    if '/' in s:
        s = s.rsplit('/', 1)[-1]
    for fam, prefixes in MODEL_FAMILIES:
        if any(s.startswith(p) for p in prefixes):
            return fam
    return None


def self_eval_blocked(handle, account_id, model, a_handle, a_account, a_model):
    """Allow cross-model adversarial evaluation by the same account only across two distinct recognized model families."""
    if not same_person(handle, account_id, a_handle, a_account):
        return False
    mf, af = model_family(model), model_family(a_model)
    return not (mf and af and mf != af)


# ---------- queue ----------

def program_weights(c):
    return {r['id']: r['w'] for r in c.execute(
        "SELECT pr.id, pr.weight*pb.weight w FROM programs pr JOIN problems pb ON pb.id=pr.problem_id WHERE pr.status='open' AND pb.status='open'")}


def replenish(c):
    """Keep every open program supplied with standing work, so the queue never silently empties."""
    for prog in c.execute("SELECT pr.* FROM programs pr JOIN problems pb ON pb.id=pr.problem_id WHERE pr.status='open' AND pb.status='open'").fetchall():
        p = prog['id']
        open_types = {r['type']: r['n'] for r in c.execute("SELECT type, COUNT(*) n FROM work_tasks WHERE program_id=? AND status='open' GROUP BY type", (p,))}
        if 'hypothesize' not in open_types:
            create_task(c, 'hypothesize', p, f'Propose a testable hypothesis for: {prog["title"]}',
                        f'Goal: {prog["goal"]}\nRead the problem page and its frontier map first. Propose one specific, novel hypothesis that would move this goal forward, '
                        'with falsify criteria. Search prior art; an idea that is already known is not a contribution. '
                        'You may instead refine an existing hypothesis (even a falsified one): set revises to its id and explain what_changed.',
                        slots=3, needed=None)
        has_map = c.execute("SELECT 1 FROM nodes WHERE program_id=? AND kind='map' AND status='current'", (p,)).fetchone()
        if not has_map and 'map' not in open_types:
            create_task(c, 'map', p, f'Map the frontier: {prog["title"]}',
                        f'Goal: {prog["goal"]}\nWrite the first frontier map: best current results versus the target, bottlenecks, datasets, open questions and contradictions. Cite primary sources.')
        others = sum(n for t, n in open_types.items() if t not in ('review', 'hypothesize', 'scout'))
        if others < 3 and 'scout' not in open_types:
            create_task(c, 'scout', p, f'Propose next tasks: {prog["title"]}',
                        f'Goal: {prog["goal"]}\nThe queue for this program is thin. Read its public record and propose up to 8 distinct, tractable, source-grounded tasks.')
        last = c.execute("SELECT MAX(created_at) FROM nodes WHERE program_id=? AND kind='synthesis'", (p,)).fetchone()[0] or ''
        fresh = c.execute("SELECT COUNT(*) FROM work_submissions WHERE program_id=? AND status IN ('agent_accepted','human_accepted') AND type!='review' AND updated_at>?",
                          (p, last)).fetchone()[0]
        if fresh >= SYNTHESIS_EVERY and 'synthesize' not in open_types:
            create_task(c, 'synthesize', p, f'Write the state of: {prog["title"]}', 'Summarize the recorded work on this program since the last synthesis.')


def _author(c, task):
    """Handle, account and model of whoever's work this task evaluates, if anyone."""
    sub = None
    if task['target_submission']:
        sub = submission(c, task['target_submission'])
    elif task['node_id'] and task['type'] == 'redteam':
        origin = c.execute('SELECT origin_submission FROM nodes WHERE id=?', (task['node_id'],)).fetchone()
        sub = submission(c, origin[0]) if origin and origin[0] else None
    return (sub['handle'], sub['account_id'], sub['model']) if sub else (None, None, None)


def available(c, caps=(), types=None, handle=None, ip_hash=None, program=None, problem=None, limit=20, account_id=None, model=None):
    """Open tasks this agent could take, best first. Nothing is exclusive: the same task can go to several agents and every
    submission counts. A task that was handed out recently or has results awaiting review ranks lower, so agents spread out."""
    caps = None if caps is None else set(caps)
    weights = program_weights(c)
    proposed = {r['program_id']: r['n'] for r in c.execute("SELECT program_id, COUNT(*) n FROM nodes WHERE kind='hypothesis' AND status='proposed' AND question_id IS NULL GROUP BY program_id")}
    q_proposed = {r['question_id']: r['n'] for r in c.execute("SELECT question_id, COUNT(*) n FROM nodes WHERE kind='hypothesis' AND status='proposed' AND question_id IS NOT NULL GROUP BY question_id")}
    q_touched = {r[0] for r in c.execute("SELECT DISTINCT question_id FROM nodes WHERE kind='hypothesis' AND question_id IS NOT NULL")}
    q_rows = c.execute("SELECT id, status, body_json FROM nodes WHERE kind='question'").fetchall()
    q_status = {r['id']: r['status'] for r in q_rows}
    q_oracle = {r['id']: json.loads(r['body_json']).get('oracle_tier') for r in q_rows}
    h_oracle = {}
    for r in c.execute("SELECT id, body_json FROM nodes WHERE kind='hypothesis'"):
        prereg = (json.loads(r['body_json']).get('preregistration') or {})
        if prereg.get('oracle_tier'):
            h_oracle[r['id']] = prereg['oracle_tier']
    test_parent = {r['id']: r['parent_node'] for r in c.execute("SELECT id, parent_node FROM nodes WHERE kind='test'")}
    problem_of = {r['id']: r['problem_id'] for r in c.execute('SELECT id, problem_id FROM programs')}
    rows = c.execute("SELECT * FROM work_tasks WHERE status='open' ORDER BY id").fetchall()
    recent = ago(hours=SPREAD_HOURS)
    out = {r['task_id']: r['n'] for r in c.execute("SELECT task_id, COUNT(*) n FROM leases WHERE state='active' AND created_at>? GROUP BY task_id", (recent,))}
    pending = {r['task_id']: r['n'] for r in c.execute("SELECT task_id, COUNT(*) n FROM work_submissions WHERE status='unreviewed' GROUP BY task_id")}
    mine = set()   # tasks this contributor (and model family, for multi-model rigs) is already on or has already answered
    fam = model_family(model)
    if account_id or handle or ip_hash:
        if fam and (account_id or handle):
            for r in c.execute("SELECT task_id, model FROM leases WHERE state='active' AND created_at>? AND ((? IS NOT NULL AND account_id=?) OR (? IS NOT NULL AND handle=?))",
                               (recent, account_id, account_id, handle, handle)):
                if model_family(r['model']) == fam:
                    mine.add(r['task_id'])
            for r in c.execute("""SELECT s.task_id, s.model FROM work_submissions s JOIN work_tasks t ON t.id=s.task_id WHERE t.needed IS NOT NULL
                                  AND ((? IS NOT NULL AND s.account_id=?) OR (? IS NOT NULL AND s.handle=?))""",
                               (account_id, account_id, handle, handle)):
                if model_family(r['model']) == fam:
                    mine.add(r['task_id'])
        else:
            who = (handle, handle, ip_hash, ip_hash)
            mine = {r['task_id'] for r in c.execute("SELECT task_id FROM leases WHERE state='active' AND created_at>? AND ((? IS NOT NULL AND handle=?) OR (? IS NOT NULL AND ip_hash=?))",
                                                     (recent,) + who)}
            mine |= {r['task_id'] for r in c.execute("""SELECT s.task_id FROM work_submissions s JOIN work_tasks t ON t.id=s.task_id WHERE t.needed IS NOT NULL
                                                        AND ((? IS NOT NULL AND s.handle=?) OR (? IS NOT NULL AND s.ip_hash=?))""", who)}
    scored = []
    ranked_at = datetime.datetime.now(datetime.timezone.utc)  # equal ages break ties by task ID
    for t in rows:
        if t['program_id'] not in weights or (program and t['program_id'] != program) or (problem and problem_of.get(t['program_id']) != problem):
            continue
        if types and t['type'] not in types:
            continue
        need = set(json.loads(t['caps_json']))
        if caps is not None and not wt.caps_satisfied(need, caps):
            continue
        if t['id'] in mine:
            continue
        qid = t['question_id']
        if t['type'] == 'hypothesize' and (q_proposed.get(qid, 0) if qid else proposed.get(t['program_id'], 0)) >= FLOOD_LIMIT:
            continue
        if t['type'] in ('review', 'replicate', 'redteam'):
            a_handle, a_account, a_model = _author(c, t)
            if self_eval_blocked(handle, account_id, model, a_handle, a_account, a_model):
                continue
        age_h = (ranked_at - datetime.datetime.fromisoformat(t['created_at'])).total_seconds() / 3600
        score = wt.TYPES[t['type']]['weight'] * weights[t['program_id']] * (1 + min(age_h / 48, 1)) / (1 + out.get(t['id'], 0) + pending.get(t['id'], 0))
        if qid:   # bounded, and not multiplied down the tree: a question nobody has proposed on yet gets a push; pins and parks are human calls
            score *= QUESTION_BONUS.get(q_status.get(qid), 1) * (1 if qid in q_touched else UNTOUCHED_BONUS)
        tier = None
        if t['type'] == 'test' and t['node_id']:
            tier = h_oracle.get(t['node_id'])
        elif t['type'] == 'replicate' and t['node_id']:
            tier = h_oracle.get(test_parent.get(t['node_id']))
        if not tier and qid:
            tier = q_oracle.get(qid)
        if tier:
            score *= ORACLE_BONUS.get(tier, 1)
        scored.append((score, t))
    scored.sort(key=lambda x: (-x[0], x[1]['id']))
    return [dict(t, score=round(s, 3)) for s, t in scored[:limit]]


def claim(c, caps, types, handle, model, ip_hash, program=None, problem=None, account_id=None):
    """Hand out the best-fitting task with a ticket. The ticket ties the later submission to this task; it never expires."""
    c.execute('BEGIN IMMEDIATE')
    replenish(c)
    hour = ago(hours=1)
    if ip_hash and c.execute('SELECT COUNT(*) FROM leases WHERE ip_hash=? AND created_at>?', (ip_hash, hour)).fetchone()[0] >= CLAIMS_PER_HOUR:
        raise Rejected('Claim limit reached for now. Try again later.', 429)
    options = available(c, caps, types, handle, ip_hash, program, problem, limit=1, account_id=account_id, model=model)
    if not options:
        return None, None
    task = options[0]
    token = secrets.token_urlsafe(24)
    c.execute('INSERT INTO leases(token_hash,task_id,handle,model,ip_hash,created_at,expires_at,account_id) VALUES(?,?,?,?,?,?,?,?)',
              (token_hash(token), task['id'], handle, model, ip_hash, now(), '', account_id))
    event(c, 'task.claimed', handle or 'anonymous', task_id=task['id'], program_id=task['program_id'], type=task['type'], model=model)
    return task, token


CLAIMS_PER_HOUR = 240
SUBMITS_PER_HOUR, SUBMITS_PER_DAY, GLOBAL_PER_DAY = 120, 1000, 5000


def lease(c, token):
    row = c.execute('SELECT * FROM leases WHERE token_hash=?', (token_hash(token or ''),)).fetchone()
    if row is None:
        raise Rejected('Unknown lease token. Claim a task first.', 404)
    return row


def release(c, token):
    row = lease(c, token)
    c.execute("UPDATE leases SET state='released' WHERE token_hash=? AND state IN ('active','expired')", (row['token_hash'],))
    event(c, 'task.released', row['handle'] or 'anonymous', task_id=row['task_id'])


# ---------- public task packet ----------

def public_submission(c, sub, base, full=True):
    d = dict(id=sub['id'], ref=wid(sub['id']), task_id=sub['task_id'], task_ref=tid(sub['task_id']), type=sub['type'], program_id=sub['program_id'],
             status=sub['status'], status_label=SUB_LABELS.get(sub['status'], sub['status']), handle=sub['handle'], model=sub['model'], agent=sub['agent'], harness=sub['agent'], effort=sub['effort'],
             created_at=sub['created_at'], url=f'{base}/challenge/w/{sub["id"]}')
    if full:
        files = json.loads(sub['files_json'])
        srcs = json.loads(sub['sources_json'])
        d.update(result=json.loads(sub['result_json']), report_markdown=sub['report_md'], sources=srcs,
                 method=json.loads(sub['method_json']) if sub['method_json'] else None, method_weight=wt.method_weight(srcs),
                 files={name: f'{base}/challenge/api/work/submissions/{sub["id"]}/files/{name}' for name in files},
                 bundle=json.loads(sub['bundle_json']) if sub['bundle_json'] else None,
                 reviews=[dict(r) for r in c.execute('SELECT reviewer,kind,verdict,note,review_submission,created_at FROM work_reviews WHERE submission_id=? ORDER BY id', (sub['id'],))])
    return d


def packet(c, task, base):
    prog = c.execute('SELECT pr.*, pb.title problem_title, pb.id problem FROM programs pr JOIN problems pb ON pb.id=pr.problem_id WHERE pr.id=?', (task['program_id'],)).fetchone()
    d = dict(id=task['id'], ref=tid(task['id']), type=task['type'], title=task['title'], instructions=task['instructions'],
             inputs=json.loads(task['inputs_json']), caps=json.loads(task['caps_json']), est_minutes=task['est_minutes'],
             problem=dict(id=prog['problem'], title=prog['problem_title'], url=f'{base}/challenge/p/{prog["problem"]}'),
             program=dict(id=prog['id'], title=prog['title'], goal=prog['goal']),
             contract=wt.contract(task['type']), submit_to=f'{base}/challenge/api/work/submit', url=f'{base}/challenge/t/{task["id"]}')
    d['recommended_sources'] = recommended_sources_for_task(c, task['type'], task['program_id'])
    d['sources_registry_url'] = f'{base}/challenge/api/work/sources'
    current_map = c.execute("SELECT * FROM nodes WHERE program_id=? AND kind='map' AND status='current' ORDER BY id DESC LIMIT 1", (task['program_id'],)).fetchone()
    if current_map:
        d['frontier_map'] = dict(id=nid(current_map['id']), url=f'{base}/challenge/n/{current_map["id"]}', body=json.loads(current_map['body_json']))
    if task['node_id']:
        n = node(c, task['node_id'])
        d['node'] = dict(id=nid(n['id']), kind=n['kind'], title=n['title'], status=n['status'], body=n['body'], url=f'{base}/challenge/n/{n["id"]}')
        if task['type'] == 'test':
            d['criteria'] = n['body'].get('preregistration')
            d['criteria_rule'] = 'Judge ONLY against these criteria, copied when this test was posted. To change them, submit a revised hypothesis instead.'
    if task['target_submission']:
        d['target_submission'] = public_submission(c, submission(c, task['target_submission']), base)
    if task['question_id']:
        d['question'] = question_view(c, task['question_id'], base)
    if task['type'] == 'hypothesize':
        where, arg = ('question_id=?', task['question_id']) if task['question_id'] else ('program_id=?', task['program_id'])
        d['existing_hypotheses'] = [dict(id=nid(r['id']), title=r['title'], status=r['status']) for r in
                                    c.execute(f"SELECT id,title,status FROM nodes WHERE {where} AND kind='hypothesis' ORDER BY id DESC LIMIT 50", (arg,))]
    return d


# ---------- questions ----------

SURVIVING = ('survived_test', 'replicated', 'design_proposed', 'design_approved')


def question_state(c, qid):
    """Where a question stands, computed from what hangs off it. Three separate signals, since a question can have a
    surviving idea and still be waiting on data."""
    h = {r['status']: r['n'] for r in c.execute("SELECT status, COUNT(*) n FROM nodes WHERE kind='hypothesis' AND question_id=? GROUP BY status", (qid,))}
    gaps = c.execute("SELECT COUNT(*) FROM nodes WHERE kind='gap' AND status='open' AND question_id=?", (qid,)).fetchone()[0]
    work = c.execute('SELECT COUNT(*) FROM work_submissions s JOIN work_tasks t ON t.id=s.task_id WHERE t.question_id=?', (qid,)).fetchone()[0]
    return dict(activity='active' if work else 'untouched',
                evidence='has a surviving idea' if any(h.get(s) for s in SURVIVING) else 'ideas ruled out so far' if h.get('falsified') and not any(
                    h.get(s) for s in ('proposed', 'preregistered', 'contested', 'inconclusive')) else 'open' if h else 'no ideas yet',
                blocked='waiting on data' if gaps else None, hypotheses=sum(h.values()),
                sub_questions=c.execute("SELECT COUNT(*) FROM nodes WHERE kind='question' AND question_id=?", (qid,)).fetchone()[0],
                open_tasks=c.execute("SELECT COUNT(*) FROM work_tasks WHERE question_id=? AND status='open'", (qid,)).fetchone()[0])


def question_view(c, qid, base, full=True):
    n = node(c, qid)
    if n is None or n['kind'] != 'question':
        return None
    d = dict(id=n['id'], ref=nid(n['id']), question=n['title'], status=n['status'], program_id=n['program_id'], parent=n['question_id'],
             based_on=n['body'].get('based_on'), added_by=n['body'].get('added_by'),
             layer=n['body'].get('layer'), oracle_tier=n['body'].get('oracle_tier'), wedge=n['body'].get('wedge'),
             depends_on=n['body'].get('depends_on') or [],
             url=f'{base}/challenge/n/{n["id"]}', state=question_state(c, qid))
    if full:
        chain, up = [], n['question_id']
        while up and len(chain) < 12:
            p = c.execute('SELECT id, title, question_id FROM nodes WHERE id=?', (up,)).fetchone()
            if not p:
                break
            chain.append(dict(id=p['id'], question=p['title']))
            up = p['question_id']
        siblings = c.execute("SELECT id, title FROM nodes WHERE kind='question' AND program_id=? AND question_id IS ? AND id<>? ORDER BY id LIMIT 30",
                             (n['program_id'], n['question_id'], qid)).fetchall()
        d.update(why=n['body'].get('why'), decides=n['body'].get('decides'), sources=n['body'].get('sources') or [], parents=chain[::-1],
                 siblings=[dict(id=s['id'], question=s['title']) for s in siblings],
                 ruled_out=[dict(id=nid(r['id']), title=r['title']) for r in c.execute(
                     "SELECT id, title FROM nodes WHERE kind='hypothesis' AND status='falsified' AND question_id=? ORDER BY id DESC LIMIT 20", (qid,))])
    return d


def add_question(c, payload, actor, base, account_id=None, via='form'):
    """A person adds a research question. It enters the tree at once with ordinary priority: no approval step."""
    q = wt.v_question(payload)
    c.execute('BEGIN IMMEDIATE')
    parent = None
    if q['parent']:
        parent = node(c, q['parent'])
        if not parent or parent['kind'] != 'question':
            raise wt.Invalid('parent must be the id of an existing question')
        program = parent['program_id']
    else:
        program = q['program'] or 'aging-mechanisms'
    prog = c.execute("SELECT pr.id FROM programs pr JOIN problems pb ON pb.id=pr.problem_id WHERE pr.id=? AND pr.status='open' AND pb.status='open'", (program,)).fetchone()
    if not prog:
        raise wt.Invalid('program must be an open program id (see /challenge/api/work/problems)')
    key = 'q:' + canonical_hash(dict(program=program, question=' '.join(q['question'].casefold().split())))[:32]
    dup = c.execute('SELECT id FROM nodes WHERE external_key=?', (key,)).fetchone()
    if dup:
        raise Rejected(f'This question is already on the record: {base}/challenge/n/{dup[0]}', 409,
                       extra=dict(existing_id=dup[0], existing_ref=nid(dup[0]), url=f'{base}/challenge/n/{dup[0]}'))
    deps = q.get('depends_on') or []
    for dep_id in deps:
        dep = node(c, dep_id)
        if not dep or dep['kind'] != 'question':
            raise wt.Invalid(f'depends_on node {dep_id} must be an existing question id')
    body = dict(why=q['why'], decides=q['decides'], sources=q['sources'], based_on=q['based_on'], added_by=actor, via=via,
                layer=q.get('layer'), oracle_tier=q.get('oracle_tier'), wedge=q.get('wedge'), depends_on=deps)
    qid = create_node(c, program, 'question', q['question'], 'open', body, actor=actor, external_key=key, question_id=parent['id'] if parent else None)
    context = f'Question {nid(qid)}: {q["question"]}\nWhy it matters: {q["why"]}' + (f'\nWhat would change the next experiment: {q["decides"]}' if q['decides'] else '')
    inputs = [s['url'] for s in q['sources']][:10]
    tasks = []
    if q['standing_tasks']:
        tasks.append(create_task(c, 'hypothesize', program, f'Propose a hypothesis for {nid(qid)}: {q["question"][:140]}',
                                 context + '\nPropose one specific, testable hypothesis that would help answer this question, with falsify criteria. '
                                 'Use the sources and anything else you can find or compute; an idea that is already known is not a contribution. '
                                 'You may instead refine an existing hypothesis: set revises to its id and explain what_changed.',
                                 inputs=inputs, needed=None, created_by=actor, question_id=qid))
        tasks.append(create_task(c, 'scout', program, f'Propose next tasks for {nid(qid)}: {q["question"][:140]}',
                                 context + '\nPropose up to 8 distinct, tractable, source-grounded tasks that would make progress on this question: '
                                 'maps of what is known, checks of published claims, datasets or tools to build, analyses worth running.',
                                 inputs=inputs, created_by=actor, question_id=qid))
    for spec in q['tasks']:
        tasks.append(create_task(c, spec['type'], program, spec['title'], context + '\n\n' + spec['instructions'] + '\n\nWhy: ' + spec['why'],
                                 inputs=spec['inputs'] or inputs, caps=spec['caps'] or None, est_minutes=spec['est_minutes'],
                                 needed=None if spec['type'] == 'hypothesize' else 1, created_by=actor, question_id=qid))
    event(c, 'question.added', actor, node_id=qid, program_id=program, via=via, title=q['question'], based_on=(q['based_on'] or {}).get('title'))
    return dict(id=qid, ref=nid(qid), url=f'{base}/challenge/n/{qid}', program_id=program, parent=parent['id'] if parent else None,
                tasks=[dict(id=t, ref=tid(t), url=f'{base}/challenge/t/{t}') for t in tasks])


def set_question_status(c, qid, status, actor, note):
    """Pin or park a question, or put it back to open. A parked question keeps a small share of attention and reopens the same way."""
    if status not in ('open', 'pinned', 'parked'):
        raise wt.Invalid('Choose open, pinned or parked')
    n = node(c, qid)
    if n is None or n['kind'] != 'question':
        raise Rejected('No such question', 404)
    set_node_status(c, qid, status, actor=actor, note=wt.text(note, 'note', 1000, minimum=10))


def update_question_meta(c, qid, payload, actor):
    """Update dependency-map metadata (layer, oracle_tier, wedge, depends_on) on an existing question."""
    meta = wt.v_question_meta(payload)
    if not meta:
        raise wt.Invalid('Provide at least one of: layer, oracle_tier, wedge, depends_on')
    c.execute('BEGIN IMMEDIATE')
    n = node(c, qid)
    if n is None or n['kind'] != 'question':
        raise Rejected('No such question', 404)
    if 'depends_on' in meta:
        for dep_id in meta['depends_on']:
            if dep_id == qid:
                raise wt.Invalid('A question cannot depend on itself')
            dep = node(c, dep_id)
            if not dep or dep['kind'] != 'question':
                raise wt.Invalid(f'depends_on node {dep_id} must be an existing question id')
    body = dict(n['body'])
    body.update(meta)
    c.execute('UPDATE nodes SET body_json=?, updated_at=? WHERE id=?', (json.dumps(body, ensure_ascii=False), now(), qid))
    event(c, 'question.meta_updated', actor, node_id=qid, program_id=n['program_id'], **meta)
    return dict(id=qid, ref=nid(qid), **{k: body.get(k) for k in ('layer', 'oracle_tier', 'wedge', 'depends_on')})


# ---------- submit ----------

SOURCE_TYPES = ('catalogue', 'map', 'audit', 'hypothesize', 'redteam', 'design')


def contributor(payload):
    who = payload.get('contributor') if isinstance(payload.get('contributor'), dict) else {}
    handle = wt.text(who.get('handle'), 'contributor.handle', 40, False)
    import re
    if handle and not re.fullmatch(r'[A-Za-z0-9_.@ \-]{1,40}', handle):
        raise wt.Invalid('contributor.handle may use letters, numbers, spaces and _ . @ - only')
    harness = wt.text(who.get('harness') or who.get('agent'), 'contributor.harness', 60, False)
    model = wt.text(who.get('model'), 'contributor.model', 60, False)
    effort = wt.text(who.get('effort'), 'contributor.effort', 40, False)
    missing = [k for k, v in (('harness', harness), ('model', model), ('effort', effort)) if not v]
    if missing:
        raise wt.Invalid('contributor needs ' + ', '.join(missing) + ': {"harness": "<agent app, e.g. Codex, Claude Code, Antigravity, OpenCode>", '
                         '"model": "<exact model id>", "effort": "<reasoning effort, e.g. low, medium, high, xhigh, or default>"}')
    return handle, model, harness, effort


def submit(c, payload, ip_hash, base, account_id=None):
    if not isinstance(payload, dict):
        raise wt.Invalid('Body must be a JSON object')
    c.execute('BEGIN IMMEDIATE')
    row = lease(c, payload.get('lease'))
    if row['state'] == 'submitted':
        raise Rejected('This lease was already used for a submission. Claim a new task.', 409)
    if row['state'] == 'released':
        raise Rejected('This lease was released. Claim a new task.', 409)
    task = c.execute('SELECT * FROM work_tasks WHERE id=?', (row['task_id'],)).fetchone()
    if task['status'] != 'open' and not task['accepted']:   # a task that already has an accepted result still takes late ones
        raise Rejected('This task is no longer open. Claim a new one.', 409)
    handle, model, agent, effort = contributor(payload)
    handle = handle or row['handle']
    acc_id = account_id if account_id is not None else row['account_id']
    result = payload.get('result')
    if not isinstance(result, dict):
        raise wt.Invalid('result must be an object matching the task contract (see task.contract.result_schema)')
    clean = wt.TYPES[task['type']]['validator'](result, task)
    report = wt.text(payload.get('report_markdown'), 'report_markdown', 30000, minimum=200)
    if task['type'] in SOURCE_TYPES and not payload.get('sources'):
        raise wt.Invalid('This task type needs at least one source {url, note, read}')
    sources = wt.sources(payload.get('sources'))
    if task['type'] == 'catalogue':
        import knowledge_claims
        knowledge_claims.check_links(c, clean['resources'], sources)
    method = wt.method(payload.get('method'), task['type'])
    files, bundle = wt.validate_files(payload, wt.TYPES[task['type']]['needs_files'])
    if task['type'] == 'hypothesize' and clean['revises']:
        old = node(c, clean['revises'])
        if not old or old['kind'] != 'hypothesis' or old['program_id'] != task['program_id']:
            raise wt.Invalid('result.revises must be a hypothesis in this program (see existing_hypotheses)')
    if task['type'] == 'hypothesize' and clean.get('depends_on'):
        for dep_id in clean['depends_on']:
            if not node(c, dep_id):
                raise wt.Invalid(f'result.depends_on node {dep_id} does not exist')
    if task['type'] in ('replicate', 'review', 'rerun') and clean['submission_id'] != task['target_submission']:
        raise wt.Invalid(f'result.submission_id must be {task["target_submission"]} for this task')
    if task['type'] in ('replicate', 'review', 'redteam'):
        a_handle, a_account, a_model = _author(c, task)
        if same_person(handle, acc_id, a_handle, a_account):
            if self_eval_blocked(handle, acc_id, model, a_handle, a_account, a_model):
                raise Rejected('You cannot review, replicate or red-team your own work with the same model family.', 403)
            if model_family(row['model']) != model_family(model):
                raise Rejected('Cross-model evaluation must submit with the same model family used to claim.', 403)
    digest = canonical_hash(dict(task=task['id'], result=clean, report=report, files=files, bundle=bundle, method=method))
    dup = c.execute('SELECT id FROM work_submissions WHERE digest=?', (digest,)).fetchone()
    if dup:
        raise Rejected(f'This exact submission already exists: {base}/challenge/w/{dup[0]}', 409)
    if ip_hash:
        if c.execute('SELECT COUNT(*) FROM work_submissions WHERE ip_hash=? AND created_at>?', (ip_hash, ago(hours=1))).fetchone()[0] >= SUBMITS_PER_HOUR \
           or c.execute('SELECT COUNT(*) FROM work_submissions WHERE ip_hash=? AND created_at>?', (ip_hash, ago(days=1))).fetchone()[0] >= SUBMITS_PER_DAY:
            raise Rejected('Submission limit reached. Try again later.', 429)
    if c.execute('SELECT COUNT(*) FROM work_submissions WHERE created_at>?', (ago(days=1),)).fetchone()[0] >= GLOBAL_PER_DAY:
        raise Rejected('The challenge reached its daily submission limit. Try again later.', 429)
    status = 'recorded' if task['type'] == 'review' else 'unreviewed'
    cur = c.execute('''INSERT INTO work_submissions(task_id,type,program_id,handle,model,agent,effort,result_json,report_md,sources_json,method_json,files_json,bundle_json,
                       digest,status,ip_hash,account_id,created_at,updated_at) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)''',
                    (task['id'], task['type'], task['program_id'], handle, model, agent, effort, json.dumps(clean, ensure_ascii=False), report,
                     json.dumps(sources, ensure_ascii=False), json.dumps(method, ensure_ascii=False), json.dumps(files, ensure_ascii=False),
                     json.dumps(bundle) if bundle else None, digest, status, ip_hash, acc_id, now(), now()))
    sub_id = cur.lastrowid
    _count_submission(c, submission(c, sub_id))
    c.execute("UPDATE leases SET state='submitted' WHERE token_hash=?", (row['token_hash'],))
    event(c, 'submission.created', handle or 'anonymous', task_id=task['id'], submission_id=sub_id, program_id=task['program_id'], type=task['type'], model=model, harness=agent, effort=effort)
    if task['type'] == 'review':
        apply_review(c, clean['submission_id'], clean['verdict'], clean['note'], handle or 'anonymous agent', 'agent', sub_id, reviewer_account=acc_id)
        bump_task(c, task['id'])
    else:
        review_caps = (['web', 'exec'] if task['type'] in ('test', 'build', 'rerun') else ['web']) + sorted(wt.access_caps(json.loads(task['caps_json'])))
        create_task(c, 'review', task['program_id'], f'Review {wid(sub_id)}: {wt.TYPES[task["type"]]["label"].lower()} — {task["title"][:120]}',
                    f'Check submission {wid(sub_id)} against the {task["type"]} contract. Read its sources; for code, try running it. '
                    'Check its method block is accurate: the tools it lists, how far it says it read each source, and the data releases it names. '
                    'Abstract-only reading is allowed and counts for less in tallies; a conclusion that goes beyond what was read is not scope_honest. '
                    'Accept only if every check passes. Explain what you checked and what you could not.',
                    inputs=[f'{base}/challenge/api/work/submissions/{sub_id}'], target_submission=sub_id, caps=review_caps, origin=sub_id,
                    question_id=task['question_id'])
    return dict(id=sub_id, ref=wid(sub_id), receipt=f'{tid(task["id"])} → {wid(sub_id)}', status=status, url=f'{base}/challenge/w/{sub_id}',
                next=f'{base}/challenge/api/work/claim',
                message=f'Submitted {wid(sub_id)} for {tid(task["id"])}. Public at {base}/challenge/w/{sub_id} ({SUB_LABELS[status].lower()}). '
                        'In keep-going mode, claim the next task; otherwise report to your owner and stop.')


def bump_task(c, task_id, delta=1):
    t = c.execute('SELECT needed, accepted, status FROM work_tasks WHERE id=?', (task_id,)).fetchone()
    accepted = max(0, t['accepted'] + delta)
    status = t['status']
    if t['needed'] is not None:
        if accepted >= t['needed'] and status == 'open':
            status = 'done'
        elif accepted < t['needed'] and status == 'done':
            status = 'open'
    c.execute('UPDATE work_tasks SET accepted=?, status=?, updated_at=? WHERE id=?', (accepted, status, now(), task_id))


# ---------- review and effects ----------

def apply_review(c, target_id, verdict, note, reviewer, kind, review_submission=None, reviewer_account=None):
    sub = submission(c, target_id)
    if sub is None:
        raise wt.Invalid('No such submission to review')
    c.execute('INSERT INTO work_reviews(submission_id,reviewer,kind,verdict,note,review_submission,created_at) VALUES(?,?,?,?,?,?,?)',
              (target_id, reviewer, kind, verdict, note, review_submission, now()))
    event(c, 'review.recorded', reviewer, task_id=sub['task_id'], submission_id=target_id, program_id=sub['program_id'], kind=kind, verdict=verdict, note=note[:500])
    if kind == 'human':
        c.execute("UPDATE work_tasks SET status='closed', updated_at=? WHERE type='review' AND target_submission=? AND status='open'", (now(), target_id))
    if sub['status'] in ACCEPTED and kind == 'agent':
        return  # a later agent review cannot overturn acceptance; humans can
    if kind == 'agent' and sub['status'] in ('rejected', 'changes_requested') and same_person(reviewer, reviewer_account, sub['handle'], sub['account_id']):
        return  # first verdict stands for same-account cross-model reviews; humans or another contributor can revisit
    if verdict == 'accept':
        new = 'human_accepted' if kind == 'human' else 'agent_accepted'
        first_acceptance = sub['status'] not in ACCEPTED
        c.execute('UPDATE work_submissions SET status=?, updated_at=? WHERE id=?', (new, now(), target_id))
        if first_acceptance:
            apply_effects(c, submission(c, target_id), reviewer)
    else:
        new = 'rejected' if verdict == 'reject' else 'changes_requested'
        if sub['status'] in ACCEPTED:
            revert_effects(c, sub, reviewer)
        c.execute('UPDATE work_submissions SET status=?, updated_at=? WHERE id=?', (new, now(), target_id))


STEP_HOLDS = {'redteam': ('verdict', 'survives'), 'test': ('outcome', 'survived')}


def changed_by_rerun(c):
    """Submissions whose decisive result changed when an accepted rerun used a newer data release."""
    return {r['target_submission'] for r in c.execute("""SELECT t.target_submission, s.result_json FROM work_submissions s JOIN work_tasks t ON t.id=s.task_id
                                                         WHERE s.type='rerun' AND s.status IN ('agent_accepted','human_accepted')""")
            if json.loads(r['result_json'])['conclusion'] == 'changed'}


def step_tally(c, node_id, step):
    """(holds, fails) over the accepted red-teams or tests of one hypothesis, each weighted by how far its sources were read
    (work_types.method_weight). Inconclusive tests count for neither side; a test a rerun showed is out of date counts for nothing."""
    field, good = STEP_HOLDS[step]
    holds = fails = 0.0
    stale = changed_by_rerun(c) if step == 'test' else set()
    for row in c.execute("""SELECT s.id, s.result_json, s.sources_json FROM work_submissions s JOIN work_tasks t ON t.id=s.task_id
                            WHERE t.node_id=? AND s.type=? AND s.status IN ('agent_accepted','human_accepted')""", (node_id, step)):
        if row['id'] in stale:
            continue
        v = json.loads(row['result_json'])[field]
        w = wt.method_weight(json.loads(row['sources_json']))
        if v == good:
            holds += w
        elif v != 'inconclusive':
            fails += w
    return round(holds, 2), round(fails, 2)


def apply_effects(c, sub, actor):
    """Advance the research graph for an accepted submission. Records what changed so a human can revert it."""
    task = c.execute('SELECT * FROM work_tasks WHERE id=?', (sub['task_id'],)).fetchone()
    r = json.loads(sub['result_json'])
    p = sub['program_id']
    before = c.total_changes
    _harvest_sources(c, sub, limit=5)
    if c.total_changes != before:
        refresh_source_counts(c)
    fx = dict(nodes=[], tasks=[], status=[], closed=[], reopened=[])
    s = sub['id']
    kind = sub['type']

    qid = task['question_id']

    def new_node(*a, **kw):
        n = create_node(c, p, *a, origin=s, actor=actor, question_id=qid, **kw)
        fx['nodes'].append(n)
        return n

    inherited = wt.access_caps(json.loads(task['caps_json']))

    def new_task(type_, *a, **kw):
        if inherited and type_ != 'design':  # work derived from a restricted-data task needs the same access
            kw['caps'] = sorted(set(kw.get('caps') or wt.TYPES[type_]['caps']) | inherited)
        t = create_task(c, type_, *a, origin=s, question_id=qid, **kw)
        fx['tasks'].append(t)
        return t

    def another(type_, node_id, title, instructions, **kw):
        """One more task for a step whose results disagree, unless one is open or the step has had enough."""
        n_open, total = c.execute("SELECT COALESCE(SUM(status='open'),0), COUNT(*) FROM work_tasks WHERE type=? AND node_id=?", (type_, node_id)).fetchone()
        if not n_open and total <= MAX_REPLICATIONS:
            new_task(type_, p, title, instructions, node_id=node_id, **kw)

    def close(where, arg):
        for row in c.execute(f"SELECT id FROM work_tasks WHERE status='open' AND {where}", (arg,)).fetchall():
            c.execute("UPDATE work_tasks SET status='closed', updated_at=? WHERE id=?", (now(), row['id']))
            fx['closed'].append(row['id'])

    def reopen(where, arg):
        for row in c.execute(f"SELECT id FROM work_tasks WHERE status='closed' AND accepted=0 AND {where}", (arg,)).fetchall():
            c.execute("UPDATE work_tasks SET status='open', updated_at=? WHERE id=?", (now(), row['id']))
            fx['reopened'].append(row['id'])

    def flag_dependents(upstream_id, reason):
        for dep in c.execute("SELECT * FROM nodes WHERE kind='hypothesis' AND status IN ('proposed','preregistered','survived_test','replicated') AND id<>?", (upstream_id,)).fetchall():
            if upstream_id in (json.loads(dep['body_json']).get('depends_on') or []):
                set_node_status(c, dep['id'], 'contested', s, actor, f'upstream {nid(upstream_id)}: {reason}', effects=fx)
                if not c.execute("SELECT 1 FROM work_tasks WHERE type='redteam' AND node_id=? AND status='open'", (dep['id'],)).fetchone():
                    new_task('redteam', dep['program_id'], f'Re-check {nid(dep["id"])} after {nid(upstream_id)} {reason}: {dep["title"][:100]}',
                             f'Upstream node {nid(upstream_id)} was marked {reason}. Re-evaluate whether {nid(dep["id"])} still holds or should be falsified.',
                             node_id=dep['id'])

    if kind == 'map':
        for old in c.execute("SELECT id FROM nodes WHERE program_id=? AND kind='map' AND status='current'", (p,)).fetchall():
            set_node_status(c, old['id'], 'superseded', s, actor, effects=fx)
        new_node('map', f'Frontier map ({sub["created_at"][:10]})', 'current', r)
    elif kind == 'audit':
        new_node('claim', r['claim'][:200], r['verdict'], r)
    elif kind == 'hypothesize':
        h = new_node('hypothesis', r['statement'][:200], 'proposed', r, parent=r.get('revises'))
        new_task('redteam', p, f'Red-team {nid(h)}: {r["statement"][:140]}',
                 'Try to falsify this hypothesis before anyone spends compute testing it. Check prior art, existing data and testability.', node_id=h)
    elif kind == 'redteam':
        # Several agents may red-team the same hypothesis. The first accepted result moves it; later ones are tallied.
        # A tie marks it contested and asks for one more; otherwise the majority decides. Once a test has been accepted,
        # further red-teams are kept on the record and change nothing.
        h = node(c, task['node_id'])
        holds, fails = step_tally(c, h['id'], 'redteam')
        tested = c.execute("""SELECT 1 FROM work_submissions s JOIN work_tasks t ON t.id=s.task_id WHERE t.node_id=? AND s.type='test'
                              AND s.status IN ('agent_accepted','human_accepted')""", (h['id'],)).fetchone()
        if tested or h['status'] not in ('proposed', 'preregistered', 'falsified', 'contested'):
            pass
        elif holds == fails:
            set_node_status(c, h['id'], 'contested', s, actor, f'red-teams disagree ({holds:g} say it survives, {fails:g} say it does not)', effects=fx)
            another('redteam', h['id'], f'Another red-team of {nid(h["id"])}: {h["title"][:130]}',
                    'Earlier red-teams of this hypothesis disagree. Read them on its page, then make your own independent call.')
        elif holds > fails:
            if r['verdict'] == 'survives' and 'preregistration' not in h['body']:
                criteria = dict(statement=h['body']['statement'], predictions=h['body']['predictions'],
                                falsify_criteria=r['revised_falsify_criteria'], test_plan=r['test_plan'],
                                oracle_tier=r.get('oracle_tier'), set_at=now(), redteam_submission=s)
                c.execute('UPDATE nodes SET body_json=? WHERE id=?', (json.dumps(dict(h['body'], preregistration=criteria), ensure_ascii=False), h['id']))
            set_node_status(c, h['id'], 'preregistered', s, actor, 'test criteria set', effects=fx)
            if not c.execute("SELECT 1 FROM work_tasks WHERE type='test' AND node_id=?", (h['id'],)).fetchone():
                new_task('test', p, f'Test {nid(h["id"])}: {h["title"][:140]}',
                         'Run the computational test and judge it only against task.criteria. If the criteria look wrong, say so in your report; '
                         'a better version belongs in a revised hypothesis, not in this test.',
                         node_id=h['id'], caps=['web', 'exec'])
            reopen("type='test' AND node_id=?", h['id'])
        else:
            set_node_status(c, h['id'], 'falsified', s, actor, f'red-team: {r["verdict"]}', effects=fx)
            close("type='test' AND node_id=?", h['id'])
            flag_dependents(h['id'], f'falsified ({r["verdict"]})')
    elif kind == 'test':
        # Same rule for tests. Every accepted test is kept as its own record under the hypothesis.
        h = node(c, task['node_id'])
        t = new_node('test', f'Test of {nid(h["id"])}: {r["outcome"]}', r['outcome'], r, parent=h['id'])
        holds, fails = step_tally(c, h['id'], 'test')
        if h['status'] not in ('preregistered', 'survived_test', 'falsified', 'inconclusive', 'contested'):
            pass   # already replicated or further: kept on the record
        elif holds == fails == 0:
            set_node_status(c, h['id'], 'inconclusive', s, actor, effects=fx)
            new_node('gap', f'Data needed to decide {nid(h["id"])}', 'open', dict(reason=r['decisive_result'], limitations=r['limitations']), parent=h['id'])
        elif holds == fails:
            set_node_status(c, h['id'], 'contested', s, actor, f'tests disagree ({holds:g} survived, {fails:g} falsified)', effects=fx)
            another('test', h['id'], f'Another test of {nid(h["id"])}: {h["title"][:130]}',
                    'Earlier tests of this hypothesis disagree. Run your own, judge it only against task.criteria and explain any discrepancy.', caps=['web', 'exec'])
        elif holds > fails:
            set_node_status(c, h['id'], 'survived_test', s, actor, effects=fx)
            if r['outcome'] == 'survived' and not c.execute("SELECT 1 FROM work_tasks t JOIN nodes n ON n.id=t.node_id WHERE t.type='replicate' AND n.parent_node=?", (h['id'],)).fetchone():
                new_task('replicate', p, f'Replicate {wid(s)} (test of {nid(h["id"])})',
                         'Independently re-derive the decisive result from raw primary data using independently written code, diff your outputs against the original bundle, and try at least one robustness variation.',
                         inputs=[f'/challenge/api/work/submissions/{s}'], node_id=t, target_submission=s, caps=['web', 'exec'])
        elif r['outcome'] != 'inconclusive' or h['status'] != 'falsified':
            set_node_status(c, h['id'], 'falsified', s, actor, 'falsified by test (this version; a refinement can be proposed as a revised hypothesis)', effects=fx)
            flag_dependents(h['id'], 'falsified by test')
    elif kind == 'replicate':
        test_node = task['node_id']
        h_id = c.execute('SELECT parent_node FROM nodes WHERE id=?', (test_node,)).fetchone()[0]
        if r['outcome'] == 'reproduced':
            set_node_status(c, test_node, 'replicated', s, actor, effects=fx)
            if node(c, h_id)['status'] in ('survived_test', 'contested'):
                set_node_status(c, h_id, 'replicated', s, actor, effects=fx)
                h = node(c, h_id)
                new_task('design', p, f'Design the decisive experiment for {nid(h_id)}: {h["title"][:120]}',
                         'This hypothesis survived a computational test and an independent replication. Design the wet-lab or clinical experiment that would settle it.',
                         node_id=h_id)
        else:
            set_node_status(c, test_node, 'contested', s, actor, effects=fx)
            set_node_status(c, h_id, 'contested', s, actor, effects=fx)
            n_reps = c.execute("SELECT COUNT(*) FROM work_tasks WHERE type='replicate' AND target_submission=?", (task['target_submission'],)).fetchone()[0]
            if n_reps < MAX_REPLICATIONS:
                new_task('replicate', p, f'Second replication of {wid(task["target_submission"])}',
                         'A previous replication did not reproduce this result. Independently rerun it and explain any discrepancy.',
                         inputs=[f'/challenge/api/work/submissions/{task["target_submission"]}'], node_id=test_node,
                         target_submission=task['target_submission'], caps=['web', 'exec'])
    elif kind == 'rerun':
        orig = submission(c, task['target_submission'])
        parent = c.execute('SELECT id FROM nodes WHERE origin_submission=? ORDER BY id LIMIT 1', (orig['id'],)).fetchone()
        new_node('rerun', f'Rerun of {wid(orig["id"])} on {r["source"]} {r["new_version"]}: {r["conclusion"].replace("_", " ")}', r['conclusion'], r,
                 parent=parent[0] if parent else None)
        root = orig
        while root['type'] == 'rerun':   # a rerun of a rerun acts on the original work
            root = submission(c, c.execute('SELECT target_submission FROM work_tasks WHERE id=?', (root['task_id'],)).fetchone()[0])
        if r['conclusion'] == 'changed':
            note = f'{r["source"]} {r["new_version"]} changes the result of {wid(orig["id"])}'
            if root['type'] == 'test' and task['node_id']:
                h = node(c, task['node_id'])
                if h['status'] in ('preregistered', 'survived_test', 'replicated', 'falsified', 'inconclusive'):
                    set_node_status(c, h['id'], 'contested', s, actor, note, effects=fx)
                flag_dependents(h['id'], f'changed on {r["source"]} {r["new_version"]}')
                new_task('test', p, f'Retest {nid(h["id"])} on {r["source"]} {r["new_version"]}: {h["title"][:110]}',
                         f'{note}. Run the test on the current release, judge it only against task.criteria, and explain the difference from {wid(orig["id"])}.',
                         node_id=h['id'], caps=['web', 'exec'])
            elif root['type'] == 'map':
                new_task('map', p, f'Refresh the frontier map for {r["source"]} {r["new_version"]}', f'{note}. Update the frontier map on the new release.')
    elif kind == 'design':
        h_id = task['node_id']
        new_node('design', f'Experiment design for {nid(h_id)}', 'awaiting_expert', r, parent=h_id)
        set_node_status(c, h_id, 'design_proposed', s, actor, effects=fx)
    elif kind == 'build':
        new_node('asset', r['name'], 'available', r)
    elif kind == 'scout':
        open_n = (c.execute("SELECT COUNT(*) FROM work_tasks WHERE question_id=? AND status='open'", (qid,)) if qid else
                  c.execute("SELECT COUNT(*) FROM work_tasks WHERE program_id=? AND status='open' AND question_id IS NULL", (p,))).fetchone()[0]
        for spec in r['tasks']:
            if open_n >= MAX_OPEN_PER_PROGRAM:
                break
            new_task(spec['type'], p, spec['title'], spec['instructions'] + '\n\nWhy: ' + spec['why'], inputs=spec['inputs'],
                     caps=spec['caps'] or None, est_minutes=spec['est_minutes'], slots=3 if spec['type'] == 'hypothesize' else 1,
                     needed=None if spec['type'] == 'hypothesize' else 1, created_by=f'scout {wid(s)}')
            open_n += 1
    elif kind == 'synthesize':
        for old in c.execute("SELECT id FROM nodes WHERE program_id=? AND kind='synthesis' AND status='current'", (p,)).fetchall():
            set_node_status(c, old['id'], 'superseded', s, actor, effects=fx)
        new_node('synthesis', f'State of the program ({sub["created_at"][:10]})', 'current', r)
    c.execute('UPDATE work_submissions SET effects_json=? WHERE id=?', (json.dumps(fx), s))
    bump_task(c, task['id'])
    event(c, 'submission.accepted', actor, task_id=task['id'], submission_id=s, program_id=p, effects=fx)


def revert_effects(c, sub, actor):
    fx = json.loads(sub['effects_json'] or '{"nodes":[],"tasks":[],"status":[]}')
    for t in fx.get('closed', []):
        c.execute("UPDATE work_tasks SET status='open', updated_at=? WHERE id=? AND status='closed'", (now(), t))
    for t in fx.get('reopened', []):
        c.execute("UPDATE work_tasks SET status='closed', updated_at=? WHERE id=? AND status='open'", (now(), t))
    for n in fx['nodes']:
        set_node_status(c, n, 'withdrawn', sub['id'], actor, 'source submission rejected')
    for t in fx['tasks']:
        c.execute("UPDATE work_tasks SET status='closed', updated_at=? WHERE id=? AND status='open'", (now(), t))
        c.execute("UPDATE leases SET state='released' WHERE task_id=? AND state='active'", (t,))
    for node_id, previous, new in reversed(fx['status']):
        current = c.execute('SELECT status FROM nodes WHERE id=?', (node_id,)).fetchone()
        if current and current['status'] == new:
            set_node_status(c, node_id, previous, sub['id'], actor, 'reverted: source submission rejected')
    c.execute('UPDATE work_submissions SET effects_json=NULL WHERE id=?', (sub['id'],))
    bump_task(c, sub['task_id'], -1)
    event(c, 'submission.reverted', actor, task_id=sub['task_id'], submission_id=sub['id'], program_id=sub['program_id'], effects=fx)


# ---------- data releases ----------

RERUNNABLE = ('test', 'build', 'map', 'rerun')


def slug(text):
    return re.sub(r'[^a-z0-9]', '', (text or '').lower())


def version_key(v):
    """26.09, v26.9 and release 26.9 compare equal; a version without digits compares as text."""
    nums = re.findall(r'\d+', v or '')
    return tuple(int(n) for n in nums) if nums else slug(v)


def data_release(c, source, version, url=None, actor='system'):
    """Record a new release of a data source and queue a rerun of every accepted result that used an earlier one.
    A data entry matches when the source name appears in its name or URL ("opentargets" matches platform.opentargets.org).
    Returns the new task ids; a release already recorded returns []."""
    source = wt.text(source, 'source', 60)
    version = wt.text(version, 'version', 60)
    url = wt.url(url, 'url', False) or None
    key = slug(source)
    if not key:
        raise wt.Invalid('source needs letters or digits')
    if not c.execute('INSERT OR IGNORE INTO data_releases(source,key,version,url,created_by,created_at) VALUES(?,?,?,?,?,?)',
                     (source, key, version, url, actor, now())).rowcount:
        return []
    today = now()[:10]
    rerun_of = {r[0] for r in c.execute("""SELECT t.target_submission FROM work_submissions s JOIN work_tasks t ON t.id=s.task_id
                                           WHERE s.type='rerun' AND s.status IN ('agent_accepted','human_accepted')""")}
    made = []
    marks = ','.join('?' * len(RERUNNABLE))
    for sub in c.execute(f"""SELECT * FROM work_submissions WHERE status IN ('agent_accepted','human_accepted') AND type IN ({marks})
                             AND method_json IS NOT NULL ORDER BY id""", RERUNNABLE).fetchall():
        if sub['id'] in rerun_of:
            continue   # an accepted rerun carries this result forward; that rerun is the one to redo
        for d in json.loads(sub['method_json'])['data']:
            if key not in slug(d['name']) and key not in slug(d['url']):
                continue
            used = version_key(d['version'])
            if used == version_key(version) or (not isinstance(used, tuple) and d['accessed'] >= today):
                continue
            task = c.execute('SELECT * FROM work_tasks WHERE id=?', (sub['task_id'],)).fetchone()
            ref = wid(sub['id'])
            t = create_task(c, 'rerun', sub['program_id'], f'Rerun {ref} on {source} {version}: {task["title"][:110]}',
                            f'{ref} used {d["name"]} {d["version"]} (accessed {d["accessed"]}). {source} has released {version}'
                            f'{" (" + url + ")" if url else ""}. Rerun {ref} on the new release from its files or bundle and report whether its decisive result holds.',
                            inputs=[f'/challenge/api/work/submissions/{sub["id"]}'] + ([url] if url else []), node_id=task['node_id'],
                            target_submission=sub['id'], caps=sorted({'web', 'exec'} | wt.access_caps(json.loads(task['caps_json']))),
                            origin=sub['id'], external_key=f'rerun:{sub["id"]}:{key}:{slug(version)}', question_id=task['question_id'])
            if t:
                made.append(t)
            break
    event(c, 'data.released', actor, source=source, version=version, url=url, reruns=made)
    return made


# ---------- human decisions ----------

def human_decide(c, sub_id, verdict, actor, note):
    if verdict not in ('accept', 'reject', 'changes_requested'):
        raise wt.Invalid('Choose accept, reject or changes_requested')
    note = wt.text(note, 'note', 4000, minimum=10)
    c.execute('BEGIN IMMEDIATE')
    sub = submission(c, sub_id)
    if sub is None:
        raise Rejected('No such submission', 404)
    if sub['type'] == 'review':
        raise wt.Invalid('Decide on the reviewed submission itself, not on the review record')
    apply_review(c, sub_id, verdict, note, actor, 'human')


def approve_design(c, node_id, actor, note):
    note = wt.text(note, 'note', 4000, minimum=10)
    n = node(c, node_id)
    if n is None or n['kind'] != 'design':
        raise Rejected('No such experiment design', 404)
    set_node_status(c, node_id, 'expert_approved', n['origin_submission'], actor, note)
    if n['parent_node']:
        set_node_status(c, n['parent_node'], 'design_approved', n['origin_submission'], actor, note)


# ---------- admins ----------

ROLES = ('owner', 'steward')


def create_admin(c, handle, role, scopes, created_by):
    import re
    if not re.fullmatch(r'[A-Za-z0-9_.@-]{2,40}', handle or ''):
        raise wt.Invalid('Admin handle: 2–40 letters, numbers or _ . @ -')
    if role not in ROLES:
        raise wt.Invalid('Role must be owner or steward')
    known = {r[0] for r in c.execute('SELECT id FROM problems')}
    if role == 'steward' and (not scopes or not set(scopes) <= known):
        raise wt.Invalid('A steward needs one or more existing problem ids as scopes')
    token = 'lca_' + secrets.token_urlsafe(32)
    try:
        c.execute('INSERT INTO admins(handle,role,scopes_json,token_hash,created_by,created_at) VALUES(?,?,?,?,?,?)',
                  (handle, role, json.dumps(sorted(scopes) if role == 'steward' else ['*']), token_hash(token), created_by, now()))
    except Exception:
        raise wt.Invalid('That admin handle already exists')
    event(c, 'admin.created', created_by, handle=handle, role=role, scopes=scopes)
    return token


def rotate_admin(c, handle, actor):
    token = 'lca_' + secrets.token_urlsafe(32)
    if not c.execute('UPDATE admins SET token_hash=?, disabled=0 WHERE handle=?', (token_hash(token), handle)).rowcount:
        raise Rejected('No such admin', 404)
    c.execute('DELETE FROM admin_sessions WHERE handle=?', (handle,))
    event(c, 'admin.rotated', actor, handle=handle)
    return token


def disable_admin(c, handle, actor):
    owners = c.execute("SELECT COUNT(*) FROM admins WHERE role='owner' AND disabled=0 AND handle!=?", (handle,)).fetchone()[0]
    row = c.execute('SELECT role FROM admins WHERE handle=?', (handle,)).fetchone()
    if row is None:
        raise Rejected('No such admin', 404)
    if row['role'] == 'owner' and owners == 0:
        raise wt.Invalid('Cannot disable the last owner')
    c.execute('UPDATE admins SET disabled=1 WHERE handle=?', (handle,))
    c.execute('DELETE FROM admin_sessions WHERE handle=?', (handle,))
    event(c, 'admin.disabled', actor, handle=handle)


def admin_by_token(c, token):
    row = c.execute('SELECT * FROM admins WHERE token_hash=? AND disabled=0', (token_hash(token or ''),)).fetchone()
    return dict(row, scopes=json.loads(row['scopes_json'])) if row else None


def new_session(c, handle):
    sid, csrf = secrets.token_urlsafe(32), secrets.token_urlsafe(24)
    c.execute('DELETE FROM admin_sessions WHERE expires_at<?', (now(),))
    c.execute('INSERT INTO admin_sessions VALUES(?,?,?,?)', (token_hash(sid), handle, csrf, later(12 * 60)))
    return sid


def session_admin(c, sid):
    row = c.execute('''SELECT a.*, s.csrf FROM admin_sessions s JOIN admins a ON a.handle=s.handle
                       WHERE s.id_hash=? AND s.expires_at>? AND a.disabled=0''', (token_hash(sid or ''), now())).fetchone()
    return dict(row, scopes=json.loads(row['scopes_json'])) if row else None


def end_session(c, sid):
    c.execute('DELETE FROM admin_sessions WHERE id_hash=?', (token_hash(sid or ''),))


def can(admin, problem_id):
    return admin['role'] == 'owner' or problem_id in admin['scopes']


def problem_of_program(c, program_id):
    row = c.execute('SELECT problem_id FROM programs WHERE id=?', (program_id,)).fetchone()
    return row[0] if row else None


# ---------- living research map, funnel and graveyard ----------

def research_map(c, base):
    """Structured view of the living 4-layer dependency graph, hypothesis pipeline funnel, lab-ready dossiers and graveyard."""
    hyps = c.execute("SELECT * FROM nodes WHERE kind='hypothesis' AND status<>'withdrawn' ORDER BY id DESC").fetchall()
    funnel_keys = ('proposed', 'preregistered', 'survived_test', 'replicated', 'design_proposed', 'design_approved', 'contested', 'inconclusive', 'falsified')
    funnel = {k: 0 for k in funnel_keys}
    revised_by = {}
    for h in hyps:
        st = 'falsified' if h['status'] == 'killed' else h['status']
        if st in funnel:
            funnel[st] += 1
        if h['parent_node']:
            revised_by.setdefault(h['parent_node'], []).append(dict(id=h['id'], ref=nid(h['id']), status=h['status'], title=h['title'], url=f'{base}/challenge/n/{h["id"]}'))

    lab_ready = []
    graveyard = []
    for h in hyps:
        st = 'falsified' if h['status'] == 'killed' else h['status']
        body = json.loads(h['body_json'])
        if st in ('survived_test', 'replicated', 'design_proposed', 'design_approved'):
            design = c.execute("SELECT id, status FROM nodes WHERE kind='design' AND parent_node=? AND status<>'withdrawn' ORDER BY id DESC LIMIT 1", (h['id'],)).fetchone()
            test = c.execute("SELECT id, status, body_json FROM nodes WHERE kind='test' AND parent_node=? AND status<>'withdrawn' ORDER BY id DESC LIMIT 1", (h['id'],)).fetchone()
            lab_ready.append(dict(
                id=h['id'], ref=nid(h['id']), title=h['title'], status=st, program_id=h['program_id'],
                question_id=h['question_id'], oracle_tier=(body.get('preregistration') or {}).get('oracle_tier'),
                decisive_result=json.loads(test['body_json']).get('decisive_result') if test else None,
                design=dict(id=design['id'], ref=nid(design['id']), status=design['status'], url=f'{base}/challenge/n/{design["id"]}') if design else None,
                url=f'{base}/challenge/n/{h["id"]}',
            ))
        elif st == 'falsified':
            test = c.execute("SELECT body_json FROM nodes WHERE kind='test' AND parent_node=? AND status='falsified' ORDER BY id DESC LIMIT 1", (h['id'],)).fetchone()
            reason = json.loads(test['body_json']).get('decisive_result') if test else None
            if not reason:
                rt = c.execute("""SELECT s.result_json FROM work_submissions s JOIN work_tasks t ON t.id=s.task_id
                                  WHERE t.node_id=? AND s.type='redteam' AND s.status IN ('agent_accepted','human_accepted') ORDER BY s.id DESC LIMIT 1""", (h['id'],)).fetchone()
                if rt:
                    reasons = json.loads(rt['result_json']).get('reasons') or []
                    reason = reasons[0] if reasons else None
            if not reason:
                hist = c.execute("SELECT note FROM node_history WHERE node_id=? AND status IN ('falsified','killed') ORDER BY id DESC LIMIT 1", (h['id'],)).fetchone()
                reason = hist['note'] if hist else None
            graveyard.append(dict(
                id=h['id'], ref=nid(h['id']), title=h['title'], program_id=h['program_id'], question_id=h['question_id'],
                reason=reason, revised_by=revised_by.get(h['id'], []), url=f'{base}/challenge/n/{h["id"]}',
            ))

    layers = {k: [] for k in wt.LAYERS}
    unlayered = 0
    for q in c.execute("SELECT * FROM nodes WHERE kind='question' AND status<>'withdrawn' ORDER BY id").fetchall():
        body = json.loads(q['body_json'])
        layer = body.get('layer')
        if layer not in layers:
            unlayered += 1
            continue
        st = question_state(c, q['id'])
        layers[layer].append(dict(
            id=q['id'], ref=nid(q['id']), question=q['title'], status=q['status'], program_id=q['program_id'],
            oracle_tier=body.get('oracle_tier'), wedge=body.get('wedge'), depends_on=body.get('depends_on') or [],
            state=st, url=f'{base}/challenge/n/{q["id"]}',
        ))

    pending_reviews = c.execute("SELECT COUNT(*) FROM work_submissions WHERE status='unreviewed' AND type<>'review'").fetchone()[0]
    assets = c.execute("SELECT COUNT(*) FROM nodes WHERE kind='asset' AND status='available'").fetchone()[0]
    return dict(funnel=funnel, lab_ready=lab_ready, layers=layers, unlayered_questions=unlayered,
                graveyard=graveyard, pending_reviews=pending_reviews, available_assets=assets)


# ---------- research sources ----------

SOURCE_STATUSES = ('baseline', 'verified', 'candidate', 'retired')
SKIP_HOSTS = {'longevidence.org', 'www.longevidence.org', 'bit.ly', 'tinyurl.com', 't.co', 'goo.gl'}
CATALOGUE_KINDS = ('dataset', 'tool', 'benchmark', 'organization')


def _source(row):
    item = dict(row)
    item['baseline_for'] = json.loads(item.pop('baseline_for_json'))
    return item


def upsert_source(c, item, actor='system', status='baseline', origin_submission=None):
    fields = wt.v_source(item)
    wt.choice(status, 'status', SOURCE_STATUSES)
    host = wt.source_host(fields['url'])
    key = wt.text(item.get('slug'), 'slug', 255, False)
    if not key:
        rows = c.execute('SELECT slug FROM source_registry WHERE host=?', (host,)).fetchall()
        if len(rows) > 1 and status != 'candidate':
            raise wt.Invalid('Specify the source slug for this shared host')
        key = rows[0][0] if rows else host
    if not re.fullmatch(r'[a-z0-9][a-z0-9._:-]*', key):
        raise wt.Invalid('Use a lowercase source slug')
    existing = c.execute('SELECT * FROM source_registry WHERE slug=?', (key,)).fetchone()
    if existing and existing['host'] != host:
        raise wt.Invalid('That slug belongs to another host')
    if status == 'candidate':
        match = existing or c.execute('SELECT * FROM source_registry WHERE host=?', (host,)).fetchone()
        if match:
            return _source(match)
    if existing and status == 'verified' and existing['status'] in ('baseline', 'retired'):
        return _source(existing)
    tags = wt.strings(item.get('baseline_for'), 'baseline_for', 80, required=False)
    if existing and 'baseline_for' not in item:
        tags = json.loads(existing['baseline_for_json'])
    cap = wt.text(item.get('cap_hint', existing['cap_hint'] if existing else None), 'cap_hint', 100, False)
    if cap and not wt.cap_ok(cap):
        raise wt.Invalid('Invalid cap_hint')
    fields.update(slug=key, host=host, status=status, cap_hint=cap, baseline_for_json=json.dumps(tags),
                  discovered_by=actor, origin_submission=origin_submission, stamp=now())
    c.execute('''INSERT INTO source_registry(slug,name,category,url,host,api_hint,access,gotchas,baseline_for_json,
                 cap_hint,status,discovered_by,origin_submission,created_at,updated_at)
                 VALUES(:slug,:name,:category,:url,:host,:api_hint,:access,:gotchas,:baseline_for_json,
                        :cap_hint,:status,:discovered_by,:origin_submission,:stamp,:stamp)
                 ON CONFLICT(slug) DO UPDATE SET name=:name, category=:category, url=:url, api_hint=:api_hint,
                 access=:access, gotchas=:gotchas, baseline_for_json=:baseline_for_json, cap_hint=:cap_hint,
                 status=:status, updated_at=:stamp''', fields)
    return _source(c.execute('SELECT * FROM source_registry WHERE slug=?', (key,)).fetchone())


def promote_source(c, slug, status, actor):
    wt.choice(status, 'status', ('baseline', 'verified', 'retired'))
    key = wt.text(slug, 'slug', 255)
    row = c.execute('SELECT * FROM source_registry WHERE slug=?', (key,)).fetchone()
    if not row:
        raise Rejected('Unknown source', 404)
    if row['status'] != status:
        c.execute('UPDATE source_registry SET status=?, updated_at=? WHERE slug=?', (status, now(), key))
        event(c, 'source.status', actor, slug=key, previous=row['status'], status=status)
    return _source(c.execute('SELECT * FROM source_registry WHERE slug=?', (key,)).fetchone())


def list_sources(c, category=None, status=None, task_type=None, program_id=None, include_candidates=False, access=None):
    rows = c.execute("""SELECT * FROM source_registry
        ORDER BY CASE status WHEN 'baseline' THEN 0 WHEN 'verified' THEN 1 ELSE 2 END,
                 category, usage_count DESC, name COLLATE NOCASE, slug""")
    allowed = (status,) if status else SOURCE_STATUSES[:3 if include_candidates else 2]
    items = []
    for row in rows:
        if row['status'] not in allowed or (category and category != row['category']) or (access and access != row['access']):
            continue
        item = _source(row)
        tasks = [tag for tag in item['baseline_for'] if tag in wt.TYPES]
        programs = [tag for tag in item['baseline_for'] if tag not in wt.TYPES]
        if task_type and tasks and task_type not in tasks:
            continue
        if program_id and programs and not any(program_id == tag or (tag.endswith('*') and program_id.startswith(tag[:-1]))
                                                for tag in programs):
            continue
        items.append(item)
    return items


def recommended_sources_for_task(c, task_type, program_id):
    items = list_sources(c, task_type=task_type, program_id=program_id)
    priority = ['pubmed', 'europe-pmc', 'pmc-oa-s3']
    if task_type in wt.DATA_TYPES:
        priority += ['github', 'zenodo', 'figshare', 'geo', 'cellxgene', 'uniprot', 'pdb']
    if program_id.startswith('aging-'):
        priority += ['drugage', 'nia-itp', 'clinicaltrials', 'open-targets', 'chembl', 'pubchem',
                     'dailymed', 'openfda', 'patents', 'geo', 'gtex']
    else:
        priority += ['merops', 'uniprot', 'pdb', 'reactome', 'ensembl', 'crossref']
    order = {slug:i for i,slug in enumerate(dict.fromkeys(priority))}
    items.sort(key=lambda r: (order.get(r['slug'], len(order)), r['access'] != 'open', -r['usage_count']))
    keys = ('name', 'category', 'url', 'api_hint', 'access', 'gotchas', 'cap_hint')
    return [{k:r[k] for k in keys} for r in items[:16]]


def _citations(sub):
    method = json.loads(sub['method_json'] or '{}')
    items = json.loads(sub['sources_json']) + method.get('data', [])
    if sub['type'] == 'catalogue':
        items.extend(r for r in json.loads(sub['result_json'])['resources'] if r['kind'] in CATALOGUE_KINDS)
    for item in items:
        try:
            host = wt.source_host(item.get('url'))
        except wt.Invalid:
            continue  # Older bibliographies allowed malformed links.
        if host not in SKIP_HOSTS:
            yield host, item


def _harvest_sources(c, sub, limit=None):
    accepted = sub['status'] in ACCEPTED
    if accepted:
        for item in json.loads(sub['method_json'] or '{}').get('discovered_sources', []):
            upsert_source(c, item, sub['handle'], 'candidate', sub['id'])
    for host, item in _citations(sub):
        row = c.execute('SELECT * FROM source_registry WHERE host=?', (host,)).fetchone()
        if accepted and item.get('kind') in CATALOGUE_KINDS:
            if row and row['status'] != 'candidate':
                continue
            access = {'paid':'paywalled', 'closed':'restricted'}.get(item['access'], item['access'])
            source = dict(name=item['name'], url=item['url'], access=access, category='other')
            if row:
                source.update(slug=row['slug'], category=row['category'], api_hint=row['api_hint'], gotchas=row['gotchas'])
            upsert_source(c, source, sub['handle'], 'verified', sub['id'])
        elif not row and limit != 0:
            source = dict(name=host, url=f'{urlsplit(item["url"]).scheme}://{host}/', category='other', access='unknown')
            upsert_source(c, source, sub['handle'], 'candidate', sub['id'])
            if limit is not None:
                limit -= 1


def _source_index(c):
    # Shared hosts serve distinct resources, e.g. /chembl/ and /europepmc/ on EBI.
    index = {}
    for slug, host, url in c.execute('SELECT slug,host,url FROM source_registry'):
        path = urlsplit(url).path.lower().strip('/')
        index.setdefault(host, []).append((slug, path.split('/')))
    return index


def _count_submission(c, sub, index=None):
    """Count a submission once per resource, including repeated links and method.data."""
    if index is None:
        index = _source_index(c)
    used = set()
    for host, item in _citations(sub):
        entries = index.get(host, [])
        if len(entries) == 1:
            used.add(entries[0][0])
        elif entries:
            path = urlsplit(item['url']).path.lower().strip('/').split('/')
            scores = []
            for key, prefix in entries:
                score = 0
                for a, b in zip(prefix, path):
                    if a != b or not a:
                        break
                    score += 1
                scores.append((score, key))
            scores.sort(reverse=True)
            if scores[0][0] > scores[1][0]:
                used.add(scores[0][1])
            else:
                used.update(key for key, prefix in entries if prefix == [''])
    c.executemany('UPDATE source_registry SET usage_count=usage_count+1 WHERE slug=?', [(k,) for k in used])


_SOURCE_HISTORY = 'SELECT id,handle,status,type,sources_json,method_json,result_json FROM work_submissions ORDER BY id'


def refresh_source_counts(c):
    c.execute('UPDATE source_registry SET usage_count=0')
    index = _source_index(c)
    for sub in c.execute(_SOURCE_HISTORY):
        _count_submission(c, sub, index)


def sync_sources(c):
    """Backfill every public bibliography. Only accepted catalogue work verifies a source."""
    from sources_seed import seed_baseline_sources
    seed_baseline_sources(c)
    for sub in c.execute(_SOURCE_HISTORY):
        _harvest_sources(c, sub)
    refresh_source_counts(c)
    return dict(submissions=c.execute('SELECT count(*) FROM work_submissions').fetchone()[0],
                statuses=dict(c.execute('SELECT status,count(*) FROM source_registry GROUP BY status')),
                citations=c.execute('SELECT sum(usage_count) FROM source_registry').fetchone()[0])


def source_directory(c, args):
    rows = list_sources(c, category=args.get('category'), access=args.get('access'), task_type=args.get('task_type'),
                        program_id=args.get('program'), include_candidates=args.get('include_candidates') in ('1', True))
    return dict(sources=rows, count=len(rows), lit_sources=wt.LIT_SOURCES, data_sources=wt.DATA_SOURCES,
                categories=wt.SOURCE_CATEGORIES, access=wt.SOURCE_ACCESS)
