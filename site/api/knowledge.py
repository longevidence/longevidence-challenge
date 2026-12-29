"""Public research index. SQLite owns workflow state. PostgreSQL owns search and graph traversal."""
import catalog_links
import aging_catalog
import knowledge_claims
import hashlib
import json
import os
import re
import sqlite3
import threading
import urllib.parse
import urllib.request
from contextlib import contextmanager
from pathlib import Path

API = '/api/kb'
PAGE = '/science'
MODEL = os.environ.get('LC_KB_MODEL')
DSN = os.environ.get('LC_KB')
_lock = threading.Lock()
_encoder = None


@contextmanager
def connect(write=False):
    import psycopg
    from psycopg.rows import dict_row
    with psycopg.connect(DSN, row_factory=dict_row, connect_timeout=2) as c:
        if write:
            # Take this before any table or row locks. CREATE INDEX takes SHARE,
            # which blocks an embedding batch upgrading from FOR UPDATE to UPDATE.
            c.execute('SELECT pg_advisory_xact_lock(761410)')
        else:
            c.read_only = True
            c.execute("SET LOCAL statement_timeout = '2s'")
        yield c


def embedding(text):
    """Pinned MiniLM encoder. One CPU thread, bounded input, no remote inference calls."""
    import numpy as np
    import onnxruntime as ort
    from tokenizers import Tokenizer
    global _encoder
    with _lock:
        if _encoder is None:
            opts = ort.SessionOptions()
            opts.intra_op_num_threads = 1
            tokenizer = Tokenizer.from_file(str(Path(MODEL) / 'tokenizer.json'))
            tokenizer.enable_truncation(max_length=192)
            session = ort.InferenceSession(str(Path(MODEL) / 'model_quantized.onnx'), opts,
                                           providers=['CPUExecutionProvider'])
            _encoder = tokenizer, session
        tokenizer, session = _encoder
        ids = np.array([tokenizer.encode(text[:2000]).ids], dtype=np.int64)
        states = session.run(None, dict(input_ids=ids, attention_mask=np.ones_like(ids),
                                        token_type_ids=np.zeros_like(ids)))[0]
        return json.dumps(states[0].mean(axis=0).tolist())


SCHEMA = """
CREATE TABLE IF NOT EXISTS kb_record (
    id text PRIMARY KEY, kind text NOT NULL, title text NOT NULL, summary text NOT NULL,
    url text NOT NULL, status text NOT NULL, metadata jsonb NOT NULL,
    updated timestamptz NOT NULL DEFAULT now(), embedding vector(384),
    document tsvector GENERATED ALWAYS AS (
      setweight(to_tsvector('english', title), 'A') ||
      to_tsvector('english', summary) || to_tsvector('simple', url)) STORED
);
CREATE INDEX IF NOT EXISTS kb_search ON kb_record USING gin(document);
CREATE INDEX IF NOT EXISTS kb_kind ON kb_record(kind, id);
CREATE TABLE IF NOT EXISTS kb_edge (
    src text REFERENCES kb_record ON DELETE CASCADE,
    relation text, dst text REFERENCES kb_record ON DELETE CASCADE,
    evidence jsonb NOT NULL, PRIMARY KEY(src, relation, dst)
);
CREATE INDEX IF NOT EXISTS kb_incoming ON kb_edge(dst, src);
CREATE TABLE IF NOT EXISTS kb_catalog (kind text PRIMARY KEY, items jsonb NOT NULL, fetched timestamptz DEFAULT now());
CREATE TABLE IF NOT EXISTS kb_feeds (name text PRIMARY KEY, items jsonb, fetched timestamptz);
CREATE TABLE IF NOT EXISTS kb_refresh (singleton boolean PRIMARY KEY DEFAULT true, checked timestamptz, digest text);
"""


def url_key(raw):
    try:
        u = urllib.parse.urlsplit(raw.strip())
        if u.scheme not in ('http', 'https') or not u.hostname or u.username or u.password:
            return None
        # Preserve query parameters and fragments. They can identify different datasets.
        return u._replace(netloc=u.netloc.lower(), path=u.path or '/').geturl()
    except (ValueError, AttributeError, TypeError):
        return None


def ref(prefix, i):
    return f'{prefix}-{i:06}' if i else None


