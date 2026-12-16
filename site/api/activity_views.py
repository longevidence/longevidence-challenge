"""/challenge/activity: one log of everything that happens, newest first, grouped by day. Server-rendered, no scripts."""
import html
import json
import urllib.parse
from datetime import datetime

import doodles
import engine
import review_store
import work_types as wt

E = html.escape
WORK_EVENTS = ('submission.created', 'review.recorded', 'submission.accepted', 'submission.reverted', 'task.claimed', 'task.created',
               'node.created', 'node.status', 'question.added', 'account.created')
# filter key -> (chip label, event types)
CATS = {'work': ('Submitted', ('submission.created',)),
        'claims': ('Picked up', ('task.claimed',)),
        'reviews': ('Reviews', ('review.recorded', 'submission.accepted', 'submission.reverted')),
        'findings': ('Findings', ('node.created', 'node.status')),
        'questions': ('Questions', ('question.added',)),
        'tasks': ('New tasks', ('task.created',)),
        'people': ('People', ('account.created',)),
        'cards': ('Evidence cards', ())}
CAT_OF = {t: k for k, (_, ts) in CATS.items() for t in ts}
NODE_ICONS = {'hypothesis': 'hypothesize', 'map': 'map', 'test': 'test', 'design': 'design', 'claim': 'audit', 'asset': 'build',
              'gap': 'scout', 'synthesis': 'synthesize', 'investigation': 'audit', 'question': 'question', 'rerun': 'rerun'}
NODE_LABELS = {'question': 'Question', 'map': 'Frontier map', 'claim': 'Checked claim', 'hypothesis': 'Hypothesis', 'test': 'Test',
               'design': 'Experiment design', 'asset': 'Asset', 'gap': 'Data gap', 'synthesis': 'Synthesis', 'investigation': 'Investigation',
               'rerun': 'Rerun on new data'}
NODE_PLURALS = {'hypothesis': 'hypotheses', 'synthesis': 'syntheses'}
MACHINES = {None, '', 'seed', 'system', 'import', 'cli'}
LIMIT = 300


def _link(href, text, cls='inline'):
    return f'<a class="{cls}" href="{E(href)}">{E(text)}</a>'


def _query(**kw):
    kw = {k: v for k, v in kw.items() if v}
    return '/challenge/activity' + ('?' + urllib.parse.urlencode(kw) if kw else '')


def _who(actor):
    return 'the queue' if actor in MACHINES else actor


def _plural(n, word):
    return f'{n} {word}' if n == 1 else f'{n} {NODE_PLURALS.get(word, word + "s")}'


def _work_rows(c, types, who, before):
    q = ','.join('?' * len(types))
    args = list(types)
    sql = f"SELECT * FROM work_events WHERE event_type IN ({q}) AND COALESCE(actor,'')<>'import'"
    if who:
        sql += ' AND actor=? COLLATE NOCASE' if who != 'the queue' else " AND COALESCE(actor,'') IN ('','seed','system','cli')"
        args += [who] if who != 'the queue' else []
    if before:
        sql += ' AND created_at<?'
        args.append(before)
    rows = c.execute(sql + ' ORDER BY id DESC LIMIT ?', args + [LIMIT + 1]).fetchall()
    return [r for r in rows if not (r['event_type'] == 'node.created' and json.loads(r['payload_json']).get('kind') == 'question')]


CARD_ACTOR = "COALESCE(json_extract(payload_json,'$.reviewer'),json_extract(payload_json,'$.recorded_by'),json_extract(payload_json,'$.handle'),'anonymous')"


def _card_rows(c, who, before):
    where, args = [], []
    if who:
        where.append(f'{CARD_ACTOR}=? COLLATE NOCASE')
        args.append(who)
    if before:
        where.append('created_at<?')
        args.append(before)
    sql = 'SELECT * FROM activity_events' + (' WHERE ' + ' AND '.join(where) if where else '')
    rows = c.execute(sql + ' ORDER BY id DESC LIMIT ?', args + [LIMIT + 1]).fetchall()
    status = {}
    ids = {r['submission_id'] for r in rows if r['submission_id']}
    if ids:
        status = {r['id']: r['status'] for r in c.execute(f"SELECT id, status FROM submissions WHERE id IN ({','.join('?' * len(ids))})", list(ids))}
    out = []
    for r in rows:
        p = json.loads(r['payload_json'])
        out.append((r, p, p.get('reviewer') or p.get('recorded_by') or p.get('handle') or 'anonymous', status.get(r['submission_id'])))
    return out


