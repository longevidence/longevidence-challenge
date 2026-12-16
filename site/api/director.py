"""Director API: steer research from the research director skill or the admin desk. Standard library only.

  GET  /challenge/admin/api/portfolio            portfolio_views.snapshot for the caller's areas, plus who is asking
  GET  /challenge/admin/api/events?after=&type=  audit events after a cursor (scoped for stewards)
  GET  /challenge/admin/api/missions/{id|slug}   mission, milestones, links, revisions and history
  GET  /challenge/admin/api/findings?mission=&show=&limit=  results newest first with one-line summaries and 7-day counts
  POST /challenge/admin/api/preview              {"base_revisions": {"<mission>": n}, "reason": "...", "operations": [...]}
  POST /challenge/admin/api/apply                same, plus "idempotency_key"
  POST /challenge/admin/api/logout               revoke the credential that sent the request

Auth: `Authorization: Bearer lcd_...` (director_auth.py), checked on every request against the holder's current role.
Admins steer everything; stewards steer inside their problem areas; nobody else steers. Research API keys never steer.

Operations (typed, validated server-side; every nested object is scope-checked):
  create_problem {id, title, summary, source?}               anyone signed in; the creator becomes its steward
  request_steward {problem, note}                            anyone signed in: ask to steward an existing area
  decide_steward_request {request, approve, note?}           admin
  create_area {id, title, summary?, parent_id?}             admin
  link_area {area_id, target_type, target_id, kind?}         admin
  move_area {area_id, parent_id}                             admin
  create_mission {mission: {slug, program_id, title, objective, ...}}
  link_mission {mission, target_type, target_id, relation?, note?}
  add_milestone {mission, milestone: {key, title, ...}}
  steer {mission, changes: {field: value}}                   target_share and protected min_share: admin
  set_priority {mission, priority}       set_share {mission, target_share} (admin)
  pause / resume {mission} or {program}
  set_program_weight {program, weight}   set_problem_weight {problem, weight} (admin)
  schedule_check {program | mission, type, title, instructions, inputs?, caps?, est_minutes?, needed?, question?}
  close_task / reopen_task {task}
  request_review {submission, note?}
  record_decision {mission, decision, next_decision?} or {submission, verdict, note}
  set_question_status {question, status, note}
  set_goals {target_type, target_id, goals: [id or title]}   areas: admin; program, mission, question: steward of its area
  link_goal / unlink_goal {target_type, target_id, goal}      the same, one goal at a time
  undo {receipt}                                             applies the receipt's compensating operations

Preview runs the batch inside a savepoint, asks dispatch.forecast before and after, and rolls back. Apply is atomic,
checks base revisions (stale: 409 with the diff), and is idempotent per account and key (same payload: the original
receipt; different payload: 409). Refused actions are stored with mission_events.reject.
"""
import json
import re
import secrets
import sys
import urllib.parse

import accounts
import director_auth
import dispatch
import engine
import goals
import mission_events
import missions
import portfolio_views
import work_types as wt

MAX_OPS = 50
KEY = re.compile(r'^[A-Za-z0-9_.:-]{8,120}$')
STEER_ROLES = ('admin', 'steward')


def migrate(c):
    director_auth.migrate(c)
    c.execute('''CREATE TABLE IF NOT EXISTS director_requests(id INTEGER PRIMARY KEY AUTOINCREMENT, account_id INTEGER NOT NULL,
                 idempotency_key TEXT NOT NULL, payload_hash TEXT NOT NULL, channel TEXT NOT NULL, receipt_json TEXT,
                 undone_by INTEGER, created_at TEXT NOT NULL, UNIQUE(account_id, idempotency_key))''')


# ---------- who is asking ----------

def principal(c, account, channel, credential=None, csrf=None):
    """The caller as every command sees it: current role and areas, read now."""
    return dict(id=account['id'], handle=account['handle'], role=account['role'], account=account, scopes=accounts.scopes(c, account),
                channel=channel, credential_id=credential['id'] if credential else None, csrf=csrf)


def _need_steer(who):
    """Anyone signed in may use the director: every operation checks the caller's areas itself, and anyone may start
    a problem area of their own with create_problem."""
    if not who or not who.get('id'):
        raise engine.Rejected('Sign in first: director.py login', 401)


def _need_scope(who, problem_id, what=''):
    if problem_id is None:
        raise engine.Rejected(f'{what or "That"} has no problem area', 404)
    if who['scopes'] is not None and problem_id not in who['scopes']:
        mine = ', '.join(sorted(who['scopes']))
        raise engine.Rejected(f'{what or problem_id} is in {problem_id}, outside your areas ({mine}).' if mine else
                              f'{what or problem_id} is in {problem_id}, and you have no problem areas yet. Start one with create_problem.', 403)


def _need_admin(who, what):
    if who['scopes'] is not None:
        raise engine.Rejected(f'Only admins {what}.', 403)


# ---------- lookups (forged or unknown ids stop here) ----------

def _mission(c, ref):
    if ref is None or ref == '':
        raise wt.Invalid('mission is required (id or slug)')
    m = missions.mission(c, str(ref))
    if not m:
        raise engine.Rejected(f'No mission {ref}', 404)
    return m


def _program(c, pid):
    row = c.execute('SELECT * FROM programs WHERE id=?', (wt.text(pid, 'program', 60),)).fetchone()
    if not row:
        raise engine.Rejected(f'No program {pid}', 404)
    return row


def _int(v, name):
    try:
        return int(v)
    except (TypeError, ValueError):
        raise wt.Invalid(f'{name} must be a number')


def _weight(v):
    try:
        w = float(v)
    except (TypeError, ValueError):
        raise wt.Invalid('weight must be a number from 0 to 5')
    if not 0 <= w <= 5:
        raise wt.Invalid('weight must be from 0 to 5')
    return round(w, 3)


# ---------- operations ----------

