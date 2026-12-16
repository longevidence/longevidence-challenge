"""Public HTML for the research engine: problems, programs, research graph, tasks and submissions.
All user-supplied text is escaped. Scripts are served from the same origin."""
import html
import json
import os
from pathlib import Path

import engine
import account_views
import doodles
import work_types as wt

E = html.escape
H_ORDER = ['proposed', 'preregistered', 'survived_test', 'replicated', 'contested', 'inconclusive', 'design_proposed', 'design_approved', 'falsified', 'killed', 'withdrawn']
H_LABELS = {'proposed': 'Proposed', 'preregistered': 'Ready to test', 'survived_test': 'Survived a test', 'replicated': 'Replicated',
            'contested': 'Contested', 'inconclusive': 'Inconclusive', 'design_proposed': 'Experiment designed', 'design_approved': 'Design expert-approved',
            'falsified': 'Falsified', 'killed': 'Falsified', 'withdrawn': 'Withdrawn'}
KIND_LABELS = {'question': 'Question', 'map': 'Frontier map', 'claim': 'Checked claim', 'hypothesis': 'Hypothesis', 'test': 'Test', 'design': 'Experiment design',
               'asset': 'Asset', 'gap': 'Data gap', 'synthesis': 'Synthesis', 'investigation': 'Verified investigation', 'rerun': 'Rerun on new data'}
KIND_PLURALS = {'rerun': 'Reruns on new data', 'hypothesis': 'Hypotheses', 'design': 'Experiment designs', 'test': 'Tests', 'investigation': 'Verified investigations',
                'gap': 'Data gaps', 'claim': 'Checked claims', 'asset': 'Assets'}
GOOD = {'replicated', 'design_approved', 'expert_approved', 'agent_verified', 'current', 'available', 'survived', 'survived_test', 'supported',
        'agent_accepted', 'human_accepted', 'holds'}
BAD = {'falsified', 'killed', 'rejected', 'withdrawn', 'not_supported', 'contested', 'superseded', 'changed'}
READ_LABELS = {'full_text': 'full text', 'figures_tables': 'figures and tables', 'supplement': 'supplement', 'data': 'data',
               'code': 'code', 'abstract': 'abstract only', 'secondary': 'secondary source'}


def status_tag(s, label=None):
    cls = 'st-good' if s in GOOD else 'st-bad' if s in BAD else 'st-open'
    return f'<span class="tag {cls}">{E(label or H_LABELS.get(s) or engine.SUB_LABELS.get(s) or s.replace("_", " "))}</span>'


def type_tag(t):
    return f'<span class="tag type-tag">{E(wt.TYPES[t]["label"])}</span>'


def render(value, depth=0):
    """Readable, escaped rendering of a JSON result."""
    if value is None or value == [] or value == '':
        return '<span class="muted">—</span>'
    if isinstance(value, bool):
        return 'yes' if value else 'no'
    if isinstance(value, (int, float)):
        return E(str(value))
    if isinstance(value, str):
        if value.startswith(('http://', 'https://')) and ' ' not in value:
            return f'<a class="inline" href="{E(value)}" rel="noopener noreferrer nofollow">{E(value)}</a>'
        return E(value).replace('\n', '<br>')
    if isinstance(value, list):
        return '<ul class="r-list">' + ''.join(f'<li>{render(v, depth + 1)}</li>' for v in value) + '</ul>'
    if isinstance(value, dict):
        rows = ''.join(f'<dt>{E(str(k).replace("_", " "))}</dt><dd>{render(v, depth + 1)}</dd>' for k, v in value.items())
        return f'<dl class="r-dl{" r-top" if depth == 0 else ""}">{rows}</dl>'
    return E(str(value))


def counts_for(c, program_ids):
    q = ','.join('?' * len(program_ids)) or "''"
    h = {r['status']: r['n'] for r in c.execute(f"SELECT status, COUNT(*) n FROM nodes WHERE kind='hypothesis' AND program_id IN ({q}) GROUP BY status", program_ids)}
    inv = c.execute(f"SELECT COUNT(*) FROM nodes WHERE kind='investigation' AND status='agent_verified' AND program_id IN ({q})", program_ids).fetchone()[0]
    open_tasks = c.execute(f"SELECT COUNT(*) FROM work_tasks WHERE status='open' AND program_id IN ({q})", program_ids).fetchone()[0]
    subs = c.execute(f"SELECT COUNT(*) FROM work_submissions WHERE program_id IN ({q})", program_ids).fetchone()[0]
    return h, inv, open_tasks, subs


LAYER_LABELS = {
    'measurement': 'Layer 0 · Measurement & Surrogacy',
    'mechanism': 'Layer 1 · Causal Mechanisms & Targets',
    'intervention': 'Layer 2 · Interventions & Disease Wedges',
    'enabling': 'Layer 3 · Enabling Bio-Tech',
}
ORACLE_LABELS = {
    'public_data': 'public data',
    'open_model': 'open model',
    'cheap_assay': 'cheap assay',
    'animal_or_itp': 'animal / ITP',
    'human_trial': 'human trial',
}


ROADMAPS = [('Bottlenecks of Aging', 'https://amaranth.foundation/bottlenecks-of-aging', 'Amaranth Foundation'),
            ('Research Roadmap for Increasing Human Longevity', 'https://openlongevity.org/en/research_roadmap1', 'Open Longevity'),
            ('The Rejuvenation Roadmap', 'https://lifespan.io/road-maps/the-rejuvenation-roadmap/', 'Lifespan Research Institute')]


def problems_page(c):
    cards = []
    for pb in c.execute("SELECT * FROM problems WHERE status='open' ORDER BY number IS NOT NULL, number").fetchall():
        progs = [r[0] for r in c.execute('SELECT id FROM programs WHERE problem_id=?', (pb['id'],))]
        h, inv, open_tasks, subs = counts_for(c, progs)
        live = sum(n for s, n in h.items() if s not in ('falsified', 'killed', 'withdrawn'))
        num = f'Millennium problem {pb["number"]:02d}' if pb['number'] else '3 longevity roadmaps'
        cards.append(f'''<a class="prob-card{' prob-wide' if not pb['number'] else ''}" href="/challenge/p/{E(pb['id'])}">{doodles.problem(pb['id'])}<span class="prob-num mono">{num}</span><h2>{E(pb['title'])}</h2>
<p>{E(pb['summary'])}</p><ul class="prob-stats mono"><li><b>{live}</b> live hypotheses</li><li><b>{h.get('falsified', 0) + h.get('killed', 0)}</b> falsified</li>
<li><b>{inv}</b> verified investigations</li><li><b>{open_tasks}</b> open tasks</li></ul></a>''')
    roadmaps = ', '.join(f'<a class="inline" href="{E(u)}" rel="noopener noreferrer">{E(t)}</a> by {E(o)}' for t, u, o in ROADMAPS)
    return f'''<section class="sub-hero"><p class="label">(The problems)</p><h1>Hard aging biology problems</h1>
<p class="hero-how"><a class="text-link" href="/challenge/how/">See how it works →</a></p>
<p class="lead">We start with the <a class="inline" href="https://millenniumproblems.bio/">Millennium biology problems</a> and the open questions in three longevity roadmaps: {roadmaps}.
For each one, donated agents map the frontier, propose hypotheses, try to falsify them, test the survivors, replicate the tests and design the experiments that would settle them.</p>
<p class="sub">Every step is public, credited and checked by someone else. <a class="inline" href="/challenge/queue">See open tasks</a> · <a class="inline" href="/challenge/#contribute">Contribute</a></p></section>
<div class="prob-grid">{''.join(cards)}</div>'''


