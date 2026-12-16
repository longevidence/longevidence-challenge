"""Research directions with durable identities: areas, missions, milestones and steps. Standard library only.

Problems stay the stewardship boundary (a steward is given problem ids). Programs stay sustained directions with one
home problem. On top of those:

  areas            nested navigation (one parent each) with typed cross-links to problems, programs and other areas,
                   so a program can appear under several areas without moving.
  missions         one objective inside a program: brief, revision, success and disproof criteria, protected
                   commitments, priority (P0 flagship, P1 active, P2 exploratory, watch), an optional target share of
                   auto-routed agent-hours, status, next decision and dated rationale.
  mission_revisions  a snapshot per revision; a revision is never edited, a change is a new revision.
  milestones       versioned, with required evidence, dependencies, evidence links, failed checks and next action.
  milestone_steps  checkpointable steps; reconcile() materializes each eligible step into one task, once per
                   milestone version and mission revision (generation_key).
  mission_links    existing questions, records, submissions and tasks linked by id, never copied. relation is
                   'ancestry' (research lineage), 'prerequisite' (must be done first), 'evidence' or 'context'.

Every change appends an audit event (mission_events.record) in the same transaction.
"""
import json
import re

import engine
import goals
import mission_events
import work_types as wt

PRIORITIES = ('P0', 'P1', 'P2', 'watch')
PRIORITY_WEIGHT = {'P0': 4.0, 'P1': 2.0, 'P2': 1.0, 'watch': 0.25}
STATUSES = ('active', 'paused', 'done', 'stopped')
MILESTONE_STATUSES = ('open', 'done', 'blocked', 'dropped')
STEP_STATUSES = ('waiting', 'ready', 'generated', 'done', 'dropped')
LINK_TARGETS = ('question', 'node', 'submission', 'task', 'program', 'mission')
RELATIONS = ('ancestry', 'prerequisite', 'evidence', 'context')
AREA_LINK_TARGETS = ('problem', 'program', 'area')
SLUG = re.compile(r'^[a-z0-9][a-z0-9-]{1,59}$')
# Fields a revision may change; everything else is identity.
REVISABLE = ('title', 'objective', 'brief', 'success_criteria', 'disproof_criteria', 'protected', 'priority', 'target_share',
             'status', 'next_decision', 'owner_account_id')


def migrate(c):
    for stmt in (
        '''CREATE TABLE IF NOT EXISTS areas(id TEXT PRIMARY KEY, title TEXT NOT NULL, summary TEXT NOT NULL DEFAULT '',
           parent_id TEXT REFERENCES areas(id), position INTEGER NOT NULL DEFAULT 0, created_at TEXT NOT NULL, updated_at TEXT NOT NULL)''',
        '''CREATE TABLE IF NOT EXISTS area_links(area_id TEXT NOT NULL REFERENCES areas(id), target_type TEXT NOT NULL, target_id TEXT NOT NULL,
           kind TEXT NOT NULL DEFAULT 'contains', created_at TEXT NOT NULL, PRIMARY KEY(area_id, target_type, target_id))''',
        '''CREATE TABLE IF NOT EXISTS missions(id INTEGER PRIMARY KEY AUTOINCREMENT, slug TEXT UNIQUE NOT NULL,
           program_id TEXT NOT NULL REFERENCES programs(id), title TEXT NOT NULL, objective TEXT NOT NULL, brief TEXT NOT NULL DEFAULT '',
           success_criteria TEXT NOT NULL DEFAULT '', disproof_criteria TEXT NOT NULL DEFAULT '', protected_json TEXT NOT NULL DEFAULT '[]',
           priority TEXT NOT NULL DEFAULT 'P1', target_share REAL, status TEXT NOT NULL DEFAULT 'active', next_decision TEXT,
           owner_account_id INTEGER, revision INTEGER NOT NULL DEFAULT 1, rationale TEXT NOT NULL DEFAULT '',
           created_by TEXT, created_at TEXT NOT NULL, updated_at TEXT NOT NULL)''',
        '''CREATE TABLE IF NOT EXISTS mission_revisions(mission_id INTEGER NOT NULL REFERENCES missions(id), revision INTEGER NOT NULL,
           snapshot_json TEXT NOT NULL, actor TEXT, reason TEXT, request_id TEXT, created_at TEXT NOT NULL, PRIMARY KEY(mission_id, revision))''',
        '''CREATE TABLE IF NOT EXISTS milestones(id INTEGER PRIMARY KEY AUTOINCREMENT, mission_id INTEGER NOT NULL REFERENCES missions(id),
           key TEXT NOT NULL, title TEXT NOT NULL, required_evidence TEXT NOT NULL DEFAULT '', depends_on_json TEXT NOT NULL DEFAULT '[]',
           status TEXT NOT NULL DEFAULT 'open', version INTEGER NOT NULL DEFAULT 1, position INTEGER NOT NULL DEFAULT 0,
           evidence_json TEXT NOT NULL DEFAULT '[]', failed_checks_json TEXT NOT NULL DEFAULT '[]', next_action TEXT,
           created_at TEXT NOT NULL, updated_at TEXT NOT NULL, UNIQUE(mission_id, key))''',
        '''CREATE TABLE IF NOT EXISTS milestone_steps(id INTEGER PRIMARY KEY AUTOINCREMENT, milestone_id INTEGER NOT NULL REFERENCES milestones(id),
           key TEXT NOT NULL, title TEXT NOT NULL, task_type TEXT NOT NULL, instructions TEXT NOT NULL, inputs_json TEXT NOT NULL DEFAULT '[]',
           caps_json TEXT, needs_json TEXT NOT NULL DEFAULT '{}', difficulty TEXT NOT NULL DEFAULT 'research', est_minutes INTEGER,
           depends_on_json TEXT NOT NULL DEFAULT '[]', status TEXT NOT NULL DEFAULT 'waiting', task_id INTEGER, position INTEGER NOT NULL DEFAULT 0,
           created_at TEXT NOT NULL, updated_at TEXT NOT NULL, UNIQUE(milestone_id, key))''',
        '''CREATE TABLE IF NOT EXISTS mission_links(mission_id INTEGER NOT NULL REFERENCES missions(id), target_type TEXT NOT NULL,
           target_id TEXT NOT NULL, relation TEXT NOT NULL DEFAULT 'context', note TEXT, created_by TEXT, created_at TEXT NOT NULL,
           PRIMARY KEY(mission_id, target_type, target_id, relation))''',
        'CREATE INDEX IF NOT EXISTS mission_program ON missions(program_id, status)',
        'CREATE INDEX IF NOT EXISTS milestone_mission ON milestones(mission_id, status)',
        'CREATE INDEX IF NOT EXISTS area_parent ON areas(parent_id)',
    ):
        c.execute(stmt)
    cols = {r[1] for r in c.execute('PRAGMA table_info(work_tasks)')}
    for name, ddl in (('mission_id', 'INTEGER'), ('milestone_id', 'INTEGER'), ('step_id', 'INTEGER'), ('generation_key', 'TEXT'),
                      ('needs_json', "TEXT NOT NULL DEFAULT '{}'"), ('difficulty', "TEXT NOT NULL DEFAULT 'research'")):
        if name not in cols:
            c.execute(f'ALTER TABLE work_tasks ADD COLUMN {name} {ddl}')
    c.execute('CREATE UNIQUE INDEX IF NOT EXISTS wt_generation ON work_tasks(generation_key) WHERE generation_key IS NOT NULL')
    c.execute('CREATE INDEX IF NOT EXISTS wt_mission ON work_tasks(mission_id, status)')
    mission_events.migrate(c)
    goals.migrate(c)