def _lookups(c, rows):
    tasks = {r['task_id'] for r in rows if r['task_id']}
    subs = {r['submission_id'] for r in rows if r['submission_id']}
    sub_task = {}
    if subs:
        for s in c.execute(f"SELECT id, task_id, type, status FROM work_submissions WHERE id IN ({','.join('?' * len(subs))})", list(subs)):
            sub_task[s['id']] = s
            tasks.add(s['task_id'])
    titles = {}
    if tasks:
        for t in c.execute(f"SELECT id, title, type FROM work_tasks WHERE id IN ({','.join('?' * len(tasks))})", list(tasks)):
            titles[t['id']] = t
    problems = {r['id']: (r['problem_id'], r['pt']) for r in c.execute('SELECT pr.id, pr.problem_id, pb.title pt FROM programs pr JOIN problems pb ON pb.id=pr.problem_id')}
    return titles, sub_task, problems


def _short(title):
    """Task titles repeat what the Type and Problem columns show: 'Review W-2: map the frontier — Map the frontier: Frontier: X'."""
    title = title.split(' — ')[0]
    for t in wt.TYPES.values():
        if title.startswith(t['label'] + ': '):
            title = title[len(t['label']) + 2:]
    return title


def _entry(r, titles, sub_task, problems):
    """One engine event -> dict(icon, type, verb, what, note, ref, who, problem, group)."""
    p = json.loads(r['payload_json'])
    et = r['event_type']
    task = titles.get(r['task_id'])
    sub = sub_task.get(r['submission_id'])
    sub_title = titles.get(sub['task_id']) if sub else None
    e = dict(ts=r['created_at'], who=_who(r['actor']), cat=CAT_OF[et], note='', problem=problems.get(r['program_id']), noun=None)
    wref = _link(f'/science/{engine.wid(r["submission_id"])}', engine.wid(r['submission_id']), 'ref') if r['submission_id'] else ''
    if et in ('submission.created', 'task.claimed', 'task.created'):
        ttype = p.get('type') or (task['type'] if task else 'map')
        e.update(icon=ttype, type=wt.TYPES.get(ttype, {}).get('label', ttype))
        title = _link(f'/challenge/t/{r["task_id"]}', _short(task['title'])) if task and r['task_id'] else E(_short(p.get('title', '')))
        if et == 'submission.created':
            e.update(verb='submitted', what=title, ref=wref, noun='submission', note=_status(sub['status'] if sub else None))
        elif et == 'task.claimed':
            e.update(verb='picked up', what=title, ref=_link(f'/challenge/t/{r["task_id"]}', engine.tid(r['task_id']), 'ref'), noun='task picked up')
            if p.get('model'):
                e['note'] = f'with {E(p["model"])}'
        else:
            e.update(verb='opened', what=title, ref=_link(f'/challenge/t/{r["task_id"]}', engine.tid(r['task_id']), 'ref'), noun='new task')
    elif et == 'review.recorded':
        verdict = p.get('verdict', '').replace('_', ' ')
        cls = 'ok' if p.get('verdict') == 'accept' else 'no' if p.get('verdict') in ('reject', 'falsified') else 'mid'
        what = f'<span class="vd vd-{cls}">{E(verdict)}</span> ' + (E(_short(sub_title['title'])) if sub_title else '')
        e.update(icon='review', type=f'{p.get("kind", "").capitalize()} review'.strip(), verb='reviewed', what=what, ref=wref, noun='review',
                 note=E(p.get('note', '')[:160]) + ('…' if len(p.get('note', '')) > 160 else ''))
    elif et == 'submission.accepted':
        e.update(icon='accept', type='Accepted', verb='accepted', what=E(_short(sub_title['title'])) if sub_title else '', ref=wref, noun='acceptance')
        n = len((p.get('effects') or {}).get('nodes') or [])
        if n:
            e['note'] = f'added {n} record{"s" if n != 1 else ""} to the research graph'
    elif et == 'submission.reverted':
        e.update(icon='revert', type='Reversed', verb='reversed acceptance of', what=E(_short(sub_title['title'])) if sub_title else '', ref=wref, noun='reversal')
    elif et == 'node.created':
        kind = p.get('kind', '')
        e.update(icon=NODE_ICONS.get(kind, 'status'), type=NODE_LABELS.get(kind, kind), verb='added',
                 what=_link(f'/science/{engine.nid(r["node_id"])}', p.get('title', '')[:160]), ref=_link(f'/science/{engine.nid(r["node_id"])}', engine.nid(r['node_id']), 'ref'),
                 noun=NODE_LABELS.get(kind, kind).lower())
    elif et == 'node.status':
        e.update(icon='status', type='Status change', verb='moved', what=f'{E((p.get("previous") or "new").replace("_", " "))} → <b>{E(p.get("status", "").replace("_", " "))}</b>',
                 ref=_link(f'/science/{engine.nid(r["node_id"])}', engine.nid(r['node_id']), 'ref'), noun='status change')
    elif et == 'question.added':
        e.update(icon='question', type='Question', verb='asked', what=_link(f'/science/{engine.nid(r["node_id"])}', p.get('title', '')[:200]),
                 ref=_link(f'/science/{engine.nid(r["node_id"])}', engine.nid(r['node_id']), 'ref'), noun='question')
        if p.get('based_on'):
            e['note'] = f'from {E(p["based_on"])}'
    else:  # account.created
        e.update(icon='person', type='Joined', verb='joined', what='', ref='', noun='new contributor')
    return e


