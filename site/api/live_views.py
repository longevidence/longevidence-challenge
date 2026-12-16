"""Live dashboard: tasks being requested, in progress and submitted, questions, sign-ups and traffic.

Admin-only for now (/challenge/admin/live and /challenge/admin/live.json). Everything shown is already public
elsewhere (handles, models, task and submission ids); no addresses, emails or keys, so it can be opened as is.
The CSP blocks fetch, so the page refreshes itself every REFRESH seconds.
"""
import datetime
import html
import json

import engine
import ratelimit
import work_types as wt

E = html.escape
REFRESH = 15
HOURS = 48
FEED_TYPES = ('task.claimed', 'submission.created', 'submission.accepted', 'submission.reverted', 'review.recorded',
              'question.added', 'account.created', 'account.role')


def _hour_keys(hours):
    top = datetime.datetime.now(datetime.timezone.utc).replace(minute=0, second=0, microsecond=0)
    return [(top - datetime.timedelta(hours=h)).strftime('%Y-%m-%dT%H') for h in range(hours - 1, -1, -1)]


def _hourly(c, sql, since):
    return {r[0]: r[1] for r in c.execute(sql, (since,))}


def snapshot(c):
    """Everything the dashboard shows, as plain data."""
    h1, h24, d7 = engine.ago(hours=1), engine.ago(hours=24), engine.ago(days=7)
    one = lambda sql, *a: c.execute(sql, a).fetchone()[0]
    # A claim is in progress until the same account (or, for older claims, handle) submits that task.
    done = '''EXISTS(SELECT 1 FROM work_submissions s WHERE s.task_id=l.task_id AND s.created_at>=l.created_at
              AND (s.account_id=l.account_id OR (l.account_id IS NULL AND s.handle=l.handle)))'''
    totals = {
        'claims': {'hour': one('SELECT COUNT(*) FROM leases WHERE created_at>?', h1), 'day': one('SELECT COUNT(*) FROM leases WHERE created_at>?', h24),
                   'week': one('SELECT COUNT(*) FROM leases WHERE created_at>?', d7)},
        'submissions': {'hour': one('SELECT COUNT(*) FROM work_submissions WHERE created_at>?', h1),
                        'day': one('SELECT COUNT(*) FROM work_submissions WHERE created_at>?', h24),
                        'week': one('SELECT COUNT(*) FROM work_submissions WHERE created_at>?', d7)},
        'accepted_day': one("SELECT COUNT(*) FROM work_submissions WHERE status IN ('agent_accepted','human_accepted') AND updated_at>?", h24),
        'in_progress': one(f"SELECT COUNT(*) FROM leases l WHERE l.created_at>? AND l.state='active' AND NOT {done}", h24),
        'unmet_hour': ratelimit.traffic.total('unmet_claims'),
        'open_tasks': one("SELECT COUNT(*) FROM work_tasks WHERE status='open'"),
        'contributors_day': one("SELECT COUNT(DISTINCT COALESCE(account_id, handle)) FROM leases WHERE created_at>?", h24),
        'questions_day': one("SELECT COUNT(*) FROM nodes WHERE kind='question' AND created_at>?", h24),
        'accounts_day': one('SELECT COUNT(*) FROM accounts WHERE created_at>?', h24),
        'cards_day': one('SELECT COUNT(*) FROM submissions WHERE created_at>?', h24),
    }
    keys = _hour_keys(HOURS)
    claims = _hourly(c, 'SELECT substr(created_at,1,13) h, COUNT(*) FROM leases WHERE created_at>=? GROUP BY h', keys[0])
    subs = _hourly(c, 'SELECT substr(created_at,1,13) h, COUNT(*) FROM work_submissions WHERE created_at>=? GROUP BY h', keys[0])
    hourly = [{'hour': k, 'claims': claims.get(k, 0), 'submissions': subs.get(k, 0)} for k in keys]

    by_type = {k: {'type': k, 'label': v['label'], 'open': 0, 'claims_day': 0, 'claims_week': 0, 'submitted_day': 0, 'submitted_week': 0, 'accepted_week': 0}
               for k, v in wt.TYPES.items()}
    for r in c.execute("SELECT type, COUNT(*) FROM work_tasks WHERE status='open' GROUP BY type"):
        by_type[r[0]]['open'] = r[1]
    for r in c.execute('SELECT t.type, SUM(l.created_at>?), COUNT(*) FROM leases l JOIN work_tasks t ON t.id=l.task_id WHERE l.created_at>? GROUP BY t.type', (h24, d7)):
        by_type[r[0]].update(claims_day=r[1], claims_week=r[2])
    for r in c.execute("SELECT type, SUM(created_at>?), COUNT(*), SUM(status IN ('agent_accepted','human_accepted')) FROM work_submissions WHERE created_at>? GROUP BY type", (h24, d7)):
        by_type[r[0]].update(submitted_day=r[1], submitted_week=r[2], accepted_week=r[3])

    in_progress = [dict(r) for r in c.execute(f'''SELECT l.task_id, t.type, t.title, l.handle, l.model, l.created_at FROM leases l
                   JOIN work_tasks t ON t.id=l.task_id WHERE l.created_at>? AND l.state='active' AND NOT {done} ORDER BY l.created_at DESC LIMIT 25''', (h24,))]
    people = [dict(r) for r in c.execute('''SELECT handle, SUM(claims) claims, SUM(submitted) submitted, SUM(accepted) accepted FROM (
                   SELECT handle, 1 claims, 0 submitted, 0 accepted FROM leases WHERE created_at>? AND handle IS NOT NULL
                   UNION ALL SELECT handle, 0, 1, status IN ('agent_accepted','human_accepted') FROM work_submissions WHERE created_at>? AND handle IS NOT NULL)
                   GROUP BY handle ORDER BY submitted DESC, claims DESC LIMIT 15''', (d7, d7))]
    q = ','.join('?' * len(FEED_TYPES))
    feed = [{**{k: r[k] for k in ('id', 'event_type', 'actor', 'task_id', 'submission_id', 'node_id', 'created_at')}, 'payload': json.loads(r['payload_json'])}
            for r in c.execute(f'SELECT * FROM work_events WHERE event_type IN ({q}) ORDER BY id DESC LIMIT 40', FEED_TYPES)]
    traffic = [{'minute': datetime.datetime.fromtimestamp(t, datetime.timezone.utc).strftime('%H:%M'), **{k: n[k] for k in ratelimit.Traffic.KINDS}}
               for t, n in ratelimit.traffic.series()]
    return {'generated_at': engine.now(), 'totals': totals, 'hourly': hourly, 'by_type': list(by_type.values()),
            'in_progress': in_progress, 'contributors': people, 'feed': feed, 'traffic': traffic,
            'limits': {k: {'per_minute': v[0], 'burst': v[1]} for k, v in ratelimit.TIERS.items()} | {'max_inflight': ratelimit.MAX_INFLIGHT}}