def _rec(ctx, type_, **kw):
    w = ctx['who']
    return mission_events.record(ctx['c'], type_, w['handle'], account_id=w['id'], channel=w['channel'], request_id=ctx['request_id'],
                                 reason=ctx['reason'], **kw)


def _kw(ctx):
    w = ctx['who']
    return dict(channel=w['channel'], account_id=w['id'], request_id=ctx['request_id'])


def _check_allocation(ctx, m, changes):
    """Stewards steer inside their areas but don't move agent time between areas: target shares and protected minimum shares are admin decisions."""
    if ctx['who']['scopes'] is None:
        return
    if 'target_share' in changes and changes['target_share'] != (m or {}).get('target_share'):
        _need_admin(ctx['who'], 'change a mission’s share of agent time')
    if 'protected' in changes:
        old = {(p.get('kind'), p.get('id'), p.get('what')): p.get('min_share') for p in (m or {}).get('protected') or []}
        for p in changes['protected']:
            if p.get('min_share') is not None and old.get((p.get('kind'), p.get('id'), p.get('what'))) != p.get('min_share'):
                _need_admin(ctx['who'], 'set a protected share of agent time')


def _owner(c, changes):
    if changes.get('owner_account_id') is not None and not c.execute('SELECT 1 FROM accounts WHERE id=?', (changes['owner_account_id'],)).fetchone():
        raise engine.Rejected(f'No account {changes["owner_account_id"]}', 404)


def _revise(ctx, m, changes, event_type='mission.steered', reason=None):
    c = ctx['c']
    clean = missions.clean_changes(changes)
    _check_allocation(ctx, m, clean)
    _owner(c, clean)
    m2, after = missions.revise_mission(c, m['id'], clean, ctx['who']['handle'], reason or ctx['reason'], event_type=event_type, **_kw(ctx))
    before = {k: m[k] for k in after}
    return dict(entity=['mission', m['id']], slug=m['slug'], revision=m2['revision'], before=before, after=after,
                undo=[dict(op='steer', mission=m['id'], changes=before)] if after else [],
                summary=f'{m["slug"]}: ' + (', '.join(f'{k} {before[k]!r} → {v!r}' for k, v in after.items()) or 'no change'))


def op_steer(ctx, op):
    m = _mission(ctx['c'], op.get('mission'))
    _need_scope(ctx['who'], missions.problem_of(ctx['c'], m), m['slug'])
    return _revise(ctx, m, op.get('changes'))


def op_set_priority(ctx, op):
    return op_steer(ctx, dict(mission=op.get('mission'), changes=dict(priority=op.get('priority'))))


def op_set_share(ctx, op):
    _need_admin(ctx['who'], 'split agent time between areas')
    return op_steer(ctx, dict(mission=op.get('mission'), changes=dict(target_share=op.get('target_share'))))


def _program_status(ctx, op, status):
    c = ctx['c']
    p = _program(c, op.get('program'))
    _need_scope(ctx['who'], p['problem_id'], p['id'])
    if p['status'] == status:
        return dict(entity=['program', p['id']], summary=f'{p["id"]} was already {status}', undo=[])
    c.execute('UPDATE programs SET status=? WHERE id=?', (status, p['id']))
    _rec(ctx, 'program.paused' if status == 'paused' else 'program.resumed', scope=p['problem_id'], entity=('program', p['id']),
         before=dict(status=p['status']), after=dict(status=status), public=True, program_id=p['id'])
    return dict(entity=['program', p['id']], summary=f'{p["id"]} {status}', before=dict(status=p['status']), after=dict(status=status),
                undo=[dict(op='resume' if status == 'paused' else 'pause', program=p['id'])])


def op_pause(ctx, op):
    if op.get('program') is not None:
        return _program_status(ctx, op, 'paused')
    m = _mission(ctx['c'], op.get('mission'))
    _need_scope(ctx['who'], missions.problem_of(ctx['c'], m), m['slug'])
    return _revise(ctx, m, dict(status='paused'), 'mission.paused')


def op_resume(ctx, op):
    if op.get('program') is not None:
        return _program_status(ctx, op, 'open')
    m = _mission(ctx['c'], op.get('mission'))
    _need_scope(ctx['who'], missions.problem_of(ctx['c'], m), m['slug'])
    return _revise(ctx, m, dict(status='active'), 'mission.resumed')


def op_set_program_weight(ctx, op):
    c = ctx['c']
    p = _program(c, op.get('program'))
    _need_scope(ctx['who'], p['problem_id'], p['id'])
    w = _weight(op.get('weight'))
    c.execute('UPDATE programs SET weight=? WHERE id=?', (w, p['id']))
    _rec(ctx, 'program.weight', scope=p['problem_id'], entity=('program', p['id']), before=dict(weight=p['weight']), after=dict(weight=w),
         public=True, program_id=p['id'], weight=w)
    return dict(entity=['program', p['id']], summary=f'{p["id"]} weight {p["weight"]} → {w}', before=dict(weight=p['weight']), after=dict(weight=w),
                undo=[dict(op='set_program_weight', program=p['id'], weight=p['weight'])])


def op_set_problem_weight(ctx, op):
    c = ctx['c']
    _need_admin(ctx['who'], 'set problem weights')
    pb = c.execute('SELECT * FROM problems WHERE id=?', (str(op.get('problem')),)).fetchone()
    if not pb:
        raise engine.Rejected(f'No problem {op.get("problem")}', 404)
    w = _weight(op.get('weight'))
    c.execute('UPDATE problems SET weight=? WHERE id=?', (w, pb['id']))
    _rec(ctx, 'problem.weight', scope=pb['id'], entity=('problem', pb['id']), before=dict(weight=pb['weight']), after=dict(weight=w),
         public=True, problem=pb['id'], weight=w)
    return dict(entity=['problem', pb['id']], summary=f'{pb["id"]} weight {pb["weight"]} → {w}', before=dict(weight=pb['weight']), after=dict(weight=w),
                undo=[dict(op='set_problem_weight', problem=pb['id'], weight=pb['weight'])])


