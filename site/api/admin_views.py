"""Admin desk for admins and stewards signed in with GitHub (account session and its CSRF token). Stewards see and change
only their problem areas. Steering forms run through the director command service (director.web_apply), so the desk and
the research director skill make the same changes and leave the same Activity log entries (channel 'web').
People and Activity pages are for admins."""
import html
import json
import re
import urllib.parse

import accounts
import director
import director_auth
import engine
import mission_events
import missions
import work_types as wt
from work_views import status_tag, type_tag, render

E = html.escape


def login_page(error=None, github=False):
    err = f'<p class="form-error" role="alert">{E(error)}</p>' if error else ''
    gh = '<p><a class="button" href="/challenge/auth/github?next=/challenge/admin">Sign in with GitHub</a></p>' if github else ''
    return f'''<section class="sub-hero"><p class="label">(Admin)</p><h1>Maintainer sign-in.</h1>
<p class="lead">Admins and stewards sign in with GitHub. An admin gives your account its role on the People page.</p>{err}{gh}</section>'''


def only_admins(admin):
    return f'''<section class="sub-hero"><p class="label">(Admin · {E(admin['handle'])} · steward)</p><h1>Admins only.</h1>
<p class="lead">People and the Activity log are for admins. <a class="inline" href="/challenge/admin">Back to the desk</a>.</p></section>'''


def _can(admin, problem_id):
    return admin['scopes'] is None or problem_id in admin['scopes']


def _is_admin(admin):
    return admin['scopes'] is None


def nav(admin, here=''):
    links = [('/challenge/admin', 'Desk'), ('/challenge/admin/portfolio', 'Portfolio'), ('/challenge/admin/live', 'Live')]
    if _is_admin(admin):
        links += [('/challenge/admin/people', 'People'), ('/challenge/admin/activity', 'Activity')]
    return '<nav class="admin-nav">' + ''.join(f'<a href="{u}"{" aria-current=page" if u == here else ""}>{"<b>" + t + "</b>" if u == here else t}</a>' for u, t in links) + '</nav>'


def _form(admin, do, fields, button, cls=''):
    return (f'<form class="admin-inline {cls}" method="post" action="/challenge/admin/action"><input type="hidden" name="csrf" value="{E(admin["csrf"])}">'
            f'<input type="hidden" name="do" value="{E(do)}">{fields}<button class="button small" type="submit">{E(button)}</button></form>')


def _scoped_programs(c, admin):
    rows = c.execute('SELECT pr.*, pb.title pt FROM programs pr JOIN problems pb ON pb.id=pr.problem_id ORDER BY pb.number IS NULL, pb.number, pr.id').fetchall()
    return [r for r in rows if _can(admin, r['problem_id'])]


def _review_queue(subs, admin, programs):
    labels = {'agent_accepted': '✓ Agent accepted', 'unreviewed': 'Awaiting review',
              'changes_requested': 'Changes requested'}
    rows, panels = [], []
    for s in subs:
        wid = engine.wid(s['id'])
        status = s['status']
        applied = status == 'agent_accepted'
        program = E(s['program_id'])
        topic = E(programs[s['program_id']])
        title = E(wt.TYPES[s['type']]['label'])
        author = E(s['handle'] or 'anonymous') + ' · ' + E(s['model'] or '')
        date = E(s['created_at'][:16].replace('T', ' '))
        label = 'Needs adjudication' if s['opinion_ids'] else labels[status]
        rows.append(f'''<a href="#review-{wid}" data-status="{status}" data-program="{program}" data-topic="{topic}">
<span class="rq-line">{wid}<time>{date}</time></span><strong>{title}</strong>
<span class="rq-line">By {author}<b class="{status}">{label}</b></span></a>''')
        explanation = {
            'agent_accepted': 'An independent agent accepted this work. It’s already applied. Requesting changes or rejecting it undoes its effects and reopens the task.',
            'unreviewed': 'This submission has not been reviewed yet. Open it to check the work before deciding.',
            'changes_requested': 'Changes were requested. Check the submission and its review history before deciding.'
        }.get(status, '')
        if s['opinion_ids']:
            links = [f'<a href="/science/{engine.wid(int(i))}">{engine.wid(int(i))}</a>'
                     for i in s['opinion_ids'].split(',')]
            explanation = 'Check the evidence and decide on the original submission. Read the advisory reviews ' + ', '.join(links)
        panels.append(f'''<article id="review-{wid}" tabindex="-1">
<div class="rq-line"><b>{wid}</b><a href="/science/{wid}" target="_blank" rel="noopener">Open submission ↗</a></div>
<h2>{title}</h2><p>By {author}</p><p>{topic} · {date}</p>
<div class="rq-status {status}"><strong>{label}</strong>{explanation}</div>
<form method="post" action="/challenge/admin/action">
<input type="hidden" name="csrf" value="{E(admin['csrf'])}"><input type="hidden" name="do" value="decide">
<input type="hidden" name="submission" value="{s['id']}">
<fieldset><legend>Your decision</legend>
<label><input type="radio" name="verdict" value="accept" required> {'Confirm' if applied else 'Accept'}</label>
<label><input type="radio" name="verdict" value="changes_requested"> Request changes</label>
<label><input type="radio" name="verdict" value="reject"> Reject</label></fieldset>
<label>Public reason<textarea name="note" required minlength="10" rows="3" aria-describedby="hint-{wid}"></textarea></label>
<p id="hint-{wid}">At least 10 characters. Your decision and reason will be public under <b>{E(admin['handle'])}</b>.</p>
<button type="submit">Record decision</button></form></article>''')
    statuses = ''.join(f'<option value="{key}">{label}</option>' for key, label in labels.items())
    topics = ''.join(f'<option value="{E(key)}">{E(programs[key])}</option>' for key in sorted({s['program_id'] for s in subs}))
    return f'''<section id="decisions">
<aside><h2>Review queue (<span aria-live="polite">{len(rows)}</span>)</h2>
<div class="rq-filters" hidden><input type="search" aria-label="Search submissions" placeholder="Search submissions…">
<select aria-label="Status"><option value="">All statuses</option>{statuses}</select>
<select aria-label="Program"><option value="">All programs</option>{topics}</select></div>
<nav aria-label="Submissions">{''.join(rows)}</nav>
<p role="status" hidden>{'No matches. Try another search or filter.' if rows else 'No submissions to review.'}</p></aside>
<div class="rq-detail"><a href="#decisions">← Back to queue</a>{''.join(panels)}</div></section>'''


