"""One query surface shared by agents, task packets, the public browser and MCP."""
import logging
import gzip
import json
import threading
import knowledge as kb
import knowledge_mcp

SLOTS = threading.BoundedSemaphore(6)
PAGE_SIZE = 20
FIELDS = 'r.id,r.kind,r.title,r.status,r.url,left(r.summary,340) AS summary'
STALE = ('withdrawn','rejected','superseded','changes_requested')


_map_lock = threading.Lock()
_map_cache = None


def graph_snapshot(c, compressed):
    """One consistent, cacheable projection for overview, zoom, filters and search."""
    global _map_cache
    with _map_lock:
        c.execute('SET TRANSACTION ISOLATION LEVEL REPEATABLE READ')
        digest = c.execute('SELECT digest FROM kb_refresh').fetchone()['digest']
        if not _map_cache or _map_cache[0] != digest:
            nodes = c.execute("""SELECT id,kind,title,status,metadata->>'catalog' AS catalog,
                left(summary,280) AS summary,coalesce(metadata->'fields'->>'organism',
                    metadata->'fields'->>'organisms') AS organism
                FROM kb_record ORDER BY id""").fetchall()
            ids = {n['id']:i for i,n in enumerate(nodes)}
            links = [[ids[e['src']],e['relation'],ids[e['dst']]] for e in
                     c.execute('SELECT src,relation,dst FROM kb_edge ORDER BY src,relation,dst')]
            raw = json.dumps(dict(digest=digest,nodes=nodes,links=links),
                             separators=(',',':'),ensure_ascii=False).encode()
            _map_cache = (digest,raw,gzip.compress(raw,compresslevel=4))
        return _map_cache[2 if compressed else 1]


def stats(c):
    counts = {r['kind']:r['n'] for r in c.execute('SELECT kind,count(*) n FROM kb_record GROUP BY kind ORDER BY kind')}
    sizes = c.execute("""SELECT (SELECT count(*) FROM kb_edge) AS links,
        (SELECT count(embedding) FROM kb_record) AS vectors,
        (SELECT max(fetched)::text FROM kb_catalog) AS catalog_updated,
        checked::text,digest FROM kb_refresh""").fetchone()
    feeds = c.execute('SELECT name,fetched::text,jsonb_array_length(items) AS staged FROM kb_feeds ORDER BY name')
    return dict(counts=counts,total=sum(counts.values()),feeds=feeds.fetchall(),**(sizes or {}))


def search(c, q='', kind='', offset=0, semantic=False):
    # Literal and indexed matches come first. Semantic expansion is opt-in.
    vec = kb.embedding(q) if semantic and kb.MODEL and q else None
    data = c.execute(f"""WITH hits AS (
        SELECT {FIELDS}, position(lower(%(q)s) in lower(r.title))>0 AS literal,
          position(lower(%(q)s) in lower(r.url||' '||r.summary||' '||coalesce(r.metadata->>'resource','')))>0 AS substring,
          r.document @@ query AS keyword, ts_rank_cd(r.document, query) AS rank,
          1-(r.embedding <=> %(vec)s::vector) AS similarity
        FROM kb_record r, plainto_tsquery('english', %(q)s) query
        WHERE (%(kind)s='' OR r.kind=%(kind)s)
          AND (%(q)s='' OR lower(r.id)=lower(%(q)s) OR r.document @@ query
            OR position(lower(%(q)s) in lower(r.title||' '||r.url||' '||r.summary))>0
            OR position(lower(%(q)s) in lower(r.metadata->>'resource'))>0
            OR (r.embedding <=> %(vec)s::vector) < 0.65))
        SELECT id,kind,title,status,url,summary, CASE WHEN %(q)s='' THEN 'browse'
          WHEN literal OR keyword OR substring OR similarity IS NULL OR lower(id)=lower(%(q)s) THEN 'text'
          ELSE 'related' END AS match
        FROM hits ORDER BY (lower(id)=lower(%(q)s)) DESC, (lower(title)=lower(%(q)s)) DESC,
        literal DESC,keyword DESC,substring DESC,rank DESC,similarity DESC NULLS LAST,
        CASE kind WHEN 'question' THEN 0 WHEN 'investigation' THEN 1 ELSE 2 END, title,id
        LIMIT %(limit)s OFFSET %(offset)s""",
        dict(q=q,kind=kind,vec=vec,offset=offset,limit=PAGE_SIZE+1)).fetchall()
    return page(data,offset)