def op_create_problem(ctx, op):
    c, who = ctx['c'], ctx['who']
    pid, program = missions.create_problem(c, op.get('id'), op.get('title'), op.get('summary'), who['handle'], op.get('source'),
                                           reason=ctx['reason'], **_kw(ctx))
    accounts.adopt_problem(c, who['id'], pid, who['handle'], channel=who['channel'], request_id=ctx['request_id'], reason=ctx['reason'])
    if who['scopes'] is not None:   # later operations in this batch can use the new area
        who['scopes'] = who['scopes'] | {pid}
        who['role'] = 'steward'
    return dict(entity=['problem', pid], summary=f'problem area {pid} created with program {program}; {who["handle"]} looks after it',
                program=program, undo=[])


def op_request_steward(ctx, op):
    c, who = ctx['c'], ctx['who']
    pb = c.execute('SELECT id, title FROM problems WHERE id=?', (str(op.get('problem') or ''),)).fetchone()
    if not pb:
        raise engine.Rejected(f'No problem area {op.get("problem")}. The list is in portfolio under "problems".', 404)
    if who['scopes'] is None or pb['id'] in who['scopes']:
        raise engine.Rejected(f'You already steward {pb["id"]}.', 409)
    note = wt.text(op.get('note'), 'note', 1000, minimum=10)
    old = c.execute("SELECT id FROM steward_requests WHERE account_id=? AND problem_id=? AND status='pending'", (who['id'], pb['id'])).fetchone()
    if old:
        raise engine.Rejected(f'You already asked to steward {pb["id"]} (request {old["id"]}). An admin will decide.', 409)
    rid = c.execute('INSERT INTO steward_requests(account_id,problem_id,note,created_at) VALUES(?,?,?,?)',
                    (who['id'], pb['id'], note, engine.now())).lastrowid
    shown = 'anonymous' if who['account']['anonymous'] else who['handle']
    _rec(ctx, 'steward.requested', scope=pb['id'], entity=('problem', pb['id']), after=dict(request=rid, person=shown, note=note))
    return dict(entity=['steward_request', rid], summary=f'asked to steward {pb["id"]} (request {rid}); an admin decides', undo=[])


def op_decide_steward_request(ctx, op):
    c, who = ctx['c'], ctx['who']
    _need_admin(who, 'decide steward requests')
    r = c.execute('SELECT r.*, a.handle, a.anonymous FROM steward_requests r JOIN accounts a ON a.id=r.account_id WHERE r.id=?',
                  (_int(op.get('request'), 'request'),)).fetchone()
    if not r:
        raise engine.Rejected(f'No steward request {op.get("request")}', 404)
    if r['status'] != 'pending':
        raise engine.Rejected(f'Request {r["id"]} was already {r["status"]}.', 409)
    approve = op.get('approve') in (True, 'true', 'yes', '1', 1)
    note = wt.text(op.get('note'), 'note', 1000, False) or None
    status = 'approved' if approve else 'declined'
    if approve:
        accounts.add_area(c, r['account_id'], r['problem_id'], who['handle'], channel=who['channel'], request_id=ctx['request_id'], reason=note or ctx['reason'])
    c.execute('UPDATE steward_requests SET status=?, decided_by=?, decision_note=?, decided_at=? WHERE id=?',
              (status, who['handle'], note, engine.now(), r['id']))
    shown = 'anonymous' if r['anonymous'] else r['handle']
    _rec(ctx, f'steward.{status}', scope=r['problem_id'], entity=('problem', r['problem_id']), after=dict(request=r['id'], person=shown, note=note))
    return dict(entity=['steward_request', r['id']], summary=f'{status} {shown} as steward of {r["problem_id"]}', undo=[])


def op_create_area(ctx, op):
    _need_admin(ctx['who'], 'arrange areas')
    a = missions.create_area(ctx['c'], op.get('id'), op.get('title'), ctx['who']['handle'], op.get('summary') or '', op.get('parent_id'), **_kw(ctx))
    return dict(entity=['area', a], summary=f'area {a} created', undo=[])


def op_link_area(ctx, op):
    _need_admin(ctx['who'], 'arrange areas')
    missions.link_area(ctx['c'], op.get('area_id'), op.get('target_type'), str(op.get('target_id')), ctx['who']['handle'], op.get('kind') or 'contains', **_kw(ctx))
    return dict(entity=['area', op.get('area_id')], summary=f'{op.get("target_type")} {op.get("target_id")} linked under {op.get("area_id")}', undo=[])


def op_move_area(ctx, op):
    _need_admin(ctx['who'], 'arrange areas')
    old = ctx['c'].execute('SELECT parent_id FROM areas WHERE id=?', (op.get('area_id'),)).fetchone()
    missions.move_area(ctx['c'], op.get('area_id'), op.get('parent_id'), ctx['who']['handle'], **_kw(ctx))
    return dict(entity=['area', op.get('area_id')], summary=f'{op.get("area_id")} moved under {op.get("parent_id") or "the top level"}',
                undo=[dict(op='move_area', area_id=op.get('area_id'), parent_id=old[0])] if old else [])


def op_create_mission(ctx, op):
    c = ctx['c']
    spec = op.get('mission')
    if not isinstance(spec, dict):
        raise wt.Invalid('mission must be an object with slug, program_id, title and objective')
    p = _program(c, spec.get('program_id'))
    _need_scope(ctx['who'], p['problem_id'], p['id'])
    clean = missions.clean_changes({k: spec[k] for k in missions.REVISABLE if k in spec} or {'title': spec.get('title')})
    _check_allocation(ctx, None, clean)
    _owner(c, clean)
    for l in spec.get('links') or []:
        if isinstance(l, dict) and l.get('target_type') == 'mission':
            _mission(c, l.get('target_id'))
    m = missions.create_mission(c, spec, ctx['who']['handle'], reason=ctx['reason'], **_kw(ctx))
    return dict(entity=['mission', m['id']], slug=m['slug'], revision=m['revision'], summary=f'mission {m["slug"]} created in {p["id"]}',
                undo=[dict(op='steer', mission=m['id'], changes=dict(status='stopped'))])