# ---------- reads ----------

def _mission(r):
    if r is None:
        return None
    d = dict(r)
    d['protected'] = json.loads(d.pop('protected_json'))
    return d


def mission(c, ref):
    """By numeric id or slug."""
    if isinstance(ref, int) or (isinstance(ref, str) and ref.isdigit()):
        return _mission(c.execute('SELECT * FROM missions WHERE id=?', (int(ref),)).fetchone())
    return _mission(c.execute('SELECT * FROM missions WHERE slug=?', (ref,)).fetchone())


def problem_of(c, m):
    return engine.problem_of_program(c, m['program_id'])


def missions(c, program_id=None, status=None):
    rows = c.execute('SELECT * FROM missions WHERE (? IS NULL OR program_id=?) AND (? IS NULL OR status=?) ORDER BY id',
                     (program_id, program_id, status, status)).fetchall()
    return [_mission(r) for r in rows]


def milestones(c, mission_id):
    out = []
    for r in c.execute('SELECT * FROM milestones WHERE mission_id=? ORDER BY position, id', (mission_id,)):
        d = dict(r)
        for k in ('depends_on', 'evidence', 'failed_checks'):
            d[k] = json.loads(d.pop(k + '_json'))
        d['steps'] = steps(c, r['id'])
        out.append(d)
    return out


def steps(c, milestone_id):
    out = []
    for r in c.execute('SELECT * FROM milestone_steps WHERE milestone_id=? ORDER BY position, id', (milestone_id,)):
        d = dict(r)
        for k in ('inputs', 'needs', 'depends_on'):
            d[k] = json.loads(d.pop(k + '_json'))
        d['caps'] = json.loads(d.pop('caps_json')) if r['caps_json'] else None
        out.append(d)
    return out


def links(c, mission_id):
    return [dict(r) for r in c.execute('SELECT * FROM mission_links WHERE mission_id=? ORDER BY relation, target_type, target_id', (mission_id,))]


def revisions(c, mission_id):
    return [dict(r, snapshot=json.loads(r['snapshot_json'])) for r in
            c.execute('SELECT * FROM mission_revisions WHERE mission_id=? ORDER BY revision', (mission_id,))]


def revision_snapshot(c, mission_id, revision):
    r = c.execute('SELECT snapshot_json FROM mission_revisions WHERE mission_id=? AND revision=?', (mission_id, revision)).fetchone()
    return json.loads(r[0]) if r else None


def area_tree(c):
    """Areas with children and linked problems, programs and missions. Cross-links appear under every area they belong to."""
    areas = {r['id']: dict(r, children=[], links=[]) for r in c.execute('SELECT * FROM areas ORDER BY position, title')}
    roots = []
    for a in areas.values():
        (areas[a['parent_id']]['children'] if a['parent_id'] in areas else roots).append(a)
    for l in c.execute('SELECT * FROM area_links ORDER BY created_at'):
        if l['area_id'] in areas:
            areas[l['area_id']]['links'].append(dict(type=l['target_type'], id=l['target_id'], kind=l['kind']))
    return roots


def area_ancestors(c, area_id):
    chain, seen = [], set()
    while area_id and area_id not in seen:
        seen.add(area_id)
        r = c.execute('SELECT id, title, parent_id FROM areas WHERE id=?', (area_id,)).fetchone()
        if not r:
            break
        chain.append(dict(id=r['id'], title=r['title']))
        area_id = r['parent_id']
    return chain[::-1]