def dashboard(c, admin, msg=None, token_notice=None):
    progs = _scoped_programs(c, admin)
    pids = [p['id'] for p in progs] or ['']
    q = ','.join('?' * len(pids))
    notice = f'<p class="admin-msg" role="status">{E(msg)}</p>' if msg else ''
    if token_notice:
        what = 'Invite link' if token_notice[1].startswith('http') else 'One-time token'
        notice += (f'<div class="admin-msg token"><p><b>{what} for {E(token_notice[0])}.</b> Copy it now; it cannot be shown again.</p>'
                   f'<p class="mono">{E(token_notice[1])}</p></div>')

    # 1. Designs awaiting expert sign-off
    designs = c.execute(f"SELECT * FROM nodes WHERE kind='design' AND status='awaiting_expert' AND program_id IN ({q}) ORDER BY id", pids).fetchall()
    design_items = ''.join(f'''<li><p class="label">{engine.nid(d['id'])} · {E(d['program_id'])}</p><h3><a class="inline" href="/science/{engine.nid(d['id'])}">{E(d['title'])}</a></h3>
{_form(admin, 'approve_design', f'<input type="hidden" name="node" value="{d["id"]}"><input name="note" placeholder="Expert sign-off note (who reviewed, what was checked)" required minlength="10">', 'Approve design')}</li>''' for d in designs)

    # 2. Submissions needing or allowing a human decision
    # Surface unresolved cases before the ordinary queue is truncated.
    subs = c.execute(f"""SELECT s.*, pending.opinion_ids FROM work_submissions s
        LEFT JOIN (SELECT target_id, group_concat(submission_id) opinion_ids, min(created_at) oldest
                   FROM review_opinions WHERE resolution_id IS NULL GROUP BY target_id) pending
        ON pending.target_id=s.id
        WHERE s.type!='review' AND s.program_id IN ({q})
          AND (pending.target_id IS NOT NULL OR s.status IN ('unreviewed','agent_accepted','changes_requested'))
        ORDER BY pending.oldest IS NULL, pending.oldest,
                 CASE s.status WHEN 'agent_accepted' THEN 0 WHEN 'unreviewed' THEN 1 ELSE 2 END,
                 s.id DESC LIMIT 80""", pids).fetchall()
    queue = _review_queue(subs, admin, {p['id']: p['title'] for p in progs})

    # 3. Tasks
    prog_opts = ''.join(f'<option value="{E(p["id"])}">{E(p["pt"])} — {E(p["title"])}</option>' for p in progs)
    type_opts = ''.join(f'<option value="{k}">{E(v["label"])}</option>' for k, v in wt.TYPES.items() if k in wt.SCOUTABLE)
    create = _form(admin, 'create_task', f'''<select name="program" required>{prog_opts}</select><select name="type">{type_opts}</select>
<input name="title" placeholder="Title" required minlength="10"><textarea name="instructions" rows="4" placeholder="Instructions for the agent" required minlength="40"></textarea>
<input name="inputs" placeholder="Input URLs, space-separated"><label><input type="checkbox" name="cap" value="web" checked> web</label>
<label><input type="checkbox" name="cap" value="exec"> exec</label>
<input name="data_caps" placeholder="Other needs, e.g. gpu model:cellgemma data:ukb (optional)">
<input name="minutes" type="number" min="5" max="480" value="45"><input name="needed" type="number" min="0" max="50" value="1" title="0 = open-ended">''', 'Create task', 'stack')
    tasks = c.execute(f"SELECT * FROM work_tasks WHERE program_id IN ({q}) AND status='open' ORDER BY id DESC LIMIT 60", pids).fetchall()
    task_items = ''.join(f'''<li><span class="mono">{engine.tid(t['id'])}</span> {type_tag(t['type'])} <a class="inline" href="/challenge/t/{t['id']}">{E(t['title'][:120])}</a>
{_form(admin, 'close_task', f'<input type="hidden" name="task" value="{t["id"]}">', 'Close')}</li>''' for t in tasks)

    # 4. Problems and programs
    prob_rows = []
    for pb in c.execute('SELECT * FROM problems ORDER BY number IS NULL, number').fetchall():
        if not _can(admin, pb['id']):
            continue
        weight_form = _form(admin, 'set_problem_weight', f'<input type="hidden" name="problem" value="{E(pb["id"])}"><input name="weight" type="number" step="0.05" min="0" max="5" value="{pb["weight"]}">', 'Set') if _is_admin(admin) else f'<span class="mono">{pb["weight"]}</span>'
        programs = []
        for p in c.execute('SELECT * FROM programs WHERE problem_id=?', (pb['id'],)):
            fields = f'<input type="hidden" name="program" value="{E(p["id"])}"><input name="weight" type="number" step="0.05" min="0" max="5" value="{p["weight"]}">'
            programs.append(f'<li>{E(p["title"])} <span class="mono">{E(p["id"])}</span> {_form(admin, "set_program_weight", fields, "Set")}</li>')
        programs = ''.join(programs)
        add_prog = _form(admin, 'add_program', f'<input type="hidden" name="problem" value="{E(pb["id"])}"><input name="slug" placeholder="program-id" required pattern="[a-z0-9-]{{3,40}}"><input name="title" placeholder="Program title" required><input name="goal" placeholder="Goal with a measurable target" required minlength="20">', 'Add program')
        prob_rows.append(f'<li><h3>{E(pb["title"])} <span class="mono">{E(pb["id"])}</span></h3><p>Weight {weight_form}</p><ul>{programs}</ul>{add_prog}</li>')
    add_problem = _form(admin, 'add_problem', '<input name="slug" placeholder="problem-id" required pattern="[a-z0-9-]{3,40}"><input name="title" placeholder="Title" required><input name="summary" placeholder="One-sentence summary" required minlength="20"><input name="source" placeholder="Source URL (optional)">', 'Add problem area') if _is_admin(admin) else ''

    researchers = ''.join(f'<li><b>{E(a["handle"])}</b> · {E(a["role"])} · joined {E(a["created_at"][:10])}</li>'
                          for a in c.execute("SELECT handle, role, created_at FROM accounts WHERE role<>'contributor' ORDER BY role, id DESC"))
    invite = _form(admin, 'invite', '<input name="label" placeholder="Their name (optional)" maxlength="80"><input name="uses" type="number" min="1" max="500" value="1" title="How many people can use this link">', 'Make invite link')
    role_opts = ''.join(f'<option value="{r}">{r.capitalize()}</option>' for r in accounts.ROLES)
    set_role = _form(admin, 'set_role', f'<input name="handle" placeholder="handle" required maxlength="40"><select name="role">{role_opts}</select>', 'Set role') if _is_admin(admin) else ''
    roles = (f'<h3 class="h-small">Change a role</h3><p>Anyone who has signed in once. Stewards get their areas on the '
             f'<a class="inline" href="/challenge/admin/people">People</a> page.</p>{set_role}<ul class="admin-list">{researchers}</ul>') if _is_admin(admin) else ''
    people = (f'<section class="admin-sec" id="researchers"><h2>Researchers and roles</h2><p>Contributors donate agents. Researchers also add research questions, by form or API '
              f'(portal: <a class="inline" href="/challenge/researchers">/challenge/researchers</a>). Stewards steer their problem areas; admins steer everything and manage people.</p>'
              f'<h3 class="h-small">Invite a researcher</h3><p>They pick a name and can add questions straight away.</p>{invite}{roles}</section>')

    stewards = ''
    if _is_admin(admin):
        waiting = accounts.steward_requests(c, 'pending')
        none = '<li class="empty">None waiting.</li>'
        items = ''.join(f'''<li><p><b>{E(r["handle"])}</b> asks to steward <a class="inline" href="/challenge/p/{E(r["problem"])}">{E(r["problem_title"] or r["problem"])}</a>
<span class="muted">· {E(r["created_at"][:10])} · request {r["id"]}</span></p><p>{E(r["note"])}</p>
{_form(admin, 'command', f'<input type="hidden" name="op" value="decide_steward_request"><input type="hidden" name="request" value="{r["id"]}"><input type="hidden" name="approve" value="true"><input name="note" placeholder="Note (optional)" maxlength="1000">', 'Approve')}
{_form(admin, 'command', f'<input type="hidden" name="op" value="decide_steward_request"><input type="hidden" name="request" value="{r["id"]}"><input type="hidden" name="approve" value="false"><input name="note" placeholder="Why not (optional)" maxlength="1000">', 'Decline')}</li>''' for r in waiting)
        stewards = (f'<section class="admin-sec" id="stewards"><h2>Steward requests ({len(waiting)})</h2><p>People asking to help run an existing area. '
                    f'Approving makes them its steward. Requests and decisions show in the <a class="inline" href="/challenge/activity?type=direction">direction log</a>.</p>'
                    f'<ul class="admin-list">{items or none}</ul></section>')

    stats = c.execute("SELECT (SELECT COUNT(*) FROM work_submissions), (SELECT COUNT(*) FROM work_tasks WHERE status='open'), (SELECT COUNT(*) FROM nodes WHERE kind='hypothesis')").fetchone()
    requests = f'<a href="#stewards">Steward requests ({len(waiting)})</a>' if stewards else ''
    return f'''<link rel="stylesheet" href="/challenge/desk.css?v=1">
<div id="desk"><div class="desk-bar"><h1>Maintainer desk</h1>
<a href="#decisions">Review queue</a><a href="#designs">Designs ({len(designs)})</a>{requests}
<details><summary>More tools</summary><div>
{nav(admin, '/challenge/admin')}<a href="#tasks">Tasks</a><a href="#problems">Problems</a><a href="#researchers">Researchers</a>
<p>{stats[0]} submissions · {stats[1]} open tasks · {stats[2]} hypotheses</p>
<form method="post" action="/challenge/admin/logout"><input type="hidden" name="csrf" value="{E(admin['csrf'])}"><button type="submit">Sign out</button></form></div></details></div>
{notice}{queue}<div class="desk-tools">{stewards}
<section class="admin-sec" id="designs"><h2>Experiment designs awaiting expert sign-off ({len(designs)})</h2><ul class="admin-list">{design_items or '<li class="empty">None waiting.</li>'}</ul></section>
<section class="admin-sec" id="tasks"><h2>Tasks</h2>{create}<details class="admin-details"><summary>Open tasks ({len(tasks)})</summary><ul class="admin-list">{task_items or '<li class="empty">None.</li>'}</ul></details></section>
<section class="admin-sec" id="problems"><h2>Problems and programs</h2><details class="admin-details"><summary>Weights and programs ({len(prob_rows)} problems)</summary><ul class="admin-list">{''.join(prob_rows)}</ul></details>{add_problem}</section>{people}</div></div><script src="/challenge/desk.js?v=1"></script>'''