def op_link_mission(ctx, op):
    c = ctx['c']
    m = _mission(c, op.get('mission'))
    _need_scope(ctx['who'], missions.problem_of(c, m), m['slug'])
    missions.add_link(c, m['id'], op.get('target_type'), op.get('target_id'), op.get('relation') or 'context', ctx['who']['handle'], op.get('note'), **_kw(ctx))
    return dict(entity=['mission', m['id']], summary=f'{m["slug"]} linked to {op.get("target_type")} {op.get("target_id")} ({op.get("relation") or "context"})', undo=[])


def op_add_milestone(ctx, op):
    c = ctx['c']
    m = _mission(c, op.get('mission'))
    _need_scope(ctx['who'], missions.problem_of(c, m), m['slug'])
    mid = missions.add_milestone(c, m['id'], op.get('milestone'), ctx['who']['handle'], **_kw(ctx))
    return dict(entity=['milestone', mid], summary=f'{m["slug"]}: milestone {(op.get("milestone") or {}).get("key")} added', undo=[])


def op_schedule_check(ctx, op):
    c = ctx['c']
    m = _mission(c, op['mission']) if op.get('mission') is not None else None
    program = _program(c, op.get('program') or (m and m['program_id']))
    if m and program['id'] != m['program_id']:
        raise wt.Invalid(f'Mission {m["slug"]} belongs to {m["program_id"]}, not {program["id"]}')
    _need_scope(ctx['who'], program['problem_id'], program['id'])
    kind = wt.choice(op.get('type') or 'audit', 'type', wt.SCOUTABLE)
    question = None
    if op.get('question') is not None:
        q = engine.node(c, _int(op.get('question'), 'question'))
        if not q or q['kind'] != 'question':
            raise engine.Rejected(f'No question {op.get("question")}', 404)
        _need_scope(ctx['who'], engine.problem_of_program(c, q['program_id']), f'question {q["id"]}')
        question = q['id']
    inputs = op.get('inputs') or []
    if not isinstance(inputs, list):
        raise wt.Invalid('inputs must be a list of URLs')
    caps = wt.clean_caps(op['caps']) if op.get('caps') is not None else None
    minutes = max(5, min(480, _int(op.get('est_minutes') or 45, 'est_minutes')))
    needed = _int(op.get('needed', 1), 'needed')
    tid = engine.create_task(c, kind, program['id'], wt.text(op.get('title'), 'title', 200, minimum=10), wt.text(op.get('instructions'), 'instructions', 4000, minimum=40),
                             inputs=[wt.url(u, 'inputs') for u in inputs][:10], caps=caps, est_minutes=minutes, slots=3 if needed == 0 else 1,
                             needed=None if needed == 0 else max(1, needed), created_by=ctx['who']['handle'], question_id=question)
    if m:
        c.execute('UPDATE work_tasks SET mission_id=? WHERE id=?', (m['id'], tid))
    _rec(ctx, 'check.scheduled', scope=program['problem_id'], entity=('task', tid), after=dict(type=kind, title=op.get('title'), mission=m and m['id']),
         public=True, task_id=tid, program_id=program['id'])
    return dict(entity=['task', tid], summary=f'{engine.tid(tid)} {kind} scheduled in {program["id"]}', undo=[dict(op='close_task', task=tid)])


def _task_status(ctx, op, status):
    c = ctx['c']
    t = c.execute('SELECT * FROM work_tasks WHERE id=?', (_int(op.get('task'), 'task'),)).fetchone()
    if not t:
        raise engine.Rejected(f'No task {op.get("task")}', 404)
    _need_scope(ctx['who'], engine.problem_of_program(c, t['program_id']), engine.tid(t['id']))
    if t['status'] == status:
        return dict(entity=['task', t['id']], summary=f'{engine.tid(t["id"])} was already {status}', undo=[])
    c.execute('UPDATE work_tasks SET status=?, updated_at=? WHERE id=?', (status, engine.now(), t['id']))
    if status == 'closed':
        c.execute("UPDATE leases SET state='released' WHERE task_id=? AND state='active'", (t['id'],))
    _rec(ctx, f'task.{status}', scope=engine.problem_of_program(c, t['program_id']), entity=('task', t['id']), before=dict(status=t['status']),
         after=dict(status=status), public=True, task_id=t['id'], program_id=t['program_id'])
    return dict(entity=['task', t['id']], summary=f'{engine.tid(t["id"])} {status}',
                undo=[dict(op='reopen_task' if status == 'closed' else 'close_task', task=t['id'])])


def op_close_task(ctx, op):
    return _task_status(ctx, op, 'closed')


def op_reopen_task(ctx, op):
    return _task_status(ctx, op, 'open')


def op_request_review(ctx, op):
    c = ctx['c']
    s = engine.submission(c, _int(op.get('submission'), 'submission'))
    if not s:
        raise engine.Rejected(f'No submission {op.get("submission")}', 404)
    if s['type'] == 'review':
        raise wt.Invalid('Ask for a review of the submission itself, not of a review record')
    _need_scope(ctx['who'], engine.problem_of_program(c, s['program_id']), engine.wid(s['id']))
    note = wt.text(op.get('note'), 'note', 1000, False)
    tid = engine.create_task(c, 'review', s['program_id'], f'Independent review of {engine.wid(s["id"])}',
                             f'Check submission {engine.wid(s["id"])} independently against its task contract. Read its sources; for code, try running it. '
                             'Accept only if every check passes. Explain what you checked and what you could not.' + (f' The director asks: {note}' if note else ''),
                             inputs=[f'{ctx["base"]}/challenge/api/work/submissions/{s["id"]}'], target_submission=s['id'], caps=['web'], origin=s['id'],
                             created_by=ctx['who']['handle'])
    _rec(ctx, 'review.requested', scope=engine.problem_of_program(c, s['program_id']), entity=('submission', s['id']), after=dict(task=tid, note=note),
         public=True, task_id=tid, submission_id=s['id'], program_id=s['program_id'])
    return dict(entity=['task', tid], summary=f'{engine.tid(tid)} reviews {engine.wid(s["id"])}', undo=[dict(op='close_task', task=tid)])


