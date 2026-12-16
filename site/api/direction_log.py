"""The public direction log: every change people make to how research is steered, from the research director skill or
the desk. New problem areas, missions, priorities, shares, pauses, checks, decisions, goals and roles, with who made
each one, when, before and after, and why. Standard library only.

  GET /challenge/activity?type=direction        the log as a page (filters: person, area, action, request, before)
  GET /challenge/api/direction                  the same as JSON

Rows come from audit_events, limited to the direction actions in VERBS. Donor machines' attempts, checkpoints and
handoffs stay private, and so do director sign-ins (credential hints and machine labels) and any key that names a credential.
"""
import html
import json
import re
import sys
import urllib.parse

import mission_events

E = html.escape
PAGE = 100
SECRET = re.compile(r'credential|token|hint|secret|password|key_|label|ip_hash|email', re.I)
VERBS = {
    'problem.created': 'created the problem area', 'problem.weight': 'changed the weight of', 'program.created': 'created the program',
    'program.weight': 'changed the weight of', 'program.paused': 'paused or resumed', 'area.created': 'created the area',
    'area.linked': 'linked something under', 'area.moved': 'moved', 'mission.created': 'created the mission', 'mission.steered': 'steered',
    'mission.linked': 'linked a record to', 'milestone.added': 'added a milestone to', 'milestone.status': 'changed a milestone on',
    'milestone.reopened': 'reopened a milestone on', 'check.scheduled': 'scheduled a check on', 'decision.recorded': 'recorded a decision on',
    'decision.needed': 'asked for a decision on', 'review.requested': 'asked for an independent review of', 'submission.decided': 'decided on',
    'question.status': 'changed the status of', 'goals.set': 'set the goals of', 'task.generated': 'sent out',
    'task.held': 'held', 'design.approved': 'approved a design for', 'account.role': 'changed the role of',
    'account.areas': 'changed the problem areas of', 'steward.requested': 'asked to steward', 'steward.approved': 'approved a steward for',
    'steward.declined': 'declined a steward request for',
}


def _clean(v):
    if isinstance(v, dict):
        return {k: _clean(x) for k, x in v.items() if not SECRET.search(str(k))}
    if isinstance(v, list):
        return [_clean(x) for x in v]
    return v


def _names(c):
    """{account id: name shown}, with anonymous accounts shown as anonymous."""
    return {r['id']: ('anonymous' if r['anonymous'] else r['handle']) for r in c.execute('SELECT id, handle, anonymous FROM accounts')}


def rows(c, q):
    """Newest first, private types and keys removed. q is a dict of single values. Returns (events, cursor for older or None)."""
    where, args = [f'type IN ({",".join("?" * len(VERBS))})'], list(VERBS)
    person = (q.get('person') or '').strip().lstrip('@')
    if person:
        acct = c.execute('SELECT id, anonymous FROM accounts WHERE handle=? COLLATE NOCASE', (person,)).fetchone()
        if not acct or acct['anonymous']:
            return [], None
        where.append('(actor_account_id=? OR (entity_type=? AND entity_id=?))')
        args += [acct['id'], 'account', str(acct['id'])]
    if q.get('area'):
        where.append('scope=?')
        args.append(q['area'].strip())
    if q.get('action'):
        t = q['action'].strip()
        where.append('type LIKE ?' if t.endswith('.') else 'type=?')
        args.append(t + '%' if t.endswith('.') else t)
    if q.get('request'):
        where.append('request_id=?')
        args.append(q['request'].strip())
    if str(q.get('before') or '').isdigit():
        where.append('id<?')
        args.append(int(q['before']))
    found = c.execute(f'SELECT * FROM audit_events WHERE {" AND ".join(where)} ORDER BY id DESC LIMIT ?', args + [PAGE + 1]).fetchall()
    names = _names(c)
    titles = {str(r['id']): (r['slug'], r['title']) for r in c.execute('SELECT id, slug, title FROM missions')}
    out = []
    for r in found[:PAGE]:
        e = mission_events.row(r)
        who = names.get(e.get('actor_account_id')) or e.get('actor') or 'system'
        target = e.get('entity_id')
        if e.get('entity_type') == 'account' and str(target or '').isdigit():
            target = names.get(int(target), 'someone')
        title = None
        if e.get('entity_type') == 'mission' and str(target) in titles:
            target, title = titles[str(target)]
        out.append(dict(id=e['id'], at=e['created_at'], who=who, type=e['type'], target_type=e.get('entity_type'), target=target,
                        target_title=title, area=e.get('scope'), channel=e.get('channel'), request=e.get('request_id'), reason=e.get('reason'),
                        before=_clean(e.get('before')), after=_clean(e.get('after')), revision=e.get('revision')))
    return out, (out[-1]['id'] if len(found) > PAGE else None)


def _value(v):
    if v is None or v == '' or v == []:
        return 'none'
    if isinstance(v, list):
        return ', '.join(_value(x) for x in v)
    if isinstance(v, dict):
        return str(v.get('title') or v.get('what') or v.get('key') or json.dumps(v, ensure_ascii=False))
    s = str(v)
    return s if len(s) <= 160 else s[:159] + '…'