def _form_op(form):
    """One operation from form fields: op=<name> plus its fields; changes.<field> fields become the changes object.
    An `operations` field may carry a JSON list instead."""
    if form.get('operations'):
        try:
            ops = json.loads(form['operations'][0])
        except ValueError:
            raise wt.Invalid('operations must be JSON')
        return ops if isinstance(ops, list) else [ops]
    op, changes = {}, {}
    for k, v in form.items():
        if k in ('csrf', 'do', 'reason', 'next'):
            continue
        val = v if len(v) > 1 or k in ('caps', 'inputs') else v[0]
        if k.startswith('changes.'):
            changes[k[8:]] = None if val == '' else val
        else:
            op[k] = val
    if changes:
        op['changes'] = changes
    return [op]


def act(c, admin, form, base=''):
    """Apply one desk action. Returns (message, token_notice)."""
    do = form.get('do', [''])[0]
    get = lambda k, d='': (form.get(k) or [d])[0].strip()
    actor = admin['handle']
    reason = get('reason') or None

    def command(ops, why=None):
        return director.web_apply(c, admin, ops, why or reason, base)

    def need_scope(program_id=None, problem_id=None):
        pb = problem_id or engine.problem_of_program(c, program_id)
        if pb is None or not _can(admin, pb):
            raise engine.Rejected('Outside your stewardship scope.', 403)

    def need_admin(what):
        if not _is_admin(admin):
            raise engine.Rejected(f'Only admins {what}.', 403)

    if do == 'command':
        r = command(_form_op(form))
        return 'Done: ' + '; '.join(ch['summary'] for ch in r['changes']) + f' (receipt {r["receipt_id"]}).', None
    if do == 'undo':
        r = command([dict(op='undo', receipt=get('receipt'))], reason or f'undo receipt {get("receipt")}')
        return r['changes'][0]['summary'] + '.', None
    if do == 'decide':
        sub = engine.submission(c, int(get('submission', '0') or 0))
        if sub is None:
            raise engine.Rejected('No such submission', 404)
        need_scope(sub['program_id'])
        command([dict(op='record_decision', submission=sub['id'], verdict=get('verdict'), note=get('note'))], get('note'))
        return f'Recorded {get("verdict")} on {engine.wid(sub["id"])}.', None
    if do == 'approve_design':
        n = engine.node(c, int(get('node', '0') or 0))
        if n is None:
            raise engine.Rejected('No such design', 404)
        need_scope(n['program_id'])
        engine.approve_design(c, n['id'], actor, get('note'))
        mission_events.record(c, 'design.approved', actor, account_id=admin['id'], channel='web', scope=engine.problem_of_program(c, n['program_id']),
                              entity=('node', n['id']), reason=get('note'), before=dict(status=n['status']), after=dict(status='expert_approved'))
        return f'Approved {engine.nid(n["id"])}.', None
    if do == 'create_task':
        program, kind = get('program'), get('type')
        need_scope(program)
        if kind not in wt.SCOUTABLE:
            raise wt.Invalid('Admins create map, audit, hypothesize, build or synthesize tasks; other types arise from the workflow.')
        caps = wt.clean_caps([x for x in form.get('cap', []) if x in wt.CAPS] + get('data_caps').replace(',', ' ').split())
        r = command([dict(op='schedule_check', program=program, type=kind, title=get('title'), instructions=get('instructions'),
                          inputs=get('inputs').split(), caps=caps, est_minutes=get('minutes', '45') or 45, needed=get('needed', '1') or 1)],
                    reason or f'task created from the desk: {get("title")[:80]}')
        return f'Created {engine.tid(r["changes"][0]["entity"][1])}.', None
    if do in ('close_task', 'reopen_task'):
        r = command([dict(op=do, task=get('task'))], reason or do.replace('_', ' '))
        return r['changes'][0]['summary'] + '.', None
    if do == 'set_program_weight':
        program = get('program')
        need_scope(program)
        r = command([dict(op='set_program_weight', program=program, weight=get('weight', '1') or 1)], reason or 'weight changed from the desk')
        return f'Weight of {program} set to {r["changes"][0]["after"]["weight"]}.', None
    if do == 'set_problem_weight':
        need_admin('set problem weights')
        r = command([dict(op='set_problem_weight', problem=get('problem'), weight=get('weight', '1') or 1)], reason or 'weight changed from the desk')
        return f'Weight of {get("problem")} set to {r["changes"][0]["after"]["weight"]}.', None
    if do == 'add_program':
        problem = get('problem')
        need_scope(problem_id=problem)
        slug = get('slug')
        if not re.fullmatch(r'[a-z0-9-]{3,40}', slug):
            raise wt.Invalid('Program id: 3–40 lowercase letters, digits or hyphens')
        if c.execute('SELECT 1 FROM programs WHERE id=?', (slug,)).fetchone():
            raise wt.Invalid('That program id exists')
        c.execute('INSERT INTO programs(id,problem_id,title,goal,created_at) VALUES(?,?,?,?,?)',
                  (slug, problem, wt.text(get('title'), 'title', 200, minimum=5), wt.text(get('goal'), 'goal', 1500, minimum=20), engine.now()))
        mission_events.record(c, 'program.created', actor, account_id=admin['id'], channel='web', scope=problem, entity=('program', slug), reason=reason,
                              after=dict(title=get('title'), problem=problem), public=True, program_id=slug, problem=problem)
        engine.replenish(c)
        return f'Program {slug} created with standing tasks.', None
    if do == 'add_problem':
        need_admin('add problem areas')
        slug, _ = missions.create_problem(c, get('slug'), get('title'), get('summary'), actor, get('source'), channel='web', account_id=admin['id'], reason=reason)
        return f'Problem area {slug} created.', None
    if do == 'set_role':
        need_admin('change roles')
        accounts.set_role(c, get('handle'), get('role'), actor, account_id=admin['id'], channel='web', reason=reason)
        return f'{get("handle")} is now {get("role")}.', None
    if do == 'set_areas':
        need_admin('change steward areas')
        new = accounts.set_areas(c, get('account'), form.get('area', []), actor, account_id=admin['id'], channel='web', reason=reason)
        return 'Areas: ' + (', '.join(new) or 'none') + '.', None
    if do == 'revoke_director':
        need_admin('revoke other people’s sign-ins')
        director_auth.revoke(c, int(get('credential', '0') or 0), actor, account_id=admin['id'], channel='web', reason=reason)
        return 'Sign-in revoked.', None
    if do == 'invite':
        label, uses = get('label'), int(get('uses', '1') or 1)
        return 'Invite link made.', (label or 'a researcher', f'{base}/challenge/invite/{accounts.create_invite(c, label, uses, actor)}')
    raise wt.Invalid('Unknown action')


