"""Operator portfolio (/challenge/admin/portfolio), public science map data and mission pages. Standard library only.

One materialized snapshot (table portfolio_snapshots) holds everything both screens read: areas, programs, missions and a
bounded landscape of nodes (areas -> programs -> missions -> questions -> evidence). It is rebuilt on read when the event
cursor moved (audit events, public work events, measured intervals) or it is older than STALE_SECONDS, never more often
than every MIN_SECONDS, and by one request at a time while the others get the last good one. If a rebuild fails the last good snapshot is served with `degraded` set.

Every task, interval, claim and record is attributed to exactly one landscape node (its question if shown, else its
mission, else its program) and rolled up through primary parents, so cross-links never count twice.

snapshot(c, scopes=None, public=False) is the contract the director API uses. Public projections never carry attempts,
heartbeats, quota, checkpoint contents, pending decisions or credential hints.

Routes:
  GET  /science                           the research tree (science.py, work_views.science_tree)
  GET  /science/missions/{slug}         public mission page
  GET  /challenge/api/map/landscape       public JSON (?after=<cursor> adds public events)
  GET  /challenge/admin/portfolio         admins and stewards (GitHub session)
  POST /challenge/admin/portfolio/preview  form -> the command service (POST /challenge/admin/api/preview), shows before/after
  POST /challenge/admin/portfolio/apply    same batch -> /challenge/admin/api/apply, shows the receipt
"""
import datetime
import html
import json
import re
import secrets
import sqlite3
import sys
import threading
import urllib.parse

import engine
import goals as gl
import missions as ms
import mission_events
import work_types as wt

E = html.escape
STALE_SECONDS = 600
MIN_SECONDS = 5
ACTIVITY_DAYS = 7
SHARE_HOURS = 24
TREND_DAYS = 14
MAX_QUESTIONS = 400
MAX_EVIDENCE = 1200
EVIDENCE_PER_PARENT = 8
EVIDENCE_KINDS = ('hypothesis', 'contradiction', 'reproduced', 'observation')
PRIVATE = ('active_attempts', 'stalled_attempts', 'decisions_needed', 'stalled_tasks', 'att', 'unmet', 'revision')
PRIORITY_LABELS = {'P0': 'Flagship', 'P1': 'Active', 'P2': 'Exploratory', 'watch': 'Watch'}
SECRET_KEYS = re.compile(r'quota|heartbeat|credential|token|hint|secret|key_|password|ip_hash', re.I)


def migrate(c):
    c.execute('''CREATE TABLE IF NOT EXISTS portfolio_snapshots(key TEXT PRIMARY KEY, cursor TEXT NOT NULL, built_at TEXT NOT NULL,
                 body_json TEXT NOT NULL)''')


def _srv(h):
    """The server module that owns this request handler (server or __main__)."""
    return sys.modules[type(h).__module__]


