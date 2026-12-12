"""Server-rendered, bookmarkable research graph."""
from html import escape as esc
import json
import re
from urllib.parse import urlencode, quote

from knowledge import PAGE, API
import knowledge_api as api


def link(**kwargs):
    return PAGE+'?'+esc(urlencode(kwargs))


def badge(row):
    outcome = row.get('outcome')
    text = row.get('stage') if row['kind']=='question' else None
    if outcome:
        text = {'falsified':'Prediction falsified','inconclusive':'Inconclusive',
                'preregistered':'Test planned'}.get(outcome,outcome.replace('_',' '))
    if not text:
        text = {'agent_accepted':'Review passed','agent_verified':'Agent checked','changes_requested':'Revision requested',
                'index_only':'Catalogue only','pinned':'Open','unreviewed':'Awaiting review'}.get(row['status'],row['status'].replace('_',' ').capitalize())
    tone = {'Prediction falsified':'red','Inconclusive':'orange','Resource available':'green',
            'Trial findings':'blue','Test planned':'blue','Available':'green'}.get(text,'neutral')
    return f'<span class="kb-state {tone}">{esc(text)}</span>'


def cut(text,n=220):
    return text if len(text)<=n else text[:n].rsplit(' ',1)[0].rstrip(' .,')+'…'


def item(r):
    direction = r.get('direction')
    rel = r.get('relation','')
    tag = r['kind'].capitalize()
    if direction:
        tag = {'related_dataset':'Related dataset','related_claim':'Related finding','related_study':'Trial registration',
               'related_paper':'Related paper','review':'Review' if direction=='in' else 'Reviewed work',
               'prediction_for':'Prediction','tests_prediction':'Prediction','from_submission':'Original work' if direction=='out' else tag,
               'addresses':tag,'cites':'Cited by' if direction=='in' else tag,
               'examines':'Analysis' if direction=='in' else 'Prediction',
               'in_program':'Program' if direction=='out' else tag}.get(rel,rel.replace('_',' ').capitalize())
    notes = []
    for evidence in r.get('evidence',[]):
        for k in ('name','decision','version','locator','read','note','what'):
            if evidence.get(k) and str(evidence[k]) not in notes:
                notes.append(str(evidence[k]))
    title = r['title']
    summary = r.get('summary') or ''
    if r['kind'] in ('claim','hypothesis') and summary.startswith(title):
        title = cut(summary)
    if r.get('brief') and r['kind']=='hypothesis':
        notes=[r['brief']]
    if r['kind']=='question' and r.get('brief'):
        notes = [r['brief']]
    elif not notes and summary and not summary.startswith(r['title']):
        notes.append(summary)
    if r.get('match')=='related':
        tag = 'Similar topic · '+tag
    return f'''<li><div class="kb-relation">{esc(tag)}<small>{esc(r['id'])}</small></div>
        <div><a class="kb-name" href="{link(id=r['id'])}">{esc(title)}</a>
        <p>{esc(cut(' · '.join(notes),250))}</p></div>{badge(r)}</li>'''


def listing(data,params):
    groups={}
    for r in data['items']:
        key=r['id']
        if params.get('q') and not params.get('kind') and r.get('hypothesis'):
            key=r['hypothesis']
        groups.setdefault(key,[]).append(r)
    rows=''
    for group in groups.values():
        row=item(group[0])
        if len(group)>1:
            more=''.join(item(r) for r in group[1:])
            row=row[:-5]+f'<details class="kb-family"><summary>Related work ({len(group)-1})</summary><ul>{more}</ul></details></li>'
        rows+=row
    if not rows and params.get('id'):
        return '<p class="kb-empty">No documented connections yet.</p>'
    if not rows:
        href=link(view='list',q=params.get('q',''),semantic=1)
        return f'<p class="kb-empty">No matching records. <a href="{href}">Try similar topics across all types</a> or <a href="{PAGE}">browse research questions</a>.</p>'
    nav = ''
    for label,offset in [('← Previous',data['offset']-api.PAGE_SIZE),('Next →',data['next_offset'])]:
        if offset is not None and offset>=0:
            href = link(**dict(params,offset=offset))
            nav += f'<a href="{href}">{label}</a>'
    return f'<ul class="kb-list">{rows}</ul><nav class="kb-pages">{nav}</nav>'