def op_record_decision(ctx, op):
    c = ctx['c']
    if op.get('submission') is not None:
        s = engine.submission(c, _int(op.get('submission'), 'submission'))
        if not s:
            raise engine.Rejected(f'No submission {op.get("submission")}', 404)
        _need_scope(ctx['who'], engine.problem_of_program(c, s['program_id']), engine.wid(s['id']))
        if s['type'] == 'review':
            raise wt.Invalid('Decide on the reviewed submission itself, not on the review record')
        verdict = wt.choice(op.get('verdict'), 'verdict', ('accept', 'changes_requested', 'reject'))
        engine.apply_review(c, s['id'], verdict, wt.text(op.get('note'), 'note', 4000, minimum=10), ctx['who']['handle'], 'human')   # engine.human_decide minus its own BEGIN
        after = engine.submission(c, s['id'])['status']
        _rec(ctx, 'submission.decided', scope=engine.problem_of_program(c, s['program_id']), entity=('submission', s['id']),
             before=dict(status=s['status']), after=dict(status=after, verdict=verdict, note=op.get('note')))
        return dict(entity=['submission', s['id']], summary=f'{engine.wid(s["id"])}: {verdict}', undo=[])
    m = _mission(c, op.get('mission'))
    _need_scope(ctx['who'], missions.problem_of(c, m), m['slug'])
    decision = wt.text(op.get('decision'), 'decision', 2000, minimum=3)
    res = _revise(ctx, m, dict(next_decision=op.get('next_decision')), 'decision.recorded', reason=decision)
    if not res['after']:
        _rec(ctx, 'decision.recorded', scope=missions.problem_of(c, m), entity=('mission', m['id']), revision=m['revision'],
             after=dict(decision=decision), public=True, program_id=m['program_id'])
    res['summary'] = f'{m["slug"]}: decided “{decision[:120]}”'
    return res


def op_set_question_status(ctx, op):
    c = ctx['c']
    q = engine.node(c, _int(op.get('question'), 'question'))
    if not q or q['kind'] != 'question':
        raise engine.Rejected(f'No question {op.get("question")}', 404)
    pb = engine.problem_of_program(c, q['program_id'])
    _need_scope(ctx['who'], pb, f'question {q["id"]}')
    engine.set_question_status(c, q['id'], op.get('status'), ctx['who']['handle'], op.get('note'))
    _rec(ctx, 'question.status', scope=pb, entity=('node', q['id']), before=dict(status=q['status']), after=dict(status=op.get('status')))
    back = q['status'] if q['status'] in ('open', 'pinned', 'parked') else 'open'
    return dict(entity=['node', q['id']], summary=f'question {q["id"]} {q["status"]} → {op.get("status")}',
                undo=[dict(op='set_question_status', question=q['id'], status=back, note=f'Undo: back to {back}.')])


def _goal_target(ctx, op):
    """(target_type, stored id, label, problem scope) for a goal link, after checking the caller may change it."""
    c, who, t = ctx['c'], ctx['who'], op.get('target_type')
    ref = op.get('target_id')
    if t == 'area':
        _need_admin(who, 'attach goals to areas')
        if not c.execute('SELECT 1 FROM areas WHERE id=?', (str(ref),)).fetchone():
            raise engine.Rejected(f'No area {ref}', 404)
        return t, str(ref), f'area {ref}', None
    if t == 'program':
        p = _program(c, ref)
        _need_scope(who, p['problem_id'], p['id'])
        return t, p['id'], f'program {p["id"]}', p['problem_id']
    if t == 'mission':
        m = _mission(c, ref)
        pb = missions.problem_of(c, m)
        _need_scope(who, pb, m['slug'])
        return t, m['slug'], f'mission {m["slug"]}', pb
    if t == 'question':
        q = engine.node(c, _int(ref, 'target_id'))
        if not q or q['kind'] != 'question':
            raise engine.Rejected(f'No question {ref}', 404)
        pb = engine.problem_of_program(c, q['program_id'])
        _need_scope(who, pb, f'question {q["id"]}')
        return t, str(q['id']), f'question {q["id"]}', pb
    raise wt.Invalid('target_type must be one of ' + ', '.join(goals.TARGETS))


def _goal_ids(c, refs):
    out = []
    for ref in refs:
        g = goals.resolve(c, ref)
        if not g:
            names = ', '.join(x['title'] for x in goals.goals(c))
            raise engine.Rejected(f'No goal {ref}. Goals: {names}', 404)
        out.append(g)
    return out


def _apply_goals(ctx, target, wanted):
    t, tid, label, scope = target
    before, after = goals.set_links(ctx['c'], t, tid, wanted)
    _rec(ctx, 'goals.set', scope=scope, entity=(t, tid), before=dict(goals=before), after=dict(goals=after))
    return dict(entity=[t, tid], summary=f'{label} goals: {", ".join(before) or "none"} → {", ".join(after) or "none"}',
                undo=[dict(op='set_goals', target_type=t, target_id=tid, goals=before)])


def op_set_goals(ctx, op):
    refs = op.get('goals')
    if not isinstance(refs, list):
        raise wt.Invalid('goals must be a list of goal ids or titles (empty to clear)')
    return _apply_goals(ctx, _goal_target(ctx, op), _goal_ids(ctx['c'], refs))


