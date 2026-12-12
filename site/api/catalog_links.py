"""Resolve explicit identifiers. Never download research files or follow contributed URLs."""
import re
import urllib.parse
import urllib.request
import hashlib
import json
import time


def identifier(url):
    u = urllib.parse.urlsplit(url)
    host = u.hostname or ''
    path = urllib.parse.unquote(u.path)
    if host in ('doi.org','dx.doi.org','www.doi.org') and path.startswith('/10.'):
        return 'doi:'+path[1:].lower()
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
    """Refresh a rotating batch of metadata cards. Preserve last known values on upstream failures."""
    old = {a['id']:a for a in previous}
    for item in items:
        if item['id'] in old:
            item['links'] = old[item['id']].get('links', {})
    pending = sorted(items, key=lambda a:a.get('links',{}).get('checked',0))
    for item in pending[:24]:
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
        time.sleep(0.25)