class Graph:
    def __init__(self):
        self.records, self.edges = {}, {}

    def add(self, key, kind, title, summary, url, status, **meta):
        self.records[key] = (kind, title, summary or '', url, status, meta)

    def link(self, src, relation, dst, evidence=None):
        if src and dst and src != dst:
            values = self.edges.setdefault((src, relation, dst), [])
            if evidence and evidence not in values:
                values.append(evidence)

    def citation(self, src, relation, item):
        if not isinstance(item, dict):
            return
        url = url_key(item.get('url'))
        if not url:
            return
        internal = re.fullmatch(r'https://longevidence[.]org/challenge/([nw])/(\d{1,9})/?',url)
        mission = re.fullmatch(r'https://longevidence[.]org/(?:challenge|science)/missions/([a-z0-9-]{2,60})/?',url)
        if mission:
            self.link(src,relation,'M-'+mission[1],item)
            return 'M-'+mission[1]
        if internal:
            key = ref(internal[1].upper(),int(internal[2]))
            self.link(src,relation,key,item)
            return key
        targets = catalog_links.lookup_targets(url)
        if targets is not None:
            evidence = dict(item, lookup_id=catalog_links.resource_id(url))
            for target in targets:
                self.source(src, relation, target, evidence)
            return
        return self.source(src, relation, url, item)

    def source(self, src, relation, url, item):
        key = catalog_links.resource_id(url)
        identifier = catalog_links.identifier(url)
        # User descriptions and version information belong to the citation, never the canonical source.
        if key not in self.records:
            title = identifier or catalog_links.source_title(url)
            self.add(key, 'source', title[:300], '', url, 'referenced', identifier=identifier)
        self.link(src, relation, key, item)
        return key

    def cited_pmids(self):
        return {r[5]['identifier'][5:] for r in self.records.values()
                if (r[5].get('identifier') or '').startswith('pmid:')}

    def finish(self, titles=()):
        import commons_index
        commons_index.project(self, titles)

    def claims(self, s, r, work, base):
        for i, a in enumerate(knowledge_claims.assertions(s['type'], r), 1):
            claim = ref('C', s['id'])+'-'+str(i)
            statement = a['finding']
            self.add(claim, 'claim', statement[:180], statement, base+'/w/'+str(s['id']), s['status'],
                     task_type=s['type'], program=s['program_id'], submission=work,
                     locator=a.get('locator'), uncertainty=a.get('uncertainty'), number=a.get('number'))
            self.link(claim, 'from_submission', work)
            self.link(claim, 'addresses', ref('N', s['question_id']))
            if a.get('source'):
                src = a['source']
                if src.startswith('10.'):
                    src = 'https://doi.org/'+src
                self.citation(claim, 'cites', dict(url=src,locator=a.get('locator')))
            if a.get('kind'):
                u = url_key(a['url'])
                if u and catalog_links.lookup_targets(u) is not None:
                    self.citation(claim, 'describes', dict(url=u, name=a['name']))
                elif u:
                    key = 'E-'+a['kind']+'-'+catalog_links.resource_id(u)[2:]
                    # A contributor's name, access and version are attributed to this claim.
                    self.add(key, a['kind'], catalog_links.source_title(u)[:240], '', u, 'referenced')
                    self.link(claim,'describes',key,{k:a.get(k) for k in ('name','organization','version','access')})
                    self.citation(key,'located_at',dict(url=u))
                if u:
                    self.link(claim,a.get('stance'),a.get('target'))
                    self.records[claim][5].update(resource=a['name'], organization=a.get('organization'),
                                                 version=a.get('version'), access=a.get('access'))

    def challenge(self, db, base):
        science = base.removesuffix('/challenge') + '/science'
        for p in db.execute('SELECT id,title,goal,problem_id FROM programs'):
            self.add('P-' + p['id'], 'program', p['title'], p['goal'], base+'/p/'+p['problem_id'], 'listed')
        tags = {}
        if db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='goals'").fetchone():
            import goals
            for g in goals.goals(db):
                self.add('G-' + g['id'], 'goal', g['title'], g['aim'], science + '?goal=' + urllib.parse.quote(g['id']), 'listed',
                         why=g['why'], decision=g['decision'], position=g['position'],
                         example=ref('N', g['example_node']) if g['example_node'] else None)
            tags = goals.question_goals(db)
        for n in db.execute("SELECT * FROM nodes ORDER BY id"):
            key, body = ref('N', n['id']), json.loads(n['body_json'])
            summary = next((body.get(k) for k in ('summary','why','claim','description','statement','decisive_result','missing_data','reason','question')
                            if isinstance(body.get(k), str)), '')
            self.add(key, n['kind'], n['title'], summary, science+'/'+key, n['status'],
                     program=n['program_id'], **{k: body[k] for k in ('layer','wedge','oracle_tier','license','decides','how_to_use','tests',
                         'limitations','minimum_design','cheapest_test','falsify_criteria','asset_kind','receipts','guide','reading') if k in body})
            self.link(key, 'in_program', 'P-'+n['program_id'])
            for g in tags.get(n['id'], []):
                self.records[key][5].setdefault('goal_tags', []).append(g)
                self.link(key, 'in_goal', 'G-' + g)
            self.link(key, 'from_submission', ref('W', n['origin_submission']))
            self.link(key, 'revises' if body.get('revises') else 'parent', ref('N', n['parent_node']))
            self.link(key, 'addresses', ref('N', n['question_id']))
            for upstream in body.get('depends_on') or []:
                self.link(key, 'depends_on', ref('N', upstream))
            for s in body.get('sources') or []:
                self.citation(key, 'cites', s)
        # Explicit projection. No leases, account details, private logs, file bodies or drafts.
        rows = db.execute("""SELECT s.id,s.status,s.type,s.program_id,s.result_json,s.sources_json,s.method_json,s.files_json,
                 s.created_at,s.handle,s.model,s.agent,s.bundle_json,t.title,t.node_id,t.question_id,t.target_submission
                 FROM work_submissions s JOIN work_tasks t ON t.id=s.task_id
                 ORDER BY s.id""")
        for s in rows:
            key = ref('W', s['id'])
            r = json.loads(s['result_json'])
            summary = next((r.get(k) for k in ('statement','summary','description','claim','note','decisive_result','observed','reason')
                            if isinstance(r.get(k), str)), '')
            if not summary and isinstance(r.get('reasons'),list):
                summary = ' '.join(x for x in r['reasons'] if isinstance(x,str))
            self.add(key, 'submission', r.get('name') or s['title'], summary, science+'/'+key,
                     s['status'], program=s['program_id'], task_type=s['type'], created=s['created_at'],
                     contributor=s['handle'], model=s['model'], harness=s['agent'],
                     decision=r.get('verdict') or r.get('outcome') or r.get('conclusion'),
                     files=list(json.loads(s['files_json'] or '{}')), bundle=json.loads(s['bundle_json'] or 'null'))
            self.claims(s,r,key,base)
            self.link(key, 'in_program', 'P-'+s['program_id'])
            self.link(key, 'addresses', ref('N', s['question_id']))
            self.link(key, 'examines', ref('N', s['node_id']), dict(decision=r.get('verdict') or r.get('outcome')))
            self.link(key, s['type'], ref('W', s['target_submission']),
                      dict(decision=r.get('verdict') or r.get('outcome') or r.get('conclusion')))
            self.link(key, 'revises', ref('N',r.get('revises')))
            for item in json.loads(s['sources_json']):
                self.citation(key, 'cites', item)
            for item in (json.loads(s['method_json'] or 'null') or {}).get('data', []):
                self.citation(key, 'used', item)
            for field, role in [('datasets','catalogues'), ('required_data','requires')]:
                for item in r.get(field) or []:
                    self.citation(key, role, item)

        self.missions(db, base)
        if db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='submissions'").fetchone():
            for row in db.execute('SELECT id,card_json,status FROM submissions ORDER BY id'):
                card = json.loads(row['card_json'])
                key = ref('L',row['id'])
                self.add(key,'card',card['source']['title'],card['summary'],base+'/c/'+str(row['id']),row['status'])
                self.citation(key,'cites',card['source'])

    def missions(self, db, base):
        """Missions and their recorded links to questions, records and submissions, so Commons records lead back to the
        mission working on them. Only the public mission record: no attempts, checkpoints or decisions waiting."""
        if not db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='missions'").fetchone():
            return
        for m in db.execute("SELECT id,slug,title,objective,priority,status,program_id,revision FROM missions ORDER BY id"):
            key = 'M-' + m['slug']
            self.add(key, 'mission', m['title'], m['objective'], base.removesuffix('/challenge') + '/science/missions/' + m['slug'], m['status'],
                     program=m['program_id'], priority=m['priority'], revision=m['revision'])
            self.link(key, 'in_program', 'P-' + m['program_id'])
        slugs = {r['id']: r['slug'] for r in db.execute('SELECT id,slug FROM missions')}
        for l in db.execute('SELECT mission_id,target_type,target_id,relation,note FROM mission_links ORDER BY mission_id'):
            if l['mission_id'] not in slugs or not l['target_id'].isdigit() and l['target_type'] != 'program':
                continue
            target = {'question': lambda i: ref('N', int(i)), 'node': lambda i: ref('N', int(i)), 'submission': lambda i: ref('W', int(i)),
                      'mission': lambda i: 'M-' + slugs.get(int(i), ''), 'program': lambda i: 'P-' + i}.get(l['target_type'])
            if target:
                self.link('M-' + slugs[l['mission_id']], 'mission_' + l['relation'], target(l['target_id']),
                          dict(note=l['note']) if l['note'] else None)

    def annotate(self, catalog):
        assays = {a['name']: 'A-assay-'+a['id'] for a in catalog.get('assay', [])}
        for kind, items in catalog.items():
            for a in items:
                key = 'A-'+kind+'-'+a['id']
                info = [a.get(k) for k in ('assay','perturbation','context','organizer','format','year')]
                info.extend(a.get('tasks') or a.get('readout') or [])
                links = a.get('links', {})
                self.add(key, kind, a['name'], ' · '.join(str(x) for x in info if x), a['url'],
                         'catalogued', catalog='annotate.bio', fields={k:a[k] for k in
                         ('organisms','cells','year','targets','status','assay','screens') if k in a})
                self.link(key, 'uses_assay', 'A-assay-'+links['assay'] if links.get('assay') else assays.get(a.get('assay')))
                for benchmark in links.get('benchmarks', []):
                    self.link('A-benchmark-'+benchmark,'benchmarks',key)
                if links.get('doi'):
                    self.citation(key, 'described_by', dict(url='https://doi.org/'+links['doi']))
                for field in ('raw','processed'):
                    if isinstance(links.get(field),str):
                        self.citation(key, field+'_location',dict(url=links[field]))
                rid = catalog_links.resource_id(a['url'])
                if rid in self.records:
                    self.link(rid, 'listed_as', key)


