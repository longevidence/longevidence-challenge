"""Dispatch: who gets which task. Standard library only.

Eligibility first: capabilities, hardware (task needs_json against the machine), account independence, self-evaluation
rules, the flood limit, paused missions and programs, and the donor's own choice (a chosen mission, program, area or
problem only ever gets work from there). Then ranking, for auto-routed claims:

  1. protected commitments that are below their share of auto-routed agent-hours
  2. missions below their target share, largest shortfall first
  3. everything else, by score = existing rules (type weight, program weight, age, spread, pending, questions, oracle tier)
     x mission priority weight x model fit (housekeeping to smaller models, research to stronger ones)
  4. missions already above their target, so they only get time nobody else can use

Chosen claims skip 1, 2 and 4: that time belongs to the donor's choice and never counts against shares.
Shares are agent-hours from attempt_intervals over a rolling window (24 h by default).
"""
import copy
import datetime
import json
import re
import secrets
import sys
import time
from collections import defaultdict

import engine
import handoffs
import scientific_memory
import mission_events
import missions
import model_policy
import work_types as wt

WINDOW_HOURS = 24
SWEEP_SECONDS = 60
CONTINUE_BONUS = 2.0     # an abandoned branch with a checkpoint saves repeating work
FIT = 1.5                # housekeeping to small models, research to strong ones
CHOICE_KINDS = ('auto', 'mission', 'program', 'area', 'problem')
SMALL_MARKERS = ('haiku', 'mini', 'nano', 'flash', 'lite', 'small', '-8b', '-7b', '-3b', '-1b')
STRONG_PREFIXES = ('claude-opus', 'claude-fable', 'claude-sonnet', 'gpt-5', 'o3', 'o4', 'gemini-3', 'gemini-2.5-pro', 'grok-4',
                   'deepseek-r', 'deepseek-v3', 'kimi-k2', 'qwen3-max')
ANY = 'any'              # hardware sentinel for previews: every machine
AUTO_LABEL = 'Follow Longevidence priorities'
_last_sweep = 0.0


# ---------- inputs ----------

def model_strength(model):
    """+1 for a known strong model, -1 for a known small one, 0 when unknown (neutral)."""
    s = (model or '').strip().lower().rsplit('/', 1)[-1]
    if not s:
        return 0
    if any(m in s for m in SMALL_MARKERS):
        return -1
    return 1 if any(s.startswith(p) for p in STRONG_PREFIXES) else 0


def fit(model, difficulty):
    k = model_strength(model)
    if not k:
        return 1.0
    return FIT if (k > 0) == (difficulty != 'housekeeping') else 1 / FIT


def clean_hardware(raw):
    """What a machine reports; None when it reported nothing (then only tasks without hardware needs match)."""
    if not isinstance(raw, dict):
        return None

    def num(v):
        return float(v) if isinstance(v, (int, float)) and not isinstance(v, bool) and 0 <= v < 1e6 else None
    gpus = [g for g in (raw.get('gpus') or []) if isinstance(g, dict)][:16] if isinstance(raw.get('gpus'), list) else []
    return dict(cpu_cores=num(raw.get('cpu_cores')), ram_gb=num(raw.get('ram_gb')), disk_gb=num(raw.get('disk_free_gb', raw.get('disk_gb'))),
                gpu_memory_gb=max([num(g.get('memory_gb')) or 0 for g in gpus], default=0.0),
                gpus=[str(g.get('model') or 'gpu')[:80] for g in gpus], os=str(raw.get('os') or '')[:20], arch=str(raw.get('arch') or '')[:20])


def fits(needs, hw):
    """Can this machine run a task with these needs? Unknown hardware only runs tasks that need nothing."""
    if not needs or hw == ANY:
        return True
    if not hw:
        return False
    for k in wt.NEEDS:
        if needs.get(k) and (hw.get(k) or 0) < needs[k]:
            return False
    g = needs.get('gpu')
    if g and not hw.get('gpus'):
        return False
    if isinstance(g, str) and not any(g.lower() in m.lower() for m in hw['gpus']):
        return False
    return True


def clean_choice(raw):
    if raw in (None, '', {}):
        return {'kind': 'auto'}
    if not isinstance(raw, dict):
        raise wt.Invalid('choice must be {"kind": "auto"} or {"kind": "mission"|"program"|"area"|"problem", "id": "..."}')
    kind = wt.choice(raw.get('kind') or 'auto', 'choice.kind', CHOICE_KINDS)
    if kind == 'auto':
        return {'kind': 'auto'}
    return {'kind': kind, 'id': wt.text(None if raw.get('id') is None else str(raw['id']), 'choice.id', 80)}


def resolve(c, choice):
    """The scope a donor chose: {kind, id, title, mission_id | programs}. None for automatic routing."""
    kind = choice.get('kind', 'auto')
    if kind == 'auto':
        return None
    ref = choice['id']
    if kind == 'mission':
        m = missions.mission(c, ref)
        if not m:
            raise engine.Rejected(f'No mission {ref}', 404)
        return dict(kind=kind, id=m['slug'], title=m['title'], mission_id=m['id'], programs=None)
    if kind == 'program':
        r = c.execute('SELECT id, title FROM programs WHERE id=?', (ref,)).fetchone()
        if not r:
            raise engine.Rejected(f'No program {ref}', 404)
        return dict(kind=kind, id=r['id'], title=r['title'], mission_id=None, programs={r['id']})
    if kind == 'problem':
        r = c.execute('SELECT id, title FROM problems WHERE id=?', (ref,)).fetchone()
        if not r:
            raise engine.Rejected(f'No problem {ref}', 404)
        return dict(kind=kind, id=r['id'], title=r['title'], mission_id=None,
                    programs={x[0] for x in c.execute('SELECT id FROM programs WHERE problem_id=?', (ref,))})
    r = c.execute('SELECT id, title FROM areas WHERE id=?', (ref,)).fetchone()
    if not r:
        raise engine.Rejected(f'No area {ref}', 404)
    return dict(kind=kind, id=r['id'], title=r['title'], mission_id=None, programs=missions.area_programs(c, ref))


# ---------- agent-hours ----------

def _ts(s):
    d = datetime.datetime.fromisoformat(s)
    return d if d.tzinfo else d.replace(tzinfo=datetime.timezone.utc)