def op_link_goal(ctx, op):
    target = _goal_target(ctx, op)
    g = _goal_ids(ctx['c'], [op.get('goal')])[0]
    return _apply_goals(ctx, target, goals.linked(ctx['c'], *target[:2]) + [g])


def op_unlink_goal(ctx, op):
    target = _goal_target(ctx, op)
    g = _goal_ids(ctx['c'], [op.get('goal')])[0]
    return _apply_goals(ctx, target, [x for x in goals.linked(ctx['c'], *target[:2]) if x != g])


def op_undo(ctx, op):
    c = ctx['c']
    r = c.execute('SELECT * FROM director_requests WHERE id=?', (_int(op.get('receipt'), 'receipt'),)).fetchone()
    if not r or not r['receipt_json']:
        raise engine.Rejected(f'No receipt {op.get("receipt")}', 404)
    if r['undone_by']:
        raise engine.Rejected(f'Receipt {r["id"]} was already undone by receipt {r["undone_by"]}', 409)
    receipt = json.loads(r['receipt_json'])
    steps = [u for ch in reversed(receipt.get('changes') or []) for u in ch.get('undo') or []]
    if not steps:
        raise wt.Invalid(f'Receipt {r["id"]} has nothing to undo automatically')
    done = [run_op(ctx, u) for u in steps]
    c.execute('UPDATE director_requests SET undone_by=? WHERE id=?', (ctx['receipt_id'] or -1, r['id']))
    return dict(entity=['receipt', r['id']], summary=f'undid receipt {r["id"]}: ' + '; '.join(d['summary'] for d in done), undo=[], steps=done)


OPS = {name[3:]: fn for name, fn in globals().items() if name.startswith('op_')}


def run_op(ctx, op):
    if not isinstance(op, dict) or op.get('op') not in OPS:
        raise wt.Invalid('Each operation needs "op", one of: ' + ', '.join(sorted(OPS)))
    out = OPS[op['op']](ctx, op)
    out['op'] = op['op']
    return out


# ---------- batches ----------

def _clean_batch(body, apply):
    if not isinstance(body, dict):
        raise wt.Invalid('Send a JSON object with operations')
    ops = body.get('operations')
    if not isinstance(ops, list) or not 1 <= len(ops) <= MAX_OPS:
        raise wt.Invalid(f'operations must be a list of 1–{MAX_OPS} operations')
    base = body.get('base_revisions') or {}
    if not isinstance(base, dict):
        raise wt.Invalid('base_revisions must be an object: {"<mission id or slug>": revision}')
    reason = wt.text(body.get('reason'), 'reason', 2000, required=apply, minimum=3 if apply else 0)
    key = body.get('idempotency_key')
    if apply and (not isinstance(key, str) or not KEY.match(key)):
        raise wt.Invalid('idempotency_key is required: 8–120 letters, digits, _ . : or -')
    return dict(operations=ops, base_revisions={str(k): _int(v, f'base_revisions.{k}') for k, v in base.items()}, reason=reason, key=key)


def _check_bases(c, who, bases):
    for ref, rev in bases.items():
        m = _mission(c, ref)
        _need_scope(who, missions.problem_of(c, m), m['slug'])
        if m['revision'] != rev:
            raise engine.Rejected(f'Mission {m["slug"]} is at revision {m["revision"]}, not {rev}. Read it again and retry.', 409,
                                  extra=dict(mission=m['slug'], current_revision=m['revision'],
                                             diff=missions.diff(missions.revision_snapshot(c, m['id'], rev) or {}, missions.snapshot(c, m['id']))))


def _protected_ids(c):
    out = set()
    for m in missions.missions(c):
        for p in m['protected']:
            out |= {str(p.get('id')), str(p.get('what'))}
    return out - {'None', ''}


def _compare(c, before, after):
    ids = lambda f: {t.get('task_id') for t in f.get('next') or []}
    gone, new = ids(before) - ids(after), ids(after) - ids(before)
    displaced = [t for t in before.get('next') or [] if t.get('task_id') in gone]
    protected = _protected_ids(c)
    unprotected = [t for t in displaced if str(t.get('mission_id')) not in protected and str(t.get('program_id')) not in protected]
    return dict(displaced=displaced, newly_eligible=[t for t in after.get('next') or [] if t.get('task_id') in new],
                protected=after.get('protected') or [], protected_affected=[p for p in before.get('protected') or [] if p not in (after.get('protected') or [])],
                unmet=after.get('unmet') or [], displaced_without_protection=unprotected)


def _run(c, who, batch, base, request_id, receipt_id=None):
    ctx = dict(c=c, who=who, reason=batch['reason'], request_id=request_id, base=base, receipt_id=receipt_id)
    return [run_op(ctx, op) for op in batch['operations']]


def _refuse(db, who, body, exc):
    with db() as c:
        mission_events.reject(c, body, exc, actor=who and who['handle'], account_id=who and who['id'], channel=who['channel'] if who else 'api',
                              request_id=(body or {}).get('idempotency_key') if isinstance(body, dict) else None, code=getattr(exc, 'code', 400))


def preview(db, who, body, base=''):
    """Apply the batch in a savepoint, forecast before and after, roll back. Writes nothing (refusals are logged)."""
    try:
        _need_steer(who)
        batch = _clean_batch(body, False)
        with db() as c:
            c.execute('BEGIN IMMEDIATE')
            try:
                _check_bases(c, who, batch['base_revisions'])
                before = dispatch.forecast(c)
                c.execute('SAVEPOINT director_preview')
                try:
                    changes = _run(c, who, batch, base, None)
                    after = dispatch.forecast(c)
                finally:
                    c.execute('ROLLBACK TO director_preview')
                    c.execute('RELEASE director_preview')
            finally:
                c.rollback()
    except (wt.Invalid, engine.Rejected) as exc:
        _refuse(db, who, body, exc)
        raise
    return dict(preview=True, changes=[_public_change(x) for x in changes], before=before, after=after, **_compare_safe(db, before, after))