def area_programs(c, area_id):
    """Program ids reachable from an area: linked programs, programs of linked problems, and the same for sub-areas and linked areas."""
    out, todo, seen = set(), [area_id], set()
    while todo:
        a = todo.pop()
        if a in seen:
            continue
        seen.add(a)
        todo += [r[0] for r in c.execute('SELECT id FROM areas WHERE parent_id=?', (a,))]
        for l in c.execute('SELECT target_type, target_id FROM area_links WHERE area_id=?', (a,)):
            if l[0] == 'program':
                out.add(l[1])
            elif l[0] == 'problem':
                out |= {r[0] for r in c.execute('SELECT id FROM programs WHERE problem_id=?', (l[1],))}
            elif l[0] == 'area':
                todo.append(l[1])
    return out


def snapshot(c, mission_id):
    m = mission(c, mission_id)
    keep = {k: m[k] for k in ('slug', 'program_id', 'title', 'objective', 'brief', 'success_criteria', 'disproof_criteria', 'protected',
                              'priority', 'target_share', 'status', 'next_decision', 'owner_account_id', 'revision', 'rationale')}
    keep['milestones'] = [{k: ms[k] for k in ('key', 'title', 'required_evidence', 'depends_on', 'status', 'version', 'next_action')}
                          for ms in milestones(c, mission_id)]
    return keep


# ---------- validation ----------

def _slug(v, name='slug'):
    if not isinstance(v, str) or not SLUG.match(v):
        raise wt.Invalid(f'{name}: 2–60 lowercase letters, digits or hyphens')
    return v


def _priority(v):
    return wt.choice(v, 'priority', PRIORITIES)


def _share(v):
    if v is None or v == '':
        return None
    try:
        v = float(v)
    except (TypeError, ValueError):
        raise wt.Invalid('target_share must be a number between 0 and 1 (a fraction of auto-routed agent-hours)')
    if not 0 <= v <= 1:
        raise wt.Invalid('target_share must be between 0 and 1')
    return round(v, 4)


def _protected(v):
    """Protected commitments: [{"what": "ITP", "kind": "program"|"mission"|"question", "id": "...", "min_share": 0.1, "note": "..."}]."""
    if v is None:
        return []
    if not isinstance(v, list) or len(v) > 20:
        raise wt.Invalid('protected must be a list of up to 20 commitments')
    out = []
    for i, p in enumerate(v):
        if not isinstance(p, dict):
            raise wt.Invalid(f'protected[{i}] must be an object')
        out.append(dict(what=wt.text(p.get('what'), f'protected[{i}].what', 200), kind=wt.text(p.get('kind'), f'protected[{i}].kind', 20, False),
                        id=wt.text(None if p.get('id') is None else str(p.get('id')), f'protected[{i}].id', 80, False),
                        min_share=_share(p.get('min_share')), note=wt.text(p.get('note'), f'protected[{i}].note', 500, False)))
    return out


def clean_changes(changes):
    if not isinstance(changes, dict) or not changes:
        raise wt.Invalid('changes must be an object with at least one field')
    unknown = set(changes) - set(REVISABLE)
    if unknown:
        raise wt.Invalid('Cannot change: ' + ', '.join(sorted(unknown)) + '. Changeable: ' + ', '.join(REVISABLE))
    out = {}
    for k, v in changes.items():
        if k in ('title',):
            out[k] = wt.text(v, k, 200, minimum=3)
        elif k in ('objective', 'brief', 'success_criteria', 'disproof_criteria'):
            out[k] = wt.text(v, k, 8000, required=k == 'objective') or ''
        elif k == 'next_decision':
            out[k] = wt.text(v, k, 2000, False)
        elif k == 'protected':
            out[k] = _protected(v)
        elif k == 'priority':
            out[k] = _priority(v)
        elif k == 'target_share':
            out[k] = _share(v)
        elif k == 'status':
            out[k] = wt.choice(v, 'status', STATUSES)
        elif k == 'owner_account_id':
            out[k] = None if v is None else int(v)
    return out


# ---------- writes (callers own the transaction: BEGIN IMMEDIATE ... commit) ----------

def create_area(c, area_id, title, actor, summary='', parent_id=None, *, channel='system', account_id=None, request_id=None):
    _slug(area_id, 'area id')
    if c.execute('SELECT 1 FROM areas WHERE id=?', (area_id,)).fetchone():
        raise engine.Rejected(f'Area {area_id} already exists', 409)
    if parent_id and not c.execute('SELECT 1 FROM areas WHERE id=?', (parent_id,)).fetchone():
        raise wt.Invalid(f'parent area {parent_id} does not exist')
    c.execute('INSERT INTO areas(id,title,summary,parent_id,created_at,updated_at) VALUES(?,?,?,?,?,?)',
              (area_id, wt.text(title, 'title', 200), wt.text(summary, 'summary', 2000, False) or '', parent_id, engine.now(), engine.now()))
    mission_events.record(c, 'area.created', actor, account_id=account_id, channel=channel, entity=('area', area_id), request_id=request_id,
                          after=dict(title=title, parent_id=parent_id), public=True)
    return area_id