def get_catalog(previous):
    result = {}
    for kind in ('dataset','benchmark','assay'):
        with urllib.request.urlopen('https://annotate.bio/api/v1/'+kind+'s', timeout=20) as response:
            items = json.loads(response.read(8_000_000))
        if not isinstance(items, list) or not items or not all(
                isinstance(x.get('id'), str) and x.get('name') and
                (url_key(x.get('url')) or '').startswith('https://annotate.bio/') for x in items):
            raise ValueError('Invalid annotate.bio response')
        if kind == 'dataset':
            catalog_links.enrich(items, previous)
        result[kind] = items
    return result


def sync(c, graph):
    """Atomically reconcile an authoritative snapshot, preserving unchanged records and vectors."""
    from psycopg.types.json import Jsonb
    rows = sorted(graph.records.items())
    edges = [(key, values) for key, values in sorted(graph.edges.items())
             if key[0] in graph.records and key[2] in graph.records]
    digest = hashlib.sha256(json.dumps([rows, edges], sort_keys=True).encode()).hexdigest()
    old = c.execute('SELECT digest FROM kb_refresh WHERE singleton').fetchone()
    if old and old['digest'] == digest:
        c.execute('UPDATE kb_refresh SET checked=now()')
        return False
    c.execute('CREATE TEMP TABLE incoming (LIKE kb_record INCLUDING DEFAULTS) ON COMMIT DROP')
    with c.cursor().copy('COPY incoming(id,kind,title,summary,url,status,metadata) FROM STDIN') as cp:
        for key, row in rows:
            cp.write_row((key, *row[:-1], Jsonb(row[-1])))
    c.execute("""INSERT INTO kb_record AS r(id,kind,title,summary,url,status,metadata)
        SELECT id,kind,title,summary,url,status,metadata FROM incoming
        ON CONFLICT(id) DO UPDATE SET kind=excluded.kind,title=excluded.title,summary=excluded.summary,
        url=excluded.url,status=excluded.status,metadata=excluded.metadata,updated=now(),
        embedding=CASE WHEN (r.title,r.summary)=(excluded.title,excluded.summary) THEN r.embedding END
        WHERE (r.kind,r.title,r.summary,r.url,r.status,r.metadata) IS DISTINCT FROM
        (excluded.kind,excluded.title,excluded.summary,excluded.url,excluded.status,excluded.metadata)""")
    c.execute('DELETE FROM kb_record r WHERE NOT EXISTS (SELECT FROM incoming i WHERE i.id=r.id)')
    c.execute('CREATE TEMP TABLE links (LIKE kb_edge) ON COMMIT DROP')
    with c.cursor().copy('COPY links FROM STDIN') as cp:
        for key, values in edges:
            cp.write_row((*key, Jsonb(values)))
    c.execute("""DELETE FROM kb_edge e WHERE NOT EXISTS
        (SELECT FROM links l WHERE (l.src,l.relation,l.dst)=(e.src,e.relation,e.dst))""")
    c.execute("""INSERT INTO kb_edge AS e SELECT * FROM links ON CONFLICT(src,relation,dst)
        DO UPDATE SET evidence=excluded.evidence WHERE e.evidence IS DISTINCT FROM excluded.evidence""")
    c.execute("""INSERT INTO kb_refresh VALUES(true,now(),%s)
                 ON CONFLICT(singleton) DO UPDATE SET checked=now(),digest=excluded.digest""", (digest,))
    return True