# ---------- People ----------

def _when(ts):
    return E((ts or 'never')[:16].replace('T', ' '))


def people_page(c, admin, q, msg=None):
    term = (q.get('q') or '').strip().lstrip('@')[:40]
    role = q.get('role') if q.get('role') in accounts.ROLES else None
    rows = c.execute('''SELECT a.*, (SELECT COUNT(*) FROM director_credentials d WHERE d.account_id=a.id AND d.revoked_at IS NULL) signins,
                        (SELECT GROUP_CONCAT(problem_id, ', ') FROM account_areas x WHERE x.account_id=a.id) areas
                        FROM accounts a WHERE (?='' OR a.handle LIKE ? OR a.github_login LIKE ?) AND (? IS NULL OR a.role=?)
                        ORDER BY CASE a.role WHEN 'admin' THEN 0 WHEN 'steward' THEN 1 WHEN 'researcher' THEN 2 ELSE 3 END, a.id DESC LIMIT 200''',
                     (term, f'%{term}%', f'%{term}%', role, role)).fetchall()
    role_opts = '<option value="">Any role</option>' + ''.join(f'<option value="{r}"{" selected" if r == role else ""}>{r.capitalize()}</option>' for r in accounts.ROLES)
    items = ''.join(f'''<li><h3><a class="inline" href="/challenge/admin/people/{a['id']}">{E(a['handle'])}</a> · {E(a['role'])}</h3>
<p>{('Areas: ' + E(a['areas']) + ' · ') if a['areas'] else ''}{a['signins']} director sign-in{'s' if a['signins'] != 1 else ''} · joined {E(a['created_at'][:10])} · last API use {_when(a['last_used_at'])}</p></li>''' for a in rows)
    legacy = accounts.legacy_admins(c)
    legacy_html = ('<section class="admin-sec"><h2>From the old maintainer list</h2><p>These had pasted tokens and no matching account yet. '
                   'Once they sign in with GitHub, give them their role here.</p><ul class="admin-list">' +
                   ''.join(f'<li><b>{E(r["handle"])}</b> · {"admin" if r["role"] == "owner" else "steward"} · {E(", ".join(json.loads(r["scopes_json"] or "[]")))}</li>' for r in legacy) +
                   '</ul></section>') if legacy else ''
    notice = f'<p class="admin-msg" role="status">{E(msg)}</p>' if msg else ''
    return f'''<section class="sub-hero"><p class="label">(Admin · {E(admin['handle'])})</p><h1>People.</h1>
<p class="lead">Everyone who signed in with GitHub. Admins steer everything and manage people. Stewards steer inside their problem areas. Researchers also add questions.</p>
{nav(admin, '/challenge/admin/people')}{notice}</section>
<form class="admin-inline" method="get" action="/challenge/admin/people"><input name="q" value="{E(term)}" placeholder="Search by handle" aria-label="Search by handle">
<select name="role" aria-label="Role">{role_opts}</select><button class="button small" type="submit">Search</button></form>
<section class="admin-sec"><ul class="admin-list">{items or '<li class="empty">Nobody matches.</li>'}</ul></section>{legacy_html}'''