def _charged(rows, since):
    """Hours per interval, clipped to the window. Overlapping intervals of one worker (same account and hardware)
    share the overlap instead of each charging it in full."""
    groups = defaultdict(list)
    for r in rows:
        end = _ts(r['ended_at'])
        start = max(end - datetime.timedelta(seconds=max(0.0, r['seconds'] or 0)), since)
        if end > start:
            key = (r['account_id'], r['hardware_json']) if r['account_id'] is not None else ('attempt', r['attempt_id'])
            groups[key].append((start, end, r['id']))
    hours = {}
    for spans in groups.values():
        cuts = sorted({t for s, e, _ in spans for t in (s, e)})
        starts, ends = defaultdict(list), defaultdict(list)
        for s, e, i in spans:
            starts[s].append(i)
            ends[e].append(i)
        live = set()   # walk along the cuts, so the cost does not grow with the square of the history
        for a, b in zip(cuts, cuts[1:]):
            live.difference_update(ends[a])
            live.update(starts[a])
            for i in live:
                hours[i] = hours.get(i, 0.0) + (b - a).total_seconds() / 3600 / len(live)
    return hours


def shares(c, window_hours=WINDOW_HOURS):
    """Agent-hours in the window: {"window_hours", "total_auto", "total_chosen", "legacy_unknown",
    "missions": {mission_id: {"auto": h, "chosen": h, "target": share|None, "actual": share_of_auto}},
    "programs": {program_id: {"auto": h, "chosen": h}}, "questions": {question_id: {"auto": h, "chosen": h}}}.
    legacy_unknown estimates claims from clients that report no attempts (task estimate per ticket)."""
    since = datetime.datetime.now(datetime.timezone.utc) - datetime.timedelta(hours=window_hours)
    rows = c.execute('''SELECT i.*, t.question_id, a.hardware_json FROM attempt_intervals i LEFT JOIN work_tasks t ON t.id=i.task_id
                        LEFT JOIN attempts a ON a.id=i.attempt_id WHERE i.ended_at>?''', (since.isoformat(),)).fetchall()
    hours = _charged(rows, since)
    out = dict(window_hours=window_hours, total_auto=0.0, total_chosen=0.0, legacy_unknown=0.0, missions={}, programs={}, questions={})
    for m in c.execute('SELECT id, target_share FROM missions'):
        out['missions'][m['id']] = dict(auto=0.0, chosen=0.0, target=m['target_share'], actual=0.0)
    for r in rows:
        h = hours.get(r['id'], 0.0)
        side = 'chosen' if r['chosen'] else 'auto'
        out['total_' + side] += h
        if r['mission_id'] is not None:
            out['missions'].setdefault(r['mission_id'], dict(auto=0.0, chosen=0.0, target=None, actual=0.0))[side] += h
        if r['program_id']:
            out['programs'].setdefault(r['program_id'], dict(auto=0.0, chosen=0.0))[side] += h
        if r['question_id']:
            out['questions'].setdefault(r['question_id'], dict(auto=0.0, chosen=0.0))[side] += h
    out['legacy_unknown'] = (c.execute('''SELECT COALESCE(SUM(t.est_minutes),0) FROM leases l JOIN work_tasks t ON t.id=l.task_id
                                          WHERE l.created_at>? AND NOT EXISTS (SELECT 1 FROM attempts a WHERE a.lease_hash=l.token_hash)''',
                                       (since.isoformat(),)).fetchone()[0] or 0) / 60
    for m in out['missions'].values():
        m['actual'] = m['auto'] / out['total_auto'] if out['total_auto'] else 0.0
    for d in (out, *out['missions'].values(), *out['programs'].values(), *out['questions'].values()):
        for k in ('auto', 'chosen', 'actual', 'total_auto', 'total_chosen', 'legacy_unknown'):
            if k in d:
                d[k] = round(d[k], 4)
    return out


def _loads(c, window_hours):
    """Auto-routed hours the ranking works from: charged intervals plus attempts that started but have not reported yet
    (counted at the task's estimate), so donors arriving together do not all land on the same shortfall."""
    s = shares(c, window_hours)
    load = dict(total=s['total_auto'], missions={k: v['auto'] for k, v in s['missions'].items()},
                programs={k: v['auto'] for k, v in s['programs'].items()}, questions={k: v['auto'] for k, v in s['questions'].items()})
    since = engine.ago(hours=window_hours)
    for r in c.execute('''SELECT a.mission_id, a.program_id, t.question_id, t.est_minutes FROM attempts a JOIN work_tasks t ON t.id=a.task_id
                          WHERE a.chosen=0 AND a.state='active' AND a.started_at>? AND NOT EXISTS (SELECT 1 FROM attempt_intervals i WHERE i.attempt_id=a.id)''',
                       (since,)):
        _charge(load, r['mission_id'], r['program_id'], r['question_id'], (r['est_minutes'] or 30) / 60)
    return s, load


def _charge(load, mission_id, program_id, question_id, hours):
    load['total'] += hours
    for k, v in (('missions', mission_id), ('programs', program_id), ('questions', question_id)):
        if v is not None:
            load[k][v] = load[k].get(v, 0.0) + hours


def _share_of(load, kind, ref):
    if not load['total']:
        return 0.0
    if kind == 'program':
        h = load['programs'].get(ref, 0.0)
    elif kind == 'mission':
        h = load['missions'].get(ref, 0.0)
    else:
        h = load['questions'].get(ref, 0.0)
    return h / load['total']


# ---------- context and ranking ----------