def challenge_graph():
    graph = Graph()
    path = Path(os.environ['LC_DB']).resolve().as_uri()+'?mode=ro'
    db = sqlite3.connect(path, uri=True)
    try:
        db.row_factory = sqlite3.Row
        db.execute('BEGIN')
        graph.challenge(db, os.environ.get('LC_BASE','https://longevidence.org')+'/challenge')
    finally:
        db.close()
    return graph


def refresh():
    import sys
    from psycopg.types.json import Jsonb
    catalog = {}
    failed = []
    if '--feeds' in sys.argv or '--papers' in sys.argv:
        sources = challenge_graph()
        with connect(write=True) as c:
            c.execute(SCHEMA)
            sources.annotate({x['kind']:x['items'] for x in c.execute('SELECT * FROM kb_catalog ORDER BY kind')})
        identifiers = {r[5]['identifier'] for r in sources.records.values() if r[5].get('identifier')}
        failed = aging_catalog.update(connect, sources.cited_pmids(), papers_only='--feeds' not in sys.argv,
                                      identifiers=identifiers)
        with connect() as c:
            cache = {r['name']:r['items'] for r in c.execute("SELECT name,items FROM kb_feeds")}
        aging_catalog.attach(sources,cache,{})
        resolved = {k for paper in cache.get('PubMed',[]) for k in aging_catalog.identifiers_for(paper)}
        identifiers.update(r[5]['identifier'] for r in sources.records.values() if r[5].get('identifier'))
        titles = aging_catalog.doi_titles(cache.get('DOI metadata',[]), identifiers - resolved)
        if titles:
            with connect(write=True) as c:
                c.execute("""INSERT INTO kb_feeds VALUES('DOI metadata',%s,now()) ON CONFLICT(name)
                           DO UPDATE SET items=excluded.items,fetched=now()""",(Jsonb(titles),))
    if '--catalog' in sys.argv:
        with connect(write=True) as c:
            c.execute(SCHEMA)
            prior = c.execute("SELECT items FROM kb_catalog WHERE kind='dataset'").fetchone()
        catalog = get_catalog(prior['items'] if prior else [])
    with connect(write=True) as c:
        c.execute(SCHEMA)
        if catalog:
            for kind, items in catalog.items():
                c.execute("""INSERT INTO kb_catalog(kind,items) VALUES(%s,%s) ON CONFLICT(kind)
                    DO UPDATE SET items=excluded.items,fetched=now()""", (kind, Jsonb(items)))
        graph = challenge_graph()
        graph.annotate({x['kind']:x['items'] for x in c.execute('SELECT * FROM kb_catalog ORDER BY kind')})
        feeds = c.execute("SELECT name,items,fetched::text FROM kb_feeds ORDER BY name").fetchall()
        aging_catalog.attach(graph,{r['name']:r['items'] for r in feeds},{r['name']:r['fetched'] for r in feeds})
        graph.finish(next((r['items'] for r in feeds if r['name']=='DOI metadata'),[]))
        print('records', len(graph.records), 'changed', sync(c, graph))
    if MODEL:
        while True:
            with connect(write=True) as c:
                batch = c.execute("""SELECT id,title,summary FROM kb_record WHERE embedding IS NULL
                                     LIMIT 64 FOR UPDATE SKIP LOCKED""").fetchall()
                if not batch:
                    break
                for item in batch:
                    vec = embedding(item['title']+' '+item['summary'])
                    c.execute('UPDATE kb_record SET embedding=%s::vector WHERE id=%s', (vec,item['id']))
    if failed:
        sys.exit('Failed feeds: '+', '.join(failed))


if __name__ == '__main__':
    refresh()