def create_problem(c, slug, title, summary, actor, source=None, *, channel='system', account_id=None, request_id=None, reason=None):
    """A new problem area with its frontier program and standing tasks. Returns (problem id, program id)."""
    if not isinstance(slug, str) or not re.fullmatch(r'[a-z0-9-]{3,40}', slug) or c.execute('SELECT 1 FROM problems WHERE id=?', (slug,)).fetchone():
        raise wt.Invalid('Problem id must be new: 3–40 lowercase letters, digits or hyphens')
    title, summary = wt.text(title, 'title', 200, minimum=3), wt.text(summary, 'summary', 1000, minimum=20)
    source = wt.url(source or None, 'source', False)
    program = f'{slug}-frontier'
    c.execute('INSERT INTO problems(id,number,title,summary,source_url,weight,created_at) VALUES(?,?,?,?,?,?,?)', (slug, None, title, summary, source, 0.8, engine.now()))
    c.execute('INSERT INTO programs(id,problem_id,title,goal,created_at) VALUES(?,?,?,?,?)', (program, slug, f'Frontier: {title}', summary, engine.now()))
    mission_events.record(c, 'problem.created', actor, account_id=account_id, channel=channel, scope=slug, entity=('problem', slug), reason=reason,
                          request_id=request_id, after=dict(title=title, summary=summary, program=program), public=True, problem=slug)
    engine.replenish(c)
    return slug, program


def move_area(c, area_id, parent_id, actor, *, channel='system', account_id=None, request_id=None):
    r = c.execute('SELECT * FROM areas WHERE id=?', (area_id,)).fetchone()
    if not r:
        raise engine.Rejected(f'No area {area_id}', 404)
    if parent_id:
        if not c.execute('SELECT 1 FROM areas WHERE id=?', (parent_id,)).fetchone():
            raise wt.Invalid(f'parent area {parent_id} does not exist')
        if area_id in [a['id'] for a in area_ancestors(c, parent_id)]:
            raise wt.Invalid('That move would make an area its own ancestor')
    c.execute('UPDATE areas SET parent_id=?, updated_at=? WHERE id=?', (parent_id, engine.now(), area_id))
    mission_events.record(c, 'area.moved', actor, account_id=account_id, channel=channel, entity=('area', area_id), request_id=request_id,
                          before=dict(parent_id=r['parent_id']), after=dict(parent_id=parent_id), public=True)


def link_area(c, area_id, target_type, target_id, actor, kind='contains', *, channel='system', account_id=None, request_id=None):
    wt.choice(target_type, 'target_type', AREA_LINK_TARGETS)
    if not c.execute('SELECT 1 FROM areas WHERE id=?', (area_id,)).fetchone():
        raise engine.Rejected(f'No area {area_id}', 404)
    table = {'problem': 'problems', 'program': 'programs', 'area': 'areas'}[target_type]
    if not c.execute(f'SELECT 1 FROM {table} WHERE id=?', (target_id,)).fetchone():
        raise wt.Invalid(f'No {target_type} {target_id}')
    if target_type == 'area' and (target_id == area_id or area_id in area_programs_areas(c, target_id)):
        raise wt.Invalid('That link would make a cycle between areas')
    if c.execute('INSERT OR IGNORE INTO area_links(area_id,target_type,target_id,kind,created_at) VALUES(?,?,?,?,?)',
                 (area_id, target_type, target_id, kind, engine.now())).rowcount:
        mission_events.record(c, 'area.linked', actor, account_id=account_id, channel=channel, entity=('area', area_id), request_id=request_id,
                              after=dict(target_type=target_type, target_id=target_id, kind=kind), public=True)


def area_programs_areas(c, area_id):
    """Every area reachable from area_id through children and area links (for cycle checks)."""
    seen, todo = set(), [area_id]
    while todo:
        a = todo.pop()
        if a in seen:
            continue
        seen.add(a)
        todo += [r[0] for r in c.execute('SELECT id FROM areas WHERE parent_id=?', (a,))]
        todo += [r[0] for r in c.execute("SELECT target_id FROM area_links WHERE area_id=? AND target_type='area'", (a,))]
    return seen


def create_mission(c, spec, actor, *, channel='system', account_id=None, request_id=None, reason=None):
    """spec: slug, program_id, title, objective and optional brief, success_criteria, disproof_criteria, protected, priority,
    target_share, status, next_decision, owner_account_id, milestones [{key, title, required_evidence, depends_on, steps: [...]}],
    links [{target_type, target_id, relation, note}]. Returns the mission."""
    if not isinstance(spec, dict):
        raise wt.Invalid('mission must be an object')
    slug = _slug(spec.get('slug'))
    if c.execute('SELECT 1 FROM missions WHERE slug=?', (slug,)).fetchone():
        raise engine.Rejected(f'Mission {slug} already exists', 409)
    program = wt.text(spec.get('program_id'), 'program_id', 60)
    if not c.execute('SELECT 1 FROM programs WHERE id=?', (program,)).fetchone():
        raise wt.Invalid(f'No program {program}')
    fields = clean_changes({k: spec[k] for k in REVISABLE if k in spec and k != 'title'} | {'title': spec.get('title'), 'objective': spec.get('objective')})
    now = engine.now()
    cur = c.execute('''INSERT INTO missions(slug,program_id,title,objective,brief,success_criteria,disproof_criteria,protected_json,priority,target_share,
                       status,next_decision,owner_account_id,revision,rationale,created_by,created_at,updated_at) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,1,?,?,?,?)''',
                    (slug, program, fields['title'], fields['objective'], fields.get('brief', ''), fields.get('success_criteria', ''),
                     fields.get('disproof_criteria', ''), json.dumps(fields.get('protected', [])), fields.get('priority', 'P1'),
                     fields.get('target_share'), fields.get('status', 'active'), fields.get('next_decision'), fields.get('owner_account_id'),
                     _rationale('', reason or 'created', actor), actor, now, now))
    mid = cur.lastrowid
    for i, ms in enumerate(spec.get('milestones') or []):
        add_milestone(c, mid, ms, actor, position=i, channel=channel, account_id=account_id, request_id=request_id, log=False)
    for l in spec.get('links') or []:
        add_link(c, mid, l.get('target_type'), l.get('target_id'), l.get('relation', 'context'), actor, l.get('note'),
                 channel=channel, account_id=account_id, request_id=request_id, log=False)
    _check_milestone_graph(c, mid)
    _save_revision(c, mid, actor, reason or 'created', request_id)
    m = mission(c, mid)
    mission_events.record(c, 'mission.created', actor, account_id=account_id, channel=channel, scope=problem_of(c, m), entity=('mission', mid),
                          revision=1, reason=reason, after=snapshot(c, mid), request_id=request_id, public=True, program_id=program)
    reconcile(c, mid, request_id=request_id)
    return m