def _card_entry(r, p, actor, status=None):
    card = _link(f'/challenge/c/{r["submission_id"]}', f'#{r["submission_id"]:04d}', 'ref')
    e = dict(ts=r['created_at'], who=actor, cat='cards', icon='card', type='Evidence card', ref=card, note='', problem=('aging', 'Aging biology'), noun='evidence card')
    if r['event_type'] == 'review.recorded':
        e.update(icon='review', type=f'{p["kind"].capitalize()} review', verb='reviewed', noun='card review',
                 what=f'<span class="vd vd-mid">{E(review_store.STATUS_LABELS.get(p["status"], p["status"]))}</span> {E(p.get("task_id", ""))}')
    elif r['event_type'] == 'credit.corrected':
        e.update(icon='person', type='Credit', verb='corrected credit', what=f'{E(p.get("previous_handle") or "anonymous")} → {E(p["handle"])}', noun='credit correction')
    else:
        e.update(verb='submitted', what=f'an evidence card for {E(p.get("task_id", ""))}', note=_status(status))
    return e


STATUS = {'agent_accepted': ('ok', 'accepted'), 'human_accepted': ('ok', 'accepted'), 'accepted': ('ok', 'accepted'),
          'unreviewed': ('mid', 'awaiting review'), 'under_review': ('mid', 'in review'), 'changes_requested': ('mid', 'changes requested'),
          'rejected': ('no', 'not accepted')}


def _status(status):
    """The submission's current status, so the log shows how each piece of work ended up."""
    cls, label = STATUS.get(status, ('', ''))
    return f'<span class="vd vd-{cls}">{label}</span>' if label else ''


def _profile(c, who):
    """Top of a person's page: their name, GitHub, when they joined and their totals."""
    import work_views
    people, _ = work_views.ranking(c, house_too=True)
    me = next((p for p in people if not p['anonymous'] and p['name'].casefold() == who.casefold()), None)
    ranked = [p for p in people if not work_views.house(p['name'])]
    account = c.execute('SELECT handle, github_login, created_at FROM accounts WHERE handle=? COLLATE NOCASE AND NOT anonymous', (who,)).fetchone()
    name = account['handle'] if account else me['name'] if me else who
    meta = []
    if account and account['github_login']:
        meta.append(f'<a class="inline" href="https://github.com/{E(urllib.parse.quote(account["github_login"]))}">github.com/{E(account["github_login"])}</a>')
    if account:
        meta.append(f'Joined {E(_date(account["created_at"]))}')
    if me and me['last']:
        meta.append(f'Last active {E(_date(me["last"]))}')
    stats = ''
    if me:
        cells = ([('Rank', f'#{ranked.index(me) + 1}')] if me in ranked else []) + [
            ('Accepted', me['accepted']), ('Reviews', me['reviews']), ('Submitted', me['submitted'])]
        stats = '<dl class="person-stats">' + ''.join(f'<div><dt>{k}</dt><dd>{v}</dd></div>' for k, v in cells) + '</dl>'
    fix = f'{review_store.REPOSITORY}/issues/new?template=credit.yml'
    return f'''<section class="sub-hero lg-hero person-hero"><p class="label">(Contributor)</p><h1>{E(name)}</h1>
{f'<p class="person-meta">{" · ".join(meta)}</p>' if meta else ''}{stats}
<p class="sub"><a class="inline" href="/challenge/leaderboard">Leaderboard</a> · <a class="inline" href="/challenge/activity">All activity</a> · <a class="inline" href="{E(fix)}">Report wrong credit</a></p></section>'''


def _date(ts):
    try:
        d = datetime.fromisoformat(ts[:10])
        return f'{d.day} {d:%b %Y}'
    except ValueError:
        return ts[:10]