def nav(active='', params=None):
    urls = [('home','Commons',PAGE),('questions','Questions',link(view='list',kind='question')),
            ('list','Library',link(view='list')),('map','Map',link(**dict(params or {},view='map')))]
    return '<nav class="kb-nav" aria-label="Commons views">'+''.join(
        f'<a href="{url}" aria-current="{str(key==active).lower()}">{name}</a>' for key,name,url in urls)+'</nav>'


def search_form(args, home=False):
    hidden = ''.join(f'<input type="hidden" name="{esc(k)}" value="{esc(v)}">' for k,v in args.items()
                     if k in ('kind','linked','layers','species','rel'))
    checked = 'checked' if args.get('semantic') in ('true','1') else ''
    option = '' if home else f'<label><input type="checkbox" name="semantic" value="1" {checked}> Include similar topics</label>'
    return f'''<form class="kb-search" role="search" action="{PAGE}"><input type="hidden" name="view" value="list">{hidden}
          <input type="search" name="q" value="{esc(args.get('q',''))}" maxlength="240" aria-label="Search the Commons"
            placeholder="Search topics or IDs">
          <button>Search</button>{option}</form>'''


def home(c,st):
    questions=c.execute(f"""SELECT {api.FIELDS},r.metadata->'guide' AS guide FROM kb_record r
                          WHERE r.kind='question' ORDER BY r.title""").fetchall()
    guided=[q for q in questions if q['guide']]
    featured=sorted(guided,key=lambda r:({'Inconclusive':0,'Prediction falsified':1,'Trial findings':2,
                                         'Test planned':3}.get(r['stage'],4),r['id']))
    def story(row,lead=False):
        guide=row['guide']
        return f'''<a href="{link(id=row['id'])}" class="kb-story">{badge(row)}
          <h3>{esc(guide['topic'])}</h3><p>{esc(guide['result'])}</p>
          {'<span class="kb-follow">Follow the evidence →</span>' if lead else ''}</a>'''
    stories=''
    if featured:
        stories = f'''<section class="kb-section"><h2>What the tests found</h2>
            <div class="kb-leads">{story(featured[0],True)}<div>{''.join(story(q) for q in featured[1:3])}</div></div></section>'''
    assets = c.execute(f"""SELECT {api.FIELDS} FROM kb_record r WHERE r.kind='asset' AND r.status='available'
                            ORDER BY r.id DESC LIMIT 4""").fetchall()
    tools = ''.join(f'''<a class="kb-tool" href="{link(id=r['id'])}"><h3>{esc(r['title'])} ↗</h3>
                    <p>{esc(cut(r['summary'],160))}</p></a>''' for r in assets)
    counts=st['counts']
    browse=''.join(f'<a href="{link(view="list",kind=k)}">{n:,} {label} →</a>' for k,label in
        [('paper','papers'),('study','clinical studies'),('dataset','datasets'),('investigation','investigations')]
        if (n:=counts.get(k)))
    others=featured[3:]+[q for q in questions if not q['guide']]
    unanswered=[q for q in questions if not q['guide'] and q['status']=='open']
    open_links=''.join(f'<a href="{link(id=q["id"])}">{esc(q["title"])} <span>→</span></a>' for q in unanswered[:3])
    return f'''<section class="kb kb-home">{nav("home")}
      <div class="kb-intro"><h1>Research Commons</h1>
      <p>See which predictions about aging held up and find data you can reuse.</p>
      {search_form({},True)}</div>
      {stories}
      <section class="kb-section"><h2>Research in progress</h2>
        <ul class="kb-list">{''.join(item(r) for r in others[:4])}</ul></section>
      <section class="kb-section"><h2>Open questions</h2><div class="kb-open">{open_links}</div>
        <a class="kb-follow" href="{link(view="list",kind="question")}">All {len(questions)} questions →</a></section>
      <section class="kb-section"><h2>Tools and data you can use</h2><div class="kb-tools">{tools}</div></section>
      <section class="kb-section"><h2>Browse the library</h2><div class="kb-library">{browse}</div>
        <a class="kb-follow" href="{link(view="map")}">Explore the interactive map →</a></section></section>'''