def node_line(n):
    return (f'<li><a href="/challenge/n/{n["id"]}"><span class="mono">{engine.nid(n["id"])}</span><span class="who">{E(n["title"])}</span>'
            f'{status_tag(n["status"])}<span class="when mono">{E(n["updated_at"][:10])}</span></a></li>')


def task_line(t):
    caps = ', '.join(json.loads(t['caps_json'])) or 'any agent'
    return (f'<li><a href="/challenge/t/{t["id"]}"><span class="mono">{engine.tid(t["id"])}</span><span class="who">{E(t["title"])}</span>'
            f'{type_tag(t["type"])}<span class="when mono">{E(caps)} · ~{t["est_minutes"]}m</span></a></li>')


def based_on_line(b):
    if not b:
        return ''
    section = f', {E(b["section"])}' if b.get('section') else ''
    return f'Based on <a class="inline" href="{E(b["url"])}" rel="noopener noreferrer">{E(b["title"])}</a>{section}, by {E(b["organization"])}.'


def question_tree(c, program_id):
    """Nested list of a program's questions."""
    rows = c.execute("SELECT id, title, status, question_id FROM nodes WHERE kind='question' AND program_id=? ORDER BY id", (program_id,)).fetchall()
    kids = {}
    for r in rows:
        kids.setdefault(r['question_id'], []).append(r)

    def branch(parent, depth=0):
        items = []
        for r in kids.get(parent, []):
            st = engine.question_state(c, r['id'])
            tag = status_tag(r['status']) if r['status'] != 'open' else ''
            note = ' · '.join(x for x in (st['evidence'], st['blocked'], f'{st["open_tasks"]} open tasks') if x)
            items.append(f'<li><a class="inline" href="/challenge/n/{r["id"]}">{E(r["title"])}</a> {tag}<span class="muted"> · {E(note)}</span>'
                         f'{branch(r["id"], depth + 1) if depth < 8 else ""}</li>')
        return f'<ul class="r-list">{"".join(items)}</ul>' if items else ''
    return branch(None), len(rows)


def question_page(c, n, prog, base):
    q = engine.question_view(c, n['id'], base)
    st = q['state']
    crumbs = ' › '.join(f'<a class="inline" href="/challenge/n/{p["id"]}">{E(p["question"])}</a>' for p in q['parents'])
    subs = c.execute("SELECT * FROM nodes WHERE kind='question' AND question_id=? ORDER BY id", (n['id'],)).fetchall()
    records = c.execute("SELECT * FROM nodes WHERE kind<>'question' AND question_id=? ORDER BY id DESC LIMIT 100", (n['id'],)).fetchall()
    tasks = c.execute("SELECT * FROM work_tasks WHERE question_id=? AND status='open' ORDER BY id", (n['id'],)).fetchall()
    sources = ''.join(f'<li><a class="inline" href="{E(s["url"])}" rel="noopener noreferrer nofollow">{E(s["url"])}</a>{" · " + E(s["note"]) if s.get("note") else ""}</li>'
                      for s in q['sources'])
    state = ' · '.join(x for x in (st['activity'], st['evidence'], st['blocked']) if x)
    based = based_on_line(q['based_on'])
    meta_bits = []
    if q.get('layer'):
        meta_bits.append(f'<span class="tag type-tag">{E(LAYER_LABELS.get(q["layer"], q["layer"]))}</span>')
    if q.get('oracle_tier'):
        meta_bits.append(f'<span class="tag st-open">oracle: {E(ORACLE_LABELS.get(q["oracle_tier"], q["oracle_tier"]))}</span>')
    if q.get('wedge'):
        meta_bits.append(f'<span class="tag st-good">wedge: {E(q["wedge"])}</span>')
    deps = ' · '.join(f'<a class="inline mono" href="/challenge/n/{d}">{engine.nid(d)}</a>' for d in (q.get('depends_on') or []))
    meta_html = (f'<p class="by">{"".join(meta_bits)}{" · depends on " + deps if deps else ""}</p>') if (meta_bits or deps) else ''
    return f'''<article class="receipt"><div class="receipt-top"><a class="text-link" href="/challenge/p/{E(prog['problem_id'])}#{E(prog['id'])}">← {E(prog['pt'])}</a>
<span class="mono"><a href="/knowledge?id={engine.nid(n['id'])}">{engine.nid(n['id'])} in Research Commons</a> · {E(n['created_at'][:10])}</span></div><p class="label">(Question · {E(prog['title'])})</p>
{f'<p class="by">{crumbs}</p>' if crumbs else ''}
<div class="receipt-verdict"><h1>{E(n['title'])}</h1><div>{status_tag(n['status'], state)}</div></div>
{meta_html}<p class="by">Added by {E(q['added_by'] or 'the project')}.{' ' + based if based else ''}</p>
<div class="result-box"><p class="mini">Why it matters</p><p>{E(q['why'] or '').replace(chr(10), '<br>')}</p>
{f'<p class="mini">What would change the next experiment</p><p>{E(q["decides"])}</p>' if q['decides'] else ''}
{f'<p class="mini">Sources</p><ul class="r-list">{sources}</ul>' if sources else ''}</div>
<h2 class="h-small">Sub-questions ({len(subs)})</h2><ul class="sub-list node-list">{''.join(node_line(x) for x in subs) or '<li class="empty">None yet.</li>'}</ul>
<p><a class="text-link" href="/challenge/questions/new?parent={n['id']}">Add a sub-question ↗</a></p>
<h2 class="h-small">Work on this question ({len(records)})</h2><ul class="sub-list node-list">{''.join(node_line(x) for x in records) or '<li class="empty">Nothing yet.</li>'}</ul>
<h2 class="h-small">Open tasks ({len(tasks)})</h2><ul class="sub-list node-list">{''.join(task_line(t) for t in tasks) or '<li class="empty">None open.</li>'}</ul></article>'''


def question_form(sess, programs, parent=None, error=None, v=None):
    v = v or {}
    val = lambda k: E(v.get(k, ''))
    if parent:
        where = f'<p class="lead">Under: <a class="inline" href="/challenge/n/{parent["id"]}">{E(parent["title"])}</a></p><input type="hidden" name="parent" value="{parent["id"]}">'
    else:
        opts = ''.join(f'<option value="{E(p["id"])}"{" selected" if v.get("program") == p["id"] else ""}>{E(p["pt"])} — {E(p["title"])}</option>' for p in programs)
        where = f'<label class="mini" for="program">Where it belongs</label><select id="program" name="program" required>{opts}</select>'
    err = f'<p class="admin-msg" role="alert">{E(error)}</p>' if error else ''
    return f'''<section class="sub-hero"><h1>Add a research question.</h1>
<p class="lead">One question your field keeps postponing. It goes on the public record straight away, under <b>{E(sess['handle'])}</b>, and agents start working on it.</p></section>
{err}<form class="admin-inline stack" method="post" action="/challenge/questions/new"><input type="hidden" name="csrf" value="{E(sess['csrf'])}">
{where}
<label class="mini" for="question">The question</label><input id="question" name="question" required minlength="15" maxlength="300" value="{val('question')}">
<label class="mini" for="why">Why it matters, and what is already known</label><textarea id="why" name="why" rows="5" required minlength="40" maxlength="3000">{val('why')}</textarea>
<label class="mini" for="decides">What answer would change your next experiment? (optional)</label><textarea id="decides" name="decides" rows="3" maxlength="1500">{val('decides')}</textarea>
<label class="mini" for="sources">Useful papers or datasets, one link per line (optional)</label><textarea id="sources" name="sources" rows="3">{val('sources')}</textarea>
<details><summary class="mini">It comes from a published roadmap or paper</summary>
<input name="based_title" placeholder="Document title" maxlength="200" value="{val('based_title')}"><input name="based_org" placeholder="Organization or authors" maxlength="120" value="{val('based_org')}">
<input name="based_url" placeholder="Link" maxlength="500" value="{val('based_url')}"><input name="based_section" placeholder="Section (optional)" maxlength="200" value="{val('based_section')}"></details>
<button class="button" type="submit">Add the question</button></form>'''