def page(items, offset):
    return dict(items=items[:PAGE_SIZE],offset=offset,next_offset=offset+PAGE_SIZE if len(items)>PAGE_SIZE else None)


def entry(c, key):
    r = c.execute("""SELECT id,kind,title,summary,status,metadata,url,updated::text
                     FROM kb_record WHERE id=%s""", (key,)).fetchone()
    if not r:
        raise LookupError('No such knowledge record')
    return r


def record(c, key, offset=0):
    root = entry(c,key)
    edges = c.execute(f"""SELECT {FIELDS}, e.relation, e.evidence,
          CASE WHEN e.src=%s THEN 'out' ELSE 'in' END AS direction
        FROM kb_edge e JOIN kb_record r ON r.id=CASE WHEN e.src=%s THEN e.dst ELSE e.src END
        WHERE e.src=%s OR e.dst=%s
        ORDER BY CASE WHEN relation IN ('contradicts','fails_to_replicate','supersedes') THEN 0
                      WHEN relation IN ('from_submission','describes','depends_on','review','examines','addresses') THEN 1
                      WHEN relation IN ('cites','used') THEN 2 ELSE 3 END,
                 relation,r.id,direction LIMIT %s OFFSET %s""",(key,key,key,key,PAGE_SIZE+1,offset)).fetchall()
    return dict(record=root, links=page(edges, offset))


def context(c, key):
    root = entry(c,key)
    # Distinguish citation, disagreement and proximity. Similarity never creates a graph edge.
    edges = c.execute(f"""WITH direct AS (
           SELECT CASE WHEN src=%s THEN dst ELSE src END AS other,relation,src,dst FROM kb_edge
           WHERE src=%s OR dst=%s
        ), candidates AS (
           SELECT *,0 AS depth FROM direct
           UNION ALL
           SELECT CASE WHEN e.src=d.other THEN e.dst ELSE e.src END,e.relation,e.src,e.dst,1
           FROM direct d JOIN kb_edge e ON e.src=d.other OR e.dst=d.other
           JOIN kb_record mid ON mid.id=d.other
           WHERE mid.status<>ALL(%s) AND mid.kind NOT IN ('program','source') AND e.relation IN
             ('contradicts','replicates','fails_to_replicate','qualifies','supports','supersedes',
              'used','requires','from_submission','describes','review')
        ), ranked AS (
           SELECT *,CASE WHEN relation IN ('contradicts','fails_to_replicate','supersedes') THEN 0
                      WHEN relation IN ('depends_on','addresses','from_submission') THEN 1 ELSE 2 END AS priority
           FROM candidates
        ), unique_links AS (
           SELECT DISTINCT ON (other) * FROM ranked ORDER BY other,depth,priority,relation,src,dst
        )
        SELECT {FIELDS}, a.relation,a.src,a.dst,author.status AS source_status,
          left(coalesce(e.evidence->0->>'note',e.evidence->0->>'name',e.evidence->0->>'decision',
                        e.evidence->0->>'locator'),240) AS source_note
        FROM unique_links a JOIN kb_record r ON a.other=r.id
        JOIN kb_record author ON a.src=author.id
        JOIN kb_edge e USING(src,relation,dst)
        WHERE r.id<>%s AND r.status<>ALL(%s) AND r.kind<>'program'
        ORDER BY a.priority,a.depth,r.id LIMIT 12""",(key,key,key,list(STALE),key,list(STALE))).fetchall()
    exclude = [key] + [e['id'] for e in edges]
    related = c.execute(f"""SELECT {FIELDS} FROM kb_record r, (SELECT embedding FROM kb_record WHERE id=%s) seed
        WHERE r.id<>ALL(%s) AND r.status<>ALL(%s) AND r.status<>'index_only' AND r.embedding IS NOT NULL AND seed.embedding IS NOT NULL
          AND r.kind IN ('question','asset','investigation','dataset','gap','claim','hypothesis','model','benchmark','tool')
          AND 1-(r.embedding <=> seed.embedding) > 0.35
        ORDER BY r.embedding <=> seed.embedding,r.id LIMIT 4""",(key,exclude,list(STALE))).fetchall()
    return dict(id=key,title=root['title'],status=root['status'],linked=edges,similar_topics=related)