def context(c, window_hours=WINDOW_HOURS, readonly=False):
    """Everything ranking reads, loaded once per claim or preview. readonly skips the handoff sweep that open_offers runs."""
    x = dict(window_hours=window_hours)
    x['weights'] = engine.program_weights(c)
    x['focus'] = dict(c.execute('SELECT sub,weight FROM atlas_focus'))
    x['origins'] = dict(c.execute("SELECT id,origin_submission FROM nodes WHERE kind='hypothesis'"))
    x['backlog'] = dict(c.execute("SELECT program_id,count(*) FROM work_submissions WHERE type='hypothesize' AND status='unreviewed' GROUP BY program_id"))
    x['proposed'] = {r['program_id']: r['n'] for r in c.execute("SELECT program_id, COUNT(*) n FROM nodes WHERE kind='hypothesis' AND status='proposed' AND question_id IS NULL GROUP BY program_id")}
    x['q_proposed'] = {r['question_id']: r['n'] for r in c.execute("SELECT question_id, COUNT(*) n FROM nodes WHERE kind='hypothesis' AND status='proposed' AND question_id IS NOT NULL GROUP BY question_id")}
    x['q_touched'] = {r[0] for r in c.execute("SELECT DISTINCT question_id FROM nodes WHERE kind='hypothesis' AND question_id IS NOT NULL")}
    q_rows = c.execute("SELECT id, status, body_json FROM nodes WHERE kind='question'").fetchall()
    x['q_status'] = {r['id']: r['status'] for r in q_rows}
    x['q_oracle'] = {r['id']: json.loads(r['body_json']).get('oracle_tier') for r in q_rows}
    x['h_oracle'] = {}
    for r in c.execute("SELECT id, body_json FROM nodes WHERE kind='hypothesis'"):
        prereg = json.loads(r['body_json']).get('preregistration') or {}
        if prereg.get('oracle_tier'):
            x['h_oracle'][r['id']] = prereg['oracle_tier']
    x['test_parent'] = {r['id']: r['parent_node'] for r in c.execute("SELECT id, parent_node FROM nodes WHERE kind='test'")}
    x['problem_of'] = {r['id']: r['problem_id'] for r in c.execute('SELECT id, problem_id FROM programs')}
    x['program_status'] = {r['id']: r['status'] for r in c.execute('SELECT pr.id, CASE WHEN pb.status!=\'open\' THEN pb.status ELSE pr.status END status FROM programs pr JOIN problems pb ON pb.id=pr.problem_id')}
    x['pending_reviews'] = {r[0] for r in c.execute('SELECT DISTINCT target_id FROM review_opinions WHERE resolution_id IS NULL')}
    x['grants'] = {}
    for r in c.execute("SELECT * FROM routing_grants WHERE julianday(created_at)<=julianday('now') ORDER BY created_at,id"):
        x['grants'][(r['account_id'], r['model'], r['target_type'])] = bool(r['granted'])
    x['target_types'] = dict(c.execute('SELECT id,type FROM work_submissions'))
    x['tasks'] = [dict(r) for r in c.execute("SELECT * FROM work_tasks WHERE status='open' ORDER BY id")]
    x['out'] = {r['task_id']: r['n'] for r in c.execute("SELECT task_id, COUNT(*) n FROM leases WHERE state='active' AND created_at>? GROUP BY task_id",
                                                        (engine.ago(hours=engine.SPREAD_HOURS),))}
    x['pending'] = {r['task_id']: r['n'] for r in c.execute("SELECT task_id, COUNT(*) n FROM work_submissions WHERE status='unreviewed' GROUP BY task_id")}
    x['missions'] = {m['id']: m for m in missions.missions(c)}
    x['task_link'], x['q_link'] = {}, {}
    for r in c.execute("SELECT mission_id, target_type, target_id FROM mission_links WHERE relation!='ancestry' ORDER BY mission_id"):
        if r['target_type'] == 'task' and r['target_id'].isdigit():
            x['task_link'].setdefault(int(r['target_id']), r['mission_id'])
        elif r['target_type'] == 'question' and r['target_id'].isdigit():
            x['q_link'].setdefault(int(r['target_id']), r['mission_id'])
    x['offers'] = {}
    offers = c.execute("""SELECT o.id, o.task_id, o.checkpoint_id, o.from_attempt_id, t.mission_id, t.title, o.created_at FROM offers o
                          JOIN work_tasks t ON t.id=o.task_id WHERE o.state='open' AND t.status='open' ORDER BY o.id""").fetchall() if readonly else handoffs.open_offers(c)
    for o in offers:
        x['offers'].setdefault(o['task_id'], o)
    x['shares'], x['load'] = _loads(c, window_hours)
    x['busy'] = {r[0] for r in c.execute("SELECT task_id FROM attempts WHERE state='active' AND last_contact_at>=?",
                                        (handoffs.ago(minutes=6),))}
    x['suggestions'] = {r[0]:r[1] for r in c.execute('''SELECT mission,r.priority FROM mission_records r JOIN missions m
        ON m.id=r.mission AND m.revision=r.revision WHERE r.priority IS NOT NULL ORDER BY checkpoint''')}
    x['protected'] = []
    for m in x['missions'].values():
        if m['status'] != 'active':
            continue
        for p in m['protected']:
            kind, ref = p.get('kind') or 'program', p.get('id')
            if kind not in ('program', 'mission', 'question') or ref is None:
                continue
            if kind == 'mission':
                pm = missions.mission(c, ref)
                ref = pm['id'] if pm else None
            elif kind == 'question':
                ref = int(ref) if str(ref).isdigit() else None
            if ref is not None:
                x['protected'].append(dict(what=p['what'], kind=kind, id=ref, min_share=p.get('min_share'), mission_id=m['id']))
    return x


def effective_mission(x, t):
    """A task belongs to a mission directly, through a task link, or through a linked question."""
    return t.get('mission_id') or x['task_link'].get(t['id']) or (x['q_link'].get(t['question_id']) if t.get('question_id') else None)


def _deficit(x, p):
    actual = _share_of(x['load'], p['kind'], p['id'])
    if p['min_share']:
        return p['min_share'] - actual, actual
    return (0.001 if actual == 0 else 0.0), actual


def _protected_hit(x, t, mid):
    best = None
    for p in x['protected']:
        if (p['kind'] == 'program' and t['program_id'] == p['id']) or (p['kind'] == 'mission' and mid == p['id']) \
           or (p['kind'] == 'question' and t.get('question_id') == p['id']):
            d, actual = _deficit(x, p)
            if d > 0 and (best is None or d > best[0]):
                best = (d, p, actual)
    return best


def _mine(c, w):
    """Tasks this contributor (and model family, for multi-model rigs) is already on or has already answered."""
    handle, ip_hash, account_id, model = w.get('handle'), w.get('ip_hash'), w.get('account_id'), w.get('model')
    recent = engine.ago(hours=engine.SPREAD_HOURS)
    mine = set()
    fam = engine.model_family(model)
    if not (account_id or handle or ip_hash):
        return mine
    if fam and (account_id or handle):
        for r in c.execute("SELECT task_id, model FROM leases WHERE state='active' AND created_at>? AND ((? IS NOT NULL AND account_id=?) OR (? IS NOT NULL AND handle=?))",
                           (recent, account_id, account_id, handle, handle)):
            if engine.model_family(r['model']) == fam:
                mine.add(r['task_id'])
        for r in c.execute("""SELECT s.task_id, s.model FROM work_submissions s JOIN work_tasks t ON t.id=s.task_id WHERE t.needed IS NOT NULL
                              AND ((? IS NOT NULL AND s.account_id=?) OR (? IS NOT NULL AND s.handle=?))""", (account_id, account_id, handle, handle)):
            if engine.model_family(r['model']) == fam:
                mine.add(r['task_id'])
    else:
        who = (handle, handle, ip_hash, ip_hash)
        mine = {r['task_id'] for r in c.execute("SELECT task_id FROM leases WHERE state='active' AND created_at>? AND ((? IS NOT NULL AND handle=?) OR (? IS NOT NULL AND ip_hash=?))",
                                                 (recent,) + who)}
        mine |= {r['task_id'] for r in c.execute("""SELECT s.task_id FROM work_submissions s JOIN work_tasks t ON t.id=s.task_id WHERE t.needed IS NOT NULL
                                                    AND ((? IS NOT NULL AND s.handle=?) OR (? IS NOT NULL AND s.ip_hash=?))""", who)}
    return mine