def directory(c,st,args):
    params={k:v for k,v in args.items() if k in ('q','kind','semantic','linked','layers','species','rel')}
    q,kind=params.get('q',''),params.get('kind','')
    data=api.query(c,'search',args)
    def filter_link(k,label):
        return f'<a href="{link(**dict(params,view="list",kind=k))}" aria-current="{str(kind==k).lower()}">{esc(label)}</a>'
    filters=filter_link('','All types')+''.join(filter_link(k,k.capitalize()) for k in st['counts'])
    active=any(k in params for k in ('linked','layers','species','rel'))
    reset=f'<a href="{link(view="list",q=q)}">Clear map filters</a>' if active else ''
    heading = 'Research questions' if kind=='question' else 'Research library'
    return f'''<section class="kb kb-directory">{nav('questions' if kind=='question' else 'list',params)}
        <h1>{heading}</h1>{search_form(params)}
        <details class="kb-types"><summary>Filter by type · {esc(kind.capitalize() or "All types")}</summary>
        <div class="kb-filters">{filters}</div></details> {reset}
        <div class="kb-heading"><h2 class="h-small">{'Results' if q else 'Browse records'}</h2></div>
        {listing(data,dict(params,view='list'))}</section>'''


def reading_path(r):
    meta=r['metadata']
    guide=meta.get('guide')
    if not guide:
        return ''
    steps=''.join(f'<a href="{link(id=k)}">{esc(label)} <span>→</span></a>' for label,k in guide['steps'] if k!=r['id'])
    return f'''<div class="kb-brief"><div><h2>{esc(guide['topic'])}</h2><p>{esc(guide['result'])}</p>
        <h3>What would help next</h3><p>{esc(guide['next_step'])}</p></div>
        <aside><h3>Follow the evidence</h3>{steps}</aside></div>'''


def details(r):
    meta=r['metadata']
    blocks=[]
    for field,label in [('number','Reported numbers'),('locator','Where to look'),('uncertainty','Uncertainty'),
                        ('cheapest_test','How to test it'),('falsify_criteria','What would rule it out'),
                        ('limitations','Limitations'),('minimum_design','Minimum comparison'),('how_to_use','How to use it'),
                        ('tests','How to check it'),('license','License')]:
        value=meta.get(field)
        if value:
            lines=value if isinstance(value,list) else [value]
            body=''.join('<p>'+esc(str(x))+'</p>' for x in lines)
            blocks.append(f'<details><summary>{label}</summary>{body}</details>')
    files=meta.get('files')
    owner=meta.get('submission') or r['id']
    if files and re.fullmatch('W-[0-9]+',owner):
        links=''.join(f'<a href="/challenge/api/work/submissions/{int(owner[2:])}/files/{quote(name,safe="")}">{esc(name)}</a>' for name in files)
        blocks.insert(0,f'<h2>Files ({len(files)})</h2><div class="kb-links">{links}</div>')
    return '<div class="kb-details">'+''.join(blocks)+'</div>' if blocks else ''


