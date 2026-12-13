"""One query surface shared by agents, task packets, the public browser and MCP."""
import logging
import re
import gzip
import json
import threading
import knowledge as kb
import knowledge_mcp

SLOTS = threading.BoundedSemaphore(6)
PAGE_SIZE = 20
FIELDS = """r.id,r.kind,r.title,r.status,r.url,left(r.summary,340) AS summary,
    r.metadata->>'outcome' AS outcome,r.metadata->>'hypothesis' AS hypothesis,
    r.metadata->'guide'->>'result' AS brief,r.metadata->'guide'->>'label' AS stage"""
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
            nodes = c.execute("""SELECT id,kind,title,status,metadata->>'catalog' AS catalog,metadata->'goals' AS goals,
                metadata->>'outcome' AS outcome,metadata->'guide'->>'label' AS stage,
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


def search_terms(q):
    text = re.sub(r'\bwalking speed\b','gait speed',q.lower())
    words = re.sub(r'\bmortality\b','death',text).strip(' ?').split()
    omit = {'how','does','do','did','affect','affects','what','is','the','can','which','on','of','a','an','are'}
    return ' '.join(x for x in words if x not in omit) or text


def scope(c, filters):
    """Apply the same layer, species and edge rules as the map to a filtered list."""
    layers = filters.get('layers','')
    species = filters.get('species','all')
    rel = filters.get('rel','all')
    linked = filters.get('linked')=='1'
    kind = filters.get('kind','')
    goal = filters.get('goal','')
    if not (layers or linked or species!='all' or rel!='all'):
        if goal:
            return [r['id'] for r in c.execute("SELECT id FROM kb_record WHERE metadata->'goals' ? %s",(goal,))]
        return None
    enabled=set(layers.split(',')) if layers else None
    if rel not in ('all','paper','catalog','evidence') or species not in ('all','human','mouse','other'):
        raise ValueError('Invalid filter')
    rows = c.execute("""SELECT id,kind,metadata->>'catalog' AS catalog,
        coalesce(metadata->'fields'->>'organism',metadata->'fields'->>'organisms','') AS organism
        FROM kb_record WHERE %s='' OR metadata->'goals' ? %s""",(goal,goal)).fetchall()
    def layer(row):
        return {'GEO':'0','annotate.bio':'4','CELLxGENE':'5'}.get(row['catalog'],
            {'paper':'1','study':'2','source':'3','collection':'6','dataset':'6',
             'claim':'8','submission':'8','card':'8','question':'7'}.get(row['kind'],'9'))
    pool = {r['id']:r for r in rows if (enabled is None or layer(r) in enabled)
            and (not kind or kind==r['kind'])}
    if species!='all':
        def matches(row):
            h = re.search('human|homo sapiens',row['organism'],re.I)
            m = re.search('mouse|mus musculus',row['organism'],re.I)
            return row['kind']=='dataset' and row['organism'] and {'human':h,'mouse':m,'other':not (h or m)}[species]
        datasets={i for i,row in pool.items() if matches(row)}
    links=c.execute('SELECT src,relation,dst FROM kb_edge').fetchall()
    selected=set(pool)
    if species!='all':
        selected=datasets.copy()
        for row in links:
            a,b=row['src'],row['dst']
            for x,y in ((a,b),(b,a)):
                if x in datasets and y in pool and pool[y]['kind']!='dataset':
                    selected.add(y)
    if linked or rel!='all':
        def group(r):
            if r in ('described_by','reports_results_in'):
                return 'paper'
            if r in ('catalogues','listed_as','same_accession','part_of','benchmarks','uses_assay','raw_location','processed_location'):
                return 'catalog'
            return 'evidence'
        selected={i for row in links if row['src'] in selected and row['dst'] in selected
                  and (rel=='all' or group(row['relation'])==rel) for i in (row['src'],row['dst'])}
    return sorted(selected)


def search(c, q='', kind='', offset=0, semantic=False, filters=None):
    vec = kb.embedding(q) if semantic and kb.MODEL and q else None
    allowed = scope(c, filters or {})
    if not q:
        # Browsing the library doesn't need full-text or vector scoring.
        data=c.execute(f"""SELECT {FIELDS},'browse' AS match FROM kb_record r
            WHERE (%s='' OR r.kind=%s) AND (%s::text[] IS NULL OR r.id=ANY(%s::text[]))
            ORDER BY CASE r.kind WHEN 'asset' THEN 0 WHEN 'test' THEN 1 WHEN 'hypothesis' THEN 2
                WHEN 'question' THEN 4 WHEN 'claim' THEN 5 WHEN 'submission' THEN 8 WHEN 'source' THEN 9
                ELSE CASE WHEN r.metadata ? 'goals' THEN 3 ELSE 6 END END,
                (r.metadata ? 'guide') DESC,r.title,r.id LIMIT %s OFFSET %s""",
            (kind,kind,allowed,allowed,PAGE_SIZE+1,offset)).fetchall()
        return page(data,offset)
    data = c.execute(f"""WITH hits AS (
        SELECT {FIELDS},lower(r.id)=lower(%(q)s) OR coalesce(r.metadata->'aliases' ? upper_id,false) AS exact_id,
          lower(coalesce(r.metadata->>'accession',''))=lower(%(q)s) AND %(q)s<>'' AS accession,
          lower(r.title)=lower(%(q)s) AS exact_title,
          position(lower(%(q)s) in lower(r.title))>0 AS literal,
          position(lower(%(q)s) in lower(concat_ws(' ',r.url,r.summary,r.metadata->>'resource',
            r.metadata->>'identifier',r.metadata->'guide'->>'topic')))>0 AS substring,
          r.document @@ query OR r.document @@ simple AS keyword,
          ts_rank_cd(r.document, query) AS rank, (r.metadata ? 'guide') AS guided,
          1-(r.embedding <=> %(vec)s::vector) AS similarity
        FROM kb_record r, plainto_tsquery('english', %(terms)s) query,
          plainto_tsquery('english', %(q)s) simple,
          (SELECT upper(left(%(q)s,1))||lower(substr(%(q)s,2)) AS upper_id) ids
        WHERE (%(kind)s='' OR r.kind=%(kind)s)
          AND (%(allowed)s::text[] IS NULL OR r.id=ANY(%(allowed)s::text[]))
        ), matches AS (
          SELECT *, (exact_id OR accession OR literal OR keyword OR substring) AS direct FROM hits
        )
        SELECT id,kind,title,status,url,summary,outcome,hypothesis,brief,stage, CASE WHEN %(q)s='' THEN 'browse'
          WHEN direct THEN 'text' ELSE 'related' END AS match
        FROM matches WHERE direct OR similarity>0.35
        ORDER BY exact_id DESC,accession DESC,exact_title DESC,direct DESC,
        CASE WHEN direct THEN CASE kind WHEN 'question' THEN 0 WHEN 'hypothesis' THEN 1
              WHEN 'test' THEN 2 WHEN 'asset' THEN 3 WHEN 'claim' THEN 4 WHEN 'investigation' THEN 5
              WHEN 'submission' THEN 8 WHEN 'source' THEN 9 ELSE 6 END END,
        literal DESC,guided DESC,rank DESC,similarity DESC NULLS LAST,title,id
        LIMIT %(limit)s OFFSET %(offset)s""",
        dict(q=q,terms=search_terms(q),kind=kind,allowed=allowed,vec=vec,offset=offset,limit=PAGE_SIZE+1)).fetchall()
    return page(data,offset)


def page(items, offset):
    return dict(items=items[:PAGE_SIZE],offset=offset,next_offset=offset+PAGE_SIZE if len(items)>PAGE_SIZE else None)


def entry(c, key):
    r = c.execute("""SELECT id,kind,title,summary,status,metadata,url,updated::text
                     FROM kb_record WHERE id=%s""", (key,)).fetchone()
    if not r and re.fullmatch('R-[a-f0-9]{24}',key):
        r = c.execute("""SELECT id,kind,title,summary,status,metadata,url,updated::text
                        FROM kb_record WHERE metadata->'aliases' ? %s""",(key,)).fetchone()
    if not r:
        raise LookupError('No such knowledge record')
    return r


def record(c, key, offset=0):
    root = entry(c,key)
    key = root["id"]
    edges = c.execute(f"""SELECT {FIELDS}, e.relation, e.evidence,
          CASE WHEN e.src=%s THEN 'out' ELSE 'in' END AS direction
        FROM kb_edge e JOIN kb_record r ON r.id=CASE WHEN e.src=%s THEN e.dst ELSE e.src END
        WHERE e.src=%s OR e.dst=%s
        ORDER BY CASE WHEN r.kind IN ('test','hypothesis','asset','gap') THEN 0
                      WHEN e.relation IN ('related_claim','related_study','related_dataset','related_paper') THEN 1
                      ELSE 2 END, CASE WHEN relation IN ('contradicts','fails_to_replicate','supersedes') THEN 0
                      WHEN relation IN ('from_submission','describes','depends_on','review','examines','addresses') THEN 1
                      WHEN relation IN ('cites','used') THEN 2 ELSE 3 END,
                 relation,r.id,direction LIMIT %s OFFSET %s""",(key,key,key,key,PAGE_SIZE+1,offset)).fetchall()
    return dict(record=root, links=page(edges, offset))


def context(c, key):
    root = entry(c,key)
    key = root["id"]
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
    return dict(id=key,title=root['title'],status=root['status'],outcome=root['metadata'].get('outcome'),
                guide=root['metadata'].get('guide'),linked=edges,similar_topics=related)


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
        return search(c,args.get('q','').strip(),args.get('kind',''),offset,args.get('semantic') in ('1','true',True),args)
    if route == 'context':
        return context(c,key)
    if route == 'record':
        return record(c,key,offset)
    raise LookupError('Unknown knowledge route')


def send_view(handler, body, partial):
    headers={'Vary':'Accept-Encoding'}
    mime='application/json' if partial else 'text/html'
    data=(json.dumps({'html':body},ensure_ascii=False) if partial else body).encode()
    encodings=handler.headers.get('Accept-Encoding','').lower().split(',')
    if any(re.fullmatch(r'\s*gzip\s*(?:;\s*q\s*=\s*(?:1(?:\.0*)?|0?\.\d*[1-9]\d*)\s*)?',e) for e in encodings):
        data=gzip.compress(data,compresslevel=4)
        headers['Content-Encoding']='gzip'
    return handler.send(200,data,mime+'; charset=utf-8',headers)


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
                if args.get('fragment')=='1':
                    return send_view(handler,body,True)
                return send_view(handler,render('Research Commons',f'<div id="commons">{body}</div>',
                    'Explore the roadmap for preventing disease and reversing aging. Follow questions to their data, tests and results.',
                    commons=True,head='<link rel="stylesheet" href="/challenge/knowledge.css?v=20261212select"><script defer src="/challenge/knowledge.js?v=20261212views"></script>'),False)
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