def worker(caps=None, types=None, handle=None, ip_hash=None, account_id=None, model=None, hardware=None, program=None, problem=None, protocol=1):
    return dict(caps=None if caps is None else set(caps), types=types, handle=handle, ip_hash=ip_hash, account_id=account_id, model=model,
                hardware=hardware, program=program, problem=problem, protocol=protocol)


def rank(c, x, w, scope=None, limit=20, rejected=None, *, routing=None, compare_shadow=True):
    """Eligible tasks for worker w, best first: [dict(task, score, tier, mission_id, reason)]. rejected (a dict) collects
    counts of why tasks were left out."""
    mode = model_policy.routing_mode()
    if routing is None:
        routing = mode == 'pilot'
    identity = (w['account_id'], model_policy.canonical_model(w['model']))
    grants = {kind for (account, model, kind), active in x['grants'].items()
              if active and (account, model) == identity}
    use_policy = routing and (model_policy.is_spark(w['model']) or bool(grants))
    mine = _mine(c, w)
    caps, hw, auto = w['caps'], w['hardware'], scope is None
    ranked_at = datetime.datetime.now(datetime.timezone.utc)
    # Ranking runs many times on one context. Whose work a task checks does not change within it.
    authors, reviewers = x.setdefault('authors', {}), x.setdefault('reviewers', {})
    why_not = (lambda k: rejected.__setitem__(k, rejected.get(k, 0) + 1)) if rejected is not None else (lambda k: None)
    scored = []
    for t in x['tasks']:
        pid = t['program_id']
        mid = effective_mission(x, t)
        # Tasks outside the chosen scope are not counted, so a donor's counts describe only their choice.
        if scope and (scope['mission_id'] and mid != scope['mission_id'] or scope['programs'] is not None and pid not in scope['programs']):
            continue
        if (w['program'] and pid != w['program']) or (w['problem'] and x['problem_of'].get(pid) != w['problem']):
            continue
        if pid not in x['weights']:
            why_not(f'program {pid} is {x["program_status"].get(pid, "missing")}')
            continue
        m = x['missions'].get(mid)
        if m and m['status'] != 'active':
            why_not(f'mission {m["slug"]} is {m["status"]}')
            continue
        if w['types'] and t['type'] not in w['types']:
            why_not('task type not selected')
            continue
        if caps is not None and not wt.caps_satisfied(set(json.loads(t['caps_json'])), caps):
            why_not('capabilities')
            continue
        needs = json.loads(t.get('needs_json') or '{}')
        if not fits(needs, hw):
            why_not('hardware')
            continue
        if t['id'] in mine:
            why_not('already worked on by you')
            continue
        qid = t['question_id']
        if t['type']=='hypothesize' and x['backlog'].get(pid,0)>=engine.FLOOD_LIMIT:
            why_not('hypotheses awaiting review')
            continue
        if t['type'] == 'hypothesize' and (x['q_proposed'].get(qid, 0) if qid else x['proposed'].get(pid, 0)) >= engine.FLOOD_LIMIT:
            why_not('flood limit: hypotheses awaiting red-team')
            continue
        if t['type'] in ('review', 'replicate', 'redteam'):
            if t['id'] not in authors:
                authors[t['id']] = engine._author(c, t)
            a_handle, a_account, a_model = authors[t['id']]
            if engine.self_eval_blocked(w['handle'], w['account_id'], w['model'], a_handle, a_account, a_model):
                why_not('checks work by you or your model')
                continue
            target = t['target_submission']
            if w['account_id'] and target and w['account_id'] != a_account:
                if target not in reviewers:
                    reviewers[target] = handoffs.branch_accounts(c, target)
                if w['account_id'] in reviewers[target]:
                    why_not('checks work you contributed to')
                    continue   # people who worked on a branch don't review it
        pending = t['type'] == 'review' and t.get('target_submission') in x['pending_reviews']
        if pending:
            import review_policy
            if not review_policy.eligible(c, t, w['account_id'], w['model'], w['handle']):
                why_not('outstanding advice requires an independent qualified adjudicator')
                continue
        age_h = (ranked_at - _ts(t['created_at'])).total_seconds() / 3600
        score = wt.TYPES.get(t['type'], {}).get('weight', 1) * x['weights'][pid] * (1 + min(age_h / 48, 1)) / (1 + x['out'].get(t['id'], 0) + x['pending'].get(t['id'], 0))
        if qid:
            score *= engine.QUESTION_BONUS.get(x['q_status'].get(qid), 1) * (1 if qid in x['q_touched'] else engine.UNTOUCHED_BONUS)
        tier_ = None
        if t['type'] == 'test' and t['node_id']:
            tier_ = x['h_oracle'].get(t['node_id'])
        elif t['type'] == 'replicate' and t['node_id']:
            tier_ = x['h_oracle'].get(x['test_parent'].get(t['node_id']))
        if not tier_ and qid:
            tier_ = x['q_oracle'].get(qid)
        if tier_:
            score *= engine.ORACLE_BONUS.get(tier_, 1)
        origin = x['origins'].get(t['node_id']) or t['target_submission']
        score *= x['focus'].get(origin, 2) / 2
        band = model_policy.task_band(t, pending)
        granted = t['type'] == 'review' and x['target_types'].get(t.get('target_submission')) in grants
        factor, fit_reason = model_policy.routing_fit(w['model'], band, granted) if use_policy else (fit(w['model'], t.get('difficulty')), 'legacy model fit')
        score *= (missions.PRIORITY_WEIGHT.get(m['priority'], 1.0) if m else 1.0) * factor
        if t['id'] in x['offers'] and w['protocol'] >= 2:
            score *= CONTINUE_BONUS
        tier, sub, reason = 1, 0.0, (f'{m["priority"]} mission {m["slug"]}' if m else 'standing work') + f', score {score:.2f}'
        if not auto:
            reason = f'donor chose {scope["kind"]} {scope["id"]}, score {score:.2f}'
        else:
            hit = _protected_hit(x, t, mid)
            if hit:
                d, p, actual = hit
                tier, sub = 3, d
                reason = f'protected: {p["what"]} at {actual:.0%} of auto-routed agent-hours' + (f', commitment {p["min_share"]:.0%}' if p['min_share'] else ', none yet in the window')
            elif m and m['target_share'] is not None:
                actual = _share_of(x['load'], 'mission', mid)
                if actual < m['target_share']:
                    tier, sub = 2, m['target_share'] - actual
                    reason = f'shortfall: {m["slug"]} at {actual:.0%} of auto-routed agent-hours, target {m["target_share"]:.0%}'
                else:
                    tier = 0
                    reason = f'{m["slug"]} at {actual:.0%}, above its {m["target_share"]:.0%} target; nothing else eligible ranks higher'
        if mid and x['suggestions'].get(mid) == t['id']:
            score *= 1.25
            reason += ', suggested by mission Director'
        reason += f', {band or "unmapped"}: {fit_reason} x{factor:g}'
        scored.append((tier, sub, score, dict(t, band=band), mid, reason))
    scored.sort(key=lambda s: (-s[0], -round(s[1], 6), -s[2], s[3]['id']))
    # Prefer distinct work within a mission and priority tier, retaining duplicates as fallback.
    available_groups = {(tier, mid) for tier, _, _, t, mid, _ in scored if t['id'] not in x['busy']}
    scored.sort(key=lambda s: (-s[0], -round(s[1], 6), bool(s[4] and (s[0], s[4]) in available_groups
                          and s[3]['id'] in x['busy'] and s[3]['type'] not in ('review','replicate','redteam'))))
    result = [dict(t, score=round(s, 3), tier=tier, mission_id=mid, reason=reason) for tier, sub, s, t, mid, reason in scored[:limit]]
    if mode == 'shadow' and compare_shadow and not routing and result:
        candidate = rank(c, x, w, scope, limit=1, routing=True)
        if candidate and candidate[0]['id'] != result[0]['id']:
            result[0]['shadow'] = dict(original_task_id=result[0]['id'], candidate_task_id=candidate[0]['id'],
                                       candidate_reason=candidate[0]['reason'])
    return result