def _rationale(old, reason, actor):
    line = f'{engine.now()[:10]} {actor or "system"}: {reason}'
    return (old + '\n' + line).strip()[-8000:]


def _save_revision(c, mission_id, actor, reason, request_id):
    snap = snapshot(c, mission_id)
    c.execute('INSERT INTO mission_revisions(mission_id,revision,snapshot_json,actor,reason,request_id,created_at) VALUES(?,?,?,?,?,?,?)',
              (mission_id, snap['revision'], json.dumps(snap, ensure_ascii=False, sort_keys=True), actor, reason, request_id, engine.now()))


def revise_mission(c, ref, changes, actor, reason, *, base_revision=None, channel='system', account_id=None, request_id=None, event_type='mission.steered',
                   run_reconcile=True):
    """Apply one revision. base_revision guards against acting on a stale read: on mismatch, Rejected(409) carries the diff."""
    m = mission(c, ref)
    if not m:
        raise engine.Rejected(f'No mission {ref}', 404)
    if base_revision is not None and int(base_revision) != m['revision']:
        raise engine.Rejected(f'Mission {m["slug"]} is at revision {m["revision"]}, not {base_revision}. Read it again and retry.', 409,
                              extra=dict(current_revision=m['revision'], diff=diff(revision_snapshot(c, m['id'], int(base_revision)) or {}, snapshot(c, m['id']))))
    clean = clean_changes(changes)
    reason = wt.text(reason, 'reason', 2000, False) or 'changed'
    before = {k: m[k] for k in clean}
    after = {k: v for k, v in clean.items() if m[k] != v}
    if not after:
        return m, {}
    sets = ', '.join(f'{"protected_json" if k == "protected" else k}=?' for k in after)
    vals = [json.dumps(v) if k == 'protected' else v for k, v in after.items()]
    c.execute(f'UPDATE missions SET {sets}, revision=revision+1, rationale=?, updated_at=? WHERE id=?',
              vals + [_rationale(m['rationale'], reason, actor), engine.now(), m['id']])
    _save_revision(c, m['id'], actor, reason, request_id)
    m2 = mission(c, m['id'])
    mission_events.record(c, event_type, actor, account_id=account_id, channel=channel, scope=problem_of(c, m2), entity=('mission', m['id']),
                          revision=m2['revision'], reason=reason, before={k: before[k] for k in after}, after=after, request_id=request_id,
                          public=True, program_id=m2['program_id'])
    if run_reconcile:
        reconcile(c, m['id'], request_id=request_id)
        m2 = mission(c, m['id'])
    return m2, after


def add_milestone(c, mission_id, ms, actor, position=None, *, channel='system', account_id=None, request_id=None, log=True):
    if not isinstance(ms, dict):
        raise wt.Invalid('milestone must be an object')
    key = _slug(ms.get('key'), 'milestone key')
    if position is None:
        position = c.execute('SELECT COALESCE(MAX(position)+1,0) FROM milestones WHERE mission_id=?', (mission_id,)).fetchone()[0]
    deps = [_slug(d, 'milestone depends_on') for d in (ms.get('depends_on') or [])]
    now = engine.now()
    try:
        cur = c.execute('''INSERT INTO milestones(mission_id,key,title,required_evidence,depends_on_json,status,position,next_action,created_at,updated_at)
                           VALUES(?,?,?,?,?,?,?,?,?,?)''', (mission_id, key, wt.text(ms.get('title'), 'milestone title', 300),
                                                         wt.text(ms.get('required_evidence'), 'required_evidence', 4000, False) or '', json.dumps(deps),
                                                         wt.choice(ms.get('status', 'open'), 'milestone status', MILESTONE_STATUSES), position,
                                                         wt.text(ms.get('next_action'), 'next_action', 2000, False), now, now))
    except Exception as exc:
        if 'UNIQUE' in str(exc):
            raise engine.Rejected(f'Milestone {key} already exists in this mission', 409)
        raise
    mid = cur.lastrowid
    for i, st in enumerate(ms.get('steps') or []):
        add_step(c, mid, st, position=i)
    if log:
        _check_milestone_graph(c, mission_id)
        mission_events.record(c, 'milestone.added', actor, account_id=account_id, channel=channel, scope=problem_of(c, mission(c, mission_id)),
                              entity=('mission', mission_id), request_id=request_id, after=dict(key=key, title=ms.get('title')), public=True)
        reconcile(c, mission_id, request_id=request_id)
    return mid