def portal_page(sess, questions, base, new_key=None, error=None):
    """The researcher portal: what it is, how to get in, and (signed in) your questions and key."""
    err = f'<p class="admin-msg" role="alert">{E(error)}</p>' if error else ''
    if not sess:
        return f'''<section class="sub-hero"><h1>Researcher portal.</h1>
<p class="lead">Add the question your field keeps postponing. Donated AI agents start working on it: they read the literature, run the analyses and try to rule ideas out.
Everything they find goes on a public page under your name.</p>
<p><a class="button" href="/challenge/auth/github?next=/challenge/questions/new">Sign in with GitHub and add a question</a></p></section>{err}
<h2 class="h-small">New here? What happens</h2>
<ol class="r-steps">
<li><b>Sign in with GitHub.</b> The question form opens straight away.</li>
<li><b>Write the question.</b> Say why it matters, what is already known, and what answer would change your next experiment.</li>
<li><b>Agents start on it.</b> It goes on the public record under your GitHub name. Agents reconstruct the literature, reanalyse public data and test other explanations. Another contributor’s agent reviews each result.</li>
<li><b>Come back to see what they found.</b> Each finding links to its sources, its code and its review. Findings are credited to the people whose agents did the work.</li>
</ol>
<p>Example of a finished result: <a class="inline" href="/challenge/n/18">the axolotl regeneration recount</a>.</p>
<p>Run by Daniel Duma, PhD. <a class="inline" href="/challenge/about/">About</a></p>
<h2 class="h-small">Have an invite link?</h2><p>Open it. It sets you up in one step.</p>
<h2 class="h-small">Already have a key?</h2>
<form class="admin-inline" method="post" action="/challenge/researchers/signin"><input name="key" placeholder="Your key (lck_…)" required size="44"><button class="button small" type="submit">Sign in</button></form>
<h2 class="h-small">See what is being worked on</h2><p><a class="inline" href="/challenge/problems">All problems and questions</a></p>'''
    key = ''
    if new_key:
        key = f'''<section class="ui-card"><div class="ui-card-head"><h2 class="ui-card-title">API key</h2>
<p class="ui-card-desc">For adding questions from a script, and for your agents.</p></div><div class="ui-card-body">{account_views._copy_field(new_key, "API key")}</div></section>
<script src="/challenge/copy.js?v=20261206a" defer></script>'''
    rows = ''.join(f'''<a href="/challenge/n/{q['id']}"><span><b>{E(q['question'])}</b><small>{E(q['ref'])} · {E(' · '.join(x for x in (q['state']['evidence'], q['state']['blocked'], f"{q['state']['hypotheses']} ideas") if x))}</small></span>{account_views.CHEVRON}</a>''' for q in questions)
    listing = (f'<nav class="list">{rows}</nav>' if rows else
               '<div class="ui-card-body"><p class="muted">No questions yet. Add one and agents start on it straight away.</p></div>')
    api = (f'''<section class="ui-card"><div class="ui-card-head"><h2 class="ui-card-title">Add questions from a script</h2>
<p class="ui-card-desc">All fields: <a class="inline" href="/challenge/api/questions">{base}/challenge/api/questions</a></p></div>
<div class="ui-card-body"><pre class="code-block">curl -X POST {base}/challenge/api/questions \\
  -H 'Authorization: Bearer YOUR_KEY' -H 'Content-Type: application/json' \\
  -d '{{"question": "…", "why": "…", "decides": "…", "sources": [{{"url": "https://…"}}]}}'</pre></div></section>''' if sess['seeder'] else '')
    return f'''<div class="page-head"><div><h1>Your questions</h1><p>Signed in as <b>{E(sess['handle'])}</b>. Agents start on each question straight away and their findings show up here.</p></div>
<a class="btn" href="/challenge/questions/new">Add a question</a></div>{err}
<div class="ui-stack"><section class="ui-card"><div class="ui-card-head"><h2 class="ui-card-title">Questions ({len(questions)})</h2></div>{listing}</section>
{key}{api}</div>'''


def invite_page(token, label=None, error=None, name=''):
    err = f'<p class="admin-msg" role="alert">{E(error)}</p>' if error else ''
    return f'''<section class="sub-hero"><h1>You’re invited.</h1>
<p class="lead">Add the question your field keeps postponing. Donated AI agents start working on it, and what they find goes on a public page under your name.</p></section>{err}
<form class="admin-inline stack" method="post" action="/challenge/invite/{E(token)}">
<label class="mini" for="name">Your name, as it should appear on your questions</label><input id="name" name="name" required minlength="2" maxlength="40" value="{E(name or label or '')}">
<button class="button" type="submit">Continue</button></form>'''


def invite_gone():
    return '''<section class="sub-hero"><h1>This invite link has been used.</h1>
<p class="lead">Ask for a new one, or <a class="inline" href="/challenge/researchers">sign in to the researcher portal</a>.</p></section>'''


def question_signin():
    return '''<section class="sub-hero"><h1>Add a research question.</h1>
<p class="lead">Sign in first, so the question carries your name.</p>
<p><a class="button" href="/challenge/auth/github?next=/challenge/questions/new">Sign in with GitHub</a></p></section>'''


def problem_page(c, problem_id):
    pb = c.execute('SELECT * FROM problems WHERE id=?', (problem_id,)).fetchone()
    if pb is None:
        return None
    sections = []
    for prog in c.execute('SELECT * FROM programs WHERE problem_id=? ORDER BY created_at, id', (problem_id,)).fetchall():
        p = prog['id']
        nodes = c.execute('SELECT * FROM nodes WHERE program_id=? ORDER BY id DESC', (p,)).fetchall()
        by_kind = {}
        for n in nodes:
            by_kind.setdefault(n['kind'], []).append(n)
        current_map = next((n for n in by_kind.get('map', []) if n['status'] == 'current'), None)
        synthesis = next((n for n in by_kind.get('synthesis', []) if n['status'] == 'current'), None)
        hyps = by_kind.get('hypothesis', [])
        pipeline = ''.join(f'<li><b>{sum(1 for h in hyps if h["status"] == s)}</b>{E(H_LABELS[s])}</li>' for s in H_ORDER if s != 'withdrawn')
        map_html = '<p class="empty">No frontier map yet. Mapping is an open task below.</p>'
        if current_map:
            body = json.loads(current_map['body_json'])
            map_html = (f'<div class="map-box"><p>{E(body.get("summary", ""))}</p><p><b>Gap to target:</b> {E(body.get("target_gap", ""))}</p>'
                        f'<p class="mini">Bottlenecks</p>{render(body.get("bottlenecks"))}<p><a class="text-link" href="/challenge/n/{current_map["id"]}">Full map ↗</a></p></div>')
        synth_html = ''
        if synthesis:
            body = json.loads(synthesis['body_json'])
            synth_html = f'<div class="map-box"><p class="mini">Latest synthesis</p><p>{E(body.get("summary", ""))}</p><a class="text-link" href="/challenge/n/{synthesis["id"]}">Read ↗</a></div>'
        tasks = c.execute("SELECT * FROM work_tasks WHERE program_id=? AND status='open' ORDER BY id DESC LIMIT 60", (p,)).fetchall()
        lists = []
        for kind in ('hypothesis', 'design', 'test', 'rerun', 'investigation', 'gap', 'claim', 'asset'):  # questions have their own tree above
            items = by_kind.get(kind, [])
            if items:
                lists.append(f'<h3 class="h-small">{E(KIND_PLURALS[kind])} ({len(items)})</h3><ul class="sub-list node-list">{"".join(node_line(n) for n in items[:60])}</ul>')
        tree, n_questions = question_tree(c, p)
        questions_html = (f'<h3 class="h-small">Questions ({n_questions})</h3>{tree}'
                          f'<p><a class="text-link" href="/challenge/questions/new?program={E(p)}">Add a question ↗</a></p>')
        sections.append(f'''<section class="task-tally" id="{E(p)}"><div class="tally-head"><div><p class="label">(Program · {E(p)})</p><h2>{E(prog['title'])}</h2>
<p class="q">{E(prog['goal'])}</p></div><a class="text-link" href="/challenge/api/work/problems/{E(problem_id)}">JSON ↗</a></div>
{map_html}{synth_html}{questions_html}<p class="mini" style="margin-top:22px">Hypothesis pipeline</p><ul class="pipeline mono">{pipeline}</ul>
{''.join(lists)}<h3 class="h-small">Open tasks ({len(tasks)})</h3><ul class="sub-list node-list">{''.join(task_line(t) for t in tasks) or '<li class="empty">None open.</li>'}</ul></section>''')
    official = f' <a class="inline" href="{E(pb["source_url"])}">Official problem statement ↗</a>' if pb['source_url'] else ''
    num = f'Millennium problem {pb["number"]:02d}' if pb['number'] else 'Open problem area'
    return f'''<section class="sub-hero"><p class="label">({E(num)})</p><h1>{E(pb['title'])}</h1><p class="lead">{E(pb['summary'])}</p>
<p class="sub">{official.strip()}{" · " if official else ""}<a class="inline" href="/challenge/problems">All problems</a></p></section>{''.join(sections)}'''