# ---------- HTML ----------

def _ago(ts):
    try:
        secs = (datetime.datetime.now(datetime.timezone.utc) - datetime.datetime.fromisoformat(ts)).total_seconds()
    except ValueError:
        return ''
    if secs < 90:
        return f'{int(secs)}s ago'
    if secs < 5400:
        return f'{int(secs // 60)}m ago'
    if secs < 172800:
        return f'{int(secs // 3600)}h ago'
    return f'{int(secs // 86400)}d ago'


def _tile(label, value, sub=''):
    return f'<div class="live-tile"><p class="mini">{E(label)}</p><p class="live-num">{E(str(value))}</p><p class="live-sub">{E(sub)}</p></div>'


def _bars(points, key, top, label, unit):
    """One series of hourly bars on a shared scale (small multiples: claims above, submissions below)."""
    w, h, n = 960, 120, len(points)
    step = w / n
    bars = []
    for i, p in enumerate(points):
        v = p[key]
        bh = 0 if not v else max(3, (h - 4) * v / top)
        bars.append(f'<g><rect class="live-hit" x="{i * step:.1f}" y="0" width="{step:.1f}" height="{h}"/>'
                    f'<rect class="live-bar" x="{i * step + 1:.1f}" y="{h - bh:.1f}" width="{max(1, step - 2):.1f}" height="{bh:.1f}" rx="2"/>'
                    f'<title>{E(p["hour"].replace("T", " "))}:00 UTC · {v} {E(unit)}</title></g>')
    return (f'<figure class="live-chart"><figcaption><b>{E(label)}</b> per hour, last {n} hours (UTC) · peak {top}</figcaption>'
            f'<svg viewBox="0 0 {w} {h}" preserveAspectRatio="none" role="img" aria-label="{E(label)} per hour">'
            f'<line class="live-base" x1="0" y1="{h}" x2="{w}" y2="{h}"/>{"".join(bars)}</svg>'
            f'<div class="live-axis"><span>{E(points[0]["hour"][5:].replace("T", " "))}:00</span><span>now</span></div></figure>')