HIDDEN = ('generation_key', 'step', 'request_id')


def _diff(before, after):
    b, a = before if isinstance(before, dict) else {}, after if isinstance(after, dict) else {}
    b, a = {k: v for k, v in b.items() if k not in HIDDEN}, {k: v for k, v in a.items() if k not in HIDDEN}
    keys = list(dict.fromkeys(list(b) + list(a)))
    parts = []
    for k in keys:
        if k in b and k in a and b[k] == a[k]:
            continue
        label = k.replace('_', ' ')
        parts.append(f'<b>{E(label)}</b>: {E(_value(b[k]))} → {E(_value(a[k]))}' if k in b and k in a else
                     f'<b>{E(label)}</b>: {E(_value(a.get(k, b.get(k))))}')
    return '<br>'.join(parts)


def _target(e):
    t, i = e['target_type'], e['target']
    if not t:
        return ''
    if t == 'mission':
        return f'<a class="inline" href="/science/missions/{E(urllib.parse.quote(str(i)))}">{E(e.get("target_title") or "mission " + str(i))}</a>'
    if t == 'account':
        return E(str(i)) if i in ('anonymous', 'someone') else f'<a class="inline" href="/challenge/activity?who={E(urllib.parse.quote(str(i)))}">{E(str(i))}</a>'
    if t == 'problem':
        return f'<a class="inline" href="/challenge/p/{E(urllib.parse.quote(str(i)))}">{E(str(i))}</a>'
    if t == 'node' and str(i).isdigit():
        return f'<a class="inline" href="/science/N-{int(i):06d}">N-{int(i):06d}</a>'
    if t == 'task' and str(i).isdigit():
        return f'<a class="inline" href="/challenge/t/{int(i)}">task T-{int(i):06d}</a>'
    if t == 'submission' and str(i).isdigit():
        return f'<a class="inline" href="/science/W-{int(i):06d}">W-{int(i):06d}</a>'
    return f'{E(t)} {E(str(i))}'


def _q(**kw):
    kw = {k: v for k, v in kw.items() if v}
    return '/challenge/activity?' + urllib.parse.urlencode(dict(type='direction', **kw))


def page(c, q):
    q = {k: (v[0] if isinstance(v, list) else v) for k, v in q.items()}
    events, older = rows(c, q)
    items = []
    for e in events:
        who = e['who'] if e['who'] in ('anonymous', 'system') else f'<a class="inline" href="/challenge/activity?who={E(urllib.parse.quote(e["who"]))}">{E(e["who"])}</a>'
        verb = VERBS.get(e['type'], e['type'].replace('.', ' '))
        rid = e['request'] or ''
        receipt = f' · <a class="inline" href="{E(_q(request=rid))}">{E(rid.replace("receipt-", "receipt "))}</a>' if rid.startswith('receipt-') else ''
        area = f' · <a class="inline" href="{E(_q(area=e["area"]))}">{E(e["area"])}</a>' if e['area'] else ''
        diff = _diff(e['before'], e['after'])
        if e['type'] == 'task.generated':   # one line: the task, its type and its mission
            a = e['after'] or {}
            diff = E(' · '.join(str(a[k]) for k in ('type', 'mission', 'milestone') if a.get(k)))
        items.append(f'''<li class="dl-item"><p class="dl-meta">{E(e["at"][:16].replace("T", " "))} UTC · {E(e["channel"] or "")}{area}{receipt}</p>
<p class="dl-what"><b>{who}</b> {E(verb)} {_target(e)}</p>{f'<p class="dl-diff">{diff}</p>' if diff else ''}{f'<p class="dl-why">“{E(e["reason"])}”</p>' if e["reason"] else ''}</li>''')
    keep = {k: q.get(k) for k in ('person', 'area', 'action', 'request') if q.get(k)}
    more = f'<p class="lg-older"><a class="text-link" href="{E(_q(**keep, before=older))}">Older entries →</a></p>' if older else ''
    filt = ''
    if keep:
        filt = ('<p class="lg-filter">Showing ' + ', '.join(f'{E(k)} <b>{E(v)}</b>' for k, v in keep.items()) +
                f'. <a class="inline" href="{E(_q())}">Clear</a></p>')
    return f'''<section class="sub-hero lg-hero"><h1>Direction log</h1>
<p class="lead">Every change to how research is steered: new problem areas, missions, priorities, shares of agent time, pauses, checks, decisions, goals and roles. Who made it, when, what changed and why.</p>
<p class="sub"><a class="inline" href="/challenge/activity">Research activity</a> · <a class="inline" href="/challenge/api/direction">This log as JSON</a> · <a class="inline" href="/science">Research tree</a></p></section>
{filt}<ol class="dl-list">{"".join(items) or '<li class="empty">Nothing here yet.</li>'}</ol>{more}'''


def api(h, match, query):
    with sys.modules[type(h).__module__].db() as c:
        events, older = rows(c, {k: v[0] for k, v in query.items() if v})
    h.send(200, dict(events=events, older=older))


ROUTES = [('GET', r'/challenge/api/direction', api)]