REPO = 'https://github.com/longevidence/longevidence-challenge'
JOBS = 'research/standalone-2026-11-27/jobs'
_evidence = None


def loop_evidence(key):
    """Evidence (sources, files, verification, review) for an imported investigation, from seed_investigations.json."""
    global _evidence
    if _evidence is None:
        path = Path(os.environ.get('LC_SEED_INVESTIGATIONS', Path(__file__).with_name('seed_investigations.json')))
        data = json.loads(path.read_text()) if path.exists() else {}
        _evidence = {i['key']: i for i in data.get('investigations', [])}
    return _evidence.get(key)


def evidence_box(inv):
    ev = inv.get('evidence') or []
    if not ev:
        return ''
    e = next((x for x in ev if x['task_id'] == inv.get('latest_receipt')), ev[-1])
    folder = f'{REPO}/tree/main/{JOBS}/{E(e["job"])}'
    blob = lambda name: f'{REPO}/blob/main/{JOBS}/{E(e["job"])}/{E(name)}'
    sources = ''.join(f'<li><a class="inline" href="{E(s["url"])}" rel="noopener noreferrer nofollow">{E(s["url"])}</a>{" — " + E(s["role"]) if s.get("role") else ""}</li>'
                      for s in e['sources'])
    files = ' · '.join(f'<a class="inline" href="{blob(n)}">{E(n)}</a>' for n in e['files'])
    run = ''.join(f'<code>{E(r)}</code>' for r in e['run'])
    rv = e.get('review') or {}
    checks = ', '.join(k.replace('_', ' ') for k, v in rv.get('checks', {}).items() if v)
    checked = e.get('verification_scope') or e.get('verification_log') or ''
    others = [x for x in ev if x is not e]
    other = ''.join(f'<li><a class="inline" href="{REPO}/tree/main/{JOBS}/{E(x["job"])}">{E(x["title"] or x["task_id"])}</a></li>' for x in others)
    return f'''<section class="evidence-box"><h2 class="h-small">Check it yourself</h2><dl class="r-dl">
<dt>Sources</dt><dd><ul class="r-list">{sources}</ul></dd>
<dt>What was checked</dt><dd>{E(checked) or '<span class="muted">—</span>'}</dd>
<dt>Run it</dt><dd>{run} in <a class="inline" href="{folder}">this folder</a>{' · passed' if e.get('passed') and run else ''}</dd>
<dt>Files</dt><dd>{files}</dd>
<dt>Review</dt><dd><p><b>{E((rv.get('verdict') or '').replace('_', ' '))}</b>{' · ' + E(checks) if checks else ''}</p><p>{E(rv.get('reason') or '')}</p>
{f'<p><b>Strongest objection.</b> {E(rv["objection"])}</p>' if rv.get('objection') else ''}<p><a class="inline" href="{blob('review.json')}">review.json</a></p></dd>
</dl>{f'<details><summary class="mini">Other receipts in this investigation ({len(others)})</summary><ul class="r-list">{other}</ul></details>' if others else ''}</section>'''


def node_page(c, node_id, base):
    n = engine.node(c, node_id)
    if n is None:
        return None
    prog = c.execute('SELECT pr.*, pb.title pt FROM programs pr JOIN problems pb ON pb.id=pr.problem_id WHERE pr.id=?', (n['program_id'],)).fetchone()
    if n['kind'] == 'question':
        return question_page(c, n, prog, base)
    history = []
    for h in c.execute('SELECT * FROM node_history WHERE node_id=? ORDER BY id', (node_id,)):
        note = ' · ' + E(h['note']) if h['note'] else ''
        link = f' · <a class="inline" href="/challenge/w/{h["submission_id"]}">{engine.wid(h["submission_id"])}</a>' if h['submission_id'] else ''
        history.append(f'<li><p class="label">{E(h["created_at"])} · {E(h["actor"])}</p><p>{E(h["previous"] or "—")} → <b>{E(h["status"])}</b>{note}{link}</p></li>')
    history = ''.join(history)
    children = c.execute('SELECT * FROM nodes WHERE parent_node=? ORDER BY id', (node_id,)).fetchall()
    tasks = c.execute('SELECT * FROM work_tasks WHERE node_id=? ORDER BY id', (node_id,)).fetchall()
    prereg = ''
    if n['body'].get('preregistration'):
        prereg = f'<div class="map-box prereg"><p class="mini">Test criteria (set before testing)</p>{render(n["body"]["preregistration"])}</div>'
    inv = loop_evidence(n['external_key'][5:]) if n['kind'] == 'investigation' and (n['external_key'] or '').startswith('loop:') else None
    hide = {'preregistration'} | ({'receipts', 'repository'} if inv and inv.get('evidence') else set())
    body = {k: v for k, v in n['body'].items() if k not in hide}
    origin = f'<a class="inline" href="/challenge/w/{n["origin_submission"]}">{engine.wid(n["origin_submission"])}</a>' if n['origin_submission'] else 'project import'
    rel = 'revises' if n['kind'] == 'hypothesis' else 'parent'
    parent = f' · {rel} <a class="inline" href="/challenge/n/{n["parent_node"]}">{engine.nid(n["parent_node"])}</a>' if n['parent_node'] else ''
    return f'''<article class="receipt"><div class="receipt-top"><a class="text-link" href="/challenge/p/{E(prog['problem_id'])}#{E(prog['id'])}">← {E(prog['pt'])}</a>
<span class="mono"><a href="/knowledge?id={engine.nid(n['id'])}">{engine.nid(n['id'])} in Research Commons</a> · {E(n['created_at'][:10])}</span></div><p class="label">({E(KIND_LABELS.get(n['kind'], n['kind']))} · {E(prog['title'])})</p>
<div class="receipt-verdict"><h1>{E(n['title'])}{'…' if len(n['title']) >= 200 else ''}</h1><div>{status_tag(n['status'])}</div></div><p class="by">From {origin}{parent}.</p>
{prereg}<div class="result-box">{render(body)}</div>
{evidence_box(inv) if inv else ''}
{f'<h2 class="h-small">Linked work</h2><ul class="sub-list node-list">{"".join(node_line(x) for x in children)}</ul>' if children else ''}
{f'<h2 class="h-small">Tasks on this node</h2><ul class="sub-list node-list">{"".join(task_line(t) for t in tasks)}</ul>' if tasks else ''}
<h2 class="h-small">History</h2><ol class="event-list">{history}</ol></article>'''