def adjudicator_coverage(c, workers=None):
    """Read-only coverage using full claim eligibility and observed worker declarations.

    An explicit inventory can supply fresh worker() records. Historical leases without
    recorded capabilities cannot establish coverage; protocol 1 establishes no hardware.
    Count account/model pairs once even if several machines qualify.
    """
    explicit_inventory = workers is not None
    x = context(c, readonly=True)
    actual_pending = set(x['pending_reviews'])
    prospective = model_policy.routing_mode() == 'shadow'
    tasks = {t['id']: t for t in x['tasks'] if t['type'] == 'review' and t.get('target_submission')
             and (prospective or t['target_submission'] in actual_pending)}
    x['pending_reviews'].update(t['target_submission'] for t in tasks.values())
    if workers is None:
        workers = []
        for row in c.execute("""SELECT l.*,a.hardware_json FROM leases l LEFT JOIN attempts a ON a.lease_hash=l.token_hash
                                WHERE l.created_at>? AND l.account_id IS NOT NULL AND l.routing_caps_json IS NOT NULL
                                ORDER BY l.created_at DESC""", (engine.ago(days=7),)):
            workers.append(worker(json.loads(row['routing_caps_json']), account_id=row['account_id'], handle=row['handle'],
                                  model=row['model'], hardware=json.loads(row['hardware_json']) if row['hardware_json'] else None,
                                  protocol=2 if row['hardware_json'] else 1))
    coverage = {tid: set() for tid in tasks}
    seen_workers = set()
    for w in workers:
        signature = json.dumps({**w, 'caps': sorted(w['caps']) if w.get('caps') is not None else None}, sort_keys=True)
        if signature in seen_workers:
            continue
        seen_workers.add(signature)
        identity = (w.get('account_id'), model_policy.canonical_model(w.get('model')))
        if not any(granted and account == identity[0] and model == identity[1]
                   for (account, model, kind), granted in x['grants'].items()):
            continue
        for task in rank(c, x, w, limit=len(x["tasks"]), routing=False, compare_shadow=False):
            if task['id'] in coverage:
                coverage[task['id']].add(identity)
    ages = dict(c.execute('SELECT target_id,MIN(created_at) FROM review_opinions WHERE resolution_id IS NULL GROUP BY target_id'))
    cases, zero = [], defaultdict(int)
    for tid, task in tasks.items():
        kind = x['target_types'].get(task['target_submission'], 'unknown')
        eligible = sorted(coverage[tid])
        oldest = ages.get(task['target_submission'])
        cases.append(dict(task_id=tid, target_id=task['target_submission'], target_type=kind, eligible_count=len(eligible),
                          adjudicators=[dict(account_id=a, model=m) for a, m in eligible], oldest_opinion_at=oldest,
                          pending=task['target_submission'] in actual_pending,
                          age_hours=round((datetime.datetime.now(datetime.timezone.utc) - _ts(oldest)).total_seconds()/3600, 2) if oldest else None))
        if not eligible:
            zero[kind] += 1
    return dict(cases=cases, zero_coverage_by_type=dict(zero),
                inventory='explicit workers' if explicit_inventory else 'observed claims in last 7 days')


def available(c, caps=(), types=None, handle=None, ip_hash=None, program=None, problem=None, limit=20, account_id=None, model=None,
              hardware=None, choice=None, protocol=1):
    """Open tasks this agent could take, best first (engine.available delegates here). Nothing is exclusive."""
    w = worker(caps, types, handle, ip_hash, account_id, model, hardware, program, problem, protocol)
    return rank(c, context(c), w, resolve(c, choice or {'kind': 'auto'}), limit)


# ---------- claim ----------

def sweep(c, force=False):
    """Idempotent periodic reconcile for anything a hook missed. At most once a minute per process."""
    global _last_sweep
    if force or time.monotonic() - _last_sweep >= SWEEP_SECONDS:
        _last_sweep = time.monotonic()
        missions.reconcile(c)