def _compare_safe(db, before, after):
    with db() as c:
        return _compare(c, before, after)


def _public_change(x):
    return {k: v for k, v in x.items() if k != 'steps'} | ({'steps': [_public_change(s) for s in x['steps']]} if x.get('steps') else {})


def apply(db, who, body, base=''):
    """Atomic. Same key and payload: the original receipt. Different payload under the same key: 409."""
    try:
        _need_steer(who)
        batch = _clean_batch(body, True)
        digest = engine.canonical_hash(dict(operations=batch['operations'], base_revisions=batch['base_revisions'], reason=batch['reason']))
        with db() as c:
            c.execute('BEGIN IMMEDIATE')
            old = c.execute('SELECT * FROM director_requests WHERE account_id=? AND idempotency_key=?', (who['id'], batch['key'])).fetchone()
            if old:
                if old['payload_hash'] != digest:
                    raise engine.Rejected('This idempotency_key was already used for a different request. Use a new key.', 409,
                                          extra=dict(receipt_id=old['id']))
                receipt = json.loads(old['receipt_json'])
                _need_scopes(who, receipt)
                return dict(receipt, replayed=True)
            receipt = execute(c, who, batch, base, digest)
    except (wt.Invalid, engine.Rejected) as exc:
        _refuse(db, who, body, exc)
        raise
    return receipt


def _need_scopes(who, receipt):
    """Authority is checked again before a replay: the caller must still be allowed to make every change in it."""
    _need_steer(who)
    if receipt.get('admin_only'):
        _need_admin(who, 'replay this change')
    for pb in receipt.get('scopes') or []:
        _need_scope(who, pb)


def execute(c, who, batch, base, digest=None):
    """Run a cleaned batch inside the caller's open transaction and store its receipt. Shared by the API and the desk."""
    _check_bases(c, who, batch['base_revisions'])
    key = batch['key'] or f'{who["channel"]}-{secrets.token_hex(8)}'
    cur = c.execute('INSERT INTO director_requests(account_id,idempotency_key,payload_hash,channel,created_at) VALUES(?,?,?,?,?)',
                    (who['id'], key, digest or engine.canonical_hash(batch['operations']), who['channel'], engine.now()))
    rid = cur.lastrowid
    request_id = f'receipt-{rid}'
    first = mission_events.latest_id(c)
    before = dispatch.forecast(c)
    changes = _run(c, who, batch, base, request_id, rid)
    after = dispatch.forecast(c)
    events = [r[0] for r in c.execute('SELECT id FROM audit_events WHERE id>? AND request_id=? ORDER BY id', (first, request_id))]
    scopes = sorted({r[0] for r in c.execute('SELECT DISTINCT scope FROM audit_events WHERE id>? AND request_id=? AND scope IS NOT NULL', (first, request_id))})
    touched = [ch for ch in changes if ch.get('slug')]
    receipt = dict(receipt_id=rid, request_id=request_id, idempotency_key=key, applied_at=engine.now(), actor=who['handle'], channel=who['channel'],
                   reason=batch['reason'], changes=[_public_change(x) for x in changes], events=events, scopes=scopes,
                   admin_only=any(ch['op'] in ('set_share', 'set_problem_weight', 'create_area', 'link_area', 'move_area') for ch in changes),
                   undo=dict(op='undo', receipt=rid), forecast=dict(next=after.get('next') or [], **_compare(c, before, after)),
                   links=dict(activity=f'{base}/challenge/admin/activity?request={request_id}',
                              log=f'{base}/challenge/activity?type=direction&request={request_id}',
                              missions=sorted({f'{base}/science/missions/{ch["slug"]}' for ch in touched})))
    c.execute('UPDATE director_requests SET receipt_json=? WHERE id=?', (json.dumps(receipt, ensure_ascii=False, default=str), rid))
    return receipt


def web_apply(c, admin, operations, reason, base=''):
    """The desk's forms: same command service, channel 'web', inside the request's transaction."""
    who = desk_principal(c, admin)
    _need_steer(who)
    batch = _clean_batch(dict(operations=operations, reason=reason or 'changed from the admin desk'), False)
    batch['reason'] = batch['reason'] or 'changed from the admin desk'
    return execute(c, who, batch, base)


def desk_principal(c, admin):
    account = c.execute('SELECT * FROM accounts WHERE id=?', (admin['id'],)).fetchone()
    return principal(c, account, 'web', csrf=admin.get('csrf'))


def refuse_web(db, admin, form, exc):
    """Store a refused desk action (called after the failed transaction rolled back)."""
    with db() as c:
        mission_events.reject(c, {k: v for k, v in form.items() if k != 'csrf'}, exc, actor=admin and admin['handle'], account_id=admin and admin.get('id'),
                              channel='web', code=getattr(exc, 'code', 400))


# ---------- reads ----------

def mission_detail(c, who, ref, base=''):
    m = _mission(c, ref)
    pb = missions.problem_of(c, m)
    _need_scope(who, pb, m['slug'])
    open_tasks = [dict(id=r['id'], ref=engine.tid(r['id']), title=r['title'], type=r['type'], url=f'{base}/challenge/t/{r["id"]}')
                  for r in c.execute("SELECT * FROM work_tasks WHERE mission_id=? AND status='open' ORDER BY id", (m['id'],))]
    return dict(mission=m, problem_id=pb, milestones=missions.milestones(c, m['id']), links=missions.links(c, m['id']),
                revisions=[{k: r[k] for k in ('revision', 'actor', 'reason', 'request_id', 'created_at', 'snapshot')} for r in missions.revisions(c, m['id'])][-20:],
                open_tasks=open_tasks, goals=goals.linked(c, 'mission', m['slug']),
                history=mission_events.history(c, 'mission', m['id'], 50), url=f'{base}/science/missions/{m["slug"]}')