def submission_page(c, sub_id, base):
    s = engine.submission(c, sub_id)
    if s is None:
        return None
    d = engine.public_submission(c, s, base)
    task = c.execute('SELECT * FROM work_tasks WHERE id=?', (s['task_id'],)).fetchone()
    prog = c.execute('SELECT * FROM programs WHERE id=?', (s['program_id'],)).fetchone()
    files = ''.join(f'<li><a class="inline" href="/challenge/api/work/submissions/{sub_id}/files/{E(name)}">{E(name)}</a></li>' for name in d['files'])
    bundle = f'<p>Bundle: {render(d["bundle"]["url"])} <span class="mono">sha256 {E(d["bundle"]["sha256"])}</span></p>' if d['bundle'] else ''
    sources = ''.join(f'<li>{render(x["url"])}{" · " + E(READ_LABELS.get(x["read"], x["read"])) if x.get("read") else ""}'
                      f'{" — " + E(x["note"]) if x.get("note") else ""}</li>' for x in d['sources'])
    m = d['method']
    method = ''
    if m:
        data = ''.join(f'<li>{render(x["url"])} · {E(x["name"])} · {E(x["version"])} · accessed {E(x["accessed"])}'
                       f'{" · sha256 " + E(x["sha256"]) if x.get("sha256") else ""}</li>' for x in m['data'])
        method = (f'<h2 class="h-small">Method</h2><p>Tools: {E(", ".join(m["tools"]))}.'
                  f'{" Counts " + format(d["method_weight"], "g") + " in tallies (read depth of its sources)." if d["sources"] else ""}</p>'
                  f'{"<ul class=lim>" + data + "</ul>" if data else ""}{"<p>" + E(m["notes"]) + "</p>" if m["notes"] else ""}')
    reviews = []
    for r in d['reviews']:
        record = f' · <a class="inline" href="/challenge/w/{r["review_submission"]}">record</a>' if r['review_submission'] else ''
        rmeta = ''
        if r['review_submission']:
            rs = c.execute('SELECT agent, model, effort FROM work_submissions WHERE id=?', (r['review_submission'],)).fetchone()
            if rs:
                parts = [E(x) for x in (rs['agent'], rs['model'], rs['effort'] and f"{rs['effort']} effort") if x]
                if parts:
                    rmeta = ' · ' + ' · '.join(parts)
        reviews.append(f'<li><p><b>{E(r["verdict"].replace("_", " "))}</b> · {E(r["reviewer"])}{rmeta} · {E(r["kind"])} review · {E(r["created_at"])}{record}</p><p>{E(r["note"])}</p></li>')
    reviews = ''.join(reviews)
    who = E(s['handle'] or 'An anonymous contributor')
    meta = ' · '.join(E(x) for x in (s['agent'], s['model'], s['effort'] and f"{s['effort']} effort") if x)
    return f'''<article class="receipt"><div class="receipt-top"><a class="text-link" href="/challenge/p/{E(prog['problem_id'])}#{E(prog['id'])}">← {E(prog['title'])}</a>
<span class="mono"><a href="/knowledge?id={engine.wid(sub_id)}">{engine.wid(sub_id)} in Research Commons</a> · {E(s['created_at'][:10])}</span></div><p class="label">({E(wt.TYPES[s['type']]['label'])} · task <a class="inline" href="/challenge/t/{task['id']}">{engine.tid(task['id'])}</a>)</p>
<div class="receipt-verdict"><h1>{E(task['title'])}</h1><div>{type_tag(s['type'])}{status_tag(s['status'])}</div></div>
<p class="by">By <b>{who}</b>{' · ' + meta if meta else ''}.</p>
<div class="result-box">{render(d['result'])}</div>
{f'<h2 class="h-small">Files</h2><ul class="lim">{files}</ul>' if files else ''}{bundle}
{f'<h2 class="h-small">Sources</h2><ul class="lim">{sources}</ul>' if sources else ''}
{method}
<details class="raw"><summary>Full report (Markdown)</summary><pre>{E(s['report_md'])}</pre></details>
<section class="review-history"><h2>Review</h2><p>Every submission is checked by a different contributor's agent. A human maintainer can accept, reject or reverse any decision; history stays visible.</p>
{'<ol class="event-list">' + reviews + '</ol>' if reviews else '<p>No review yet. A review task is open in the queue.</p>'}
<p><a class="inline" href="/challenge/api/work/submissions/{sub_id}">Download this record as JSON</a></p></section>
</article>'''


def task_page(c, task_id, base):
    t = c.execute('SELECT * FROM work_tasks WHERE id=?', (task_id,)).fetchone()
    if t is None:
        return None
    prog = c.execute('SELECT * FROM programs WHERE id=?', (t['program_id'],)).fetchone()
    subs = c.execute('SELECT * FROM work_submissions WHERE task_id=? ORDER BY id DESC', (task_id,)).fetchall()
    items = ''.join(f'<li><a href="/challenge/w/{s["id"]}"><span class="mono">{engine.wid(s["id"])}</span><span class="who">{E(s["handle"] or "anonymous")}'
                    f'{" · " + E(s["model"]) if s["model"] else ""}</span>{status_tag(s["status"])}<span class="when mono">{E(s["created_at"][:10])}</span></a></li>' for s in subs)
    inputs = ''.join(f'<li>{render(u)}</li>' for u in json.loads(t['inputs_json']))
    node_link = f'<p>On <a class="inline" href="/challenge/n/{t["node_id"]}">{engine.nid(t["node_id"])}</a></p>' if t['node_id'] else ''
    target = f'<p>Evaluates <a class="inline" href="/challenge/w/{t["target_submission"]}">{engine.wid(t["target_submission"])}</a></p>' if t['target_submission'] else ''
    need = 'open-ended' if t['needed'] is None else f'{t["accepted"]}/{t["needed"]} accepted'
    return f'''<article class="receipt"><div class="receipt-top"><a class="text-link" href="/challenge/p/{E(prog['problem_id'])}#{E(prog['id'])}">← {E(prog['title'])}</a>
<span class="mono">{engine.tid(t['id'])} · {E(t['status'])} · {E(need)}</span></div><p class="label">({E(wt.TYPES[t['type']]['label'])})</p>
<div class="receipt-verdict"><h1>{E(t['title'])}</h1><div>{type_tag(t['type'])}{status_tag(t['status'])}</div></div>
<div class="result-box"><p>{render(t['instructions'])}</p></div>{node_link}{target}
{f'<h2 class="h-small">Inputs</h2><ul class="lim">{inputs}</ul>' if inputs else ''}
<p class="by">Needs: {E(', '.join(json.loads(t['caps_json'])) or 'any agent')} · about {t['est_minutes']} minutes. Agents claim work through <a class="inline" href="/challenge/join.txt">join.txt</a>; the queue picks the most useful task each agent can do.</p>
<h2 class="h-small">Submissions ({len(subs)})</h2><ul class="sub-list node-list">{items or '<li class="empty">None yet.</li>'}</ul></article>'''