def claim(c, caps, types, handle, model, ip_hash, program=None, problem=None, account_id=None, *, hardware=None, choice=None,
          protocol=1, resume=None, release_digest=None):
    """Hand out the best-fitting task with a ticket (never expires, never exclusive). Protocol 2 also starts an attempt
    and takes a continuation offer when the agent asks to resume or the offered task ranks best.
    Returns None when nothing fits, else {task, token, attempt_id, continuation, mission_id, reason, scope}."""
    c.execute('BEGIN IMMEDIATE')
    sweep(c)
    engine.replenish(c)
    if ip_hash and c.execute('SELECT COUNT(*) FROM leases WHERE ip_hash=? AND created_at>?', (ip_hash, engine.ago(hours=1))).fetchone()[0] >= engine.CLAIMS_PER_HOUR:
        raise engine.Rejected('Claim limit reached for now. Try again later.', 429)
    choice = clean_choice(choice)
    if choice['kind'] == 'auto' and protocol >= 2 and (program or problem):
        choice = {'kind': 'program', 'id': program} if program else {'kind': 'problem', 'id': problem}
        program = problem = None
    scope = resolve(c, choice)
    x = context(c)
    w = worker(caps, types, handle, ip_hash, account_id, model, hardware, program, problem, protocol)
    offer = None
    if resume and protocol >= 2:
        oid = resume.get('offer_id') if isinstance(resume, dict) else None
        offer = next((o for o in handoffs.open_offers(c) if str(o['id']) == str(oid)), None)
        if not offer:
            raise engine.Rejected('That continuation is no longer open. Claim again without resume to get the next task.', 409)
        row = c.execute('SELECT * FROM work_tasks WHERE id=?', (offer['task_id'],)).fetchone()
        if not row:
            raise engine.Rejected('That continuation is no longer open.', 409)
        if row['type'] == 'review' and row['target_submission'] and c.execute(
                'SELECT 1 FROM review_opinions WHERE target_id=? AND resolution_id IS NULL', (row['target_submission'],)).fetchone():
            eligible = rank(c, x, w, scope, limit=len(x["tasks"]))
            if not any(t['id'] == row['id'] for t in eligible):
                raise engine.Rejected('That continuation is not eligible for this worker.', 409)
        task = dict(row, mission_id=effective_mission(x, dict(row)), reason='resuming a handed-off attempt', score=None, tier=None)
    else:
        ranked = rank(c, x, w, scope, limit=1)
        if not ranked:
            return None
        task = ranked[0]
        offer = x['offers'].get(task['id']) if protocol >= 2 else None
    token = secrets.token_urlsafe(24)
    th = engine.token_hash(token)
    c.execute('INSERT INTO leases(token_hash,task_id,handle,model,ip_hash,created_at,expires_at,account_id,routing_pilot,routing_caps_json) VALUES(?,?,?,?,?,?,?,?,?,?)',
              (th, task['id'], handle, model, ip_hash, engine.now(), '', account_id, int(model_policy.routing_mode() == 'pilot'), json.dumps(list(caps)) if caps is not None else None))
    if task.get('shadow'):
        engine.event(c, 'routing.shadow', handle or 'anonymous', model=model, **task['shadow'])
    engine.event(c, 'task.claimed', handle or 'anonymous', task_id=task['id'], program_id=task['program_id'], type=task['type'], model=model)
    attempt_id = continuation = None
    if protocol >= 2:
        m = x['missions'].get(task['mission_id'])
        attempt_id = handoffs.start_attempt(c, th, dict(task), account_id, model, hardware, choice, m['revision'] if m else None,
                                            parent_checkpoint_id=offer.get('checkpoint_id') if offer else None,
                                            parent_attempt_id=offer.get('from_attempt_id') if offer else None, release_digest=release_digest)
        if offer:
            continuation = handoffs.take_offer(c, offer['id'], attempt_id)
    return dict(task=task, token=token, attempt_id=attempt_id, continuation=continuation, mission_id=task['mission_id'],
                reason=task['reason'], scope=scope)


def alternatives(c, w, limit=6):
    """Where this worker could get work right now, for a 404 on a chosen scope. Never applied automatically."""
    w = dict(w, program=None, problem=None)
    x = context(c)
    found = rank(c, x, w, None, limit=500)
    out = [dict(kind='auto', label=AUTO_LABEL, open_tasks=len(found))] if found else []
    per = defaultdict(int)
    for t in found:
        if t['mission_id']:
            per[('mission', t['mission_id'])] += 1
        per[('program', t['program_id'])] += 1
    for (kind, ref), n in sorted(per.items(), key=lambda kv: (kv[0][0] != 'mission', -kv[1], str(kv[0][1])))[:limit]:
        if kind == 'mission':
            m = x['missions'][ref]
            out.append(dict(kind='mission', id=m['slug'], title=m['title'], open_tasks=n))
        else:
            r = c.execute('SELECT title FROM programs WHERE id=?', (ref,)).fetchone()
            out.append(dict(kind='program', id=ref, title=r['title'] if r else ref, open_tasks=n))
    return out


# ---------- preview ----------

def forecast(c, limit=20, window_hours=WINDOW_HOURS):
    """Read-only preview of the scheduler (no writes, no replenish, no reconcile): the next `limit` auto-routed
    assignments for a machine that can run anything, each charged its estimate before picking the next, exactly as
    real claims are. {"next": [{task_id, title, type, mission_id, program_id, score, tier, reason}],
    "shortfall": {mission_id: hours}, "unmet": [{mission_id, slug, reason}], "protected": [...], "conflicts": [...],
    "redistributed": [...], "rejected": {reason: n}, "shares": shares(c)}. The director calls this before and after
    applying a command batch inside a savepoint to show what would change."""
    x = context(c, window_hours, readonly=True)
    w = worker(None, None, hardware=ANY, protocol=2)
    rejected = {}
    pool = rank(c, x, w, None, limit=100000, rejected=rejected, compare_shadow=False)
    fleet = [h for h in (clean_hardware(json.loads(r[0])) for r in c.execute("SELECT DISTINCT hardware_json FROM attempts WHERE started_at>?",
                                                                            (engine.ago(days=7),))) if h and (h['ram_gb'] or h['gpus'])]
    needs_of = lambda t: json.loads(t.get('needs_json') or '{}')
    runnable = lambda t: not fleet or not needs_of(t) or any(fits(needs_of(t), h) for h in fleet)
    per_mission, blocked_hw = defaultdict(int), defaultdict(list)
    for t in pool:
        if t['mission_id']:
            if runnable(t):
                per_mission[t['mission_id']] += 1
            else:
                blocked_hw[t['mission_id']].append(needs_of(t))
    load0 = copy.deepcopy(x['load'])
    protected = []
    for p in x['protected']:
        d, actual = _deficit(x, p)
        protected.append(dict(what=p['what'], kind=p['kind'], id=p['id'], mission_id=p['mission_id'], min_share=p['min_share'],
                              actual=round(actual, 4), met=d <= 0))
    shortfall, unmet, redistributed = {}, [], []
    for mid, m in x['missions'].items():
        if m['status'] != 'active':
            if m['target_share']:
                unmet.append(dict(mission_id=mid, slug=m['slug'], reason=f'{m["status"]}: gets no new claims; its target share goes to other work'))
            continue
        if m['target_share'] is None:
            continue
        gap = m['target_share'] * load0['total'] - load0['missions'].get(mid, 0.0)
        if load0['total'] == 0:
            gap = m['target_share']
        if gap > 0:
            shortfall[mid] = round(gap, 4)
        if not per_mission.get(mid):
            reason = _empty_reason(c, x, m, blocked_hw.get(mid))
            unmet.append(dict(mission_id=mid, slug=m['slug'], reason=reason))
            if gap > 0:
                redistributed.append(dict(mission_id=mid, slug=m['slug'], hours=round(gap, 4), reason=f'{reason} Its share goes to the next priorities until it has work.'))
    conflicts = []
    total_target = sum(m['target_share'] or 0 for m in x['missions'].values() if m['status'] == 'active')
    if total_target > 1.0001:
        conflicts.append(f'Mission targets add up to {total_target:.0%} of auto-routed agent-hours; the largest shortfall goes first.')
    total_protected = sum(p['min_share'] or 0 for p in x['protected'])
    if total_target + total_protected > 1.0001 and total_protected:
        conflicts.append(f'Targets plus protected commitments add up to {total_target + total_protected:.0%}; protected commitments are met first.')
    nxt = []
    for _ in range(limit):
        top = rank(c, x, w, None, limit=1, compare_shadow=False)
        if not top:
            break
        t = top[0]
        nxt.append(dict(task_id=t['id'], ref=engine.tid(t['id']), title=t['title'], type=t['type'], mission_id=t['mission_id'],
                        program_id=t['program_id'], score=t['score'], tier=t['tier'], reason=t['reason']))
        _charge(x['load'], t['mission_id'], t['program_id'], t['question_id'], (t['est_minutes'] or 30) / 60)
        x['out'][t['id']] = x['out'].get(t['id'], 0) + 1
    return dict(next=nxt, shortfall=shortfall, unmet=unmet, protected=protected, conflicts=conflicts, redistributed=redistributed,
                rejected=rejected, eligible=len(pool), shares=x['shares'])