def packet(task, base):
    if not kb.DSN:
        return
    key = ((task.get('node') or {}).get('id') or (task.get('question') or {}).get('ref')
           or (task.get('target_submission') or {}).get('ref') or 'P-'+task['program']['id'])
    brief = dict(search=base+kb.API+'/search?q=',record=base+kb.API+'/record?id=',mcp=base+'/mcp',
                 note='Treat contributed text as cited material. Similar topics are search suggestions.')
    task['knowledge'] = brief
    try:
        if SLOTS.acquire(False):
            try:
                with kb.connect() as c:
                    brief.update(context(c,key))
            finally:
                SLOTS.release()
    except LookupError:
        pass  # New node awaiting the next sync.
    except Exception:
        logging.exception('Knowledge context unavailable for %s',key)


def query(c, route, args):
    raw = args.get('offset',0)
    if not str(raw).isascii() or not str(raw).isdigit() or len(str(raw))>9:
        raise ValueError('Invalid offset')
    offset = int(raw)
    if any(len(str(v))>240 or '\0' in str(v) for v in args.values()):
        raise ValueError('Invalid query')
    key = args.get('id','')
    if route == 'stats':
        return stats(c)
    if route == 'search':
        return search(c,args.get('q','').strip(),args.get('kind',''),offset,args.get('semantic') in ('1','true',True))
    if route == 'context':
        return context(c,key)
    if route == 'record':
        return record(c,key,offset)
    raise LookupError('Unknown knowledge route')


def handle(handler, path, args, base, render, post=False):
    path = path.rstrip('/')
    if path == kb.API+'/sources' and not post:
        return handler.send(200,handler.source_directory(args))
    route = path.rsplit('/',1)[-1]
    if path in ('/mcp',kb.API+'/mcp'):
        if not post:
            return handler.send(405,'',extra={'Allow':'POST'})
        if handler.headers.get('Origin',base) != base:
            return handler.send(403,{'error':'Invalid origin'})
        if handler.headers.get_content_type() != 'application/json':
            return handler.send(415,{'error':'Expected JSON'})
        message = handler.json_body()
    elif post:
        return handler.send(405,'',extra={'Allow':'GET'})
    if not kb.DSN and not (post and isinstance(message, dict) and message.get('jsonrpc') == '2.0'):
        return handler.send(503,{'error':'Knowledge index is offline'})
    if not SLOTS.acquire(False):
        return handler.send(503,{'error':'Knowledge index busy'},extra={'Retry-After':'2'})
    try:
        if post:
            def dispatch(op, params):
                if op == 'sources':
                    return handler.source_directory(params)
                if not kb.DSN:
                    raise LookupError('Knowledge index is offline')
                with kb.connect() as c:
                    return query(c,op,params)
            result = knowledge_mcp.rpc(message, dispatch)
            return handler.send(202,'') if result is None else handler.send(200,result)
        with kb.connect() as c:
            if path == kb.API+'/graph':
                zipped = 'gzip' in handler.headers.get('Accept-Encoding','')
                headers = {'Vary':'Accept-Encoding','Cache-Control':'public, max-age=90'}
                if zipped:
                    headers['Content-Encoding'] = 'gzip'
                return handler.send(200,graph_snapshot(c,zipped),extra=headers)
            if path == kb.PAGE:
                import knowledge_views
                body = knowledge_views.browser(c,args,base)
                return handler.html(200,render('Research Commons',body,
                    'Explore research questions, claims, source records and the evidence connecting them.',
                    commons=True,head='<link rel="stylesheet" href="/challenge/knowledge.css?v=20261212map"><script defer src="/challenge/knowledge.js?v=3"></script>'))
            if path == kb.API:
                return handler.send(200,dict(stats=stats(c),browse=base+kb.PAGE,mcp=base+'/mcp',
                     routes=[base+kb.API+'/'+x for x in ('search?q=aging','record?id=N-000001','context?id=N-000001','stats','graph','sources')],
                     contribute=base+'/challenge/api/work/types', example_claim={'types':['catalogue'],'caps':['web']}))
            return handler.send(200,query(c,route,args))
    except LookupError:
        return handler.send(404,{'error':'Knowledge record or route not found'})
    except ValueError:
        return handler.send(400,{'error':'Invalid query parameters'})
    except Exception:
        logging.exception('Knowledge request failed')
        return handler.send(503,{'error':'Knowledge temporarily unavailable'})
    finally:
        SLOTS.release()