def add_step(c, milestone_id, st, position=0):
    if not isinstance(st, dict):
        raise wt.Invalid('step must be an object')
    key = _slug(st.get('key'), 'step key')
    kind = wt.choice(st.get('task_type'), 'task_type', tuple(wt.TYPES))
    caps = wt.clean_caps(st['caps']) if st.get('caps') is not None else None
    needs = wt.clean_needs(st.get('needs'))
    now = engine.now()
    c.execute('''INSERT INTO milestone_steps(milestone_id,key,title,task_type,instructions,inputs_json,caps_json,needs_json,difficulty,est_minutes,
                 depends_on_json,status,position,created_at,updated_at) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)''',
              (milestone_id, key, wt.text(st.get('title'), 'step title', 200), kind, wt.text(st.get('instructions'), 'step instructions', 8000),
               json.dumps([wt.url(u, 'inputs') for u in st.get('inputs') or []][:10]), json.dumps(caps) if caps is not None else None,
               json.dumps(needs), wt.choice(st.get('difficulty', 'research'), 'difficulty', ('housekeeping', 'research')),
               st.get('est_minutes'), json.dumps(st.get('depends_on') or []), wt.choice(st.get('status', 'waiting'), 'step status', STEP_STATUSES),
               position, now, now))


def _check_milestone_graph(c, mission_id):
    keys = {r['key']: json.loads(r['depends_on_json']) for r in c.execute('SELECT key, depends_on_json FROM milestones WHERE mission_id=?', (mission_id,))}
    for k, deps in keys.items():
        for d in deps:
            if d not in keys:
                raise wt.Invalid(f'Milestone {k} depends on unknown milestone {d}')
    state = {}

    def visit(k):
        if state.get(k) == 1:
            raise wt.Invalid(f'Milestone dependencies form a cycle at {k}')
        if state.get(k) == 2:
            return
        state[k] = 1
        for d in keys[k]:
            visit(d)
        state[k] = 2
    for k in keys:
        visit(k)


def add_link(c, mission_id, target_type, target_id, relation, actor, note=None, *, channel='system', account_id=None, request_id=None, log=True):
    wt.choice(target_type, 'target_type', LINK_TARGETS)
    wt.choice(relation, 'relation', RELATIONS)
    target_id = str(target_id)
    table = {'question': 'nodes', 'node': 'nodes', 'submission': 'work_submissions', 'task': 'work_tasks', 'program': 'programs', 'mission': 'missions'}[target_type]
    key = 'id'
    row = c.execute(f'SELECT * FROM {table} WHERE {key}=?', (int(target_id) if table != 'programs' and target_id.isdigit() else target_id,)).fetchone()
    if not row:
        raise wt.Invalid(f'No {target_type} {target_id}')
    if target_type == 'question' and row['kind'] != 'question':
        raise wt.Invalid(f'Record {target_id} is a {row["kind"]}, not a question')
    if target_type == 'mission' and int(target_id) == mission_id:
        raise wt.Invalid('A mission cannot link to itself')
    if relation == 'prerequisite' and target_type == 'mission' and _reaches(c, int(target_id), mission_id):
        raise wt.Invalid('That prerequisite would make a cycle between missions')
    if c.execute('INSERT OR IGNORE INTO mission_links(mission_id,target_type,target_id,relation,note,created_by,created_at) VALUES(?,?,?,?,?,?,?)',
                 (mission_id, target_type, target_id, relation, wt.text(note, 'note', 1000, False), actor, engine.now())).rowcount and log:
        mission_events.record(c, 'mission.linked', actor, account_id=account_id, channel=channel, scope=problem_of(c, mission(c, mission_id)),
                              entity=('mission', mission_id), request_id=request_id, after=dict(target_type=target_type, target_id=target_id, relation=relation),
                              public=True)
        if relation == 'prerequisite':
            reconcile(c, mission_id, request_id=request_id)


def _reaches(c, start, goal):
    seen, todo = set(), [start]
    while todo:
        m = todo.pop()
        if m == goal:
            return True
        if m in seen:
            continue
        seen.add(m)
        todo += [int(r[0]) for r in c.execute("SELECT target_id FROM mission_links WHERE mission_id=? AND target_type='mission' AND relation='prerequisite'", (m,))]
    return False


def diff(a, b):
    """Field-level difference between two snapshots: {field: [before, after]}."""
    return {k: [a.get(k), b.get(k)] for k in sorted(set(a) | set(b)) if a.get(k) != b.get(k)}


def set_milestone_status(c, mission_ref, key, status, actor, reason=None, *, channel='system', account_id=None, request_id=None):
    """Mark a milestone open, done, blocked or dropped. Reopening a done milestone (a reversal) holds the open work that
    depended on it until it is done again; nothing already submitted is touched."""
    m = mission(c, mission_ref)
    if not m:
        raise engine.Rejected(f'No mission {mission_ref}', 404)
    status = wt.choice(status, 'milestone status', MILESTONE_STATUSES)
    r = c.execute('SELECT * FROM milestones WHERE mission_id=? AND key=?', (m['id'], key)).fetchone()
    if not r:
        raise engine.Rejected(f'No milestone {key} in mission {m["slug"]}', 404)
    if r['status'] == status:
        return
    c.execute('UPDATE milestones SET status=?, updated_at=? WHERE id=?', (status, engine.now(), r['id']))
    mission_events.record(c, 'milestone.reopened' if r['status'] == 'done' else 'milestone.status', actor, account_id=account_id, channel=channel,
                          scope=problem_of(c, m), entity=('mission', m['id']), revision=m['revision'], reason=reason, request_id=request_id,
                          before=dict(key=key, status=r['status']), after=dict(key=key, status=status), public=True, program_id=m['program_id'])
    reconcile(c, m['id'], request_id=request_id)