def _group(entries):
    """Fold bursts like a squashed commit: within one person's uninterrupted run on a day (gaps under 10 minutes),
    3+ entries of the same kind become one expandable row. Smaller sets stay as single rows."""
    def secs(ts):
        try:
            return datetime.fromisoformat(ts).timestamp()
        except ValueError:
            return 0
    runs = []
    for e in entries:
        r = runs[-1] if runs else None
        if r and r[-1]['who'] == e['who'] and r[-1]['ts'][:10] == e['ts'][:10] and secs(r[-1]['ts']) - secs(e['ts']) < 600:
            r.append(e)
        else:
            runs.append([e])
    out = []
    for run in runs:
        kinds = {}
        for e in run:
            kinds.setdefault((e['cat'], e['type'], e['verb']), []).append(e)
        big = {k for k, v in kinds.items() if len(v) >= 3}
        done = set()
        for e in run:
            k = (e['cat'], e['type'], e['verb'])
            if k in big:
                if k not in done:
                    out.append(dict(items=kinds[k]))
                    done.add(k)
            else:
                out.append(dict(items=[e]))
    return out


def _time(ts):
    return ts[11:16]


def _day(ts):
    try:
        d = datetime.fromisoformat(ts[:10])
        return f'{d:%A} {d.day} {d:%B %Y}'
    except ValueError:
        return ts[:10]


def _who_cell(who):
    return _link(_query(who=who), who, 'who' if who != 'the queue' else 'queue') if who else ''


def _problem_cell(problem):
    return _link(f'/challenge/p/{problem[0]}', problem[1], 'prob') if problem else ''


def _type_cell(e):
    return f'<td class="lg-type"><div class="lg-t"><span class="lg-ico">{doodles.icon(e["icon"])}</span><span>{E(e["type"])}</span></div></td>'


def _row(g):
    items = g['items']
    if len(items) < 3:
        rows = []
        for x in items:
            note = f'<span class="lg-note">{x["note"]}</span>' if x['note'] else ''
            rows.append(f'<tr class="lg-row c-{x["cat"]}"><td class="lg-time mono" title="{E(x["ts"])}">{_time(x["ts"])}</td>{_type_cell(x)}'
                        f'<td class="lg-what"><span class="lg-verb">{E(x["verb"])}</span> {x["what"]}{note}</td>'
                        f'<td class="lg-prob">{_problem_cell(x["problem"])}</td><td class="lg-who">{_who_cell(x["who"])}</td>'
                        f'<td class="lg-ref mono">{x["ref"]}</td></tr>')
        return ''.join(rows)
    e = items[0]
    probs = {x['problem'][1] for x in items if x['problem']}
    prob = _problem_cell(e['problem']) if len(probs) == 1 else f'<span class="muted">{len(probs)} problems</span>' if probs else ''
    lis = ''.join(f'<li><span class="mono muted">{_time(x["ts"])}</span><span>{x["what"]}{"<span class=lg-note>" + x["note"] + "</span>" if x["note"] else ""}</span>'
                  f'<span class="mono">{x["ref"]}</span></li>' for x in items)
    first, last = _time(items[-1]['ts']), _time(e['ts'])
    return (f'<tr class="lg-row lg-squash c-{e["cat"]}"><td class="lg-time mono">{first + "–" + last if first != last else last}</td>{_type_cell(e)}'
            f'<td class="lg-what"><details><summary><span class="lg-verb">{E(e["verb"])}</span> <b>{_plural(len(items), e["noun"] or "entry")}</b>'
            f'<span class="lg-more">show all</span></summary><ol class="lg-sub">{lis}</ol></details></td>'
            f'<td class="lg-prob">{prob}</td><td class="lg-who">{_who_cell(e["who"])}</td><td class="lg-ref mono">{len(items)}×</td></tr>')


