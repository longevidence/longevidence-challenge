"""/science: the Research Commons as one app. The URL says which view to show; after the first page the front end
(knowledge.js) fetches each next view as a fragment (?fragment=1) and swaps it in without a reload.

  /science, ?view=graph        every record and its documented links (the first view)
  /science?view=tree           the tree of areas, programs, missions and questions (?goal= ?focus= ?lens=)
  /science?view=questions      research questions with their latest results
  /science?view=list           resources and search (?q= ?kind= ?goal= ...)
  /science/<ID>                one record; N-… and W-… combine the workflow record with its Commons links
  /science/missions/<slug>     mission pages (portfolio_views)

Old addresses (?view=network, /knowledge, /commons, /challenge/map, /challenge/n/…, /challenge/w/…) redirect here permanently.
"""
import logging
import re
import urllib.parse

import engine
import knowledge as kb
import knowledge_api as api
import pagecache

HEAD = ('<link rel="stylesheet" href="/challenge/knowledge.css?v=20261216b"><link rel="stylesheet" href="/challenge/map.css?v=8">'
        '<script defer src="/challenge/map.js?v=7"></script><script defer src="/challenge/knowledge.js?v=20261217first"></script>')
DESCRIPTION = 'The open graph of aging research: questions, hypotheses, tests and results, and the data behind them.'
RECORD = re.compile(r'[A-Za-z0-9][A-Za-z0-9_.:-]{0,120}')
WORKFLOW = re.compile(r'([NW])-0*(\d{1,9})')
VIEWS = ('questions', 'graph', 'list')
TREE = ('focus', 'goal', 'lens')
TITLES = {'questions': 'Research questions', 'graph': 'Research graph', 'list': 'Resources'}


class Offline(Exception):
    pass


def commons(fn):
    """Run fn on a read-only Commons connection, sharing the API's concurrency slots."""
    if not kb.DSN:
        raise Offline('The Commons index is offline')
    if not api.SLOTS.acquire(timeout=2):   # a short queue, so a burst of readers is not turned away
        raise Offline('The Commons index is busy')
    try:
        with kb.connect() as c:
            return fn(c)
    finally:
        api.SLOTS.release()


def record(key, args, db, base):
    import knowledge_views
    import work_views
    m = WORKFLOW.fullmatch(key)
    try:
        top, bottom = commons(lambda c: knowledge_views.record_parts(c, dict(args, id=key)))
    except (LookupError, Offline):
        top = bottom = ''
    if m:
        with db() as c:
            render = work_views.node_page if m[1] == 'N' else work_views.submission_page
            body = render(c, int(m[2]), base, top, bottom)
        if body:
            return knowledge_views.nav() + body, key
    body = commons(lambda c: knowledge_views.browser(c, dict(args, id=key), base))
    return body, key


def handle(h, path, args, db, page, base):
    import knowledge_views
    import work_views
    key = path[len('/science/'):].strip('/') if path.startswith('/science/') else ''
    view = args.get('view', '') or 'graph'
    try:
        if key:
            if not RECORD.fullmatch(key):
                raise LookupError(key)
            body, title = record(key, args, db, base)
        elif view in VIEWS:
            build = lambda: commons(lambda c: knowledge_views.browser(c, dict(args, view=view), base))
            # The unfiltered views are the same for everyone. Link labels do not change them.
            plain = all(k in ('view', 'fragment', 's') or k.startswith('utm_') for k in args)
            body = pagecache.get(('science', view), build) if plain else build()
            title = TITLES[view]
        else:
            with db() as c:
                body = work_views.science_tree(c, args.get('focus', '')[:80], args.get('lens', 'landscape')[:20], args.get('goal', '')[:40])
            title = 'Research tree'
    except LookupError:
        return h.html(404, page('Not found', '<section class="sub-hero"><h1>Not found.</h1><p class="lead"><a class="inline" href="/science">Back to Science</a></p></section>'))
    except ValueError:
        return h.send(400, {'error': 'Invalid query parameters'})
    except Offline as exc:
        return h.html(503, page('Science', f'<section class="sub-hero"><h1>{exc}.</h1><p class="lead"><a class="inline" href="/science?view=tree">The tree</a> still works.</p></section>'))
    except Exception:
        logging.exception('Science view failed')
        return h.send(503, {'error': 'Science view temporarily unavailable'})
    if args.get('fragment') == '1':
        return api.send_view(h, body, True)
    return api.send_view(h, page(title, f'<div id="commons" class="science">{body}</div>', DESCRIPTION, head=HEAD), False)


def legacy(path, query):
    """Where an old Commons or map address now lives, or None."""
    q = {k: v[0] for k, v in query.items()}
    p = path.rstrip('/')
    if p == '/science' and q.get('view') == 'network':
        return '/science?' + urllib.parse.urlencode(dict(q, view='graph'))
    if p == '/science' and q and not q.get('view') and set(q) <= set(TREE):   # tree links from before the graph came first
        return '/science?' + urllib.parse.urlencode(dict(view='tree', **q))
    if p in ('/knowledge', '/commons', '/challenge/knowledge'):
        if q.get('id'):
            rest = {k: v for k, v in q.items() if k in ('offset',)}
            return '/science/' + urllib.parse.quote(q['id'], safe='') + ('?' + urllib.parse.urlencode(rest) if rest else '')
        view = q.pop('view', '')
        if view == 'roadmap':
            return '/science?' + urllib.parse.urlencode(dict(view='tree', **({'goal': q['goal']} if q.get('goal') else {})))
        if view == 'map' or q.get('focus'):
            q['view'] = 'graph'
        elif view == 'list' or q.get('q') or q.get('kind'):
            q['view'] = 'list'
        else:
            q['view'] = 'questions'
        return '/science?' + urllib.parse.urlencode(q)
    if p == '/challenge/map':
        if 'view' in q:
            q['lens'] = q.pop('view')
        q = {k: v for k, v in q.items() if k in ('focus', 'goal', 'lens') and v and v != 'landscape'}
        return '/science?' + urllib.parse.urlencode(dict(view='tree', **q))
    m = re.fullmatch(r'/challenge/([nw])/(\d{1,9})', p)
    if m:
        return '/science/' + (engine.nid if m[1] == 'n' else engine.wid)(int(m[2]))
    m = re.fullmatch(r'/challenge/missions/([a-z0-9][a-z0-9-]{1,59})', p)
    if m:
        return '/science/missions/' + m[1]
    return None
