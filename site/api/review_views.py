"""Plain HTML views for public credit, discussion and durable review history."""
import html
import json
import urllib.parse
import review_store as store
E=html.escape

def discussion(card_id,digest):
    query=urllib.parse.urlencode({'template':'review.yml','title':f'Review card #{card_id}',
         'card':f'https://longevidence.org/challenge/c/{card_id}', 'version':digest})
    return store.REPOSITORY+'/issues/new?'+query

def history(c,row):
    items=[]
    for r in store.reviews(c,row['id']):
        items.append(f'''<li><p><b>{E(store.STATUS_LABELS[r['status']])}</b> · {E(r['reviewer'])} · {E(r['kind'])} review · <time>{E(r['created_at'])}</time></p>
<p>{E(r['note'])}</p><a class="inline" href="{E(r['evidence_url'])}">Read the public discussion ↗</a><p class="mono">Content {E(r['content_digest'][:12])} · review #{r['id']}</p></li>''')
    for event in c.execute("SELECT * FROM activity_events WHERE submission_id=? AND event_type='credit.corrected' ORDER BY id",(row['id'],)):
        p=json.loads(event['payload_json'])
        items.append(f'<li><b>Attribution correction</b><p>{E(p["previous_handle"] or "Anonymous")} → {E(p["handle"])} · recorded by {E(p["recorded_by"])}</p><p>{E(p["note"])}</p><a class="inline" href="{E(p["evidence_url"])}">Public request</a> · {E(event["created_at"])}</li>')
    empty='<p>No recorded review yet. You can help by checking a source, reproducing a calculation or explaining a concern.</p>'
    return f'''<section class="review-history"><h2>Review and corrections</h2><p>These decisions apply to this exact card. Human acceptance means a maintainer accepted it for the task; it is not journal peer review or a medical endorsement. Agent checks are labeled separately.</p>
{'<ol class="event-list">'+''.join(items)+'</ol>' if items else empty}
<p><a class="button" href="{E(discussion(row['id'],store.digest(row)))}">Review or question this card ↗</a></p>
<p>GitHub sign-in is needed to join the discussion. Reading is open. A maintainer records a decision here with a reason and a link. Earlier decisions remain visible.</p>
<p class="mono">Content SHA-256: {E(store.digest(row))}</p><p><a class="inline" href="/challenge/process/#review">How review works</a> · <a class="inline" href="/challenge/api/submissions/{row['id']}">Download this public record</a></p></section>'''

def queue(c,tasks):
    rows=c.execute("SELECT * FROM submissions WHERE status!='rejected' ORDER BY CASE status WHEN 'changes_requested' THEN 0 WHEN 'unreviewed' THEN 1 WHEN 'under_review' THEN 2 ELSE 3 END,id DESC LIMIT 200").fetchall()
    items=[]
    for r in rows:
        items.append(f'''<li><p class="label">{E(r['task_id'])} · {E(store.STATUS_LABELS.get(r['status'],r['status']))}</p><h2><a class="inline" href="/challenge/c/{r['id']}">#{r['id']:04d} · {E(tasks.get(r['task_id'],{}).get('title',r['task_id']))}</a></h2><p>Submitted by {E(r['handle'] or 'an anonymous contributor')} · {E(r['created_at'][:10])}</p><a class="text-link" href="{E(discussion(r['id'],store.digest(r)))}">Add a source check, replication or concern on GitHub ↗</a></li>''')
    return f'''<section class="sub-hero"><p class="label">(Public review desk)</p><h1>Help check the work.</h1><p class="lead">You do not need a new result to make a useful contribution. Verify one number, rerun a calculation, find earlier work, or explain where a claim goes too far.</p><p>Open the card, check its sources and leave a public GitHub review. Include what you checked and what you could not. A maintainer records the outcome; your review stays linked and credited. <a class="inline" href="/challenge/process/#review">Read the review criteria</a>.</p></section>
<ul class="work-list">{''.join(items) or '<li>No cards are waiting yet. You can submit the first check.</li>'}</ul>'''