def _event_line(e):
    who = E(e['actor'] or 'system')
    if e.get('actor_account_id'):
        who = f'<a class="inline" href="/challenge/admin/people/{e["actor_account_id"]}">{who}</a>'
    target = f' {E(e["entity_type"])} {E(str(e["entity_id"] or ""))}' if e.get('entity_type') else ''
    if e.get('entity_type') == 'account' and e.get('entity_id'):
        target = f' <a class="inline" href="/challenge/admin/people/{E(e["entity_id"])}">account {E(e["entity_id"])}</a>'
    elif e.get('entity_type') == 'mission':
        target = f' <a class="inline" href="/science/missions/{E(str(e["entity_id"]))}">mission {E(str(e["entity_id"]))}</a>'
    change = ''
    if e.get('before') is not None or e.get('after') is not None:
        change = f'<p class="mono">{E(json.dumps(e.get("before"), ensure_ascii=False)[:400])} → {E(json.dumps(e.get("after"), ensure_ascii=False)[:400])}</p>'
    reason = f'<p>{E(e["reason"])}</p>' if e.get('reason') else ''
    rid = e.get('request_id') or ''
    receipt = f' · <a class="inline" href="/challenge/admin/activity?request={E(rid)}">{E(rid)}</a>' if rid.startswith('receipt-') else ''
    return (f'<li><p class="label">#{e["id"]} · {_when(e["created_at"])} · {E(e["channel"])}{" · " + E(e["scope"]) if e.get("scope") else ""}{receipt}</p>'
            f'<p><b>{who}</b> {E(e["type"])}{target}</p>{change}{reason}</li>')