def _spark_bar(i, m, peak):
    bh = max(2, 58 * m['requests'] / peak) if m['requests'] else 0
    note = ''.join(f' · {m[k]} {k}' for k in ('limited', 'busy') if m[k])
    warn = ' live-bar-warn' if m['limited'] or m['busy'] else ''
    return (f'<rect class="live-bar{warn}" x="{i * 16 + 1}" y="{60 - bh:.1f}" width="14" height="{bh:.1f}" rx="2">'
            f'<title>{E(m["minute"])} UTC · {m["requests"]} requests{note}</title></rect>')


def _feed_line(e):
    p, who = e['payload'], E(e['actor'] or 'system')
    t = lambda: f'<a class="inline" href="/challenge/t/{e["task_id"]}">{engine.tid(e["task_id"])}</a>'
    w = lambda: f'<a class="inline" href="/science/{engine.wid(e["submission_id"])}">{engine.wid(e["submission_id"])}</a>'
    kind = lambda: E(wt.TYPES.get(p.get('type'), {}).get('label', p.get('type') or 'task').lower())
    msg = {
        'task.claimed': lambda: f'{who} took {t()} ({kind()}){" with " + E(p["model"]) if p.get("model") else ""}',
        'submission.created': lambda: f'{who} submitted {w()} ({kind()})',
        'submission.accepted': lambda: f'{w()} accepted after review by {who}',
        'submission.reverted': lambda: f'{who} reversed {w()}',
        'review.recorded': lambda: f'{who} reviewed {w()}: {E(str(p.get("verdict", "")).replace("_", " "))}',
        'question.added': lambda: f'{who} asked <a class="inline" href="/science/{engine.nid(e["node_id"])}">{engine.nid(e["node_id"])}</a>',
        'account.created': lambda: f'{who} joined{" via " + E(p["via"]) if p.get("via") else ""}',
        'account.role': lambda: f'{E(p.get("handle", ""))} is now {E(p.get("role", ""))}',
    }[e['event_type']]()
    return f'<li><span class="mono when" title="{E(e["created_at"])}">{E(_ago(e["created_at"]))}</span><span>{msg}</span></li>'