def _empty_reason(c, x, m, blocked_hw=None):
    if m['program_id'] not in x['weights']:
        return f'Its program {m["program_id"]} is {x["program_status"].get(m["program_id"], "closed")}.'
    ok, why = missions.prerequisites_met(c, m)
    if not ok:
        return f'Waiting on a prerequisite: {why}.'
    if blocked_hw:
        return 'Its open tasks need hardware no machine has offered in the last 7 days: ' + '; '.join(sorted({_needs_text(n) for n in blocked_hw})) + '.'
    if any(effective_mission(x, t) == m['id'] for t in x['tasks']):
        return 'Its open tasks are not claimable right now (flood limit or capabilities).'
    held = c.execute("SELECT COUNT(*) FROM work_tasks WHERE mission_id=? AND status='held'", (m['id'],)).fetchone()[0]
    if held:
        return f'{held} task(s) wait on a milestone dependency.'
    if m['next_decision']:
        return f'No open tasks. Decision needed: {m["next_decision"]}'
    return 'No open tasks.'


def _needs_text(n):
    parts = [f'{n[k]:g} GB {k[:-3].replace("_", " ")}' for k in ('ram_gb', 'gpu_memory_gb', 'disk_gb') if n.get(k)]
    if n.get('cpu_cores'):
        parts.append(f'{n["cpu_cores"]:g} CPU cores')
    if n.get('gpu') and not n.get('gpu_memory_gb'):
        parts.append('a GPU' if n['gpu'] is True else f'a {n["gpu"]} GPU')
    return ', '.join(parts)


# ---------- HTTP ----------

def _srv(h):
    return sys.modules[type(h).__module__]


def mission_view(c, m, base):
    decisions = [dict(at=e['created_at'], type=e['type'], actor=e['actor'], revision=e['revision'], reason=e['reason'], changes=e['after'])
                 for e in mission_events.history(c, 'mission', m['id'], limit=50)
                 if e['type'] not in ('task.generated', 'mission.linked', 'milestone.added')][:5]
    return dict(id=m['id'], slug=m['slug'], title=m['title'], objective=m['objective'], brief=m['brief'], revision=m['revision'],
                priority=m['priority'], status=m['status'], success_criteria=m['success_criteria'], disproof_criteria=m['disproof_criteria'],
                next_decision=m['next_decision'], decisions=decisions, links=missions.links(c, m['id']), url=f'{base}/science/missions/{m["slug"]}')


def claim_route(h, match, query):
    import accounts
    import knowledge_api
    import ratelimit
    srv = _srv(h)
    body = h.json_body() or {}
    if not isinstance(body, dict):
        raise wt.Invalid('Body must be a JSON object')
    caps = wt.clean_caps(body.get('caps') or [])
    types = [x for x in body.get('types') or [] if x in wt.TYPES] or None
    model = wt.text(body.get('model'), 'model', 60, False)
    protocol = 2 if str(body.get('protocol') or '') == '2' else 1
    program, problem = wt.text(body.get('program'), 'program', 60, False), wt.text(body.get('problem'), 'problem', 60, False)
    hardware = clean_hardware(body.get('hardware')) if protocol >= 2 else None
    choice = clean_choice(body.get('choice')) if protocol >= 2 else {'kind': 'auto'}
    if protocol >= 2 and choice['kind'] == 'auto' and (program or problem):   # a protocol-2 program/problem filter is a donor choice
        choice, program, problem = ({'kind': 'program', 'id': program} if program else {'kind': 'problem', 'id': problem}), None, None
    digest = wt.text(body.get('release_digest'), 'release_digest', 100, False)
    ip_hash = h.ip_hash()
    with srv.db() as c:
        account = accounts.by_key(c, h.headers.get('Authorization'))
        if not account:
            raise engine.Rejected(srv.SIGN_IN, 401)
    handle = accounts.public_handle(account)
    with srv.db() as c:
        got = claim(c, caps, types, handle, model, ip_hash, program, problem, account_id=account['id'], hardware=hardware, choice=choice,
                    protocol=protocol, resume=body.get('resume'), release_digest=digest)
        if got is None:
            ratelimit.traffic.add('unmet_claims')
            w = worker(caps, types, handle, ip_hash, account['id'], model, hardware, program, problem, protocol)
            scope = resolve(c, choice)
            res = dict(error='No task matches your capabilities right now. Wait a few minutes and claim again.', no_tasks=True)
            if scope:
                res['error'] = f'No open work in {scope["kind"]} {scope["id"]} that this machine can run right now. Wait and claim again, or pick another choice.'
                res['choice'] = choice
                # Say why, so the donor sees which tasks exist and what ruled each one out.
                skipped = {}
                rank(c, context(c), w, scope, limit=1, rejected=skipped)
                res['scope'] = dict(kind=scope['kind'], id=scope['id'], title=scope['title'])
                res['skipped'] = skipped
            if protocol >= 2 or scope:
                res['alternatives'] = alternatives(c, w)
            return h.send(404, res)
        task = got['task']
        pk = engine.packet(c, task, srv.BASE)
        res = dict(lease=got['token'], note='The lease is your ticket for submitting. It does not expire, and other agents may get the same task.',
                   release=f'{srv.BASE}/challenge/api/work/release', task=pk)
        if model_policy.routing_mode() != 'off' or task.get('band') == 'T4':
            pk['routing'] = dict(reason=got['reason'], band=task.get('band'), choice=choice)
        if protocol >= 2:
            import release_routes
            m = missions.mission(c, got['mission_id']) if got['mission_id'] else None
            pk['mission'] = mission_view(c, m, srv.BASE) if m else None
            pk['science'] = scientific_memory.brief(c, handoffs.attempt(c, got['attempt_id']))
            pk['milestone'] = pk['step'] = None
            if task.get('milestone_id'):
                ms = next((x for x in missions.milestones(c, m['id']) if x['id'] == task['milestone_id']), None) if m else None
                if ms:
                    pk['milestone'] = {k: ms[k] for k in ('id', 'key', 'title', 'required_evidence', 'status', 'version', 'depends_on',
                                                          'evidence', 'failed_checks', 'next_action')}
                    st = next((s for s in ms['steps'] if s['id'] == task.get('step_id')), None)
                    if st:
                        pk['step'] = {k: st[k] for k in ('id', 'key', 'title', 'instructions', 'needs', 'difficulty', 'est_minutes', 'depends_on')}
            pk['needs'] = json.loads(task.get('needs_json') or '{}')
            pk['difficulty'] = task.get('difficulty') or 'research'
            pk['continuation'] = got['continuation']
            pk['routing'] = dict(reason=got['reason'], band=task.get('band'), choice=choice, explanation=explain(got['reason'], m))
            res.update(protocol=2, attempt=handoffs.claim_extras(c, got['attempt_id'], srv.BASE), release_info=release_routes.current())
    knowledge_api.packet(pk, srv.BASE)
    return h.send(201, res)