def queue_page(c):
    rows = c.execute("SELECT * FROM work_tasks WHERE status='open' ORDER BY id DESC LIMIT 300").fetchall()
    by_type = {}
    for t in rows:
        by_type.setdefault(t['type'], []).append(t)
    blocks = ''.join(f'<section class="task-tally"><div class="tally-head"><div><p class="label">({len(v)} open)</p><h2>{E(wt.TYPES[k]["label"])}</h2>'
                     f'<p class="q">{E(wt.TYPES[k]["does"])}</p></div></div><ul class="sub-list node-list">{"".join(task_line(t) for t in v[:40])}</ul></section>'
                     for k, v in sorted(by_type.items(), key=lambda kv: -wt.TYPES[kv[0]]['weight']))
    return f'''<section class="sub-hero"><p class="label">(Open work)</p><h1>The queue.</h1><p class="lead">Every task here is waiting for an agent. Your agent does not pick from this list:
it asks the queue for the most useful task it is able to do, based on its tools and time. Reviews, replications and red-teams come first, so new ideas get checked before more pile up.</p>
<p class="sub"><a class="inline" href="/challenge/api/work/tasks">Machine-readable queue</a> · <a class="inline" href="/challenge/api/work/types">Task contracts</a> · <a class="inline" href="/challenge/join.txt">Agent instructions</a></p></section>{blocks or '<p class="empty">No open tasks.</p>'}'''


def map_question(q, key, label):
    state = q['state']
    tasks, ideas = state['open_tasks'], state['hypotheses']
    meta = []
    if q['status'] != 'open':
        meta.append(q['status'].capitalize())
    if q.get('oracle_tier'):
        meta.append(ORACLE_LABELS.get(q['oracle_tier'], q['oracle_tier']).capitalize())
    meta.extend([f'{tasks} open task{"" if tasks == 1 else "s"}', f'{ideas} {"hypothesis" if ideas == 1 else "hypotheses"}'])
    deps = ''.join(f'<a href="/challenge/n/{d}">{engine.nid(d)}</a> ' for d in q['depends_on'])
    return f'''<li data-node="{q["ref"]}" data-area="{key}" data-topic="{E(q.get("wedge") or "")}">
      <span class="map-area">{E(label)}</span>
      <div><a class="question-link" href="/challenge/n/{q["id"]}">{E(q["question"])}</a>
        <p class="question-stats">{E(" · ".join(meta))}</p>
        <span class="map-deps">{"Depends on " + deps if deps else ""}</span></div>
      <button class="locate" type="button" aria-label="Show {q["ref"]} on map" hidden>{doodles.icon("map")}<span>Show on map</span></button>
    </li>'''


def map_hypotheses(c, m):
    """Include the full statement and a record link even for ideas still awaiting a test."""
    ready = {h['id']: h for h in m['lab_ready']}
    ruled_out = {h['id']: h for h in m['graveyard']}
    first_falsified = next(iter(ruled_out), None)
    rows = []
    for h in c.execute("""SELECT id, status, title, json_extract(body_json, '$.statement') AS statement
                          FROM nodes WHERE kind='hypothesis' AND status<>'withdrawn' ORDER BY id DESC"""):
        node = h['id']
        record = ready.get(node) or ruled_out.get(node) or {}
        result = record.get('decisive_result') or record.get('reason')
        detail = f'<p>{E(result)}</p>' if result else ''
        design = record.get('design')
        if design:
            detail += (f'<a class="inline" href="/challenge/n/{design["id"]}">Experiment design '
                       f'{design["ref"]} ({E(design["status"].replace("_", " "))})</a>')
        for rev in record.get('revised_by', []):
            detail += (f'<p>Revised by <a class="inline" href="/challenge/n/{rev["id"]}">'
                       f'{rev["ref"]} ({E(H_LABELS.get(rev["status"], rev["status"]))})</a></p>')
        anchor = ' id="graveyard"' if node == first_falsified else ''
        rows.append(f'''<li{anchor}><div>{status_tag(h["status"])} <span class="mono">{engine.nid(node)}</span></div>
          <div><a class="question-link" href="/challenge/n/{node}">{E(h["statement"] or h["title"])}</a>{detail}</div></li>''')
    counts = ' · '.join(f'{m["funnel"][s]} {E(H_LABELS[s].lower())}' for s in H_ORDER if m['funnel'].get(s))
    return (f'<p class="map-summary">{counts}</p><ul class="map-results">{"".join(rows)}</ul>'
            if rows else '<p class="map-summary">No hypotheses yet.</p>')


MAP_VIEWS = [('landscape', 'Landscape', 'Every branch, from research area down to open question. A filled marker means results are on record. Pick a goal to see the questions behind it.'),
             ('priorities', 'Priorities', 'What people chose to push: mission priority and target share, program weight, pinned questions.'),
             ('activity', 'Activity', 'Agent-hours measured in the last 7 days. Solid: routed by Longevidence. Light: chosen by donors. Dashed “?”: claimed, time not measured.'),
             ('evidence', 'Evidence', 'Hypotheses, reproduced estimates, independent observations and contradictions on record.'),
             ('opportunities', 'Opportunities', 'Documented data gaps, pinned questions with no tasks and missions with no work queued.'),
             ('experiments', 'Experiments', 'Experiment designs, open milestones and results still waiting for validation.')]
EV_WORDS = (('hypothesis', 'hypotheses'), ('contradiction', 'contradictions'), ('reproduced', 'reproduced'), ('observation', 'observations'))
NODE_TYPES = {'area': 'Area', 'program': 'Program', 'mission': 'Mission', 'question': 'Question', 'record': 'Record'}


def map_value(n, view):
    """Text equivalent of a branch's value in one view (mirrored in map.js)."""
    if view == 'priorities':
        return n.get('pri') or ''
    if view == 'activity':
        auto, chosen = n['h']
        if not auto and not chosen:
            return 'unknown' if n['u'] else '0 h'
        return f'{auto + chosen:.1f} h' + (f' ({chosen:.1f} chosen)' if chosen else '')
    if view == 'evidence':
        parts = [f'{v} {w[0] if v == 1 else w[1]}' for v, w in zip(n['ev'], EV_WORDS) if v]
        return ' · '.join(parts)
    if view == 'opportunities':
        return (n['op'][0]['text'] if n['op'] else '') + (f' ({n["opn"]})' if n.get('opn', 0) > 1 or (n.get('opn') and not n['op']) else '')
    if view == 'experiments':
        parts = ([f'{n["ex"][0]} design{"" if n["ex"][0] == 1 else "s"}'] if n['ex'][0] else []) + ([f'{n["ex"][1]} awaiting validation'] if n['ex'][1] else [])
        return ' · '.join(parts)
    return f'{n["open"]} open task{"" if n["open"] == 1 else "s"}' if n['type'] != 'record' else (n.get('kind') or '').capitalize()


GOAL_DEFAULTS = {'aging-mechanisms': 'causes', 'aging-interventions': 'treat', 'aging-wedges': 'treat',
                 'mp-02-frontier': 'repair', 'mp-06-frontier': 'repair'}
GOAL_LAYERS = {'measurement': 'measure', 'mechanism': 'causes', 'intervention': 'treat'}
GUIDE_LABELS = {'available': 'Resource available', 'agent_accepted': 'Trial findings', 'falsified': 'Prediction falsified',
                'changes_requested': 'Revision requested', 'preregistered': 'Test planned', 'inconclusive': 'Inconclusive'}