def person_page(c, admin, account_id, q, msg=None):
    a = c.execute('SELECT * FROM accounts WHERE id=?', (account_id,)).fetchone()
    if not a:
        raise engine.Rejected('No such account', 404)
    mine = set(accounts.areas(c, a['id']))
    role_opts = ''.join(f'<option value="{r}"{" selected" if r == a["role"] else ""}>{r.capitalize()}</option>' for r in accounts.ROLES)
    back = f'<input type="hidden" name="next" value="/challenge/admin/people/{a["id"]}">'
    role_form = _form(admin, 'set_role', f'<input type="hidden" name="handle" value="{E(a["handle"])}">{back}<select name="role" aria-label="Role">{role_opts}</select>'
                                         '<input name="reason" placeholder="Why (kept in the Activity log)" maxlength="500">', 'Change role')
    boxes = ''.join(f'<label><input type="checkbox" name="area" value="{E(p["id"])}"{" checked" if p["id"] in mine else ""}> {E(p["title"])}</label>'
                    for p in c.execute('SELECT id, title FROM problems ORDER BY number IS NULL, number, id'))
    area_form = _form(admin, 'set_areas', f'<input type="hidden" name="account" value="{a["id"]}">{back}<div class="scopes">{boxes}</div>'
                                          '<input name="reason" placeholder="Why (kept in the Activity log)" maxlength="500">', 'Save areas', 'stack')
    creds = director_auth.credentials(c, a['id'], include_revoked=True)
    cred_items = []
    for r in creds:
        state = (f'· revoked {_when(r["revoked_at"])} by {E(r["revoked_by"] or "")}' if r['revoked_at'] else
                 _form(admin, 'revoke_director', f'<input type="hidden" name="credential" value="{r["id"]}">{back}<input name="reason" placeholder="Why" maxlength="500">', 'Revoke'))
        cred_items.append(f'<li><span class="mono">{E(r["hint"])}</span> {E(r["label"] or "")} · signed in {_when(r["created_at"])} · last used {_when(r["last_used_at"])} {state}</li>')
    about = mission_events.history(c, 'account', a['id'], 100)
    by = [mission_events.row(r) for r in c.execute('SELECT * FROM audit_events WHERE actor_account_id=? ORDER BY id DESC LIMIT 100', (a['id'],))]
    hist = sorted({e['id']: e for e in about + by}.values(), key=lambda e: -e['id'])
    notice = f'<p class="admin-msg" role="status">{E(msg)}</p>' if msg else ''
    gh = f' · GitHub <a class="inline" href="https://github.com/{E(a["github_login"])}">{E(a["github_login"])}</a>' if a['github_login'] else ''
    return f'''<section class="sub-hero"><p class="label">(People · <a class="inline" href="/challenge/admin/people">all</a>)</p><h1>{E(a['handle'])}</h1>
<p class="lead">{E(a['role'].capitalize())}{gh} · joined {E(a['created_at'][:10])}{' · credited as anonymous' if a['anonymous'] else ''}</p>
{nav(admin, '/challenge/admin/people')}{notice}</section>
<section class="admin-sec"><h2>Role</h2>{role_form}</section>
<section class="admin-sec"><h2>Steward areas</h2><p>A steward steers missions, priorities inside the area, pauses, checks and decisions in these problems.</p>{area_form}</section>
<section class="admin-sec"><h2>Research director sign-ins</h2><ul class="admin-list">{''.join(cred_items) or '<li class="empty">None.</li>'}</ul></section>
<section class="admin-sec"><h2>History</h2><p>Changes to this person and changes they made, newest first.</p><ul class="admin-list">{''.join(_event_line(e) for e in hist) or '<li class="empty">Nothing yet.</li>'}</ul></section>'''


