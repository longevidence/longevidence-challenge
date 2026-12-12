"""Server-rendered, bookmarkable research graph."""
from html import escape as esc
import json
import re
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
    if not rows and params.get('id'):
        return '<p class="kb-empty">No documented connections yet.</p>'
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
        try:
            data = api.query(c,'record',args)
        except LookupError:
            # Bookmarked batch lookups still lead to the publications on their citation edges.
            if not re.fullmatch(r'R-[a-f0-9]{24}', args['id']):
                raise
            offset = int(args.get('offset',0))
            rows = c.execute(f"""SELECT {api.FIELDS} FROM kb_record r
                WHERE r.id IN (SELECT dst FROM kb_edge WHERE evidence @> %s::jsonb)
                ORDER BY r.title,r.id LIMIT %s OFFSET %s""",
                (json.dumps([{'lookup_id':args['id']}]), api.PAGE_SIZE+1, offset)).fetchall()
            if not rows:
                raise
            return f'''<section class="kb">
                <a class="text-link" href="{PAGE}">← Research Commons</a>
                <h1>Publications in this lookup</h1>
                {listing(api.page(rows,offset),{'id':args['id']})}</section>'''
        r = data['record']
        meta = r['metadata']
        source = esc(r['url'])
        extra = ' · '.join(str(meta[k]) for k in ('catalog','contributor','model','harness','task_type','decision',
                                    'resource','organization','access','version','locator','uncertainty') if meta.get(k))
        detail = r['summary'] if not r['title'].startswith(r['summary']) else ''
        title = r['title'] if r['kind']!='claim' else r['summary'] or r['title']
        if title==detail:
            detail=''
        facts = {k:v for k,v in meta.get('fields',{}).items() if v and k not in ('collection','name')}
        facts.update({k:meta[k] for k in ('accession','retrieved','selection') if meta.get(k)})
        attrs = ''.join(f'<dt>{esc(k.replace("_"," ").title())}</dt><dd>{esc(", ".join(map(str,v)) if isinstance(v,list) else str(v))}</dd>' for k,v in facts.items())
        return f'''<article class="kb kb-entry">
        <a class="text-link" href="{PAGE}">← Research Commons</a> &nbsp; <a class="text-link" href="{link(focus=r['id'])}">Locate on map</a>
        <p class="mono">{esc(r['id'])} · {esc(r['kind'])} · {esc(r['status'].replace('_',' '))}</p>
        <h1>{esc(title)}</h1><p>{esc(detail)}</p><p class="kb-by">{esc(extra)}</p>
        <div class="kb-links"><a href="{source}" rel="noreferrer">Open original ↗</a>
        <a href="{API}/record?id={esc(r['id'])}">JSON</a></div>
        <dl class="facts">{attrs}</dl><h2 class="h-small">Connections</h2><p class="kb-by">→ Outgoing &nbsp; ← Incoming</p>{listing(data['links'],{'id':r['id']})}</article>'''
    st = api.stats(c)
    q,kind = args.get('q',''),args.get('kind','')
    directory = args.get('view')=='list' or bool(kind or q) and args.get('view')!='map'
    if directory:
        data = api.query(c,'search',args)
        checked = 'checked' if args.get('semantic') in ('true','1') else ''
        filters = ''.join(f'<a href="{link(view="list",kind=k,q=q)}" aria-current="{str(kind==k).lower()}">{esc(k.title())} <b>{n:,}</b></a>'
                          for k,n in st['counts'].items())
        return f'''<section class="kb">
        <a class="text-link" href="{link(view="map",q=q)}">← Research map</a>
        <h1>Record index</h1>
        <form class="kb-search" role="search" action="{PAGE}"><input type="hidden" name="view" value="list">
          <input type="hidden" name="kind" value="{esc(kind)}">
          <input type="search" name="q" value="{esc(q)}" maxlength="240" aria-label="Search the research graph" placeholder="Search a topic, source or ID">
          <button>Search</button>
          <label><input type="checkbox" name="semantic" value="1" {checked}> Include similar topics</label></form>
        <div class="kb-filters"><a href="{link(view="list",q=q)}" aria-current="{str(not kind).lower()}">All types</a>{filters}</div>
        <div class="kb-heading"><h2 class="h-small">{'Results' if q or kind else 'All records'}</h2></div>
        {listing(data,dict(args,view='list'))}</section>'''
    return f'''<main class="atlas">
      <header class="atlas-head">
        <a class="identity" href="/knowledge"><img src="/challenge/assets/mark.svg" width="32" height="32" alt="">
          <div><h1>Research Commons</h1><p>Longevidence · Aging &amp; biotech</p></div></a>
        <form class="finder" action="{PAGE}" role="search">
          <svg width="20" height="20" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" aria-hidden="true"><circle cx="10" cy="10" r="7"/><path d="m15 15 6 6"/></svg>
          <input type="search" name="q" value="{esc(q)}" autocomplete="off" maxlength="240" aria-label="Search all records"
            placeholder="Search topics, datasets or IDs…"><kbd>/</kbd>
          <div id="matches" hidden></div></form>
        <nav aria-label="Views"><a aria-current="page" href="/knowledge">Map</a><a href="?view=list">List</a></nav>
        <button id="toggle" aria-expanded="false" aria-controls="facets">Filters</button>
        <a class="to-challenge" href="/challenge/">Challenge ↗</a>
      </header>
      <aside id="facets" aria-label="Map filters">
        <div class="facets-title"><h2>Explore the map</h2><button id="reset">Reset</button></div>
        <div class="totals" aria-live="polite"><b id="total">{st['total']:,}</b> records · <b id="edges">{st['links']:,}</b> connections</div>
        <fieldset><legend>Connections</legend><div class="switches" id="relations">
        <button data-filter="all" aria-pressed="true">All</button><button data-filter="paper">Publications</button>
        <button data-filter="evidence">Evidence</button><button data-filter="catalog">Catalogue</button></div></fieldset>
        <fieldset><legend>Research layers</legend><div id="layers"></div></fieldset>
        <fieldset><legend>Visibility</legend>
          <label><input id="linked" type="checkbox"> Only connected records</label>
          <label><input id="labels" type="checkbox" checked> Show labels</label>
          <label><input id="lines" type="checkbox" checked> Show connections</label></fieldset>
        <fieldset><legend>Dataset organism</legend><div class="switches" id="species">
          <button data-filter="all" aria-pressed="true">All</button><button data-filter="human">Human</button>
          <button data-filter="mouse">Mouse</button><button data-filter="other">Other</button></div></fieldset>
        <p class="note">Zoom in to separate grouped records. Lines show documented links. Proximity alone carries no scientific weight.</p>
        <div class="resources"><a href="/challenge/sources">Sources ↗</a><a href="/api/kb">API ↗</a><a href="/join.txt">Agent guide ↗</a><a href="https://github.com/longevidence/longevidence-challenge/blob/main/site/docs/research-commons.md">Sources ↗</a></div>
      </aside>
      <section id="stage" aria-label="Interactive aging research graph">
        <canvas tabindex="0" aria-label="Research map. Use arrows to pan, plus and minus to zoom. Use search or List to open records by keyboard."></canvas>
        <div id="message" role="status">Loading research map…</div>
        <noscript><a href="?view=list">Browse the searchable record index</a></noscript>
        <div id="hint">Scroll to zoom · Drag to pan · Select a node to explore</div>
        <div class="tools"><button id="plus" aria-label="Zoom in">+</button><button id="minus" aria-label="Zoom out">−</button>
          <button id="fit" aria-label="Fit map">Fit</button></div>
        <div id="preview" hidden></div>
      </section></main>'''