def page(c, q):
    cat = (q.get('type') or [''])[0]
    if cat == 'direction':
        import direction_log
        return direction_log.page(c, q)
    cat = cat if cat in CATS else ''
    who = (q.get('who') or [''])[0][:80]
    before = (q.get('before') or [''])[0][:40]
    types = CATS[cat][1] if cat else WORK_EVENTS
    entries = []
    hidden = {r['handle'].casefold() for r in c.execute('SELECT handle FROM accounts WHERE anonymous')}
    if not cat or types:
        rows = [r for r in _work_rows(c, types, who, before) if not (r['event_type'] == 'account.created' and who and (r['actor'] or '').casefold() in hidden)]
        titles, sub_task, problems = _lookups(c, rows)
        entries += [_entry(r, titles, sub_task, problems) for r in rows]
        for r, e in zip(rows, entries[-len(rows):] if rows else []):
            if r['event_type'] == 'account.created' and (r['actor'] or '').casefold() in hidden:
                e['who'] = 'anonymous'
    if not cat or cat == 'cards':
        entries += [_card_entry(*x) for x in _card_rows(c, who, before)]
    entries.sort(key=lambda e: e['ts'], reverse=True)
    more = len(entries) > LIMIT
    entries = entries[:LIMIT]

    counts = {k: 0 for k in CATS}
    mine, mine_args = '', []
    if who:
        mine, mine_args = (' AND actor=? COLLATE NOCASE', [who]) if who != 'the queue' else (" AND COALESCE(actor,'') IN ('','seed','system','cli')", [])
    for r in c.execute(f"SELECT event_type, COUNT(*) n FROM work_events WHERE event_type IN ({','.join('?' * len(WORK_EVENTS))}) AND COALESCE(actor,'')<>'import'{mine} GROUP BY event_type", WORK_EVENTS + tuple(mine_args)):
        counts[CAT_OF[r['event_type']]] += r['n']
    counts['findings'] -= c.execute(f"SELECT COUNT(*) FROM work_events WHERE event_type='node.created' AND COALESCE(actor,'')<>'import' AND payload_json LIKE '%\"kind\": \"question\"%'{mine}", mine_args).fetchone()[0]
    counts['cards'] = (c.execute(f'SELECT COUNT(*) FROM activity_events WHERE {CARD_ACTOR}=? COLLATE NOCASE', (who,)) if who and who != 'the queue'
                       else c.execute('SELECT COUNT(*) FROM activity_events')).fetchone()[0]
    if who.casefold() in hidden:
        counts['people'] = 0
    chips = [f'<a class="chip{" on" if not cat else ""}" href="{E(_query(who=who))}">All <b>{sum(counts.values())}</b></a>']
    chips += [f'<a class="chip{" on" if k == cat else ""}" href="{E(_query(type=k, who=who))}">{E(label)} <b>{counts[k]}</b></a>'
              for k, (label, _) in CATS.items() if counts[k]]
    chips.append(f'<a class="chip" href="{E(_query(type="direction", person=who if who and who != "the queue" else ""))}">Direction</a>')

    body, day = [], None
    for g in _group(entries):
        d = g['items'][0]['ts'][:10]
        if d != day:
            if day:
                body.append('</tbody>')
            n = sum(1 for x in entries if x['ts'][:10] == d)
            body.append(f'<tbody><tr class="lg-day"><th colspan="6"><span>{E(_day(d))}</span><span class="mono muted">{n} entr{"y" if n == 1 else "ies"}</span></th></tr>')
            day = d
        body.append(_row(g))
    if day:
        body.append('</tbody>')
    older = f'<p class="lg-older"><a class="text-link" href="{E(_query(type=cat, who=who, before=entries[-1]["ts"]))}">Older entries →</a></p>' if more and entries else ''
    filt = ''
    if (who and who == 'the queue') or before:
        bits = [f'by <b>{E(who)}</b>' if who else '', f'before {E(before[:16].replace("T", " "))}' if before else '']
        filt = f'<p class="lg-filter">Showing entries {" ".join(b for b in bits if b)}. <a class="inline" href="{E(_query(type=cat))}">Clear</a></p>'
    key = ''.join(f'<li><span class="lg-ico">{doodles.icon(k)}</span>{E(v["label"])}</li>' for k, v in wt.TYPES.items())
    table = (f'<div class="lg-wrap"><table class="log{" solo" if who and who != "the queue" else ""}"><thead><tr><th>UTC</th><th>Type</th><th>What</th><th>Problem</th><th>Who</th><th>Ref</th></tr></thead>'
             f'{"".join(body)}</table></div>') if entries else '<p class="empty">Nothing here yet.</p>'
    hero = _profile(c, who) if who and who != 'the queue' else '''<section class="sub-hero lg-hero"><h1>Activity log</h1>
<p class="lead">Every task picked up, submission, review, finding and question, newest first.</p>
<p class="sub"><a class="inline" href="/challenge/api/work/events">Research events as JSON</a> · <a class="inline" href="/challenge/api/activity">Evidence-card events as JSON</a> · <a class="inline" href="/challenge/queue">Open tasks</a> · <a class="inline" href="/challenge/leaderboard">Leaderboard</a></p></section>'''
    return f'''{hero}
<nav class="chips" aria-label="Filter the log">{"".join(chips)}</nav>{filt}
<details class="lg-key"><summary>Task types</summary><ul>{key}</ul></details>
{table}{older}'''