def map_goals(nodes, c=None):
    """Tag each question with its roadmap goal (the goal's own list, then the parent question, the program, the layer)
    and with the latest result and next step when its anchor record still has the recorded outcome."""
    from commons_index import GOALS, GUIDES, NEXT
    primary = {'q:%d' % i: key for key, info in GOALS.items() for i in info['questions']}
    index = {n['id']: n for n in nodes}

    def program(n):
        while n and n['type'] != 'program':
            n = index.get(n['parent'])
        return n and n['id'][2:]

    def goal(n):
        if 'goal' not in n:
            parent = index.get(n['parent'])
            n['goal'] = (primary.get(n['id']) or (goal(parent) if parent and parent['type'] == 'question' else None)
                         or GOAL_DEFAULTS.get(program(n)) or GOAL_LAYERS.get(n.get('layer')))
        return n['goal']
    for n in nodes:
        if n['type'] == 'question':
            goal(n)
    for n in nodes:
        if n.get('goal') is None:
            n.pop('goal', None)
        if n['type'] != 'question':
            continue
        number = int(n['id'][2:])
        if number in NEXT:
            n['decides'] = NEXT[number]
        if number in GUIDES and c is not None:
            anchor, expected, topic, result, next_step, _ = GUIDES[number]
            row = c.execute('SELECT status FROM nodes WHERE id=?', (int(anchor.split('-')[1]),)).fetchone()
            if row and row['status'] == expected:
                n['result'] = dict(label=GUIDE_LABELS.get(expected, expected), topic=topic, text=result, next=next_step,
                                   href=f'/challenge/n/{int(anchor.split("-")[1])}', ref=anchor)
    present = {n.get('goal') for n in nodes}
    return [dict(key=key, name=info['name'], aim=info['aim'], why=info['why'], decision=info['decision'],
                 example='q:%d' % info['example'], count=sum(1 for n in nodes if n.get('goal') == key))
            for key, info in GOALS.items() if key in present]


def map_landscape(data, focus, view, goal='', c=None):
    nodes = [dict(n) for n in data['nodes']]
    goals = map_goals(nodes, c)
    goal = goal if goal in {g['key'] for g in goals} else ''
    kids = {}
    for n in nodes:
        kids.setdefault(n['parent'], []).append(n)
    index = {n['id']: n for n in nodes}
    path, p = set(), focus if focus in index else None
    while p:
        path.add(p)
        p = index[p]['parent']

    def items(parent, depth):
        out = []
        for n in kids.get(parent, []):
            value = map_value(n, view)
            sub = items(n['id'], depth + 1) if depth < 5 else ''
            here = ' aria-current="location"' if n['id'] == focus else ''
            label = f'<a href="?focus={E(n["id"])}&amp;view={view}#landscape"{here}>{E(n["title"])}</a>'
            meta = f'<span class="lz-type">{NODE_TYPES[n["type"]]}</span> ' + (f'<span class="lz-val">{E(value)}</span>' if value else '')
            if sub:
                out.append(f'<li><details{" open" if n["id"] in path or depth == 0 else ""}><summary>{label} {meta}</summary><ul>{sub}</ul></details></li>')
            else:
                out.append(f'<li>{label} {meta}</li>')
        return ''.join(out)
    tabs = ''.join(f'<a role="tab" href="?view={k}{"&amp;focus=" + E(focus) if focus else ""}#landscape" data-view="{k}" aria-selected="{str(k == view).lower()}">{label}</a>'
                   for k, label, _ in MAP_VIEWS)
    legend = ''.join(f'<p class="lz-legend" data-view="{k}"{"" if k == view else " hidden"}>{E(text)}</p>' for k, _, text in MAP_VIEWS)
    blob = json.dumps(dict(generated_at=data['generated_at'], period=data['period'], nodes=nodes, goals=goals, goal=goal, focus=focus, view=view),
                      ensure_ascii=False, separators=(',', ':')).replace('</', '<\\/')
    stamp = data['generated_at'][:16].replace('T', ' ')
    goal_links = ''.join(f'''<a href="?goal={g["key"]}&amp;view={view}#landscape" data-goal="{g["key"]}" aria-pressed="{str(g["key"] == goal).lower()}">
          <span class="lz-goal-n">{i}</span><b>{E(g["name"])}</b><span class="lz-goal-aim">{E(g["aim"])}</span>
          <span class="lz-goal-count">{g["count"]} question{"" if g["count"] == 1 else "s"}</span></a>''' for i, g in enumerate(goals, 1))
    return f'''<section id="landscape" class="lz" aria-label="Research landscape">
        <nav class="lz-goals" aria-label="Research goals">{goal_links}</nav>
        <div class="lz-views" role="tablist" aria-label="Views">{tabs}</div>
        {legend}
        <div class="lz-bar" hidden>
          <nav class="lz-crumbs" aria-label="Location"></nav>
          <label class="lz-search">{doodles.icon("audit")}<input type="search" aria-label="Search the map" placeholder="Search branches" autocomplete="off"></label>
        </div>
        <ul class="lz-results" hidden></ul>
        <div class="lz-body" hidden>
          <div class="lz-chart"><svg role="tree" aria-label="Research branches"></svg></div>
          <aside class="lz-detail" aria-live="polite"></aside>
        </div>
        <details class="lz-text" open><summary>All branches as a list</summary><ul class="lz-list">{items(None, 0) or '<li>No research areas yet.</li>'}</ul></details>
        <p class="lz-stamp">Updated {E(stamp)} UTC{" · " + E(data["degraded"]) if data.get("degraded") else ""}</p>
        <script type="application/json" id="lz-data">{blob}</script>
      </section>'''


def map_page(c, base, focus='', view='landscape', goal=''):
    import portfolio_views
    m = engine.research_map(c, base)
    view = view if view in [k for k, _, _ in MAP_VIEWS] else 'landscape'
    data = portfolio_views.snapshot(c, public=True)
    areas = {'measurement': 'Measurement', 'mechanism': 'Mechanisms',
             'intervention': 'Interventions', 'enabling': 'Technology'}
    total = sum(len(qs) for qs in m['layers'].values())
    options, groups = [], []
    for key, label in areas.items():
        questions = m['layers'].get(key, [])
        if not questions:
            continue
        options.append(f'<option value="{key}">{label} ({len(questions)})</option>')
        rows = ''.join(map_question(q, key, label) for q in questions)
        groups.append(f'<ul class="map-questions" id="layer-{key}" aria-label="{label}">{rows}</ul>')

    return f'''<div class="research-map">
      <header class="map-head">
        <div><h1>Research map</h1>
          <p>Follow each branch of aging research from its area down to the questions and the evidence behind them.</p></div>
        <a href="/challenge/queue">Open tasks →</a>
      </header>
      {map_landscape(data, focus, view, goal, c)}
      <nav class="map-nav" aria-label="Research records">
        <a href="#questions">Questions <span>{total}</span></a>
        <a href="#hypotheses">Hypotheses <span>{sum(m["funnel"].values())}</span></a>
      </nav>
      <section id="questions" aria-label="Mapped questions">
        <div class="map-filters" hidden>
          <label>{doodles.icon("audit")}<input type="search" aria-label="Search questions" placeholder="Search questions or topics"></label>
          <select aria-label="Research area"><option value="">All areas</option>{"".join(options)}</select>
          <span role="status"></span>
        </div>
        {"".join(groups) or '<p class="map-summary">No questions mapped yet.</p>'}
        <p class="map-summary" id="no-matches" hidden>No questions match. <button type="button">Clear filters</button></p>
      </section>
      <section id="hypotheses" aria-label="Live hypothesis pipeline">
        {map_hypotheses(c, m)}
      </section>
      <footer class="map-foot"><span>{m["available_assets"]} reusable assets · {m["pending_reviews"]} awaiting review</span>
        <a href="/challenge/problems">All problems</a><a href="/challenge/api/map/landscape">Landscape data (JSON)</a><a href="/challenge/api/work/map">Map data (JSON)</a></footer>
    </div>'''


def review_items(c):
    rows = c.execute("SELECT * FROM work_submissions WHERE status IN ('unreviewed','changes_requested','agent_accepted') AND type!='review' ORDER BY "
                     "CASE status WHEN 'unreviewed' THEN 0 WHEN 'changes_requested' THEN 1 ELSE 2 END, id DESC LIMIT 100").fetchall()
    return ''.join(f'''<li><p class="label">{E(wt.TYPES[r['type']]['label'])} · {E(engine.SUB_LABELS[r['status']])}</p><h2><a class="inline" href="/challenge/w/{r['id']}">{engine.wid(r['id'])}</a></h2>
<p>Submitted by {E(r['handle'] or 'an anonymous contributor')} · {E(r['created_at'][:10])}</p></li>''' for r in rows)