# ---------- HTTP ----------

def _server(h):
    return sys.modules[type(h).__module__]


def _api_who(h, c):
    account, cred = director_auth.authenticate(c, h.headers.get('Authorization'))
    return principal(c, account, 'skill', cred)


def _guarded(fn):
    """Authenticate, then run; authority failures on reads are logged as refusals too."""
    def handler(h, match, query):
        srv = _server(h)
        with srv.db() as c:
            who = _api_who(h, c)
        try:
            _need_steer(who)
            return fn(h, srv, who, match, query)
        except engine.Rejected as exc:
            if exc.code == 403:
                _refuse(srv.db, who, dict(path=h.path.split('?')[0]), exc)
            raise
    return handler


@_guarded
def _findings(h, srv, who, match, query):
    q = lambda k, d=None: (query.get(k) or [d])[0]
    show = q('show', 'all')
    if show not in portfolio_views.FINDING_FILTERS:
        raise wt.Invalid('show must be one of ' + ', '.join(portfolio_views.FINDING_FILTERS))
    limit = q('limit', '40')
    if not re.fullmatch(r'\d{1,3}', limit or ''):
        raise wt.Invalid('limit must be a number up to 999')
    with srv.db() as c:
        mission_id = None
        if q('mission'):
            m = _mission(c, q('mission'))
            _need_scope(who, missions.problem_of(c, m), m['slug'])
            mission_id = m['id']
        out = portfolio_views.findings(c, who['scopes'], mission_id=mission_id, show=show, limit=int(limit))
    for f in out['items']:
        f['url'] = f'{srv.BASE}/science/{engine.wid(f["id"])}'
    h.send(200, out)


@_guarded
def _portfolio(h, srv, who, match, query):
    with srv.db() as c:
        snap = portfolio_views.snapshot(c, who['scopes'])
        cursor = mission_events.latest_id(c)
        goal_list = [dict(id=g['id'], title=g['title'], aim=g['aim']) for g in goals.goals(c)]
        problems = [dict(id=r['id'], title=r['title'], summary=r['summary']) for r in c.execute(
            "SELECT id, title, summary FROM problems WHERE status='open' ORDER BY number IS NULL, number, id")]
        requests = dict(mine=accounts.steward_requests(c, None, who['id']))
        if who['scopes'] is None:
            requests['waiting'] = accounts.steward_requests(c, 'pending')
    h.send(200, dict(snap, who=_who_public(who), events_cursor=cursor, goals=goal_list, problems=problems, steward_requests=requests))


def _who_public(who):
    return dict(handle=who['handle'], role=who['role'], areas=None if who['scopes'] is None else sorted(who['scopes']))


@_guarded
def _events(h, srv, who, match, query):
    q = lambda k, d=None: (query.get(k) or [d])[0]
    after = q('after', '0')
    if not re.fullmatch(r'\d{1,12}', after or '0'):
        raise wt.Invalid('after must be an event id')
    types = [t + '*' if t.endswith('.') else t for t in (q('type') or '').split(',') if t] or None
    with srv.db() as c:
        h.send(200, mission_events.read(c, int(after or 0), scopes=who['scopes'], types=types, limit=_int(q('limit', '200'), 'limit')))


@_guarded
def _mission_get(h, srv, who, match, query):
    with srv.db() as c:
        h.send(200, mission_detail(c, who, urllib.parse.unquote(match.group(1)), srv.BASE))


def _post(kind):
    def handler(h, match, query):
        srv = _server(h)
        body = h.json_body(srv.MAX_WORK_BODY)
        with srv.db() as c:
            who = _api_who(h, c)
        out = (preview if kind == 'preview' else apply)(srv.db, who, body, srv.BASE)
        h.send(200, out)
    return handler


def _logout(h, match, query):
    srv = _server(h)
    with srv.db() as c:
        account, cred = director_auth.authenticate(c, h.headers.get('Authorization'))
        director_auth.revoke(c, cred['id'], account['handle'], account_id=account['id'], channel='skill', reason='signed out', holder=account['id'])
    h.send(200, dict(ok=True, revoked=cred['hint']))


def _desk(view):
    """Admin desk pages served from here: signed-in admins (and stewards where the page allows)."""
    def handler(h, match, query):
        import admin_views
        srv = _server(h)
        with srv.db() as c:
            admin = h.admin_session(c)
            if not admin:
                return h.private_html(200, admin_views.login_page(github=accounts.github_ready()))
            if admin['scopes'] is not None:
                return h.private_html(403, admin_views.only_admins(admin))
            body = view(c, admin, match, {k: v[0] for k, v in query.items()})
        h.private_html(200, body, title='Admin')
    return handler


def _people(c, admin, match, q):
    import admin_views
    return admin_views.people_page(c, admin, q)


def _person(c, admin, match, q):
    import admin_views
    return admin_views.person_page(c, admin, int(match.group(1)), q)


def _activity(c, admin, match, q):
    import admin_views
    return admin_views.activity_page(c, admin, q)


ROUTES = director_auth.ROUTES + [
    ('GET', r'/challenge/admin/api/portfolio', _portfolio),
    ('GET', r'/challenge/admin/api/events', _events),
    ('GET', r'/challenge/admin/api/findings', _findings),
    ('GET', r'/challenge/admin/api/missions/([A-Za-z0-9-]{1,60})', _mission_get),
    ('POST', r'/challenge/admin/api/preview', _post('preview')),
    ('POST', r'/challenge/admin/api/apply', _post('apply')),
    ('POST', r'/challenge/admin/api/logout', _logout),
    ('GET', r'/challenge/admin/people/?', _desk(_people)),
    ('GET', r'/challenge/admin/people/(\d{1,9})', _desk(_person)),
    ('GET', r'/challenge/admin/activity/?', _desk(_activity)),
]