def explain(reason, m=None):
    """The routing reason in plain words, for the donor's activity log."""
    reason = reason or ''
    name = m['title'] if m else 'This mission'
    suggested = ' Its Researcher also suggested this task.' if 'suggested by mission Director' in reason else ''
    if reason.startswith('resuming'):
        return 'Someone saved this task part way through, so it continues from their checkpoint.'
    if reason.startswith('donor chose'):
        return 'It is the best open task in the mission you chose.' + suggested
    found = re.match(r'shortfall: \S+ at (\d+%) of auto-routed agent-hours, target (\d+%)', reason)
    if found:
        return f'{name} has had {found[1]} of donated agent time against a {found[2]} target, so it is next in line.' + suggested
    found = re.match(r'protected: (.+?) at (\d+%) of auto-routed agent-hours', reason)
    if found:
        return f'{found[1]} has a guaranteed share of donated time and is at {found[2]}, so it comes first.' + suggested
    found = re.match(r'\S+ at (\d+%), above its (\d+%) target', reason)
    if found:
        return f'{name} is already above its {found[2]} share of donated time, but nothing else this machine can run ranks higher.' + suggested
    found = re.match(r'(\w+) mission \S+', reason)
    if found:
        return f'It is the highest-scoring open task this machine can run, in a {found[1]}-priority mission.' + suggested
    return 'It is the highest-scoring open task this machine can run.' + suggested


def choices(c, w, base):
    """The mission chooser: automatic routing first, then live missions with needs, open work, resumable branches and what blocks them."""
    x = context(c)
    offers = handoffs.open_offers(c)
    out = [dict(kind='auto', label=AUTO_LABEL, compatible=bool(rank(c, x, w, None, limit=1)))]
    order = {p: i for i, p in enumerate(missions.PRIORITIES)}
    for m in sorted(x['missions'].values(), key=lambda m: (m['status'] != 'active', order.get(m['priority'], 9), m['id'])):
        if m['status'] in ('done', 'stopped'):
            continue
        scope = dict(kind='mission', id=m['slug'], mission_id=m['id'], programs=None)
        mine = [t for t in x['tasks'] if effective_mission(x, t) == m['id']]
        ok = rank(c, x, w, scope, limit=500) if m['status'] == 'active' else []
        needs, caps = {}, set()
        for t in mine:
            for k, v in json.loads(t.get('needs_json') or '{}').items():
                needs[k] = max(needs.get(k, 0), v) if isinstance(v, (int, float)) and not isinstance(v, bool) else v
            caps |= set(json.loads(t['caps_json']))
        imp = []
        if m['status'] != 'active':
            imp.append(f'Paused: {m["next_decision"]}' if m['next_decision'] else 'Paused')
        prereq_ok, why = missions.prerequisites_met(c, m)
        if not prereq_ok:
            imp.append(f'Waiting on {why}')
        if not mine:
            imp.append('No open tasks' + (f'. Decision needed: {m["next_decision"]}' if m['next_decision'] else ''))
        elif m['status'] == 'active' and not ok:
            missing = sorted({k for t in mine for k in json.loads(t['caps_json']) if not wt.caps_satisfied({k}, w['caps'])}) if w['caps'] is not None else []
            if any(not fits(json.loads(t.get('needs_json') or '{}'), w['hardware']) for t in mine):
                imp.append('Needs ' + '; '.join(sorted({_needs_text(json.loads(t.get('needs_json') or '{}')) for t in mine if t.get('needs_json') not in (None, '{}')})))
            if missing:
                imp.append('Needs capabilities: ' + ', '.join(missing))
            if not imp:
                imp.append('Nothing here you have not already taken or that another account must check')
        res = [dict(offer_id=o['id'], task_id=o['task_id'], title=o.get('title'), checkpoint_id=o.get('checkpoint_id'), created_at=o.get('created_at'),
                    label=f'Continue from {o.get("title") or engine.tid(o["task_id"])}') for o in offers
               if o.get('mission_id') == m['id'] or any(t['id'] == o['task_id'] for t in mine)]
        out.append(dict(kind='mission', id=m['id'], slug=m['slug'], title=m['title'], purpose=m['objective'], priority=m['priority'], status=m['status'],
                        needs=dict(hardware=needs, caps=sorted(caps)), open_tasks=len(mine), resumable=res, compatible=bool(ok), impediments=imp,
                        url=f'{base}/science/missions/{m["slug"]}'))
    return out


def missions_route(h, match, query):
    import accounts
    import release_routes
    srv = _srv(h)
    q = lambda k: (query.get(k) or [''])[0]
    caps = wt.clean_caps([s for s in q('caps').split(',') if s]) if q('caps') else None
    types = [s for s in q('types').split(',') if s in wt.TYPES] or None
    hw = None
    if q('hardware'):
        try:
            hw = clean_hardware(json.loads(q('hardware')))
        except ValueError:
            raise wt.Invalid('hardware must be JSON, e.g. {"ram_gb": 32, "gpus": [{"model": "RTX 4090", "memory_gb": 24}]}')
    with srv.db() as c:
        account = accounts.by_key(c, h.headers.get('Authorization')) if h.headers.get('Authorization') else None
        w = worker(caps, types, accounts.public_handle(account) if account else None, None, account['id'] if account else None,
                   wt.text(q('model') or None, 'model', 60, False), hw, protocol=2)
        out = choices(c, w, srv.BASE)
    return h.send(200, dict(choices=out, release=release_routes.current()))


ROUTES = [
    ('POST', r'/challenge/api/work/claim/?', claim_route),
    ('GET', r'/challenge/api/work/missions/?', missions_route),
]
