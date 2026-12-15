"""Change history for research direction: who changed what, when, from where and why. Standard library only.

Every mutation that steers research (roles, steward areas, director sign-ins, missions, priorities, shares, pauses,
checkpoints, handoffs, decisions) appends one row to audit_events inside the same transaction as the change.
Rows are never edited. A request that fails is rolled back and then stored in rejected_actions.

Public rows (public=1) are mirrored to work_events so they show on /challenge/activity; private rows
(quota, heartbeats, checkpoint contents, sign-ins) stay here and are read only by admins and stewards.

Reads use a cursor (?after=<id>) and return next_cursor; a client that falls behind resyncs from a snapshot
(the portfolio) and continues from its cursor.
"""
import json

import engine

CHANNELS = ('web', 'skill', 'cli', 'api', 'system')


def migrate(c):
    c.execute('''CREATE TABLE IF NOT EXISTS audit_events(id INTEGER PRIMARY KEY AUTOINCREMENT, type TEXT NOT NULL,
                 actor TEXT, actor_account_id INTEGER, channel TEXT NOT NULL DEFAULT 'system', scope TEXT,
                 entity_type TEXT, entity_id TEXT, revision INTEGER, reason TEXT, before_json TEXT, after_json TEXT,
                 request_id TEXT, public INTEGER NOT NULL DEFAULT 0, created_at TEXT NOT NULL)''')
    c.execute('CREATE INDEX IF NOT EXISTS audit_entity ON audit_events(entity_type, entity_id, id)')
    c.execute('CREATE INDEX IF NOT EXISTS audit_actor ON audit_events(actor_account_id, id)')
    c.execute('CREATE INDEX IF NOT EXISTS audit_scope ON audit_events(scope, id)')
    c.execute('CREATE INDEX IF NOT EXISTS audit_type ON audit_events(type, id)')
    c.execute('''CREATE TABLE IF NOT EXISTS rejected_actions(id INTEGER PRIMARY KEY AUTOINCREMENT, actor TEXT, actor_account_id INTEGER,
                 channel TEXT, request_id TEXT, operation_json TEXT NOT NULL, error TEXT NOT NULL, code INTEGER, created_at TEXT NOT NULL)''')


def _dump(value):
    return None if value is None else json.dumps(value, ensure_ascii=False, sort_keys=True, default=str)


def record(c, type_, actor=None, *, account_id=None, channel='system', scope=None, entity=None, revision=None, reason=None,
           before=None, after=None, request_id=None, public=False, **work_event):
    """Append one change. entity is (type, id). Returns the event id.
    With public=True the change also goes to work_events (the public activity feed); pass task_id, program_id,
    node_id or submission_id as keywords to link it there."""
    if channel not in CHANNELS:
        channel = 'system'
    etype, eid = entity if entity else (None, None)
    cur = c.execute('''INSERT INTO audit_events(type,actor,actor_account_id,channel,scope,entity_type,entity_id,revision,reason,
                       before_json,after_json,request_id,public,created_at) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?)''',
                    (type_, actor, account_id, channel, scope, etype, None if eid is None else str(eid), revision, reason,
                     _dump(before), _dump(after), request_id, int(bool(public)), engine.now()))
    if public:
        links = {k: work_event.pop(k) for k in ('task_id', 'submission_id', 'node_id', 'program_id') if k in work_event}
        engine.event(c, type_, actor, **links, entity=etype, entity_id=eid, revision=revision, reason=reason, **work_event)
    return cur.lastrowid


def reject(c, operation, error, *, actor=None, account_id=None, channel='system', request_id=None, code=400):
    """Store a refused action after its transaction was rolled back. Commit is the caller's."""
    c.execute('''INSERT INTO rejected_actions(actor,actor_account_id,channel,request_id,operation_json,error,code,created_at)
                 VALUES(?,?,?,?,?,?,?,?)''', (actor, account_id, channel, request_id, _dump(operation) or 'null', str(error)[:2000], code, engine.now()))


def row(r):
    d = {k: r[k] for k in r.keys() if k not in ('before_json', 'after_json')}
    d['before'] = json.loads(r['before_json']) if r['before_json'] else None
    d['after'] = json.loads(r['after_json']) if r['after_json'] else None
    return d


def read(c, after=0, *, scopes=None, entity=None, account_id=None, types=None, public_only=False, limit=200):
    """Events after a cursor, oldest first. scopes=None means every scope; otherwise only rows whose scope is in the
    set (a steward's problem ids) or that belong to their own account. entity=(type, id) narrows to one record."""
    where, args = ['id>?'], [int(after or 0)]
    if public_only:
        where.append('public=1')
    if entity:
        where.append('entity_type=? AND entity_id=?')
        args += [entity[0], str(entity[1])]
    if account_id is not None:
        where.append('(actor_account_id=? OR (entity_type=? AND entity_id=?))')
        args += [account_id, 'account', str(account_id)]
    if types:
        where.append('(' + ' OR '.join('type LIKE ?' for _ in types) + ')')
        args += [t.replace('*', '%') for t in types]
    if scopes is not None:
        scopes = sorted(scopes)
        where.append('(scope IN (' + ','.join('?' * len(scopes)) + ') OR scope IS NULL AND public=1)' if scopes else '(scope IS NULL AND public=1)')
        args += scopes
    rows = [row(r) for r in c.execute(f'SELECT * FROM audit_events WHERE {" AND ".join(where)} ORDER BY id LIMIT ?', args + [max(1, min(int(limit), 1000))])]
    return dict(events=rows, next_cursor=rows[-1]['id'] if rows else int(after or 0))


def history(c, entity_type, entity_id, limit=200):
    """Newest first: every change to one record (a person, a mission, a problem)."""
    return [row(r) for r in c.execute('SELECT * FROM audit_events WHERE entity_type=? AND entity_id=? ORDER BY id DESC LIMIT ?',
                                       (entity_type, str(entity_id), limit))]


def latest_id(c):
    return c.execute('SELECT COALESCE(MAX(id),0) FROM audit_events').fetchone()[0]
