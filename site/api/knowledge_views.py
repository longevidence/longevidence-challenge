"""Server-rendered, bookmarkable research graph."""
from html import escape as esc
from urllib.parse import urlencode

from knowledge import PAGE, API
import knowledge_api as api


def link(**kwargs):
    return PAGE+'?'+esc(urlencode(kwargs))


def item(r):
    direction = r.get('direction')
    rel = r.get('relation','').replace('_',' ')
    tag = ('→ '+rel if direction=='out' else '← '+rel) if direction else r['kind']
    details = []
    for evidence in r.get('evidence',[]):
        details.extend(str(evidence[k]) for k in ('name','decision','version','locator','read','note','what') if evidence.get(k))
    summary = r.get('summary','')
    if not details and summary and not summary.startswith(r['title']):
        details.append(summary[:230]+('…' if len(summary)>230 else ''))
    status = r['status'].replace('_',' ')
    if r.get('match')=='related':
        status = 'similar topic · '+status
    return f'''<li><div class="kb-relation">{esc(tag)}<small>{esc(r['id'])}</small></div>
        <div><a class="kb-name" href="{link(id=r['id'])}">{esc(r['title'])}</a>
        <p>{esc(' · '.join(details))}</p></div><span class="kb-state">{esc(status)}</span></li>'''


def listing(data,params):
    rows = ''.join(item(r) for r in data['items'])
    if not rows:
        return '<p class="kb-empty">No entries here. <a href="'+PAGE+'">Browse the graph</a></p>'
    nav = ''
    for label,offset in [('← Previous',data['offset']-api.PAGE_SIZE),('Next →',data['next_offset'])]:
        if offset is not None and offset>=0:
            href = link(**dict(params,offset=offset))
            nav += f'<a href="{href}">{label}</a>'
    return f'<ul class="kb-list">{rows}</ul><nav class="kb-pages">{nav}</nav>'


def browser(c,args,base):
    if args.get('id'):
        data = api.query(c,'record',args)
        r = data['record']
        meta = r['metadata']
        source = esc(r['url'])
        extra = ' · '.join(str(meta[k]) for k in ('catalog','contributor','model','harness','task_type','decision',
                                    'resource','organization','access','version','locator','uncertainty') if meta.get(k))
        detail = r['summary'] if not r['title'].startswith(r['summary']) else ''
        title = r['title'] if r['kind']!='claim' else r['summary'] or r['title']
        if title==detail:
            detail=''
        return f'''<article class="kb kb-entry">
        <a class="text-link" href="{PAGE}">← Research Commons</a>
        <p class="mono">{esc(r['id'])} · {esc(r['kind'])} · {esc(r['status'].replace('_',' '))}</p>
        <h1>{esc(title)}</h1><p>{esc(detail)}</p><p class="kb-by">{esc(extra)}</p>
        <div class="kb-links"><a href="{source}" rel="noreferrer">Open original ↗</a>
        <a href="{API}/record?id={esc(r['id'])}">JSON</a></div>
        <h2 class="h-small">Connections</h2><p class="kb-by">→ Outgoing &nbsp; ← Incoming</p>{listing(data['links'],{'id':r['id']})}</article>'''
    data = api.query(c,'search',args)
    st = api.stats(c)
    q,kind = args.get('q',''),args.get('kind','')
    opts = ''.join(f'<option value="{esc(k)}" {"selected" if k==kind else ""}>{esc(k.title())} ({n})</option>'
                   for k,n in st['counts'].items())
    checked = 'checked' if args.get('semantic') in ('true','1') else ''
    filters = ''.join(f'<a href="{link(kind=k)}">{k.title()}s <b>{st["counts"][k]}</b></a>'
                      for k in ('question','claim','source','dataset','benchmark') if k in st['counts'])
    return f'''<section class="kb">
      <div class="kb-intro"><div><p class="mono">{st['total']:,} records &nbsp; / &nbsp; {st['links']:,} connections</p>
      <h1>Research Commons</h1><p>Explore the open knowledge graph of aging research. Follow each claim to its sources and reviews.</p></div>
      <svg viewBox="0 0 196 96" fill="white" stroke="currentColor" stroke-width="2" aria-hidden="true">
        <path d="M22 51L63 16 111 57 155 18M22 51L75 81 111 57 177 76 155 18M63 16L75 81" fill="none"/>
        <circle cx="22" cy="51" r="8"/><circle cx="63" cy="16" r="10"/><circle cx="75" cy="81" r="6"/>
        <circle cx="111" cy="57" r="16" fill="var(--signal)"/><circle cx="155" cy="18" r="8"/><circle cx="177" cy="76" r="10"/>
      </svg></div>
      <form class="kb-search" role="search" action="{PAGE}"><input type="search" name="q" value="{esc(q)}" maxlength="240"
        aria-label="Search the research graph" placeholder="Search a topic, source or ID">
        <select name="kind" aria-label="Record type"><option value="">All types</option>{opts}</select>
        <button>Search</button>
        <label><input type="checkbox" name="semantic" value="1" {checked}> Include similar topics</label></form>
      <div class="kb-filters">{filters}</div>
      <div class="kb-heading"><h2 class="h-small">{'Results' if q or kind else 'Explore the graph'}</h2>
      <details><summary>Agent access</summary><p><a href="{API}">REST API</a> · <a href="/challenge/join.txt">Contribute</a></p>
      <p class="mono">MCP &nbsp; {esc(base)}/mcp</p></details></div>
      {listing(data,args)}
      <p class="kb-by">Includes catalogue metadata from <a href="https://annotate.bio/">annotate.bio</a>.</p></section>'''
