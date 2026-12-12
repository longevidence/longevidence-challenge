"""Resolve explicit identifiers. Never download research files or follow contributed URLs."""
import re
import urllib.parse
import urllib.request
import hashlib
import json
import time


def lookup_targets(url):
    """Return canonical targets for a lookup, [] for a search, None for a resource."""
    u = urllib.parse.urlsplit(url)
    host, path = u.hostname, u.path.rstrip('/').lower()
    query = urllib.parse.parse_qs(u.query, keep_blank_values=True)

    def single(field):
        values = query.get(field, [])
        return values[0].strip() if len(values) == 1 else ''

    def pubmed(ids):
        return ['https://pubmed.ncbi.nlm.nih.gov/'+i+'/' for i in dict.fromkeys(ids)]

    if host in ('www.ebi.ac.uk','ebi.ac.uk') and path == '/europepmc/webservices/rest/search':
        # Match the entire expression. IDs in exclusions or keyword searches are not citations.
        expr = single('query').upper()
        if re.fullmatch(r'PMCID:PMC[0-9]+', expr):
            return ['https://pmc.ncbi.nlm.nih.gov/articles/'+expr[6:]+'/']
        expr = re.sub(r'\s+AND\s+SRC:MED$', '', expr)
        if expr.startswith('(') and expr.endswith(')'):
            expr = expr[1:-1].strip()
        terms = re.split(r'\s+OR\s+', expr)
        if all(re.fullmatch(r'EXT_ID:[1-9][0-9]{0,8}', term) for term in terms):
            return pubmed(term[7:] for term in terms)
        return []
    if host == 'eutils.ncbi.nlm.nih.gov' and path in (
            '/entrez/eutils/esummary.fcgi','/entrez/eutils/efetch.fcgi'):
        ids = single('id').split(',')
        if single('db') == 'pubmed' and all(re.fullmatch(r'[1-9][0-9]{0,8}', i) for i in ids):
            return pubmed(ids)
        return []
    if query and (path.endswith(('/search','/search.json','/esearch.fcgi')) or
                  (host in ('clinicaltrials.gov','www.clinicaltrials.gov') and path == '/api/v2/studies') or
                  (host == 'pubmed.ncbi.nlm.nih.gov' and not path and 'term' in query) or
                  (host == 'api.fda.gov' and 'search' in query) or
                  (host == 'dailymed.nlm.nih.gov' and path == '/dailymed/services/v2/spls.json') or
                  (host == 'www.ebi.ac.uk' and re.fullmatch(r'/chembl/api/data/\w+\.json', path)) or
                  (host == 'longevidence.org' and path == '/challenge/api/work/tasks')):
        return []
    return None


def source_title(url):
    """Keep resource identifiers visible without printing request options."""
    u = urllib.parse.urlsplit(url)
    query = urllib.parse.parse_qs(u.query)
    path = urllib.parse.unquote(u.netloc + u.path)
    if not u.query:
        return urllib.parse.unquote(url.split('://', 1)[1])
    if u.hostname == 'www.ncbi.nlm.nih.gov' and u.path == '/geo/query/acc.cgi' and 'acc' in query:
        target = 'samples' if query.get('targ') == ['gsm'] else 'record'
        return 'GEO '+query['acc'][0]+' · '+target
    if u.hostname == 'www.ncbi.nlm.nih.gov' and u.path == '/sra' and 'term' in query:
        return 'SRA '+query['term'][0]
    for field in ('file','acc','accession','study_id','setid','ID','id','term','prefix'):
        value = query.get(field, [''])[0]
        if value and len(value) <= 90:
            return u.hostname+' · '+value
    if len(u.query) <= 24 and '&' not in u.query:
        return urllib.parse.unquote(url.split('://', 1)[1])
    return path


def identifier(url):
    u = urllib.parse.urlsplit(url)
    host = u.hostname or ''
    path = urllib.parse.unquote(u.path)
    if host in ('doi.org','dx.doi.org','www.doi.org') and path.startswith('/10.'):
        return 'doi:'+path[1:].lower()
    if host == 'www.ebi.ac.uk':
        xml = re.fullmatch('/europepmc/webservices/rest/(PMC[0-9]+)/fullTextXML',path)
        if xml:
            return 'pmcid:'+xml[1]
    if host.endswith('.ncbi.nlm.nih.gov'):
        if host.startswith('pubmed.') and re.fullmatch(r'/[0-9]+/?',path):
            return 'pmid:'+path.strip('/')
        article = re.fullmatch(r'/(?:pmc/)?articles/(PMC[0-9]+)/?',path,re.I)
        if article:
            return 'pmcid:'+article[1].upper()
        if path == '/geo/query/acc.cgi':
            query = urllib.parse.parse_qs(u.query)
            if set(query) == {'acc'} and re.fullmatch(r'G(SE|SM|PL)\d+', query['acc'][0], re.I):
                return 'geo:'+query['acc'][0].upper()
        if re.fullmatch(r'/bioproject/PRJ[A-Z]+\d+/?',path):
            return 'bioproject:'+path.split('/')[2]
    if host == 'arxiv.org' and re.fullmatch(r'/(abs|pdf)/\d+\.\d+(v\d+)?',path):
        return 'arxiv:'+path.split('/')[-1]
    return None


def resource_id(url):
    return 'R-' + hashlib.sha256((identifier(url) or url).encode()).hexdigest()[:24]


def enrich(items, previous):
    """Refresh a expired metadata cards. Preserve last known values on upstream failures."""
    old = {a['id']:a for a in previous}
    for item in items:
        if item['id'] in old:
            item['links'] = old[item['id']].get('links', {})
    pending = sorted(items, key=lambda a:a.get('links',{}).get('checked',0))
    for item in pending:
        if item.get('links',{}).get('checked',0) > time.time()-7*86400:
            break
        path = urllib.parse.quote(item['id'], safe='')
        try:
            with urllib.request.urlopen('https://annotate.bio/api/v1/datasets/'+path, timeout=8) as r:
                card = json.loads(r.read(4_000_000))
            if card['id'] != item['id']:
                continue
            access = card.get('access') or {}
            item['links'] = dict(checked=int(time.time()), doi=(card.get('paper') or {}).get('doi'),
                                 assay=card.get('assay_id'), raw=access.get('raw'), processed=access.get('processed'),
                                 benchmarks=[b['id'] for b in card.get('benchmarks') or []])
        except (OSError,ValueError,TypeError,KeyError,AttributeError) as exc:
            print('Metadata refresh failed', path, type(exc).__name__)
        time.sleep(1.05)