# ---------- Activity log ----------

PAGE = 50


def activity_query(c, q):
    """Newest first. Filters: person (handle or id), area (problem id), type (prefix such as "mission." or an exact type),
    channel, request (receipt-N). Paging with before=<event id>. Returns (rows, cursor for older or None)."""
    where, args = [], []
    person = (q.get('person') or '').strip()
    if person:
        acct = accounts.find(c, person)
        if not acct:
            return [], None
        where.append('(actor_account_id=? OR (entity_type=? AND entity_id=?))')
        args += [acct['id'], 'account', str(acct['id'])]
    if q.get('area'):
        where.append('scope=?')
        args.append(q['area'].strip())
    if q.get('type'):
        t = q['type'].strip()
        prefix = t.endswith(('.', '*'))
        where.append('type LIKE ?' if prefix else 'type=?')
        args.append(t.rstrip('*') + '%' if prefix else t)
    if q.get('channel') in mission_events.CHANNELS:
        where.append('channel=?')
        args.append(q['channel'])
    if q.get('request'):
        where.append('request_id=?')
        args.append(q['request'].strip())
    if (q.get('before') or '').isdigit():
        where.append('id<?')
        args.append(int(q['before']))
    rows = [mission_events.row(r) for r in c.execute(f'SELECT * FROM audit_events {"WHERE " + " AND ".join(where) if where else ""} ORDER BY id DESC LIMIT ?',
                                                     args + [PAGE + 1])]
    return rows[:PAGE], (rows[PAGE - 1]['id'] if len(rows) > PAGE else None)


