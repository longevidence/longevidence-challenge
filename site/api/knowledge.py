"""Public research index. SQLite owns workflow state. PostgreSQL owns search and graph traversal."""
import hashlib
import json
import os
import sqlite3
import threading
import urllib.parse
import urllib.request
from pathlib import Path

API = '/challenge/api/kb'
PAGE = '/challenge/knowledge'
MODEL = os.environ.get('LC_KB_MODEL')
DSN = os.environ.get('LC_KB')
_lock = threading.Lock()
_encoder = None


def connect(write=False):
    import psycopg
    from psycopg.rows import dict_row
    c = psycopg.connect(DSN, row_factory=dict_row, connect_timeout=2)
    if not write:
        c.read_only = True
        c.execute("SET LOCAL statement_timeout = '2s'")
    return c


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
CREATE TABLE IF NOT EXISTS kb_refresh (singleton boolean PRIMARY KEY DEFAULT true, checked timestamptz, digest text);
"""


def url_key(raw):
    try:
        u = urllib.parse.urlsplit(raw.strip())
        if u.scheme not in ('http', 'https') or not u.hostname or u.username or u.password:
            return None
        # Preserve query parameters and fragments. They can identify different datasets.
        return u._replace(netloc=u.netloc.lower(), path=u.path or '/').geturl()
    except (ValueError, AttributeError):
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
        key = 'R-' + hashlib.sha256(url.encode()).hexdigest()[:24]
        kind = 'source' if relation == 'cites' else 'dataset'
        previous = self.records.get(key)
        if not previous or (previous[0] == 'source' and kind == 'dataset'):
            title = item.get('name') or urllib.parse.unquote(url.split('://', 1)[1])
            note = item.get('what') or item.get('note') or (previous and previous[2])
            self.add(key, kind, title[:300], note, url, 'referenced')
        self.link(src, relation, key, item)

    def challenge(self, db, base):
        for p in db.execute('SELECT id,title,goal FROM programs'):
            self.add('P-' + p['id'], 'program', p['title'], p['goal'], base+'/p/'+p['id'], 'listed')
        for n in db.execute("SELECT * FROM nodes WHERE status <> 'withdrawn' ORDER BY id"):
            key, body = ref('N', n['id']), json.loads(n['body_json'])
            summary = next((body.get(k) for k in ('summary','why','claim','description','statement','decisive_result')
                            if isinstance(body.get(k), str)), '')
            self.add(key, n['kind'], n['title'], summary, base+'/n/'+str(n['id']), n['status'],
                     program=n['program_id'], **{k: body[k] for k in ('layer','wedge','oracle_tier','license') if k in body})
            self.link(key, 'in_program', 'P-'+n['program_id'])
            self.link(key, 'from_submission', ref('W', n['origin_submission']))
            self.link(key, 'parent', ref('N', n['parent_node']))
            self.link(key, 'addresses', ref('N', n['question_id']))
            for upstream in body.get('depends_on') or []:
                self.link(key, 'depends_on', ref('N', upstream))
            for s in body.get('sources') or []:
                self.citation(key, 'cites', s)
        # Explicit projection. No leases, account details, private logs, file bodies or drafts.
        rows = db.execute("""SELECT s.id,s.status,s.type,s.program_id,s.result_json,s.sources_json,s.method_json,
                 s.created_at,s.files_json,s.bundle_json,t.title,t.node_id,t.question_id,t.target_submission
                 FROM work_submissions s JOIN work_tasks t ON t.id=s.task_id
                 WHERE s.status NOT IN ('rejected','withdrawn') ORDER BY s.id""")
        for s in rows:
            key = ref('W', s['id'])
            r = json.loads(s['result_json'])
            summary = next((r.get(k) for k in ('statement','summary','description','claim','note','decisive_result','observed','reason')
                            if isinstance(r.get(k), str)), '')
            self.add(key, 'submission', r.get('name') or s['title'], summary, base+'/w/'+str(s['id']),
                     s['status'], program=s['program_id'], task_type=s['type'], created=s['created_at'],
                     files=list(json.loads(s['files_json'])), bundle=json.loads(s['bundle_json'] or 'null'))
            self.link(key, 'in_program', 'P-'+s['program_id'])
            self.link(key, 'addresses', ref('N', s['question_id']))
            self.link(key, 'examines', ref('N', s['node_id']))
            self.link(key, s['type'], ref('W', s['target_submission']))
            for item in json.loads(s['sources_json']):
                self.citation(key, 'cites', item)
            for item in (json.loads(s['method_json'] or 'null') or {}).get('data', []):
                self.citation(key, 'used', item)
            for field, role in [('datasets','catalogues'), ('required_data','requires')]:
                for item in r.get(field) or []:
                    self.citation(key, role, item)

    def annotate(self, catalog):
        assays = {a['name']: 'A-assay-'+a['id'] for a in catalog.get('assay', [])}
        for kind, items in catalog.items():
            for a in items:
                key = 'A-'+kind+'-'+a['id']
                info = [a.get(k) for k in ('assay','perturbation','context','organizer','format','year')]
                info.extend(a.get('tasks') or a.get('readout') or [])
                self.add(key, kind, a['name'], ' · '.join(str(x) for x in info if x), a['url'],
                         'catalogued', catalog='annotate.bio', **{k:v for k,v in a.items() if k not in ('id','name','url','status')})
                self.link(key, 'uses_assay', assays.get(a.get('assay')))
                rid = 'R-'+hashlib.sha256(a['url'].encode()).hexdigest()[:24]
                if rid in self.records:
                    self.link(rid, 'listed_as', key)


def get_catalog():
    result = {}
    for kind in ('dataset','benchmark','assay'):
        with urllib.request.urlopen('https://annotate.bio/api/v1/'+kind+'s', timeout=20) as response:
            items = json.loads(response.read(8_000_000))
        if not isinstance(items, list) or not items or not all(
                isinstance(x.get('id'), str) and x.get('name') and
                (url_key(x.get('url')) or '').startswith('https://annotate.bio/') for x in items):
            raise ValueError('Invalid annotate.bio response')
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


def refresh():
    import sys
    from psycopg.types.json import Jsonb
    with connect(write=True) as c:
        c.execute('SELECT pg_advisory_xact_lock(761410)')
        c.execute(SCHEMA)
        if '--catalog' in sys.argv:
            for kind, items in get_catalog().items():
                c.execute("""INSERT INTO kb_catalog(kind,items) VALUES(%s,%s) ON CONFLICT(kind)
                    DO UPDATE SET items=excluded.items,fetched=now()""", (kind, Jsonb(items)))
        graph = Graph()
        path = Path(os.environ['LC_DB']).resolve().as_uri()+'?mode=ro'
        db = sqlite3.connect(path, uri=True)
        try:
            db.row_factory = sqlite3.Row
            db.execute('BEGIN')
            graph.challenge(db, os.environ.get('LC_BASE','https://longevidence.org')+'/challenge')
        finally:
            db.close()
        graph.annotate({x['kind']:x['items'] for x in c.execute('SELECT * FROM kb_catalog ORDER BY kind')})
        print('records', len(graph.records), 'changed', sync(c, graph))
    if MODEL:
        with connect(write=True) as c:
            while True:
                batch = c.execute("""SELECT id,title,summary FROM kb_record WHERE embedding IS NULL
                                     LIMIT 64 FOR UPDATE SKIP LOCKED""").fetchall()
                if not batch:
                    break
                for item in batch:
                    vec = embedding(item['title']+' '+item['summary'])
                    c.execute('UPDATE kb_record SET embedding=%s::vector WHERE id=%s', (vec,item['id']))
                c.commit()


if __name__ == '__main__':
    refresh()