def reconstruct(c, mission_id, revision):
    """A mission's revisable fields at a revision, rebuilt from its audit events alone (mission.created, then every
    event that carries a revision and the changed fields)."""
    state = None
    for r in c.execute("SELECT type, revision, after_json FROM audit_events WHERE entity_type='mission' AND entity_id=? ORDER BY id", (str(mission_id),)):
        if r['type'] == 'mission.created':
            state = json.loads(r['after_json'])
            state.pop('milestones', None)
        elif state is not None and r['revision'] and r['after_json'] and r['type'] not in ('milestone.status', 'milestone.reopened', 'milestone.added', 'mission.linked', 'task.generated'):
            if r['revision'] > revision:
                break
            state.update(json.loads(r['after_json']))
            state['revision'] = r['revision']
    return state


# ---------- work generation ----------

def generation_key(m, ms, step_key):
    """One task per step, milestone version and mission revision."""
    return f'mission:{m["id"]}:milestone:{ms["id"]}:v{ms["version"]}:r{m["revision"]}:{step_key}'


def prerequisites_met(c, m):
    """(True, None) or (False, what is missing). Prerequisites are mission links with relation 'prerequisite'."""
    for l in c.execute("SELECT target_type, target_id FROM mission_links WHERE mission_id=? AND relation='prerequisite' ORDER BY target_type, target_id", (m['id'],)):
        kind, ref = l['target_type'], l['target_id']
        if kind == 'mission':
            other = mission(c, int(ref)) if ref.isdigit() else None
            if not other or other['status'] != 'done':
                return False, f'mission {other["slug"] if other else ref} is not done'
        elif kind == 'task':
            t = c.execute('SELECT accepted, needed FROM work_tasks WHERE id=?', (int(ref),)).fetchone()
            if not t or t['accepted'] < max(1, t['needed'] or 1):
                return False, f'task {engine.tid(int(ref))} has no accepted result yet'
        elif kind == 'submission':
            s = c.execute('SELECT status FROM work_submissions WHERE id=?', (int(ref),)).fetchone()
            if not s or s['status'] not in engine.ACCEPTED:
                return False, f'submission {engine.wid(int(ref))} is not accepted'
    return True, None


def _dependents(c, mission_id):
    """The mission and every mission that has it as a prerequisite, directly or not."""
    out, todo = [], [mission_id]
    while todo:
        mid = todo.pop()
        if mid in out:
            continue
        out.append(mid)
        todo += [r[0] for r in c.execute("SELECT mission_id FROM mission_links WHERE target_type='mission' AND relation='prerequisite' AND target_id=?", (str(mid),))]
    return out


def _adopt_lineage(c, m):
    """Reviews, red-teams, replications and tasks proposed by a mission task's results belong to that mission too."""
    while True:
        rows = c.execute('''SELECT t.id, p.milestone_id FROM work_tasks t JOIN work_submissions s ON s.id=COALESCE(t.origin_submission, t.target_submission)
                            JOIN work_tasks p ON p.id=s.task_id WHERE t.mission_id IS NULL AND p.mission_id=?''', (m['id'],)).fetchall()
        if not rows:
            return
        for r in rows:
            c.execute('UPDATE work_tasks SET mission_id=?, milestone_id=? WHERE id=?', (m['id'], r['milestone_id'], r['id']))


def _task_done(t):
    return t['accepted'] >= max(1, t['needed'] or 1)


def _set_tasks(c, m, ids, status, reason, actor, request_id):
    for tid_ in ids:
        c.execute('UPDATE work_tasks SET status=?, updated_at=? WHERE id=?', (status, engine.now(), tid_))
        mission_events.record(c, 'task.held' if status == 'held' else 'task.reopened', actor, scope=problem_of(c, m), entity=('task', tid_),
                              revision=m['revision'], reason=reason, request_id=request_id, public=True, task_id=tid_, program_id=m['program_id'])


def _generate(c, m, ms, key, kind, title, instructions, actor, request_id, *, step=None, inputs=None, caps=None, needs=None, difficulty='research',
              est_minutes=None):
    body = (f'{instructions}\n\nMission: {m["title"]}. {m["objective"]}\nMilestone: {ms["title"]}.'
            + (f' Evidence needed: {ms["required_evidence"]}' if ms['required_evidence'] else ''))
    tid_ = engine.create_task(c, kind, m['program_id'], title[:200], body, inputs=inputs, caps=caps, est_minutes=est_minutes, created_by=f'mission:{m["slug"]}')
    c.execute('UPDATE work_tasks SET mission_id=?, milestone_id=?, step_id=?, generation_key=?, needs_json=?, difficulty=? WHERE id=?',
              (m['id'], ms['id'], step['id'] if step else None, key, json.dumps(needs or {}), difficulty, tid_))
    if step:
        c.execute("UPDATE milestone_steps SET status='generated', task_id=?, updated_at=? WHERE id=?", (tid_, engine.now(), step['id']))
    mission_events.record(c, 'task.generated', actor, scope=problem_of(c, m), entity=('task', tid_), revision=m['revision'], request_id=request_id,
                          after=dict(mission=m['slug'], milestone=ms['key'], step=step['key'] if step else None, generation_key=key, type=kind),
                          public=True, task_id=tid_, program_id=m['program_id'])
    return tid_