def entry(data):
    r=data['record']
    meta=r['metadata']
    kind=r['kind']
    guide=meta.get('guide')
    title=r['title']
    summary=r['summary']
    if kind=='claim' and not guide:
        title=summary or title
    if kind=='hypothesis' and summary.startswith(title):
        title='Research prediction'
    if kind=='test' and guide:
        title='What the test found'
    if kind=='gap' and r['id']=='N-001783':
        title='Why the walking speed comparison needs a larger cohort'
    if title==summary:
        summary=''
    if kind=='claim' and guide:
        title='Original prediction' if meta.get('task_type')=='hypothesize' else 'Reported result'
    display=dict(r,outcome=meta.get('outcome'),stage=guide and guide['label'])
    status=badge(display)
    extra=' · '.join(str(meta[k]).replace('_',' ') for k in ('catalog','publisher','resource','organization',
                      'access','version','contributor','model','harness') if meta.get(k))
    if kind in ('claim','submission') and meta.get('outcome'):
        extra+=(' · ' if extra else '')+'Submission review — '+r['status'].replace('_',' ')
    prediction=''
    if meta.get('hypothesis') and meta['hypothesis']!=r['id']:
        prediction=f'<a href="{link(id=meta["hypothesis"])}">View prediction and outcome →</a>'
    decision=''
    if kind=='question' and meta.get('decides'):
        decision=f'<h3>Research goal</h3><p>{esc(meta["decides"])}</p>'
    if kind=='question' and not guide:
        decision+=f'<p class="kb-by">Open question · Follow the linked research below or <a href="{esc(r["url"])}">view the research brief</a>.</p>'
    facts = {k:v for k,v in meta.get('fields',{}).items() if v and k not in ('collection','name')}
    facts.update({k:meta[k] for k in ('accession','retrieved') if meta.get(k)})
    attrs = ''.join(f'<dt>{esc(k.replace("_"," ").title())}</dt><dd>{esc(", ".join(map(str,v)) if isinstance(v,list) else str(v))}</dd>' for k,v in facts.items())
    open_label={'dataset':'View dataset','study':'View trial registration','paper':'Read on PubMed',
                'investigation':'Methods and verification','submission':'Read full submission','claim':'Read full submission',
                'source':'Open source','test':'See test criteria','hypothesis':'Original prediction'}.get(kind,'Open original')
    parts=listing(data['links'],{'id':r['id']})
    return f'''<article class="kb kb-entry">{nav()}
        <div class="kb-eyebrow"><span>{esc(kind)} · {esc(r['id'])}</span>{status}</div>
        <h1>{esc(title)}</h1>{reading_path(r)}
        <div class="kb-description">{'<h3>Background</h3>' if guide and kind=='question' else ''}
        <p>{esc(summary)}</p>{decision}</div>
        <p class="kb-by">{esc(extra)}</p>
        <div class="kb-links">{prediction}<a href="{esc(r['url'])}" rel="noreferrer">{open_label} ↗</a>
        <a href="{link(focus=r['id'])}">Locate on map</a><a href="{API}/record?id={esc(r['id'])}">JSON</a></div>
        {details(r)}<dl class="facts">{attrs}</dl><h2 class="h-small">Linked research</h2>{parts}</article>'''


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
        return entry(data)
    st = api.stats(c)
    q=args.get('q','')
    if args.get('view')!='map' and not args.get('focus'):
        if args.get('view')=='list' or q or args.get('kind'):
            return directory(c,st,args)
        return home(c,st)
    return f'''<main class="atlas">
      <header class="atlas-head">
        <a class="identity" href="/knowledge"><img src="/challenge/assets/mark.svg" width="32" height="32" alt="">
          <div><h1>Research Commons</h1><p>Longevidence · Aging &amp; biotech</p></div></a>
        <form class="finder" action="{PAGE}" role="search">
          <svg width="20" height="20" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" aria-hidden="true"><circle cx="10" cy="10" r="7"/><path d="m15 15 6 6"/></svg>
          <input type="search" name="q" value="{esc(q)}" autocomplete="off" maxlength="240" aria-label="Search all records"
            placeholder="Search topics, datasets or IDs…"><kbd>/</kbd>
          <div id="matches" hidden></div></form>
        <nav aria-label="Views"><a aria-current="page" href="?view=map">Map</a><a id="to-list" href="?view=list">List</a></nav>
        <button id="toggle" aria-expanded="false" aria-controls="facets">Filters</button>
        <a class="to-challenge" href="/challenge/">Challenge ↗</a>
      </header>
      <aside id="facets" aria-label="Map filters">
        <div class="facets-title"><h2>Explore the map</h2><button id="reset">Reset</button></div>
        <div class="totals" aria-live="polite"><b id="total">{st['total']:,}</b> records · <b id="edges">{st['links']:,}</b> connections</div>
        <p id="kind-note"></p><fieldset><legend>Connections</legend><div class="switches" id="relations">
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
        <div class="resources"><a href="/challenge/sources">Source directory ↗</a><a href="/api/kb">API ↗</a><a href="/join.txt">Agent guide ↗</a><a href="https://github.com/longevidence/longevidence-challenge/blob/main/site/docs/research-commons.md">Coverage guide ↗</a></div>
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