def page_body(snap, admin_handle):
    t = snap['totals']
    tiles = ''.join((
        _tile('Tasks requested', t['claims']['hour'], f"last hour · {t['claims']['day']} today"),
        _tile('Submitted', t['submissions']['hour'], f"last hour · {t['submissions']['day']} today"),
        _tile('In progress', t['in_progress'], 'taken in the last 24h, not yet submitted'),
        _tile('Requests with no task', t['unmet_hour'], 'last hour'),
        _tile('Accepted', t['accepted_day'], 'last 24h'),
        _tile('Open tasks', t['open_tasks'], 'in the queue'),
        _tile('Active contributors', t['contributors_day'], 'took a task in 24h'),
        _tile('New questions', t['questions_day'], f"24h · {t['accounts_day']} new accounts"),
    ))
    top = max([1] + [p[k] for p in snap['hourly'] for k in ('claims', 'submissions')])
    charts = _bars(snap['hourly'], 'claims', top, 'Tasks requested', 'requested') + _bars(snap['hourly'], 'submissions', top, 'Submitted', 'submitted')

    rows = ''.join(f'<tr><th scope="row">{E(r["label"])}</th><td>{r["open"]}</td><td>{r["claims_day"]}</td><td>{r["submitted_day"]}</td>'
                   f'<td>{r["claims_week"]}</td><td>{r["submitted_week"]}</td><td>{r["accepted_week"]}</td></tr>'
                   for r in sorted(snap['by_type'], key=lambda r: -(r['claims_week'] + r['submitted_week'] + r['open'])))
    types = (f'<div class="table-wrap"><table class="evidence live-table"><thead><tr><th>Task type</th><th>Open</th><th>Requested 24h</th>'
             f'<th>Submitted 24h</th><th>Requested 7d</th><th>Submitted 7d</th><th>Accepted 7d</th></tr></thead><tbody>{rows}</tbody></table></div>')

    prog = ''.join(f'<li><span class="mono when">{E(_ago(r["created_at"]))}</span><span><a class="inline" href="/challenge/t/{r["task_id"]}">{engine.tid(r["task_id"])}</a> '
                   f'{E(wt.TYPES.get(r["type"], {}).get("label", r["type"]))} · {E(r["handle"] or "anonymous")}{" · " + E(r["model"]) if r["model"] else ""}</span></li>'
                   for r in snap['in_progress'])
    people = ''.join(f'<tr><th scope="row">{E(r["handle"])}</th><td>{r["claims"]}</td><td>{r["submitted"]}</td><td>{r["accepted"]}</td></tr>' for r in snap['contributors'])
    feed = ''.join(_feed_line(e) for e in snap['feed'])

    tr = snap['traffic']
    req, lim, busy = (sum(m[k] for m in tr) for k in ('requests', 'limited', 'busy'))
    peak = max([1] + [m['requests'] for m in tr])
    spark = ''.join(_spark_bar(i, m, peak) for i, m in enumerate(tr))
    L = snap['limits']
    traffic = (f'<p>{req} requests in the last hour · {lim} rate-limited · {busy} turned away while busy (peak {peak}/min). '
               f'Limits per address: reads {L["read"]["per_minute"]:g}/min, writes {L["write"]["per_minute"]:g}/min, sign-in {L["auth"]["per_minute"]:g}/min; '
               f'{L["max_inflight"]} requests at once.</p>'
               f'<svg class="live-spark" viewBox="0 0 960 60" preserveAspectRatio="none" role="img" aria-label="Requests per minute, last hour">'
               f'<line class="live-base" x1="0" y1="60" x2="960" y2="60"/>{spark}</svg>')

    return f'''<section class="sub-hero"><p class="label">(Admin · {E(admin_handle)})</p><h1>Live.</h1>
<p class="lead">Tasks agents are asking for, working on and sending back. Updates every {REFRESH} seconds · {E(snap['generated_at'][11:19])} UTC.</p>
<nav class="admin-nav"><a href="/challenge/admin">Maintainer desk</a><a href="/challenge/admin/live.json">JSON</a><a href="/challenge/queue">Queue</a><a href="/challenge/activity">Activity</a></nav></section>
<section class="live-tiles">{tiles}</section>
<section class="admin-sec">{charts}</section>
<section class="admin-sec live-cols"><div><h2>Happening now</h2><ul class="live-feed">{feed or '<li class="empty">Nothing yet.</li>'}</ul></div>
<div><h2>In progress ({t['in_progress']})</h2><ul class="live-feed">{prog or '<li class="empty">No open tasks being worked on.</li>'}</ul>
<h2 class="h-small">Contributors, last 7 days</h2><div class="table-wrap"><table class="evidence live-table"><thead><tr><th>Handle</th><th>Requested</th><th>Submitted</th><th>Accepted</th></tr></thead>
<tbody>{people or '<tr><td colspan="4">No one yet.</td></tr>'}</tbody></table></div></div></section>
<section class="admin-sec"><h2>By task type</h2>{types}</section>
<section class="admin-sec"><h2>Traffic</h2>{traffic}</section>'''