def activity_page(c, admin, q, msg=None):
    rows, older = activity_query(c, q)
    keep = {k: q[k] for k in ('person', 'area', 'type', 'channel', 'request') if q.get(k)}
    areas = ''.join(f'<option value="{E(p[0])}"{" selected" if q.get("area") == p[0] else ""}>{E(p[0])}</option>' for p in c.execute('SELECT id FROM problems ORDER BY number IS NULL, number, id'))
    types = sorted({r[0].split('.')[0] + '.' for r in c.execute('SELECT DISTINCT type FROM audit_events')})
    type_opts = ''.join(f'<option value="{E(t)}"{" selected" if q.get("type") == t else ""}>{E(t.rstrip("."))}</option>' for t in types)
    channels = ''.join(f'<option value="{ch}"{" selected" if q.get("channel") == ch else ""}>{ch}</option>' for ch in mission_events.CHANNELS)
    more = f'<p><a class="button small" href="/challenge/admin/activity?{E(urllib.parse.urlencode(dict(keep, before=older)))}">Older</a></p>' if older else ''
    undo = ''
    if (q.get('request') or '').startswith('receipt-'):
        undo = _form(admin, 'undo', f'<input type="hidden" name="receipt" value="{E(q["request"][8:])}"><input type="hidden" name="next" value="/challenge/admin/activity?request={E(q["request"])}">'
                                    '<input name="reason" placeholder="Why undo (kept in the log)" maxlength="500">', 'Undo this change')
    refused = ''.join(f'<li><p class="label">{_when(r["created_at"])} · {E(r["channel"] or "")} · {r["code"]}</p><p><b>{E(r["actor"] or "unknown")}</b>: {E(r["error"])}</p>'
                      f'<p class="mono">{E(r["operation_json"][:300])}</p></li>' for r in c.execute('SELECT * FROM rejected_actions ORDER BY id DESC LIMIT 20'))
    notice = f'<p class="admin-msg" role="status">{E(msg)}</p>' if msg else ''
    return f'''<section class="sub-hero"><p class="label">(Admin · {E(admin['handle'])})</p><h1>Activity log.</h1>
<p class="lead">Every change to roles, areas, sign-ins, missions, priorities, shares, pauses and decisions: who, when, from the desk or the skill, before and after, and why.</p>
{nav(admin, '/challenge/admin/activity')}{notice}</section>
<form class="admin-inline" method="get" action="/challenge/admin/activity"><input name="person" value="{E(q.get('person') or '')}" placeholder="Person" aria-label="Person">
<select name="area" aria-label="Area"><option value="">Any area</option>{areas}</select><select name="type" aria-label="Action"><option value="">Any action</option>{type_opts}</select>
<select name="channel" aria-label="Channel"><option value="">Any channel</option>{channels}</select><button class="button small" type="submit">Filter</button></form>{undo}
<section class="admin-sec"><ul class="admin-list">{''.join(_event_line(e) for e in rows) or '<li class="empty">Nothing matches.</li>'}</ul>{more}</section>
<section class="admin-sec"><h2>Refused</h2><p>Requests that were turned down, newest first.</p><ul class="admin-list">{refused or '<li class="empty">None.</li>'}</ul></section>'''