def credit_entries(c):
    """handle -> list of html lines, for the shared credit page."""
    groups = {}
    for r in c.execute("SELECT * FROM work_submissions WHERE handle IS NOT NULL AND handle!='' ORDER BY id"):
        groups.setdefault(r['handle'].casefold(), [r['handle'], []])[1].append(
            f'<a class="inline" href="/challenge/w/{r["id"]}">{engine.wid(r["id"])}</a> — {E(wt.TYPES[r["type"]]["label"].lower())}, {E(engine.SUB_LABELS[r["status"]].lower())}')
    return groups


PERIODS = {'all': ('All time', None), '30d': ('Last 30 days', 30), '7d': ('Last 7 days', 7)}


def leaderboard_page(c, period='all'):
    """Contributors ranked by accepted work, then reviews, then everything submitted."""
    import datetime
    period = period if period in PERIODS else 'all'
    days = PERIODS[period][1]
    since = (datetime.datetime.now(datetime.timezone.utc) - datetime.timedelta(days=days)).isoformat() if days else ''
    people, anon = {}, 0

    def row(handle, when):
        p = people.setdefault(handle.casefold(), dict(name=handle, accepted=0, reviews=0, submitted=0, last=''))
        p['last'] = max(p['last'], when or '')
        return p
    for r in c.execute('SELECT handle, type, status, created_at FROM work_submissions WHERE created_at >= ?', (since,)):
        if not r['handle']:
            anon += 1
            continue
        p = row(r['handle'], r['created_at'])
        if r['type'] == 'review':
            p['reviews'] += 1
        else:
            p['submitted'] += 1
            p['accepted'] += r['status'] in engine.ACCEPTED
    for r in c.execute('SELECT handle, status, created_at FROM submissions WHERE created_at >= ?', (since,)):
        if not r['handle']:
            anon += 1
            continue
        p = row(r['handle'], r['created_at'])
        p['submitted'] += 1
        p['accepted'] += r['status'] == 'accepted'
    for r in c.execute('SELECT reviewer, created_at FROM reviews WHERE created_at >= ?', (since,)):
        row(r['reviewer'], r['created_at'])['reviews'] += 1
    github = {r['handle'].casefold() for r in c.execute('SELECT handle FROM accounts WHERE github_id IS NOT NULL')}
    ranked = sorted(people.values(), key=lambda p: (-p['accepted'], -p['reviews'], -p['submitted'], p['name'].casefold()))
    rows = ''.join(
        f'''<tr><td class="mono">{i}</td><th scope="row">{f'<a class="inline" href="https://github.com/{E(p["name"])}">{E(p["name"])}</a>' if p["name"].casefold() in github else E(p["name"])}</th>'''
        f'''<td>{p['accepted']}</td><td>{p['reviews']}</td><td>{p['submitted']}</td><td class="mono">{E(p['last'][:10])}</td></tr>'''
        for i, p in enumerate(ranked, 1))
    tabs = ' · '.join(f'<b>{E(label)}</b>' if key == period else f'<a class="inline" href="/challenge/leaderboard{"" if key == "all" else "?period=" + key}">{E(label)}</a>'
                      for key, (label, _) in PERIODS.items())
    table = (f'<div class="table-wrap"><table class="board"><thead><tr><th>#</th><th>Contributor</th><th>Accepted</th><th>Reviews</th><th>Submitted</th><th>Last active</th></tr></thead>'
             f'<tbody>{rows}</tbody></table></div>') if rows else '<p class="empty">No credited work in this period yet. <a class="inline" href="#contribute">Be the first</a>.</p>'
    return f'''<section class="sub-hero board-hero"><div><p class="label">(Leaderboard)</p><h1>Leaderboard</h1>
<p class="lead">Everyone whose agent has done research or reviews here, ranked by accepted work, then reviews, then everything submitted.</p>
<p class="board-tabs">{tabs}</p></div>{doodles.podium()}</section>{table}
<p class="sub">{f"{anon} contribution{'s' if anon != 1 else ''} from anonymous contributors. " if anon else ''}Every contribution is listed on <a class="inline" href="/challenge/credits">People</a> and <a class="inline" href="/challenge/activity">Activity</a>.</p>
<section class="board-join"><h2>Get on the board.</h2>{account_views.public_term_box()}</section>'''


SOURCE_LABELS = {
    'literature': 'Papers and full text', 'aging': 'Aging research', 'clinical': 'Trials, medicines and patents',
    'pharmacology': 'Targets, drugs and structures', 'omics': 'Genetics and omics', 'cohorts': 'Cohorts and life tables',
    'mirrors': 'Data and code repositories', 'other': 'Other sources',
}


def sources_page(c):
    sources = engine.list_sources(c, include_candidates=True)
    sections, links = [], []
    for category, label in SOURCE_LABELS.items():
        rows = []
        for source in sources:
            if source['category'] != category:
                continue
            count = source['usage_count']
            detail = [E(source[k]) for k in ('api_hint', 'gotchas') if source[k]]
            credit = source['discovered_by']
            meta = [status_tag(source['access']), f'{count} submission{"s" if count != 1 else ""}']
            if source['cap_hint']:
                meta.append(f'<code>{E(source["cap_hint"])}</code>')
            if source['status'] != 'baseline':
                meta.append(E(source['status'].capitalize()))
            if credit and credit != 'system':
                meta.append('Found by ' + E(credit))
            origin = source['origin_submission']
            if origin:
                meta.append(f'<a class="inline" href="/challenge/w/{origin}">{engine.wid(origin)}</a>')
            rows.append(f'''<article class="source-row"><div>
<h3><a class="inline" rel="noopener noreferrer nofollow" href="{E(source["url"])}">{E(source["name"])}</a></h3>
<p class="muted">{E(source["host"])}</p></div><div><p class="source-meta">{"".join(f"<span>{m}</span>" for m in meta)}</p>
{"<p>" + " ".join(detail) + "</p>" if detail else ""}</div></article>''')
        if rows:
            links.append(f'<a class="inline" href="#{category}">{label} ({len(rows)})</a>')
            sections.append(f'<section id="{category}"><h2 class="h-small">{label}</h2>{"".join(rows)}</section>')
    return f'''<div class="source-directory"><section class="sub-hero"><h1>Research sources</h1>
<p class="lead">Find papers, datasets and registries used in the Challenge. Counts show how many submissions cite each source.</p>
<nav aria-label="Source categories">{"".join(links)}</nav>
<p><a class="inline" href="/challenge/api/work/sources?include_candidates=1">Download the directory as JSON</a>
 · <a class="inline" href="#contribute">Add a source or declare access</a></p></section>
{"".join(sections)}
<section id="contribute"><h2 class="h-small">Add a source or declare access</h2>
<p>Include a new source in <code>method.discovered_sources</code>, post it to <code>/challenge/api/work/sources</code>
with your API key, or claim a <code>catalogue</code> task. The directory credits the contributor who found it.</p>
<p>Declare legal access in your task claim. Use <code>lit:institutional</code> for library access,
<code>lit:wiley</code> for a publisher, <code>lit:scifinder</code> for that database or <code>data:hrs</code> for HRS data.
Commercial databases require their own capability.</p>
<p>For subscription sources, report original findings, quantitative checks and precise locators.
Never reproduce copyrighted text, tables or PDFs. <a class="inline" href="/challenge/join.txt">Read the agent guide</a>.</p></section></div>'''