def _has(c, table):
    return bool(c.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name=?", (table,)).fetchone())


def _cols(c, table):
    return {r[1] for r in c.execute(f'PRAGMA table_info({table})')}


def _hours(seconds):
    return round((seconds or 0) / 3600, 2)


def _seconds_since(stamp):
    try:
        return (datetime.datetime.now(datetime.timezone.utc) - datetime.datetime.fromisoformat(stamp)).total_seconds()
    except (TypeError, ValueError):
        return 1e9


def _classify(kind, status):
    """Evidence category for the Evidence view, or None (gaps go to Opportunities, designs to Experiments)."""
    if status in ('contested', 'falsified', 'killed', 'not_supported', 'contradicted', 'rejected'):
        return 'contradiction'
    if status == 'replicated' or kind in ('rerun', 'investigation'):
        return 'reproduced'
    if kind == 'hypothesis':
        return 'hypothesis'
    if kind in ('test', 'claim', 'synthesis', 'map', 'asset'):
        return 'observation'
    return None


def _credit(rows):
    """[(account_id, handle, anonymous)] -> names credited once each, anonymous accounts shown as anonymous."""
    seen, names = set(), []
    for account_id, handle, anonymous in rows:
        key = ('a', account_id) if account_id else ('h', (handle or '').lower())
        if key in seen or key == ('h', ''):
            continue
        seen.add(key)
        names.append('anonymous' if anonymous or not handle else handle)
    named = sorted({n for n in names if n != 'anonymous'}, key=str.lower)
    return dict(named=named, anonymous=names.count('anonymous'))


# ---------- build ----------

def build(c):
    now = engine.now()
    since7, since24 = engine.ago(days=ACTIVITY_DAYS), engine.ago(hours=SHARE_HOURS)
    problems = {r['id']: dict(r) for r in c.execute('SELECT id, number, title, weight, status FROM problems ORDER BY number IS NULL, number, id')}
    programs = {r['id']: dict(r) for r in c.execute('SELECT id, problem_id, title, goal, weight, status FROM programs ORDER BY id')}
    mlist = ms.missions(c)
    by_mid = {m['id']: m for m in mlist}
    nodes, index = [], {}

    def add(node):
        node.setdefault('h', [0.0, 0.0])
        node.setdefault('u', 0)
        node.setdefault('ev', [0, 0, 0, 0])
        node.setdefault('open', 0)
        node.setdefault('op', [])
        node.setdefault('ex', [0, 0])
        node.setdefault('cross', [])
        node.setdefault('deps', [])
        node.setdefault('att', [0, 0])
        nodes.append(node)
        index[node['id']] = node
        return node

    # Areas: real areas first (a program sits under the first area that reaches it; later ones get a cross-link),
    # then one group per problem for programs no area covers yet.
    placed = {}

    def walk(a, parent):
        node = add(dict(id='a:' + a['id'], type='area', title=a['title'], parent=parent, summary=a['summary'], href=None, status='open'))
        progs = []
        for l in a['links']:
            if l['type'] == 'program':
                progs.append(l['id'])
            elif l['type'] == 'problem':
                progs += [p for p in programs if programs[p]['problem_id'] == l['id']]
            elif l['type'] == 'area':
                node['cross'].append('a:' + l['id'])
        for p in dict.fromkeys(progs):
            if p not in programs:
                continue
            if p in placed:
                node['cross'].append('p:' + p)
            else:
                placed[p] = node['id']
        for ch in a['children']:
            walk(ch, node['id'])
    for root in ms.area_tree(c):
        walk(root, None)
    for pid, pb in problems.items():
        rest = [p for p in programs if programs[p]['problem_id'] == pid and p not in placed]
        if rest:
            add(dict(id='a:~' + pid, type='area', title=pb['title'], parent=None, summary='', href=f'/challenge/p/{pid}', status=pb['status'], problem=pid))
            for p in rest:
                placed[p] = 'a:~' + pid
    for pid, p in programs.items():
        if pid in placed:
            add(dict(id='p:' + pid, type='program', title=p['title'], parent=placed[pid], summary=p['goal'], href=f'/challenge/p/{p["problem_id"]}',
                     status=p['status'], problem=p['problem_id'], pri=f'weight {p["weight"]:g}', pr=min(1.0, p['weight'] / 4)))
    for m in mlist:
        if 'p:' + m['program_id'] not in index:
            continue
        add(dict(id='m:' + m['slug'], type='mission', title=m['title'], parent='p:' + m['program_id'], summary=m['objective'],
                 href=f'/science/missions/{m["slug"]}', status=m['status'], problem=programs[m['program_id']]['problem_id'], mission=m['slug'],
                 pri=m['priority'] + (f' · target {m["target_share"]:.0%}' if m['target_share'] is not None else ''),
                 pr={'P0': 1.0, 'P1': .6, 'P2': .3, 'watch': .1}.get(m['priority'], .3)))

    # Mission links: a linked question or record in the mission's own program sits under the mission; others are cross-links.
    home_mission, mission_links = {}, {}
    for l in c.execute('SELECT * FROM mission_links ORDER BY mission_id, created_at'):
        m = by_mid.get(l['mission_id'])
        if not m or 'm:' + m['slug'] not in index:
            continue
        mission_links.setdefault(m['id'], []).append(dict(l))
        if l['target_type'] == 'mission' and l['target_id'].isdigit() and int(l['target_id']) in by_mid:
            other = 'm:' + by_mid[int(l['target_id'])]['slug']
            index['m:' + m['slug']]['deps' if l['relation'] == 'prerequisite' else 'cross'].append(other)
        elif l['target_type'] == 'program':
            index['m:' + m['slug']]['cross'].append('p:' + l['target_id'])
        elif l['target_type'] in ('question', 'node') and l['target_id'].isdigit():
            home_mission.setdefault(int(l['target_id']), []).append(m)

    # Questions (bounded), under their mission, parent question or program.
    qrows = c.execute(f"""SELECT id, program_id, title, status, question_id, body_json FROM nodes WHERE kind='question' AND status<>'withdrawn'
                          ORDER BY status='pinned' DESC, id LIMIT {MAX_QUESTIONS}""").fetchall()
    qids = {r['id'] for r in qrows}
    for r in sorted(qrows, key=lambda r: r['id']):
        if 'p:' + r['program_id'] not in index:
            continue
        body = json.loads(r['body_json'] or '{}')
        own = [m for m in home_mission.get(r['id'], []) if m['program_id'] == r['program_id']]
        parent = 'm:' + own[0]['slug'] if own else 'p:' + r['program_id']
        if not own and r['question_id'] in qids:
            parent = 'q:%d' % r['question_id']
        node = add(dict(id='q:%d' % r['id'], type='question', title=r['title'], parent=parent, summary=body.get('why') or body.get('decides') or '',
                        href=f'/science/{engine.nid(r["id"])}', status=r['status'], problem=programs[r['program_id']]['problem_id'],
                        ref=engine.nid(r['id']), pri='Pinned' if r['status'] == 'pinned' else ('Parked' if r['status'] == 'parked' else ''),
                        pr=1.0 if r['status'] == 'pinned' else 0, layer=body.get('layer')))
        node['deps'] = ['q:%d' % d for d in body.get('depends_on') or [] if isinstance(d, int)]
        node['cross'] += ['m:' + m['slug'] for m in home_mission.get(r['id'], []) if m not in own]
    for n in nodes:
        n['deps'] = [d for d in n['deps'] if d in index]
        n['cross'] = list(dict.fromkeys(x for x in n['cross'] if x in index and x != n['id']))

    def home(question_id=None, mission_id=None, program_id=None):
        if question_id and 'q:%d' % question_id in index:
            return 'q:%d' % question_id
        if mission_id in by_mid and 'm:' + by_mid[mission_id]['slug'] in index:
            return 'm:' + by_mid[mission_id]['slug']
        return 'p:' + program_id if program_id and 'p:' + program_id in index else None

    # Records under questions (or the linking mission, or the program): counted all, shown up to EVIDENCE_PER_PARENT each.
    shown, total_shown = {}, 0
    for r in c.execute("""SELECT id, program_id, question_id, parent_node, kind, status, title, body_json FROM nodes
                          WHERE kind<>'question' AND status<>'withdrawn' ORDER BY id DESC"""):
        mission = next((m for m in home_mission.get(r['id'], []) if m['program_id'] == r['program_id']), None)
        where = home(r['question_id'], mission['id'] if mission and not (r['question_id'] in qids) else None, r['program_id'])
        if not where:
            continue
        cat = _classify(r['kind'], r['status'])
        target = index[where]
        if cat:
            target['ev'][EVIDENCE_KINDS.index(cat)] += 1
        if r['kind'] == 'gap' and r['status'] == 'open':
            body = json.loads(r['body_json'] or '{}')
            target['op'].append(dict(kind='gap', text=(body.get('missing_data') or r['title'])[:300], ref=engine.nid(r['id']), href=f'/science/{engine.nid(r["id"])}'))
        if r['kind'] == 'design':
            target['ex'][0] += 1
            if r['status'] in ('awaiting_expert', 'design_proposed', 'proposed'):
                target['ex'][1] += 1
        if shown.get(where, 0) < EVIDENCE_PER_PARENT and total_shown < MAX_EVIDENCE:
            shown[where] = shown.get(where, 0) + 1
            total_shown += 1
            add(dict(id='n:%d' % r['id'], type='record', kind=r['kind'], title=r['title'], parent=where, href=f'/science/{engine.nid(r["id"])}',
                     status=r['status'], problem=target.get('problem'), ref=engine.nid(r['id']), cat=cat))
    # Submissions linked to a mission (evidence links) appear under it.
    for mid, links in mission_links.items():
        for l in links:
            if l['target_type'] == 'submission' and l['target_id'].isdigit():
                s = c.execute('SELECT id, type, status FROM work_submissions WHERE id=?', (int(l['target_id']),)).fetchone()
                if s and 'w:%d' % s['id'] not in index:
                    add(dict(id='w:%d' % s['id'], type='record', kind='submission', title=f'{engine.wid(s["id"])} · {s["type"]}', parent='m:' + by_mid[mid]['slug'],
                             href=f'/science/{engine.wid(s["id"])}', status=s['status'], problem=index['m:' + by_mid[mid]['slug']].get('problem'), ref=engine.wid(s['id'])))

    # Tasks: open work per node.
    for r in c.execute("SELECT question_id, mission_id, program_id, COUNT(*) n FROM work_tasks WHERE status='open' GROUP BY 1,2,3"):
        where = home(r['question_id'], r['mission_id'], r['program_id'])
        if where:
            index[where]['open'] += r['n']
    for r in c.execute("""SELECT t.question_id, t.mission_id, t.program_id, COUNT(*) n FROM work_submissions s JOIN work_tasks t ON t.id=s.task_id
                          WHERE s.status='unreviewed' AND s.type<>'review' GROUP BY 1,2,3"""):
        where = home(r['question_id'], r['mission_id'], r['program_id'])
        if where:
            index[where]['ex'][1] += r['n']

    # Measured agent-hours (attempt intervals) and claims with no measured time (unknown, not zero).
    totals = dict(auto_hours=0.0, chosen_hours=0.0, auto_hours_24h=0.0, chosen_hours_24h=0.0, unmeasured_claims=0, active_attempts=0, stalled_attempts=0)
    mission_hours, mission_att = {}, {}
    trend = {}
    has_attempts = _has(c, 'attempt_intervals') and _has(c, 'attempts')
    if has_attempts:
        for r in c.execute('''SELECT t.question_id, i.mission_id, COALESCE(i.program_id, t.program_id) program_id, i.chosen, SUM(i.seconds) s,
                              SUM(CASE WHEN i.ended_at>? THEN i.seconds ELSE 0 END) s24
                              FROM attempt_intervals i LEFT JOIN work_tasks t ON t.id=i.task_id WHERE i.ended_at>? GROUP BY 1,2,3,4''', (since24, since7)):
            col = 1 if r['chosen'] else 0
            totals[('chosen' if col else 'auto') + '_hours'] += r['s'] / 3600
            totals[('chosen' if col else 'auto') + '_hours_24h'] += r['s24'] / 3600
            where = home(r['question_id'], r['mission_id'], r['program_id'])
            if where:
                index[where]['h'][col] += r['s'] / 3600
            if r['mission_id'] in by_mid:
                mh = mission_hours.setdefault(r['mission_id'], [0.0, 0.0, 0.0, 0.0])
                mh[col] += r['s'] / 3600
                mh[2 + col] += r['s24'] / 3600
        for r in c.execute('SELECT substr(ended_at,1,10) d, chosen, SUM(seconds) s FROM attempt_intervals WHERE ended_at>? GROUP BY 1,2',
                           (engine.ago(days=TREND_DAYS),)):
            trend.setdefault(r['d'], [0.0, 0.0])[1 if r['chosen'] else 0] += r['s'] / 3600
        cutoff = engine.ago(minutes=_continue_after())
        for r in c.execute('''SELECT a.task_id, a.mission_id, a.program_id, t.question_id, a.state, a.last_contact_at FROM attempts a
                              LEFT JOIN work_tasks t ON t.id=a.task_id WHERE a.state IN ('active','stalled','abandoned')'''):
            stalled = r['state'] != 'active' or r['last_contact_at'] < cutoff
            where = home(r['question_id'], r['mission_id'], r['program_id'])
            totals['stalled_attempts' if stalled else 'active_attempts'] += 1
            if where:
                index[where]['att'][1 if stalled else 0] += 1
            if r['mission_id'] in by_mid:
                mission_att.setdefault(r['mission_id'], [0, 0])[1 if stalled else 0] += 1
    unmeasured = '''SELECT t.question_id, t.mission_id, t.program_id, COUNT(*) n FROM leases l JOIN work_tasks t ON t.id=l.task_id
                    WHERE l.created_at>? {} GROUP BY 1,2,3'''.format('AND NOT EXISTS(SELECT 1 FROM attempts a WHERE a.lease_hash=l.token_hash)' if has_attempts else '')
    for r in c.execute(unmeasured, (since7,)):
        totals['unmeasured_claims'] += r['n']
        where = home(r['question_id'], r['mission_id'], r['program_id'])
        if where:
            index[where]['u'] += r['n']

    # Questions: pinned with nothing to do, or never started, are opportunities.
    for n in nodes:
        if n['type'] == 'question' and n['status'] in ('open', 'pinned') and not n['open']:
            kids = [k for k in nodes if k['parent'] == n['id'] and k['type'] == 'question' and k['open']]
            if n['status'] == 'pinned' and not kids:
                n['op'].insert(0, dict(kind='pinned', text='Pinned, but no open tasks are attached to it.'))

    for r in c.execute("SELECT mission_id, COUNT(*) n FROM milestones WHERE status='open' GROUP BY 1"):
        if r['mission_id'] in by_mid and 'm:' + by_mid[r['mission_id']]['slug'] in index:
            index['m:' + by_mid[r['mission_id']]['slug']]['ex'][1] += r['n']

    # Roll up through primary parents (children first).
    children = {}
    for n in nodes:
        children.setdefault(n['parent'], []).append(n)

    def roll(n):
        for k in children.get(n['id'], []):
            roll(k)
            n['h'] = [n['h'][0] + k['h'][0], n['h'][1] + k['h'][1]]
            n['u'] += k['u']
            n['ev'] = [a + b for a, b in zip(n['ev'], k['ev'])]
            n['open'] += k['open']
            n['opn'] = n.get('opn', 0) + k.get('opn', 0)
            n['ex'] = [a + b for a, b in zip(n['ex'], k['ex'])]
            n['att'] = [a + b for a, b in zip(n['att'], k['att'])]
        n['opn'] = n.get('opn', 0) + len(n['op'])
    for n in children.get(None, []):
        roll(n)
    for n in nodes:
        n['h'] = [round(n['h'][0], 2), round(n['h'][1], 2)]

    # Missions: the scheduler's view (hours charged to the mission) plus what a person needs to act.
    forecast = _forecast(c)
    total24 = totals['auto_hours_24h'] or 0
    mrows = []
    for m in mlist:
        node = index.get('m:' + m['slug'])
        if not node:
            continue
        mid = m['id']
        mh = mission_hours.get(mid, [0.0, 0.0, 0.0, 0.0])
        milestone_rows = ms.milestones(c, mid)
        open_tasks = c.execute('''SELECT COUNT(DISTINCT id) FROM work_tasks WHERE status='open' AND (mission_id=? OR question_id IN
                                  (SELECT CAST(target_id AS INTEGER) FROM mission_links WHERE mission_id=? AND target_type IN ('question','node')))''',
                               (mid, mid)).fetchone()[0]
        nxt = next((f for f in forecast.get('next', []) if f.get('mission_id') == mid), None)
        if nxt:
            next_action = dict(text=nxt.get('title') or engine.tid(nxt['task_id']), href=f'/challenge/t/{nxt["task_id"]}', why=nxt.get('reason'))
        else:
            t = c.execute("SELECT id, title FROM work_tasks WHERE status='open' AND mission_id=? ORDER BY id LIMIT 1", (mid,)).fetchone()
            step = next((x['next_action'] for x in milestone_rows if x['status'] == 'open' and x['next_action']), None)
            next_action = (dict(text=t['title'], href=f'/challenge/t/{t["id"]}') if t else dict(text=step) if step else None)
        reason = c.execute('''SELECT reason, created_at, after_json FROM audit_events WHERE public=1 AND entity_type='mission' AND entity_id=?
                              AND (after_json LIKE '%"priority"%' OR after_json LIKE '%"target_share"%' OR type='mission.created') ORDER BY id DESC LIMIT 1''',
                           (str(mid),)).fetchone()
        science = [x for x in (
            c.execute("""SELECT MAX(s.updated_at) FROM work_submissions s JOIN work_tasks t ON t.id=s.task_id WHERE t.mission_id=?
                         AND s.status IN ('agent_accepted','human_accepted')""", (mid,)).fetchone()[0],
            c.execute("SELECT MAX(updated_at) FROM milestones WHERE mission_id=? AND (status<>'open' OR evidence_json<>'[]' OR failed_checks_json<>'[]')",
                      (mid,)).fetchone()[0],
            c.execute("""SELECT MAX(h.created_at) FROM node_history h JOIN mission_links l ON l.target_id=CAST(h.node_id AS TEXT)
                         AND l.target_type IN ('question','node') WHERE l.mission_id=?""", (mid,)).fetchone()[0]) if x]
        checks = c.execute("""SELECT COUNT(*) FROM work_submissions s JOIN work_tasks t ON t.id=s.task_id
                              LEFT JOIN work_submissions s2 ON s2.id=t.target_submission LEFT JOIN work_tasks t2 ON t2.id=s2.task_id
                              WHERE s.type IN ('review','replicate','redteam','rerun') AND s.status IN ('agent_accepted','human_accepted','recorded')
                              AND (t.mission_id=? OR t2.mission_id=?)""", (mid, mid)).fetchone()[0]
        decisions = []
        if m['next_decision']:
            decisions.append(dict(text=m['next_decision'], since=m['updated_at']))
        last_decided = c.execute("SELECT COALESCE(MAX(id),0) FROM audit_events WHERE entity_type='mission' AND entity_id=? AND type LIKE 'decision.recorded%'",
                                 (str(mid),)).fetchone()[0]
        for e in c.execute("""SELECT reason, after_json, created_at FROM audit_events WHERE entity_type='mission' AND entity_id=? AND type='decision.needed'
                              AND id>? ORDER BY id DESC LIMIT 5""", (str(mid), last_decided)):
            decisions.append(dict(text=e['reason'] or (json.loads(e['after_json'] or '{}') or {}).get('question') or 'A decision is needed', since=e['created_at']))
        if reason and reason['reason']:
            node['reason'] = reason['reason']
        att = mission_att.get(mid, [0, 0])
        no_work = m['status'] == 'active' and not open_tasks and not att[0]
        if no_work:
            node['op'].insert(0, dict(kind='no_work', text='No work is queued for this mission.'))
            p = node
            while p:
                p['opn'] += 1
                p = index.get(p['parent'])
        mrows.append(dict(
            id=mid, slug=m['slug'], title=m['title'], objective=m['objective'], program_id=m['program_id'], problem_id=node['problem'],
            priority=m['priority'], status=m['status'], target_share=m['target_share'], revision=m['revision'],
            actual_share=round(mh[2] / total24, 4) if total24 else None, auto_hours=round(mh[0], 2), chosen_hours=round(mh[1], 2),
            auto_hours_24h=round(mh[2], 2), chosen_hours_24h=round(mh[3], 2), open_tasks=open_tasks,
            active_attempts=att[0], stalled_attempts=att[1], last_change=max(science) if science else None,
            next_action=next_action, next_decision=m['next_decision'], decisions_needed=decisions, independent_checks=checks,
            public_reason=dict(text=reason['reason'], at=reason['created_at']) if reason and reason['reason'] else None,
            milestones=dict(done=sum(1 for x in milestone_rows if x['status'] == 'done'), total=len(milestone_rows)),
            pinned_no_work=no_work, unknown=not (mh[0] or mh[1]) and bool(node['u']),
            contributors=_contributors(c, mid), last_saved=_last_saved(c, mid)))

    prows = []
    for pid, p in programs.items():
        node = index.get('p:' + pid)
        if node:
            prows.append(dict(id=pid, title=p['title'], problem_id=p['problem_id'], weight=p['weight'], status=p['status'], area=node['parent'][2:],
                              missions=[m['id'] for m in mlist if m['program_id'] == pid], open_tasks=node['open'],
                              auto_hours=node['h'][0], chosen_hours=node['h'][1], unmeasured_claims=node['u']))
    arows = [dict(id=n['id'][2:], title=n['title'], parent_id=n['parent'] and n['parent'][2:], synthetic=n['id'].startswith('a:~'),
                  programs=[k['id'][2:] for k in children.get(n['id'], []) if k['type'] == 'program'], cross=n['cross'],
                  open_tasks=n['open'], auto_hours=n['h'][0], chosen_hours=n['h'][1]) for n in nodes if n['type'] == 'area']
    for k in ('auto_hours', 'chosen_hours', 'auto_hours_24h', 'chosen_hours_24h'):
        totals[k] = round(totals[k], 2)
    totals.update(missions_active=sum(1 for m in mrows if m['status'] == 'active'), open_tasks=sum(n['open'] for n in nodes if n['parent'] is None),
                  decisions_needed=sum(len(m['decisions_needed']) for m in mrows), pinned_no_work=sum(1 for m in mrows if m['pinned_no_work']),
                  measured=has_attempts)
    days = [(datetime.date.today() - datetime.timedelta(days=d)).isoformat() for d in range(TREND_DAYS - 1, -1, -1)]
    return dict(generated_at=now, period=dict(activity_days=ACTIVITY_DAYS, share_hours=SHARE_HOURS), areas=arows, programs=prows, missions=mrows,
                nodes=nodes, totals=totals, unmet=forecast.get('unmet', []),
                trend=[dict(day=d, auto=round(trend.get(d, [0, 0])[0], 2), chosen=round(trend.get(d, [0, 0])[1], 2)) for d in days])


def _continue_after():
    try:
        import handoffs
        return handoffs.CONTINUE_AFTER_MINUTES
    except ImportError:
        return 60


def _forecast(c):
    try:
        import dispatch
        return dispatch.forecast(c) or {}
    except Exception as exc:   # a scheduler preview must never take the portfolio down
        sys.stderr.write(f'portfolio forecast failed {exc!r}\n')
        return {}


def _contributors(c, mission_id):
    rows = []
    if _has(c, 'attempts'):
        rows += [tuple(r) for r in c.execute('''SELECT a.account_id, ac.handle, ac.anonymous FROM attempts a LEFT JOIN accounts ac ON ac.id=a.account_id
                                               WHERE a.mission_id=? ORDER BY a.id''', (mission_id,))]
    rows += [tuple(r) for r in c.execute('''SELECT s.account_id, COALESCE(ac.handle, s.handle), COALESCE(ac.anonymous, s.handle IS NULL) FROM work_submissions s
                                           JOIN work_tasks t ON t.id=s.task_id LEFT JOIN accounts ac ON ac.id=s.account_id
                                           WHERE t.mission_id=? AND s.status<>'rejected' ORDER BY s.id''', (mission_id,))]
    return _credit(rows)


def _last_saved(c, mission_id):
    """Only when and by whom: checkpoint contents stay private."""
    if not (_has(c, 'checkpoints') and _has(c, 'attempts')):
        return None
    cols = _cols(c, 'checkpoints')
    at = next((k for k in ('acknowledged_at', 'created_at', 'committed_at') if k in cols), None)
    if not at or 'attempt_id' not in cols:
        return None
    r = c.execute(f'''SELECT k.{at} at, ac.handle, ac.anonymous FROM checkpoints k JOIN attempts a ON a.id=k.attempt_id
                      LEFT JOIN accounts ac ON ac.id=a.account_id WHERE a.mission_id=? ORDER BY k.{at} DESC LIMIT 1''', (mission_id,)).fetchone()
    return dict(at=r['at'], by='anonymous' if not r['handle'] or r['anonymous'] else r['handle']) if r else None


# ---------- findings ----------

FINDINGS_DAYS = 7
FINDINGS_LIMIT = 40
FINDING_FILTERS = {'all': 'All', 'checked': 'Checked', 'waiting': 'Waiting for a check', 'ruled_out': 'Ruled out'}
STATUS_TEXT = {'agent_accepted': 'Checked by an agent', 'human_accepted': 'Checked by a person', 'unreviewed': 'Waiting for a check',
               'changes_requested': 'Sent back', 'rejected': 'Not accepted'}
OUTCOME_FIELD = {'audit': 'verdict', 'redteam': 'verdict', 'test': 'outcome', 'replicate': 'outcome', 'rerun': 'conclusion'}
RULED_OUT = {('audit', 'not_supported'), ('redteam', 'contradicted'), ('test', 'falsified'), ('replicate', 'not_reproduced')}


def _clip(text, n):
    text = re.sub(r'\s+', ' ', str(text or '')).strip()
    return text if len(text) <= n else text[:n - 1].rstrip() + '…'


def _first(r, key):
    v = r.get(key)
    return next((str(x.get('finding') or x.get('point') or '') if isinstance(x, dict) else str(x) for x in v if x), '') if isinstance(v, list) else ''


def _report_line(report):
    for line in (report or '').splitlines():
        line = re.sub(r'[*_`>#]+', '', line).strip(' -')
        if len(line) > 20:
            return line
    return ''


def _headline(kind, r, report):
    """(headline, detail) for one result, in the words its author used."""
    g = lambda k: str(r.get(k) or '').strip()
    pairs = {
        'map': (g('summary'), _first(r, 'open_questions') and 'Open question: ' + _first(r, 'open_questions')),
        'catalogue': (g('summary') or _first(r, 'resources'), ''),
        'audit': (g('claim'), _first(r, 'findings')),
        'hypothesize': (g('statement'), g('cheapest_test') and 'How to test: ' + g('cheapest_test')),
        'redteam': (_first(r, 'reasons'), g('test_plan') and 'How to test: ' + g('test_plan')),
        'test': (g('decisive_result'), ''),
        'replicate': (g('observed'), g('robustness_variation')),
        'rerun': (g('after'), g('what_changed')),
        'design': (g('system'), g('supports') and 'Supports it if: ' + g('supports')),
        'build': (f"{g('name')}: {g('description')}".strip(': '), g('how_to_use')),
        'synthesize': (g('summary'), _first(r, 'next_priorities') and 'Next: ' + _first(r, 'next_priorities')),
        'scout': (g('reason'), ''),
    }
    head, detail = pairs.get(kind, ('', ''))
    return _clip(head or _report_line(report) or wt.TYPES.get(kind, {}).get('label', kind), 260), _clip(detail, 220)


def _bucket(status, ruled_out):
    if ruled_out:
        return 'ruled_out'
    return 'checked' if status in engine.ACCEPTED else 'waiting' if status == 'unreviewed' else 'other'


FINDINGS_SQL = """SELECT s.id, s.type, s.status, s.result_json, s.report_md, s.created_at, COALESCE(ac.handle, s.handle) handle,
       COALESCE(ac.anonymous, s.handle IS NULL) anon, t.mission_id, mi.slug, mi.title mission_title
  FROM work_submissions s JOIN work_tasks t ON t.id=s.task_id JOIN programs p ON p.id=t.program_id
  LEFT JOIN accounts ac ON ac.id=s.account_id LEFT JOIN missions mi ON mi.id=t.mission_id
 WHERE s.type<>'review' AND s.status<>'recorded' {where} ORDER BY s.id DESC LIMIT 3000"""


def findings(c, scopes=None, mission_id=None, show='all', limit=FINDINGS_LIMIT):
    """Results newest first with a one-line summary, plus counts for the last FINDINGS_DAYS days.
    scopes limits a steward to their problem areas; mission_id limits to one mission's tasks and linked submissions."""
    where, args = [], []
    if scopes is not None:
        if not scopes:
            return dict(items=[], counts=dict(new=0, checked=0, waiting=0, ruled_out=0), days=FINDINGS_DAYS, show=show)
        where.append(f'p.problem_id IN ({",".join("?" * len(scopes))})')
        args += sorted(scopes)
    if mission_id is not None:
        where.append("""(t.mission_id=? OR s.id IN (SELECT CAST(target_id AS INTEGER) FROM mission_links
                         WHERE mission_id=? AND target_type='submission'))""")
        args += [mission_id, mission_id]
    sql = FINDINGS_SQL.format(where=''.join(' AND ' + w for w in where))
    cutoff = engine.ago(days=FINDINGS_DAYS)
    counts, items = dict(new=0, checked=0, waiting=0, ruled_out=0), []
    for r in c.execute(sql, args):
        try:
            res = json.loads(r['result_json'] or '{}')
        except ValueError:
            res = {}
        res = res if isinstance(res, dict) else {}
        outcome = str(res.get(OUTCOME_FIELD.get(r['type'], ''), '') or '')
        bucket = _bucket(r['status'], (r['type'], outcome) in RULED_OUT)
        recent = r['created_at'] >= cutoff
        if recent:
            counts['new'] += 1
            if bucket in counts:
                counts[bucket] += 1
        if len(items) >= limit:
            if not recent:
                break
            continue
        if show != 'all' and bucket != show:
            continue
        head, detail = _headline(r['type'], res, r['report_md'])
        items.append(dict(id=r['id'], ref=engine.wid(r['id']), kind=r['type'], label=wt.TYPES.get(r['type'], {}).get('label', r['type']),
                          status=r['status'], status_text=STATUS_TEXT.get(r['status'], r['status']), bucket=bucket,
                          outcome=outcome.replace('_', ' '), headline=head, detail=detail, at=r['created_at'],
                          by='anonymous' if r['anon'] or not r['handle'] else r['handle'],
                          mission=dict(slug=r['slug'], title=r['mission_title']) if r['slug'] else None))
    return dict(items=items, counts=counts, days=FINDINGS_DAYS, show=show)


def milestone_progress(c):
    """{mission_id: (done, total)} counting milestones that weren't dropped."""
    return {r[0]: (r[1], r[2]) for r in c.execute("""SELECT mission_id, SUM(status='done'), SUM(status<>'dropped') FROM milestones
                                                     GROUP BY mission_id""")}


def _progress_html(done, total):
    if not total:
        return '<span class="muted">No milestones</span>'
    return (f'<span class="fd-progress" role="img" aria-label="{done} of {total} milestones done"><span style="width:{done / total:.0%}"></span></span>'
            f' {done} of {total}')


def findings_html(data, mission_links=True, filter_href=None):
    k = data['counts']
    summary = (f'<p class="fd-summary">Last {data["days"]} days: <b>{k["new"]}</b> new · <b>{k["checked"]}</b> checked · '
               f'<b>{k["waiting"]}</b> waiting for a check · <b>{k["ruled_out"]}</b> ruled out</p>')
    tabs = ''
    if filter_href:
        current = ' aria-current="true"'
        tabs = '<nav class="fd-tabs" aria-label="Filter findings">' + ''.join(
            f'<a href="{filter_href(key)}"{current if key == data["show"] else ""}>{E(label)}</a>' for key, label in FINDING_FILTERS.items()) + '</nav>'
    rows = []
    for f in data['items']:
        tags = [f'<span class="badge">{E(f["label"])}</span>', f'<span class="badge fd-{f["bucket"]}">{E(f["status_text"])}</span>']
        if f['bucket'] == 'ruled_out':
            tags.append('<span class="badge fd-ruled_out">Ruled out</span>')
        elif f['outcome']:
            tags.append(f'<span class="badge">{E(f["outcome"].capitalize())}</span>')
        where = (f' · <a href="/science/missions/{E(urllib.parse.quote(f["mission"]["slug"]))}">{E(f["mission"]["title"])}</a>'
                 if mission_links and f['mission'] else '')
        rows.append(f'''<li class="fd-item"><div class="fd-tags">{" ".join(tags)}</div>
<p class="fd-head"><a href="/science/{engine.wid(f["id"])}">{E(f["headline"])}</a></p>{f'<p class="fd-detail">{E(f["detail"])}</p>' if f["detail"] else ''}
<p class="fd-meta"><a href="/science/{engine.wid(f["id"])}">{f["ref"]}</a> · {E(f["by"])} · {_when(f["at"])[:10]}{where}</p></li>''')
    empty = '<p class="muted">Nothing here yet.</p>' if data['show'] != 'all' else '<p class="muted">No results yet. They appear here as soon as an agent submits one.</p>'
    return f'{summary}{tabs}' + (f'<ol class="fd-list">{"".join(rows)}</ol>' if rows else empty)


# ---------- snapshot store ----------

def cursor(c):
    parts = [mission_events.latest_id(c), c.execute('SELECT COALESCE(MAX(id),0) FROM work_events').fetchone()[0]]
    if _has(c, 'attempt_intervals'):
        parts.append(c.execute('SELECT COALESCE(MAX(id),0) FROM attempt_intervals').fetchone()[0])
    return ':'.join(map(str, parts))


_rebuild = threading.Lock()


def current(c, fresh=False):
    """The full private snapshot, rebuilt when the cursor moved. Falls back to the last good one if the rebuild fails.
    Readers never rebuild side by side: while one does, the rest get the last good snapshot."""
    if fresh:
        return _build_and_store(c, _stored(c))
    row = _stored(c)
    if row and _usable(c, row):
        return json.loads(row['body_json'])
    if not _rebuild.acquire(blocking=row is None):
        return json.loads(row['body_json'])
    try:
        row = _stored(c)   # another request may have finished while this one got here
        if row and _usable(c, row):
            return json.loads(row['body_json'])
        return _build_and_store(c, row)
    finally:
        _rebuild.release()


def _stored(c):
    return c.execute("SELECT * FROM portfolio_snapshots WHERE key='all'").fetchone()


def _usable(c, row):
    age = _seconds_since(row['built_at'])
    return age < MIN_SECONDS or (age < STALE_SECONDS and row['cursor'] == cursor(c))


def _build_and_store(c, row):
    key = cursor(c)
    try:
        data = build(c)
    except sqlite3.OperationalError as exc:
        if not row:
            raise
        data = json.loads(row['body_json'])
        data['degraded'] = f'Showing the view from {row["built_at"][:16].replace("T", " ")} UTC; the latest read failed ({exc}).'
        return data
    data['cursor'] = key
    try:
        c.execute("INSERT OR REPLACE INTO portfolio_snapshots(key,cursor,built_at,body_json) VALUES('all',?,?,?)",
                  (key, data['generated_at'], json.dumps(data, ensure_ascii=False, separators=(',', ':'))))
        c.commit()
    except sqlite3.OperationalError:
        pass   # someone else is writing; the next read stores it
    return data


def refresh(c):
    """Rebuild now (call after a batch of changes)."""
    return current(c, fresh=True)


def _strip(d):
    return {k: v for k, v in d.items() if k not in PRIVATE}


def project(data, scopes=None, public=False):
    data = json.loads(json.dumps(data))
    if scopes is not None:
        scopes = set(scopes)
        keep = {n['id'] for n in data['nodes'] if n['type'] != 'area' and n.get('problem') in scopes}
        parents = {n['id']: n['parent'] for n in data['nodes']}
        for nid in list(keep):
            p = parents.get(nid)
            while p and p not in keep:
                keep.add(p)
                p = parents.get(p)
        data['nodes'] = [n for n in data['nodes'] if n['id'] in keep]
        data['missions'] = [m for m in data['missions'] if m['problem_id'] in scopes]
        data['programs'] = [p for p in data['programs'] if p['problem_id'] in scopes]
        data['areas'] = [a for a in data['areas'] if 'a:' + a['id'] in keep]
        t = data['totals']
        t.update(missions_active=sum(1 for m in data['missions'] if m['status'] == 'active'),
                 open_tasks=sum(p['open_tasks'] for p in data['programs']),
                 decisions_needed=sum(len(m['decisions_needed']) for m in data['missions']),
                 pinned_no_work=sum(1 for m in data['missions'] if m['pinned_no_work']),
                 auto_hours=round(sum(p['auto_hours'] for p in data['programs']), 2),
                 chosen_hours=round(sum(p['chosen_hours'] for p in data['programs']), 2))
        data['unmet'] = [u for u in data.get('unmet', []) if any(m['id'] == u.get('mission_id') for m in data['missions'])]
    if public:
        data['missions'] = [_strip(m) for m in data['missions']]
        data['nodes'] = [_strip(n) for n in data['nodes']]
        data['totals'] = {k: v for k, v in data['totals'].items() if k not in ('active_attempts', 'stalled_attempts', 'decisions_needed')}
        data.pop('unmet', None)
        data.pop('cursor', None)
    return data


def snapshot(c, scopes=None, public=False, fresh=False):
    """Bounded materialized view: {"generated_at", "areas": [...], "missions": [{id, slug, title, program_id, problem_id, priority,
    status, target_share, actual_share, auto_hours, chosen_hours, open_tasks, active_attempts, stalled_attempts, last_change,
    next_action, decisions_needed}], "programs": [...], "totals": {...}, "nodes": [...], "trend": [...]}. scopes limits to problem
    ids; public strips private fields."""
    return project(current(c, fresh), scopes, public)


def public_events(c, after=0, limit=200):
    out = mission_events.read(c, after, public_only=True, limit=limit)

    def clean(v):
        if isinstance(v, dict):
            return {k: clean(x) for k, x in v.items() if not SECRET_KEYS.search(k)}
        return [clean(x) for x in v] if isinstance(v, list) else v
    events = [dict(id=e['id'], type=e['type'], actor=e['actor'], entity=[e['entity_type'], e['entity_id']], revision=e['revision'],
                   reason=e['reason'], before=clean(e['before']), after=clean(e['after']), at=e['created_at']) for e in out['events']]
    return dict(events=events, next_cursor=out['next_cursor'])


# ---------- public mission page ----------

STATUS_WORDS = {'active': 'Active', 'paused': 'Paused', 'done': 'Done', 'stopped': 'Stopped'}
RELATION_WORDS = {'ancestry': 'Builds on', 'prerequisite': 'Needs first', 'evidence': 'Evidence', 'context': 'Context'}


def _when(stamp):
    return E((stamp or '')[:16].replace('T', ' ')) + (' UTC' if stamp and len(stamp) > 10 else '')


def _paras(text):
    return ''.join(f'<p>{E(p)}</p>' for p in (text or '').split('\n\n') if p.strip())


def _link_target(c, l):
    t, i = l['target_type'], l['target_id']
    if t in ('question', 'node') and i.isdigit():
        r = c.execute('SELECT title, kind FROM nodes WHERE id=?', (int(i),)).fetchone()
        return f'/science/{engine.nid(int(i))}', engine.nid(int(i)), r['title'] if r else ''
    if t == 'submission' and i.isdigit():
        return f'/science/{engine.wid(int(i))}', engine.wid(int(i)), ''
    if t == 'task' and i.isdigit():
        r = c.execute('SELECT title FROM work_tasks WHERE id=?', (int(i),)).fetchone()
        return f'/challenge/t/{i}', engine.tid(int(i)), r['title'] if r else ''
    if t == 'mission' and i.isdigit():
        m = ms.mission(c, int(i))
        return (f'/science/missions/{m["slug"]}', 'Mission', m['title']) if m else ('#', 'Mission', '')
    if t == 'program':
        r = c.execute('SELECT problem_id, title FROM programs WHERE id=?', (i,)).fetchone()
        return (f'/challenge/p/{r["problem_id"]}', 'Program', r['title']) if r else ('#', 'Program', i)
    return '#', t, i


def _evidence_item(v):
    if isinstance(v, dict):
        url, label = v.get('url') or v.get('href'), v.get('label') or v.get('title') or v.get('note') or v.get('url') or ''
    else:
        url, label = (v if isinstance(v, str) and v.startswith(('http://', 'https://', '/')) else None), str(v)
    if url and url.startswith(('http://', 'https://', '/challenge/')):
        return f'<a class="inline" href="{E(url)}">{E(label)}</a>'
    return E(label)


def mission_page(c, slug):
    m = ms.mission(c, slug)
    if not m:
        return None
    data = snapshot(c, public=True)
    row = next((x for x in data['missions'] if x['id'] == m['id']), {})
    index = {n['id']: n for n in data['nodes']}
    crumbs, p = [], index.get('m:' + m['slug'], {}).get('parent')
    while p and p in index:
        crumbs.append(f'<a href="/science?focus={urllib.parse.quote(p)}">{E(index[p]["title"])}</a>')
        p = index[p]['parent']
    crumbs = ' › '.join(['<a href="/science">Tree</a>'] + crumbs[::-1])
    stones = ms.milestones(c, m['id'])
    done, total = sum(x['status'] == 'done' for x in stones), sum(x['status'] != 'dropped' for x in stones)
    milestones = []
    for x in stones:
        ev = ''.join(f'<li>{_evidence_item(v)}</li>' for v in x['evidence'])
        failed = ''.join(f'<li>{_evidence_item(v)}</li>' for v in x['failed_checks'])
        milestones.append(f'''<li class="ms-{E(x["status"])}"><div class="ms-head"><span class="tag">{E(x["status"].capitalize())}</span><h3>{E(x["title"])}</h3></div>
          {f'<p><b>Evidence needed:</b> {E(x["required_evidence"])}</p>' if x["required_evidence"] else ''}
          {f'<p><b>Evidence so far</b></p><ul>{ev}</ul>' if ev else ''}
          {f'<p><b>Checks that failed</b></p><ul>{failed}</ul>' if failed else ''}
          {f'<p><b>Next:</b> {E(x["next_action"])}</p>' if x["next_action"] and x["status"] == "open" else ''}</li>''')
    found = findings(c, mission_id=m['id'], limit=20)
    links = {}
    for l in ms.links(c, m['id']):
        href, ref, title = _link_target(c, l)
        links.setdefault(l['relation'], []).append(f'<li><a class="inline" href="{E(href)}">{E(ref)}</a> {E(title)}{" — " + E(l["note"]) if l["note"] else ""}</li>')
    link_html = ''.join(f'<h3>{RELATION_WORDS.get(k, k)}</h3><ul>{"".join(v)}</ul>' for k, v in links.items())
    credit = row.get('contributors') or dict(named=[], anonymous=0)
    names = [E(n) for n in credit['named']] + (['anonymous'] if credit['anonymous'] == 1 else [f'{credit["anonymous"]} anonymous contributors'] if credit['anonymous'] else [])
    saved = row.get('last_saved')
    hours = row.get('auto_hours', 0) + row.get('chosen_hours', 0)
    hours_text = (f'{hours:.1f} agent-hours in the last {ACTIVITY_DAYS} days' if hours else
                  f'Agent time unknown for the last {ACTIVITY_DAYS} days' if row.get('unknown') else f'No agent time in the last {ACTIVITY_DAYS} days')
    reason = row.get('public_reason')
    join = f'/challenge/account?mission={urllib.parse.quote(m["slug"])}'
    facts = [f'<span class="tag pri-{E(m["priority"])}">{E(m["priority"])} · {E(PRIORITY_LABELS.get(m["priority"], ""))}</span>',
             f'<span class="tag">{E(STATUS_WORDS.get(m["status"], m["status"]))}</span>']
    if m['target_share'] is not None:
        facts.append(f'<span>Target: {m["target_share"]:.0%} of agent time Longevidence routes</span>')
    return f'''<article class="mission-page">
<nav class="crumbs" aria-label="Location">{crumbs}</nav>
<header class="mission-head"><h1>{E(m["title"])}</h1><p class="lead">{E(m["objective"])}</p>
<p class="mission-facts">{" ".join(facts)}</p>
{f'<p class="mission-why"><b>Why this priority:</b> {E(reason["text"])} <span class="muted">({_when(reason["at"])[:10]})</span></p>' if reason else ''}
<p><a class="button" href="{join}">Work on this mission</a> <a class="text-link" href="/science?focus={urllib.parse.quote("m:" + m["slug"])}">See it on the tree</a></p></header>
<section class="mission-grid">
<div>{f'<h2 class="h-small">Brief</h2>{_paras(m["brief"])}' if m["brief"] else ''}
{f'<h2 class="h-small">What counts as success</h2>{_paras(m["success_criteria"])}' if m["success_criteria"] else ''}
{f'<h2 class="h-small">What would falsify it</h2>{_paras(m["disproof_criteria"])}' if m["disproof_criteria"] else ''}
{f'<h2 class="h-small">Next decision</h2><p>{E(m["next_decision"])}</p>' if m["next_decision"] else ''}
<h2 class="h-small">Findings</h2>{findings_html(found, mission_links=False)}
<h2 class="h-small">Milestones</h2>{f'<p class="ms-progress">{_progress_html(done, total)} milestones done</p>' if total else ''}{f'<ol class="milestones">{"".join(milestones)}</ol>' if milestones else '<p class="muted">No milestones yet.</p>'}
{f'<h2 class="h-small">Linked records</h2><div class="mission-links">{link_html}</div>' if link_html else ''}</div>
<aside class="mission-side">
<h2 class="h-small">Work</h2><ul>
<li>{row.get("open_tasks", 0)} open task{"" if row.get("open_tasks") == 1 else "s"}</li>
<li>{E(hours_text)}{f" ({row['chosen_hours']:.1f} h chosen by donors)" if row.get("chosen_hours") else ""}</li>
<li>{row.get("independent_checks", 0)} independent check{"" if row.get("independent_checks") == 1 else "s"}</li>
{f'<li>Last change to the evidence: {_when(row["last_change"])}</li>' if row.get("last_change") else ''}
{f'<li>Last saved at {_when(saved["at"])} by {E(saved["by"])}</li>' if saved else ''}
</ul>
<h2 class="h-small">Contributors</h2><p>{", ".join(names) if names else "No one yet. Be the first."}</p>
<p class="muted">Revision {m["revision"]} · <a class="inline" href="/challenge/api/map/landscape">Map data (JSON)</a></p>
</aside></section></article>'''


# ---------- admin portfolio ----------

SORTS = {'name': lambda r: r['title'].lower(), 'priority': lambda r: r.get('prio', 9), 'target': lambda r: -(r.get('target') or 0),
         'hours': lambda r: -(r['auto'] + r['chosen']), 'open': lambda r: -r['open'], 'change': lambda r: r.get('change') or '',
         'decisions': lambda r: -r.get('decisions', 0), 'stalled': lambda r: -r.get('stalled', 0)}


def _who(h, c):
    """(account, scopes) for a signed-in admin (scopes None = everything) or steward (their problem ids), else (account, False)."""
    import accounts
    sess = accounts.session(c, h.cookie('lc_user'))
    if not sess:
        legacy = getattr(h, 'admin_session', lambda c: None)(c)
        if legacy and legacy.get('scopes') == ['*']:
            return legacy, None
        return None, False
    if hasattr(accounts, 'scopes') and sess['role'] in ('admin', 'steward'):
        scopes = accounts.scopes(c, sess)
        return sess, None if scopes is None else set(scopes)
    if sess['role'] == 'admin':
        return sess, None
    if sess['role'] == 'steward':
        if hasattr(accounts, 'areas'):
            return sess, set(accounts.areas(c, sess['id']))
        if _has(c, 'account_areas'):
            return sess, {r[0] for r in c.execute('SELECT problem_id FROM account_areas WHERE account_id=?', (sess['id'],))}
        return sess, set()
    return sess, False


def _bar(value, top, cls, width=80):
    w = 0 if not top else max(2, round(width * min(value, top) / top)) if value else 0
    return f'<svg class="pf-bar" width="{width}" height="8" aria-hidden="true"><rect class="pf-bar-bg" width="{width}" height="8" rx="4"/><rect class="{cls}" width="{w}" height="8" rx="4"/></svg>'


def _trend_chart(trend):
    days = len(trend)
    top = max([d['auto'] + d['chosen'] for d in trend] + [1])
    W, H, P = 960, 200, 34
    step = (W - P) / days
    bars, labels = [], []
    for i, d in enumerate(trend):
        x = P + i * step + 3
        bw = max(4, step - 6)
        ha = (H - 30) * d['auto'] / top
        hc = (H - 30) * d['chosen'] / top
        tip = f'{d["day"]}: {d["auto"]:.1f} h auto-routed, {d["chosen"]:.1f} h chosen'
        bars.append(f'<g class="pf-day"><title>{tip}</title><rect class="pf-hit" x="{x - 3:.1f}" y="0" width="{step:.1f}" height="{H - 18}"/>'
                    + (f'<rect class="pf-auto" x="{x:.1f}" y="{H - 20 - ha:.1f}" width="{bw:.1f}" height="{ha:.1f}" rx="2"/>' if ha else '')
                    + (f'<rect class="pf-chosen" x="{x:.1f}" y="{H - 22 - ha - hc:.1f}" width="{bw:.1f}" height="{hc:.1f}" rx="2"/>' if hc else '') + '</g>')
        if i % 2 == 0 or i == days - 1:
            labels.append(f'<text x="{x + bw / 2:.1f}" y="{H - 4}" text-anchor="middle">{d["day"][5:]}</text>')
    grid = ''.join(f'<line x1="{P}" x2="{W}" y1="{H - 20 - (H - 30) * f:.1f}" y2="{H - 20 - (H - 30) * f:.1f}"/><text x="{P - 6}" y="{H - 16 - (H - 30) * f:.1f}" text-anchor="end">{top * f:.{0 if top >= 10 else 1}f}</text>'
                   for f in (0, .5, 1))
    rows = ''.join(f'<tr><td>{d["day"]}</td><td>{d["auto"]:.1f}</td><td>{d["chosen"]:.1f}</td></tr>' for d in trend)
    return (f'<svg class="pf-trend" viewBox="0 0 {W} {H}" role="img" aria-label="Agent-hours per day for {days} days, auto-routed and chosen by donors">'
            f'<g class="pf-grid">{grid}</g>{"".join(bars)}<g class="pf-axis">{"".join(labels)}</g></svg>'
            '<p class="pf-legend"><span class="k-auto"></span>Auto-routed (counts toward shares) <span class="k-chosen"></span>Chosen by donors</p>'
            f'<details class="pf-table"><summary>Table</summary><table><thead><tr><th>Day</th><th>Auto h</th><th>Chosen h</th></tr></thead><tbody>{rows}</tbody></table></details>')


def _tree_rows(data, sort, desc):
    index = {n['id']: n for n in data['nodes']}
    by_m = {m['slug']: m for m in data['missions']}
    kids = {}
    for n in data['nodes']:
        if n['type'] in ('area', 'program', 'mission'):
            kids.setdefault(n['parent'], []).append(n)
    out = []

    def info(n):
        m = by_m.get(n.get('mission'))
        return dict(n=n, m=m, title=n['title'], auto=(m['auto_hours'] if m else n['h'][0]), chosen=(m['chosen_hours'] if m else n['h'][1]),
                    open=(m['open_tasks'] if m else n['open']), prio=['P0', 'P1', 'P2', 'watch'].index(m['priority']) if m else 9,
                    target=m['target_share'] if m else None, change=m['last_change'] if m else None,
                    decisions=len(m['decisions_needed']) if m else 0, stalled=n['att'][1] if 'att' in n else 0)

    def walk(parent, depth):
        rows = [info(n) for n in kids.get(parent, [])]
        rows.sort(key=SORTS.get(sort, SORTS['name']), reverse=desc)
        for r in rows:
            out.append((depth, r))
            walk(r['n']['id'], depth + 1)
    walk(None, 0)
    return out, index


def admin_page(c, who, scopes, query, csrf, notice=''):
    data = snapshot(c, scopes)
    sort = (query.get('sort') or ['name'])[0]
    sort = sort if sort in SORTS else 'name'
    desc = (query.get('dir') or [''])[0] == 'desc'
    rows, index = _tree_rows(data, sort, desc)
    t = data['totals']
    progress = milestone_progress(c)
    show = (query.get('findings') or ['all'])[0]
    show = show if show in FINDING_FILTERS else 'all'
    found = findings(c, scopes, show=show)
    top = max([r['auto'] + r['chosen'] for _, r in rows] + [1])

    def head(key, label):
        d = 'asc' if sort == key and desc else 'desc' if sort == key else ('asc' if key in ('name', 'priority', 'change') else 'desc')
        cur = f' aria-sort="{"descending" if desc else "ascending"}"' if sort == key else ''
        return f'<th scope="col"{cur}><a href="?sort={key}&amp;dir={d}">{label}</a></th>'
    trs = []
    for depth, r in rows:
        n, m = r['n'], r['m']
        kind = n['type']
        name = (f'<a href="?mission={E(m["slug"])}#steer">{E(n["title"])}</a>' if m else
                f'<a href="/science?focus={E(urllib.parse.quote(n["id"]))}">{E(n["title"])}</a>')
        flags = []
        if m and m['pinned_no_work']:
            flags.append('<span class="badge pf-warn">No work queued</span>')
        if m and m['status'] == 'paused':
            flags.append('<span class="badge">Paused</span>')
        if m and m['decisions_needed']:
            flags.append(f'<span class="badge pf-ask">{len(m["decisions_needed"])} decision{"s" if len(m["decisions_needed"]) > 1 else ""}</span>')
        hours = r['auto'] + r['chosen']
        unknown = not hours and n['u']
        hours_cell = ('<span class="pf-unknown" title="Claims with no measured time">unknown</span>' if unknown else
                      f'{_bar(r["auto"], top, "pf-auto")} {r["auto"]:.1f} / {r["chosen"]:.1f}')
        target = f'{m["target_share"]:.0%}' if m and m['target_share'] is not None else '—'
        actual = f'{m["actual_share"]:.0%}' if m and m['actual_share'] is not None else '—'
        nxt = m and m['next_action']
        nxt_html = (f'<a href="{E(nxt["href"])}">{E(nxt["text"][:70])}</a>' if nxt and nxt.get('href') else E((nxt or {}).get('text', '')[:70])) if m else ''
        trs.append(f'''<tr class="pf-{kind}{' pf-nowork' if m and m['pinned_no_work'] else ''}" aria-level="{depth + 1}">
<th scope="row" class="pf-name pf-d{min(depth, 4)}"><span class="pf-kind">{kind}</span> {name} {" ".join(flags)}</th>
<td>{E(m["priority"]) if m else E(n.get("pri") or "")}</td><td>{target} <span class="muted">/ {actual}</span></td><td class="pf-hours">{hours_cell}</td>
<td>{r["open"]}</td><td>{_when(r["change"])[:16] if r["change"] else '<span class="muted">—</span>'}</td><td class="pf-next">{nxt_html}</td>
<td class="pf-ms">{_progress_html(*progress.get(m["id"], (0, 0))) if m else ''}</td><td>{m["independent_checks"] if m else ''}</td><td>{n["att"][1] or ''}</td><td>{r["decisions"] or ''}</td></tr>''')
    nowork = [m for m in data['missions'] if m['pinned_no_work']]
    alert = ''
    if nowork:
        alert = ('<div class="pf-alert" role="alert"><b>' + (f'{len(nowork)} active missions have' if len(nowork) > 1 else 'An active mission has') +
                 ' no work queued.</b> ' + ', '.join(f'<a href="?mission={E(m["slug"])}#steer">{E(m["title"])}</a>' for m in nowork) +
                 '. Add a step, link a question with open tasks, or pause it.</div>')
    if data.get('degraded'):
        alert += f'<div class="pf-alert pf-degraded" role="status">{E(data["degraded"])}</div>'
    if scopes is None:
        import accounts
        waiting = len(accounts.steward_requests(c, 'pending'))
        if waiting:
            alert += (f'<div class="pf-alert" role="status"><b>{waiting} steward request{"s" if waiting > 1 else ""} waiting.</b> '
                      '<a href="/challenge/admin#stewards">Approve or decline them on the desk</a>.</div>')
    decisions = ''.join(f'<a href="?mission={E(m["slug"])}#steer"><span><b>{E(m["title"])}</b><small>{E(d["text"])} · since {_when(d["since"])[:10]}</small></span></a>'
                        for m in data['missions'] for d in m['decisions_needed'])
    unmet = ''.join(f'<li>{E(str(u.get("reason") or u))}</li>' for u in data.get('unmet', [])[:10])
    mission = (query.get('mission') or [''])[0]
    steer = _steer_card(c, data, mission, csrf) if mission else ''
    scope_note = 'all areas' if scopes is None else ('problems ' + ', '.join(sorted(scopes)) if scopes else 'no areas yet')
    hours_total = t['auto_hours'] + t['chosen_hours']
    return f'''<div class="pf-shell">
<aside class="pf-side" aria-label="Portfolio sections">
<p class="pf-side-title">Research director</p>
<nav><a href="#overview">Overview</a><a href="#findings">Findings</a><a href="#tree">Areas and missions</a><a href="#decisions">Decisions</a>{'<a href="#steer">Steer</a>' if steer else ''}</nav>
<p class="pf-side-title">Elsewhere</p>
<nav><a href="/challenge/admin/live">Live dashboard</a><a href="/science">Research tree</a><a href="/challenge/steer/">Research director guide</a><a href="/challenge/admin">Admin desk</a></nav>
</aside>
<div class="pf-main">
<div class="page-head" id="overview"><div><h1>Portfolio</h1><p>Signed in as <b>{E(who["handle"])}</b> · {E(scope_note)} · updated {_when(data["generated_at"])}</p></div></div>
{notice}{alert}
<div class="pf-cards">
<div class="ui-card pf-stat"><p>Agent-hours, last {ACTIVITY_DAYS} days</p><b>{hours_total:.1f}</b><small>{t["auto_hours"]:.1f} auto-routed · {t["chosen_hours"]:.1f} chosen{f' · {t["unmeasured_claims"]} claims unmeasured' if t.get("unmeasured_claims") else ''}</small></div>
<div class="ui-card pf-stat"><p>Active missions</p><b>{t["missions_active"]}</b><small>{t["pinned_no_work"]} with no work queued</small></div>
<div class="ui-card pf-stat"><p>Decisions waiting</p><b>{t["decisions_needed"]}</b><small>for a person to make</small></div>
<div class="ui-card pf-stat"><p>Agents working</p><b>{t.get("active_attempts", 0)}</b><small>{t.get("stalled_attempts", 0)} stalled</small></div>
</div>
<section class="ui-card" id="findings"><div class="ui-card-head"><h2 class="ui-card-title">Findings</h2>
<p class="ui-card-desc">What agents found, newest first. Open one to read the full result and its sources.</p></div>
<div class="ui-card-body">{findings_html(found, filter_href=lambda key: f"?findings={key}#findings")}</div></section>
<section class="ui-card pf-chart"><div class="ui-card-head"><h2 class="ui-card-title">Agent-hours per day</h2><p class="ui-card-desc">Measured from heartbeats and progress, last {TREND_DAYS} days.</p></div>
<div class="ui-card-body">{_trend_chart(data["trend"])}</div></section>
<section class="ui-card" id="tree"><div class="ui-card-head"><h2 class="ui-card-title">Areas, programs and missions</h2>
<p class="ui-card-desc">Hours are auto-routed / chosen in the last {ACTIVITY_DAYS} days. Target and actual are shares of auto-routed time in the last {SHARE_HOURS} hours. Sort by any column.</p></div>
<div class="pf-scroll"><table class="pf-tree"><thead><tr>{head("name", "Name")}{head("priority", "Priority")}{head("target", "Target / actual")}{head("hours", "Hours auto / chosen")}{head("open", "Open tasks")}{head("change", "Last scientific change")}<th scope="col">Next action</th><th scope="col">Milestones</th><th scope="col">Checks</th>{head("stalled", "Stalled")}{head("decisions", "Decisions")}</tr></thead>
<tbody>{"".join(trs) or '<tr><td colspan="11">No areas or programs yet.</td></tr>'}</tbody></table></div></section>
<section class="ui-card" id="decisions"><div class="ui-card-head"><h2 class="ui-card-title">Decisions waiting for a person</h2></div>
{f'<div class="list">{decisions}</div>' if decisions else '<div class="ui-card-body"><p class="muted">None right now.</p></div>'}
{f'<div class="ui-card-body"><h3 class="ui-card-title">Unmet demand</h3><ul>{unmet}</ul></div>' if unmet else ''}</section>
{steer}
</div></div>'''


def _steer_card(c, data, slug, csrf, values=None):
    m = next((x for x in data['missions'] if x['slug'] == slug), None)
    if not m:
        return '<div class="pf-alert" role="alert">That mission is outside your areas or does not exist.</div>'
    full = ms.mission(c, m['id'])
    v = values or {}
    opts = ''.join(f'<option value="{p}"{" selected" if (v.get("priority") or full["priority"]) == p else ""}>{p} · {PRIORITY_LABELS[p]}</option>' for p in ms.PRIORITIES)
    share = v.get('target_share', '' if full['target_share'] is None else f'{full["target_share"] * 100:g}')
    hidden = f'<input type="hidden" name="csrf" value="{E(csrf)}"><input type="hidden" name="mission" value="{E(full["slug"])}"><input type="hidden" name="revision" value="{full["revision"]}">'
    pause = 'resume' if full['status'] == 'paused' else 'pause'
    mine = set(gl.linked(c, 'mission', full['slug']))
    boxes = ''.join(f'<label class="pf-check"><input type="checkbox" name="goal" value="{E(g["id"])}"{" checked" if g["id"] in mine else ""}> {E(g["title"])}</label>'
                    for g in gl.goals(c))
    goal_form = (f'''<form method="post" action="/challenge/admin/portfolio/preview">{hidden}<input type="hidden" name="action" value="goals">
<fieldset class="pf-goals"><legend>Goals</legend><p class="muted">Questions this mission works on show under these goals in the research tree.</p>{boxes}</fieldset>
<input type="hidden" name="reason" value="Goals set from the portfolio"><button class="btn btn-outline" type="submit">Preview goals</button></form>''' if boxes else '')
    return f'''<section class="ui-card" id="steer"><div class="ui-card-head"><h2 class="ui-card-title">Steer: {E(full["title"])}</h2>
<p class="ui-card-desc">Revision {full["revision"]} · {E(full["status"])} · <a href="/science/missions/{E(full["slug"])}">public page</a>. Every change is previewed first and logged with your reason.</p></div>
<div class="ui-card-body">
<form method="post" action="/challenge/admin/portfolio/preview" class="pf-form">{hidden}<input type="hidden" name="action" value="steer">
<div class="pf-fields"><div><label for="pf-pri">Priority</label><select id="pf-pri" name="priority" class="input">{opts}</select></div>
<div><label for="pf-share">Target share of auto-routed hours (%)</label><input id="pf-share" name="target_share" type="number" min="0" max="100" step="1" value="{E(str(share))}"></div></div>
<label for="pf-brief">Brief</label><textarea id="pf-brief" name="brief" rows="5">{E(v.get("brief", full["brief"]))}</textarea>
<label for="pf-next">Next decision</label><input id="pf-next" name="next_decision" value="{E(v.get("next_decision", full["next_decision"] or ""))}">
<label for="pf-reason">Reason (shown on the public mission page)</label><input id="pf-reason" name="reason" required minlength="5" value="{E(v.get("reason", ""))}">
<button class="btn" type="submit">Preview change</button></form>
<div class="pf-actions">
<form method="post" action="/challenge/admin/portfolio/preview">{hidden}<input type="hidden" name="action" value="{pause}">
<label for="pf-pr">Reason</label><div class="input-group"><input id="pf-pr" name="reason" required minlength="5" placeholder="Why {pause}?"><button class="btn btn-outline" type="submit">Preview {pause}</button></div></form>
<form method="post" action="/challenge/admin/portfolio/preview">{hidden}<input type="hidden" name="action" value="decide">
<label for="pf-dec">Record a decision</label><div class="input-group"><input id="pf-dec" name="decision" required minlength="5" placeholder="What did you decide?"><button class="btn btn-outline" type="submit">Preview decision</button></div>
<input type="hidden" name="reason" value="Decision recorded from the portfolio"></form>
{goal_form}
</div></div></section>'''


def operations(form):
    """Browser form -> one command batch for the director service."""
    f = {k: (v[0] if v else '').strip() for k, v in form.items()}
    slug, action, reason = f.get('mission', ''), f.get('action', ''), f.get('reason', '')
    if action == 'steer':
        changes = {k: f[k] for k in ('priority', 'brief', 'next_decision') if k in f}
        share = f.get('target_share', '')
        changes['target_share'] = None if share == '' else round(float(share) / 100, 4)
        changes['next_decision'] = changes.get('next_decision') or None
        op = dict(op='steer', mission=slug, changes=changes)
    elif action in ('pause', 'resume'):
        op = dict(op=action, mission=slug)
    elif action == 'decide':
        op = dict(op='record_decision', mission=slug, decision=f.get('decision', ''))
    elif action == 'goals':
        op = dict(op='set_goals', target_type='mission', target_id=slug, goals=[g.strip() for g in form.get('goal', []) if g.strip()])
    else:
        raise ValueError('Unknown action')
    return dict(base_revisions={slug: int(f.get('revision') or 0)}, idempotency_key=f.get('idempotency_key') or secrets.token_urlsafe(12),
                reason=reason, operations=[op])


def command(h, what, batch, who):
    """Send a desk batch to the command service (director.preview / director.apply, the same code behind
    POST /challenge/admin/api/preview and /apply) as the signed-in person, channel 'web'."""
    srv = _srv(h)
    try:
        import director
    except ImportError:
        return 503, {'error': 'The command service is not installed on this server.'}
    try:
        with srv.db() as c:
            account = c.execute('SELECT * FROM accounts WHERE id=?', (who['id'],)).fetchone()
            principal = director.principal(c, account, 'web', csrf=who['csrf'])
        return 200, (director.preview if what == 'preview' else director.apply)(srv.db, principal, batch, getattr(srv, 'BASE', ''))
    except engine.Rejected as exc:
        return exc.code, {'error': str(exc), **exc.extra}
    except Exception as exc:
        if type(exc).__name__ == 'Invalid':
            return 400, {'error': str(exc)}
        raise


def _value(v):
    if v is None:
        return '<span class="muted">empty</span>'
    if isinstance(v, (dict, list)):
        return f'<code>{E(json.dumps(v, ensure_ascii=False)[:400])}</code>'
    return E(str(v)[:600])


def _diff_rows(body):
    """Field changes from a preview or receipt ({"changes": [{slug, before, after}]})."""
    rows = []
    if isinstance(body, dict) and 'changes' in body:
        body = body['changes']

    def visit(x, label=''):
        if isinstance(x, dict):
            label = str(x.get('mission') or x.get('slug') or label)
            if 'before' in x and 'after' in x and isinstance(x['before'], dict) and isinstance(x['after'], dict):
                for k in sorted(set(x['before']) | set(x['after'])):
                    if x['before'].get(k) != x['after'].get(k):
                        rows.append((label, k, x['before'].get(k), x['after'].get(k)))
                return
            if 'diff' in x and isinstance(x['diff'], dict):
                for k, pair in x['diff'].items():
                    if isinstance(pair, list) and len(pair) == 2:
                        rows.append((label, k, pair[0], pair[1]))
                return
            for k, v in x.items():
                if k not in ('forecast',):
                    visit(v, label)
        elif isinstance(x, list):
            for v in x:
                visit(v, label)
    visit(body)
    return rows


def _forecast_html(body):
    if not isinstance(body, dict):
        return ''
    if isinstance(body.get('before'), dict) and 'next' in body['before']:
        before, after, extra = body['before'], body['after'], body
    elif isinstance(body.get('forecast'), dict):
        before, after, extra = None, body['forecast'], body['forecast']
    else:
        return ''

    def col(title, items):
        li = ''.join(f'<li>{E(str(n.get("title") or engine.tid(n["task_id"]) if n.get("task_id") else n))} <span class="muted">{E(str(n.get("reason") or ""))}</span></li>'
                     for n in (items or [])[:8])
        return f'<div><h3 class="ui-card-title">{title}</h3><ol>{li or "<li class=muted>Nothing</li>"}</ol></div>'
    cols = (col('Next assignments now', before.get('next')) if before else '') + col('Next assignments after this change' if before else 'Next assignments', after.get('next'))
    more = col('Displaced', extra.get('displaced')) + col('Newly eligible', extra.get('newly_eligible')) if extra.get('displaced') or extra.get('newly_eligible') else ''
    unmet = ''.join(f'<li>{E(str(u.get("reason") if isinstance(u, dict) else u))}</li>' for u in (extra.get('unmet') or [])[:6])
    return f'<div class="pf-forecast">{cols}{more}</div>' + (f'<p class="muted">Unmet demand:</p><ul>{unmet}</ul>' if unmet else '')


def result_card(kind, code, body, batch=None, csrf=None):
    ok = 200 <= code < 300
    rows = _diff_rows(body) if ok else []
    table = ''.join(f'<tr><td>{E(str(lbl))}</td><th scope="row">{E(k)}</th><td>{_value(b)}</td><td>{_value(a)}</td></tr>' for lbl, k, b, a in rows)
    summaries = ''.join(f'<li>{E(str(ch.get("summary")))}</li>' for ch in (body.get('changes') or []) if isinstance(ch, dict) and ch.get('summary')) if ok and isinstance(body, dict) else ''
    apply = ''
    if ok and kind == 'preview' and batch:
        apply = (f'<form method="post" action="/challenge/admin/portfolio/apply"><input type="hidden" name="csrf" value="{E(csrf)}">'
                 f'<input type="hidden" name="batch" value="{E(json.dumps(batch))}"><button class="btn" type="submit">Apply this change</button> '
                 f'<a class="btn btn-ghost" href="?mission={E(next(iter(batch["base_revisions"]), ""))}#steer">Edit</a></form>')
    title = {'preview': 'Preview', 'apply': 'Applied'}.get(kind, kind) if ok else 'Not applied'
    msg = '' if ok else f'<p class="form-error" role="alert">{E(str(body.get("error") if isinstance(body, dict) else body))}</p>'
    return f'''<section class="ui-card pf-result" id="result"><div class="ui-card-head"><h2 class="ui-card-title">{title}</h2></div><div class="ui-card-body">{msg}
{f'<ul class="pf-summary">{summaries}</ul>' if summaries else ''}
{f'<div class="pf-scroll"><table class="pf-diff"><thead><tr><th>Record</th><th>Field</th><th>Before</th><th>After</th></tr></thead><tbody>{table}</tbody></table></div>' if table else ''}
{_forecast_html(body)}
<details class="pf-raw"><summary>Full response</summary><pre class="code-block">{E(json.dumps(body, indent=2, ensure_ascii=False)[:20000])}</pre></details>{apply}</div></section>'''


# ---------- routes ----------

def _admin(h, query, notice_fn=None):
    srv = _srv(h)
    with srv.db() as c:
        who, scopes = _who(h, c)
        if who is None:
            return h.redirect('/challenge/auth/github?next=/challenge/admin/portfolio')
        if scopes is False:
            return h.private_html(403, '<div class="page-head"><div><h1>Portfolio</h1><p>This page is for admins and stewards.</p></div></div>', title='Portfolio')
        csrf = who['csrf']
        notice = notice_fn(c, who, scopes, csrf) if notice_fn else ''
        body = admin_page(c, who, scopes, query, csrf, notice)
    h.private_html(200, body, title='Portfolio', head='<link rel="stylesheet" href="/challenge/portfolio.css?v=3">')


def get_admin(h, match, query):
    _admin(h, query)


def _post_form(h):
    return urllib.parse.parse_qs(h.read_body(64 * 1024).decode('utf-8', 'replace'))


def post_preview(h, match, query):
    form = _post_form(h)
    srv = _srv(h)
    with srv.db() as c:
        who, scopes = _who(h, c)
    if who is None or scopes is False:
        return h.send(403, {'error': 'Sign in as an admin or steward.'})
    if not secrets.compare_digest((form.get('csrf') or [''])[0], who['csrf']):
        return h.send(403, {'error': 'The form expired. Reload the page and try again.'})
    try:
        batch = operations(form)
    except ValueError as exc:
        return h.send(400, {'error': str(exc)})
    op = batch['operations'][0]
    if op['op'] == 'steer':
        with srv.db() as c:
            m = ms.mission(c, op['mission'])
        if m:
            op['changes'] = {k: v for k, v in op['changes'].items() if m.get(k) != v and not (k == 'brief' and (m.get(k) or '') == v)}
        if not op['changes']:
            return _admin(h, {'mission': [op['mission']]}, lambda c, w, s, csrf: result_card('preview', 400, {'error': 'Nothing changed.'}))
    code, body = command(h, 'preview', batch, who)
    slug = next(iter(batch['base_revisions']))
    _admin(h, {'mission': [slug]}, lambda c, w, s, csrf: result_card('preview', code, body, batch, csrf))


def post_apply(h, match, query):
    form = _post_form(h)
    srv = _srv(h)
    with srv.db() as c:
        who, scopes = _who(h, c)
    if who is None or scopes is False:
        return h.send(403, {'error': 'Sign in as an admin or steward.'})
    if not secrets.compare_digest((form.get('csrf') or [''])[0], who['csrf']):
        return h.send(403, {'error': 'The form expired. Reload the page and try again.'})
    try:
        batch = json.loads((form.get('batch') or ['{}'])[0])
    except ValueError:
        return h.send(400, {'error': 'Batch is not valid JSON'})
    code, body = command(h, 'apply', batch, who)
    slug = next(iter(batch.get('base_revisions') or {}), '')

    def notice(c, w, s, csrf):
        if 200 <= code < 300:
            refresh(c)
        return result_card('apply', code, body)
    _admin(h, {'mission': [slug]} if slug else {}, notice)


def get_mission(h, match, query):
    srv = _srv(h)
    with srv.db() as c:
        body = mission_page(c, match.group(1))
        m = body and ms.mission(c, match.group(1))
    if not body:
        return h.html(404, srv.page('Mission not found', '<section class="sub-hero"><h1>No such mission.</h1><p class="lead"><a class="inline" href="/science">See the research tree</a></p></section>'))
    h.html(200, srv.page(m['title'], body, m['objective'][:200], head='<link rel="stylesheet" href="/challenge/map.css?v=7">'))


def get_landscape(h, match, query):
    srv = _srv(h)
    after = (query.get('after') or [''])[0]
    if after and not after.isdigit():
        return h.send(400, {'error': 'after must be a nonnegative event id'})
    with srv.db() as c:
        data = snapshot(c, public=True)
        out = dict(generated_at=data['generated_at'], period=data['period'], totals=data['totals'], trend=data['trend'],
                   missions=data['missions'], nodes=data['nodes'], degraded=data.get('degraded'))
        if after:
            out.update(public_events(c, int(after)))
        else:
            out['next_cursor'] = mission_events.latest_id(c)
    h.send(200, out)


ROUTES = [
    ('GET', r'/science/missions/([a-z0-9][a-z0-9-]{1,59})/?', get_mission),
    ('GET', r'/challenge/api/map/landscape/?', get_landscape),
    ('GET', r'/challenge/admin/portfolio/?', get_admin),
    ('POST', r'/challenge/admin/portfolio/preview', post_preview),
    ('POST', r'/challenge/admin/portfolio/apply', post_apply),
]