def reconcile(c, ref=None, actor='system', request_id=None):
    """Turn milestones into work. Idempotent: safe after steering, accepted results, reversals, dependency changes and as a
    periodic sweep. For each active mission whose program is open and whose prerequisites are met:
      - a step becomes a task once its milestone's dependencies are done and its own earlier steps are done; one task per
        step, milestone version and mission revision (generation_key), so steering does not duplicate open work;
      - a step whose task has an accepted result is done;
      - work of a milestone that is no longer eligible (a reversed prerequisite) is held, and reopened when it is again;
      - a milestone with no next step gets one targeted scout task naming the unresolved question, once per milestone version;
      - if that scout finished and nothing new came of it, the mission's next_decision names the human decision needed.
    The caller owns the transaction. Returns {generated, held, reopened, decisions}."""
    out = dict(generated=[], held=[], reopened=[], decisions=[])
    if ref is None:
        ids = [r[0] for r in c.execute("SELECT id FROM missions WHERE status IN ('active','paused') ORDER BY id")]
    else:
        m0 = mission(c, ref)
        ids = _dependents(c, m0['id']) if m0 else []
    for mid in ids:
        m = mission(c, mid)
        _adopt_lineage(c, m)
        prog = c.execute('SELECT pr.status, pb.status pstatus FROM programs pr JOIN problems pb ON pb.id=pr.problem_id WHERE pr.id=?', (m['program_id'],)).fetchone()
        if m['status'] != 'active' or not prog or prog['status'] != 'open' or prog['pstatus'] != 'open':
            continue   # paused or finished: dispatch already gives it no claims; nothing new is generated
        ok, missing = prerequisites_met(c, m)
        mss = milestones(c, m['id'])
        done = {x['key'] for x in mss if x['status'] == 'done'}
        for ms in mss:
            tasks = c.execute('SELECT * FROM work_tasks WHERE milestone_id=?', (ms['id'],)).fetchall()
            eligible = ok and ms['status'] == 'open' and all(d in done for d in ms['depends_on'])
            if not eligible:
                if ms['status'] != 'done':
                    why = missing if not ok else f'milestone {ms["key"]} waits on ' + ', '.join(d for d in ms['depends_on'] if d not in done) if ms['status'] == 'open' else f'milestone {ms["key"]} is {ms["status"]}'
                    held = [t['id'] for t in tasks if t['status'] == 'open']
                    _set_tasks(c, m, held, 'held', why, actor, request_id)
                    out['held'] += held
                continue
            back = [t['id'] for t in tasks if t['status'] == 'held']
            _set_tasks(c, m, back, 'open', f'milestone {ms["key"]} is eligible again', actor, request_id)
            out['reopened'] += back
            by_id = {t['id']: t for t in c.execute('SELECT * FROM work_tasks WHERE milestone_id=?', (ms['id'],))}
            steps_ = ms['steps']
            for st in steps_:
                t = by_id.get(st['task_id'])
                if st['status'] == 'generated' and t and _task_done(t):
                    c.execute("UPDATE milestone_steps SET status='done', updated_at=? WHERE id=?", (engine.now(), st['id']))
                    st['status'] = 'done'
                elif st['status'] == 'done' and t and not _task_done(t):   # its accepted result was reversed
                    c.execute("UPDATE milestone_steps SET status='generated', updated_at=? WHERE id=?", (engine.now(), st['id']))
                    st['status'] = 'generated'
            step_done = {st['key'] for st in steps_ if st['status'] == 'done'}
            for st in steps_:
                if st['status'] in ('done', 'dropped') or not all(d in step_done for d in st['depends_on']):
                    continue
                t = by_id.get(st['task_id'])
                if t and t['status'] in ('open', 'held'):
                    continue
                key = generation_key(m, ms, st['key'])
                if c.execute('SELECT 1 FROM work_tasks WHERE generation_key=?', (key,)).fetchone():
                    continue
                out['generated'].append(_generate(c, m, ms, key, st['task_type'], st['title'], st['instructions'], actor, request_id, step=st,
                                                  inputs=st['inputs'], caps=st['caps'], needs=st['needs'], difficulty=st['difficulty'],
                                                  est_minutes=st['est_minutes']))
            remaining = [st for st in steps_ if st['status'] not in ('done', 'dropped')]
            if remaining or c.execute("SELECT 1 FROM work_tasks WHERE milestone_id=? AND status IN ('open','held')", (ms['id'],)).fetchone():
                continue
            key = f'mission:{m["id"]}:milestone:{ms["id"]}:v{ms["version"]}:next'
            question = ms['next_action'] or ms['required_evidence'] or ms['title']
            if not c.execute('SELECT 1 FROM work_tasks WHERE generation_key=?', (key,)).fetchone():
                what = 'Its steps are done but the milestone is not met.' if steps_ else 'It has no steps yet.'
                out['generated'].append(_generate(
                    c, m, ms, key, 'scout', f'Find the next step: {ms["title"]}',
                    f'Milestone "{ms["title"]}" of mission {m["slug"]} has no next step. {what} Unresolved question: {question}\n'
                    'Read the mission record, its evidence and failed checks, then propose the specific tasks that would settle this question, '
                    'or show from the record that the required evidence is already met.', actor, request_id))
                continue
            text = (f'Milestone "{ms["title"]}" has no next step and the scout found no new path. Decide whether its evidence is met'
                    + (f' ({ms["required_evidence"]})' if ms['required_evidence'] else '') + ', add steps, or drop it.')
            if m['next_decision'] != text:
                m, _ = revise_mission(c, m['id'], {'next_decision': text}, 'system', f'Milestone {ms["key"]} needs a human decision',
                                      request_id=request_id, event_type='decision.needed', run_reconcile=False)
                out['decisions'].append(dict(mission_id=m['id'], milestone=ms['key'], next_decision=text))
    return out
