"""Public biomedical catalogue metadata only. No subject records or scientific files."""
import json
import re
import time
import urllib.parse
import urllib.request

from catalog_links import resource_id

EUTILS = 'https://eutils.ncbi.nlm.nih.gov/entrez/eutils/'
TRIALS = 'https://clinicaltrials.gov/api/v2/studies'
CELL = 'https://api.cellxgene.cziscience.com/curation/v1/collections'
BIO = 'https://raw.githubusercontent.com/bio-learn/biolearn/master/biolearn/data/library.yaml'
GEO = 'https://www.ncbi.nlm.nih.gov/geo/query/acc.cgi?acc='
TERMS = ('aging','ageing','longevity','senescence','senolytic','rejuvenation','lifespan',
         'senescent','progeria','frailty','sarcopenia','healthspan','geroscience','senolytics',
         'immunosenescence','inflammaging','accelerated ageing','Werner syndrome')
TOPIC = re.compile(r'\b('+'|'.join(TERMS)+r'|age.related|life.span|health.span)\b',re.I)
CONDITIONS = ('healthy aging','healthy ageing','biological aging','cellular senescence',
              'longevity','frailty','sarcopenia','progeria','aging','ageing','Werner syndrome')
EXCLUDE = re.compile(r'\b(retreats?|health spas?|wine aging|dental material aging)\b',re.I)


def fetch(url, **params):
    if params:
        url += '?' + urllib.parse.urlencode(params)
    request = urllib.request.Request(url,headers={'User-Agent':'Longevidence/1.0 (https://longevidence.org/knowledge)'})
    for attempt in range(3):
        try:
            with urllib.request.urlopen(request,timeout=60) as f:
                data = f.read(48_000_000)
            if url == BIO:
                import yaml
                return yaml.safe_load(data)
            return json.loads(data)
        except (OSError,ValueError):
            if attempt == 2:
                raise
            time.sleep(3 * (attempt+1))


def geo(previous):
    query = '('+' OR '.join(f'"{term}"[Title]' for term in TERMS)+') AND gse[ETYP] AND (animals[Organism] OR fungi[Organism])'
    ids = []
    while True:
        time.sleep(.45)
        page = fetch(EUTILS+'esearch.fcgi',db='gds',retmode='json',term=query,
                     retmax=5000,retstart=len(ids),tool='longevidence')['esearchresult']
        ids.extend(page['idlist'])
        if len(ids) >= int(page['count']):
            break
        if not page['idlist']:
            raise ValueError('Interrupted GEO search')
    if len(set(ids)) != int(page['count']):
        raise ValueError('Inconsistent GEO search')
    now = int(time.time())
    cache = {r['uid']:r for r in previous if r['checked'] > now-30*86400}
    missing = [i for i in ids if i not in cache]
    for start in range(0,len(missing),70):
        time.sleep(.45)
        batch = missing[start:start+70]
        result = fetch(EUTILS+'esummary.fcgi',db='gds',retmode='json',id=','.join(batch),tool='longevidence')['result']
        for uid in batch:
            r = result[uid]
            if not re.fullmatch('GSE[0-9]+',r['accession']):
                raise ValueError('Unexpected GEO identifier')
            cache[uid] = dict(uid=uid,id=r['accession'],title=r['title'],organism=r['taxon'],
                              assay=r['gdstype'],samples=r['n_samples'],date=r['pdat'],
                              pmids=r.get('pubmedids') or [],checked=now)
    return [cache[i] for i in ids if not EXCLUDE.search(cache[i]['title'])]


def clinical(_):
    args = {'query.cond':'AREA[Condition]('+' OR '.join('"'+x+'"' for x in CONDITIONS)+')',
            'pageSize':500,'countTotal':'true','format':'json',
            'fields':'NCTId,BriefTitle,LeadSponsorName,Condition,OverallStatus,StudyType,StartDate,Phase,ReferencePMID,ReferenceType,InterventionType,LastUpdatePostDate'}
    rows = {}
    while True:
        page = fetch(TRIALS,**args)
        if 'pageToken' not in args:
            total = page['totalCount']
        for study in page['studies']:
            p = study['protocolSection']
            i, s = p['identificationModule'],p['statusModule']
            d = p.get('designModule',{})
            sponsor = p['sponsorCollaboratorsModule']['leadSponsor']['name']
            refs = p.get('referencesModule',{}).get('references',[])
            rows[i['nctId']] = dict(id=i['nctId'],title=i['briefTitle'],sponsor=sponsor,
                    date=s.get('startDateStruct',{}).get('date'),status=s['overallStatus'].lower(),
                    study=d.get('studyType','').title(),phases=d.get('phases',[]),
                    conditions=p['conditionsModule']['conditions'],
                    updated=s.get('lastUpdatePostDateStruct',{}).get('date'),
                    classes=sorted({x['type'] for x in p.get('armsInterventionsModule',{}).get('interventions',[])}),
                    pmids=[r['pmid'] for r in refs if r.get('type')=='RESULT' and r.get('pmid')])
        if not page.get('nextPageToken'):
            break
        args['pageToken'] = page['nextPageToken']
        time.sleep(.5)
    if len(rows) != total:
        raise ValueError('Incomplete ClinicalTrials.gov feed')
    return [r for r in rows.values() if TOPIC.search(' '.join(r['conditions']))
            and r['status'] != 'withdrawn' and not EXCLUDE.search(r['title']) and re.fullmatch('NCT[0-9]+',r['id'])]


def cell(_):
    rows = []
    for c in fetch(CELL):
        if not TOPIC.search(c['name']):
            continue
        if not re.fullmatch('[a-f0-9-]{36}',c['collection_id']):
            raise ValueError('Invalid collection ID')
        time.sleep(.5)
        for d in fetch(CELL+'/'+c['collection_id'])['datasets']:
            def labels(field):
                return ', '.join(sorted({x['label'] for x in d.get(field) or []}))
            rows.append(dict(id=d['dataset_id'],title=d['title'],updated=d.get('revised_at'),collection=c['collection_id'],
                        name=c['name'],doi=c.get('doi'),assay=labels('assay'),
                        organism=labels('organism'),tissue=labels('tissue'),cells=d.get('cell_count')))
    return rows


def biolearn(_):
    return [{k:r.get(k) for k in ('id','title','samples','organism')} for r in fetch(BIO)['items']]


FEEDS = {'GEO':geo,'ClinicalTrials.gov':clinical,'CELLxGENE':cell,'Biolearn':biolearn}


def update(connect, cited=(), papers_only=False, identifiers=()):
    """Replace each feed independently, only after all pages validate."""
    from psycopg.types.json import Jsonb
    errors = []
    sources = {} if papers_only else FEEDS
    for name, load in {**sources,'PubMed':papers}.items():
        try:
            with connect(write=True) as c:
                c.execute('CREATE TABLE IF NOT EXISTS kb_feeds (name text PRIMARY KEY, items jsonb, fetched timestamptz)')
                prev = c.execute('SELECT items FROM kb_feeds WHERE name=%s',(name,)).fetchone()
                if name=='PubMed':
                    feeds = {r['name']:r['items'] for r in c.execute("SELECT name,items FROM kb_feeds WHERE name IN ('GEO','ClinicalTrials.gov')")}
            prior = prev['items'] if prev else []
            rows = load(prior, feeds, cited, identifiers) if name=='PubMed' else load(prior)
            if len(rows) > 25000 or (prior and len(rows) < .75*len(prior)):
                raise ValueError('Feed size outside refresh limits, inspect upstream changes')
            if not rows or any(not r['id'] or not r['title'] for r in rows):
                raise ValueError('Empty or invalid metadata')
            with connect(write=True) as c:
                c.execute("""INSERT INTO kb_feeds VALUES(%s,%s,now()) ON CONFLICT(name)
                           DO UPDATE SET items=excluded.items,fetched=now()""",(name,Jsonb(rows)))
            print(name,len(rows),flush=True)
        except Exception as exc:
            print(name,'retained last snapshot',type(exc).__name__,str(exc)[:150],flush=True)
            errors.append(name)
    return errors


def medical(r):
    # A registry condition alone can select wellness programs or social interventions.
    classes = set(r['classes'])
    return bool(classes & {'DRUG','BIOLOGICAL','DEVICE','PROCEDURE','DIAGNOSTIC_TEST','COMBINATION_PRODUCT'}
        or re.search(r'\b(biomarkers?|methylation|proteomics?|metabolomics?|genetics?|epigenetic|biological age|'
                     r'inflammaging|senescence|senolytics?|geroscience|transcriptomics?|genomic|progeria)\b',
                     r['title'],re.I))


def identifiers_for(row):
    return {f"{key}:{row[key]}".lower() for key in ('doi','pmcid') if row.get(key)}


def lookup(ids):
    # Only request public identifiers from NCBI. A search hit must subsequently
    # match the article metadata exactly before it can enter the graph.
    terms = []
    for value in sorted(ids):
        if re.fullmatch(r'doi:10[.][0-9]{4,9}/[-._()/:a-z0-9]+',value):
            terms.append('"'+value[4:]+'"[doi]')
        elif re.fullmatch('pmcid:pmc[0-9]+',value):
            terms.append(value[6:].upper()+'[pmc]')
    for i in range(0,len(terms),15):
        time.sleep(.45)
        result = fetch(EUTILS+'esearch.fcgi', db='pubmed',term=' OR '.join(terms[i:i+15]),
                       retmode='json',retmax=60,tool='longevidence')['esearchresult']
        yield from result['idlist']


def papers(previous, feeds, cited=(), identifiers=()):
    wanted = {str(p) for name in ('GEO','ClinicalTrials.gov') for r in feeds.get(name,[])
              if name=='GEO' or medical(r) for p in r['pmids'] if str(p).isdigit()}
    wanted.update(i for i in cited if re.fullmatch(r'[1-9][0-9]{0,8}', i))
    now = int(time.time())
    cache = {r['id']:r for r in previous if r['checked'] > now-90*86400}
    ids = {x.lower() for x in identifiers}
    known = {value for row in cache.values() for value in identifiers_for(row)}
    candidates = set(lookup(ids - known))
    missing = sorted((wanted | candidates) - cache.keys())
    # Previously cached titles may predate collection of PMC identifiers.
    missing.extend(sorted(i for i in candidates & cache.keys() if 'pmcid' not in cache[i]))
    for start in range(0,len(missing),100):
        time.sleep(.45)
        data = fetch(EUTILS+'esummary.fcgi',db='pubmed',retmode='json',
                     id=','.join(missing[start:start+100]),tool='longevidence')['result']
        for uid in data['uids']:
            r = data[uid]
            if r.get('title'):
                cache[uid] = dict(id=uid,title=r['title'],journal=r.get('source'),date=r.get('pubdate'),
                      doi=next((x['value'] for x in r.get('articleids',[]) if x['idtype']=='doi'),None),
                      pmcid=next((x['value'] for x in r.get('articleids',[]) if x['idtype']=='pmc'),None),
                      checked=now)
    wanted.update(i for i,row in cache.items() if identifiers_for(row) & ids)
    return [cache[i] for i in sorted(wanted) if i in cache]


HAGR = {'GenAge':('genes','Genes associated with aging'), 'AnAge':('species','Animal longevity records'),
        'GenDR':('diet','Genetics of dietary restriction'), 'DrugAge':('drugs','Compounds studied in lifespan research'),
        'CellAge':('cells','Genes associated with cellular senescence'),
        'LongevityMap':('longevity','Human genetic variants associated with longevity')}


def attach(graph, feeds, dates):
    """Only explicit accessions, provider memberships and reported publications form edges."""
    def put(key, kind, feed, r, url, summary, status='catalogued'):
        fields = {k:v for k,v in r.items() if k not in ('id','title','uid','checked','pmids') and v}
        graph.add(key,kind,r['title'],summary,url,status,catalog=feed,accession=r['id'],
                  retrieved=dates.get(feed),selection='aging-v1',fields=fields)

    def publication(key, feed, r, url, relation):
        for pmid in r.get('pmids',[]):
            if str(pmid).isdigit():
                graph.citation(key,relation,dict(url='https://pubmed.ncbi.nlm.nih.gov/'+str(pmid)+'/',
                        source=url,locator=feed+' '+r['id'],read='metadata'))

    def existing(key,url):
        rid = resource_id(url)
        if rid in graph.records:
            graph.link(rid,'listed_as',key,dict(url=url))

    root = 'https://genomics.senescence.info/'
    graph.add('DB-HAGR','collection','Human Ageing Genomic Resources','Aging and longevity databases',root,'catalogued')
    for name,(path,title) in HAGR.items():
        key = 'DB-'+name
        url = root+path+'/'
        put(key,'collection','HAGR',dict(id=name,title=name),url,title)
        graph.link(key,'part_of','DB-HAGR',dict(url=root+'help.html'))
        existing(key,url)
    bio = {r['id'] for r in feeds.get('Biolearn',[])}
    for r in feeds.get('GEO',[]):
        acc = r['id']
        key, url = 'D-'+acc, GEO+acc
        linked = acc in bio or r['pmids'] or resource_id(url) in graph.records
        summary = ' · '.join(str(x) for x in (acc,r['organism'],r['assay'],str(r['samples'])+' samples',r['date']) if x)
        put(key,'dataset','GEO',r,url,summary,'catalogued' if linked else 'index_only')
        existing(key,url)
        publication(key,'GEO',r,url,'described_by')
    graph.add('DB-Biolearn','collection','Biolearn','Curated datasets for aging biomarker research',
              'https://github.com/bio-learn/biolearn/blob/master/biolearn/data/library.yaml','catalogued')
    for r in feeds.get('Biolearn',[]):
        acc = r['id']
        key = 'B-'+acc
        url = GEO+acc if re.fullmatch('GSE[0-9]+',acc) else 'https://github.com/bio-learn/biolearn/blob/master/biolearn/data/library.yaml'
        put(key,'dataset','Biolearn',r,url,' · '.join(str(x) for x in ('Biolearn',acc,r.get('organism')) if x))
        graph.link(key,'part_of','DB-Biolearn',dict(url=BIO,locator=acc))
        if 'D-'+acc in graph.records:
            graph.link(key,'same_accession','D-'+acc,dict(url=url))
        existing(key,url)
    for r in feeds.get('CELLxGENE',[]):
        col, key = 'X-'+r['collection'], 'D-'+r['id']
        url = 'https://cellxgene.cziscience.com/collections/'+r['collection']
        if col not in graph.records:
            put(col,'collection','CELLxGENE',dict(id=r['collection'],title=r['name']),url,'CZ CELLxGENE Discover')
            if r.get('doi'):
                graph.citation(col,'described_by',dict(url='https://doi.org/'+r['doi'],source=url))
            existing(col,url)
        summary = ' · '.join(x for x in (r['organism'],r['tissue'],r['assay'],r['name']) if x)
        put(key,'dataset','CELLxGENE',r,url+'#'+r['id'],summary)
        graph.link(key,'part_of',col,dict(url=url,locator=r['id']))
    for r in feeds.get('ClinicalTrials.gov',[]):
        if not medical(r):
            continue
        key = 'T-'+r['id']
        url = 'https://clinicaltrials.gov/study/'+r['id']
        summary = ' · '.join(x for x in (r['id'],r['sponsor'],r['study'],', '.join(r['classes']).replace('_',' ').title(),
                                      ', '.join(r['conditions']),r.get('date')) if x)
        put(key,'study','ClinicalTrials.gov',r,url,summary,r['status'])
        publication(key,'ClinicalTrials.gov',r,url,'reports_results_in')
        existing(key,url)
    for r in feeds.get('PubMed',[]):
        url = 'https://pubmed.ncbi.nlm.nih.gov/'+r['id']+'/'
        key = resource_id(url)
        aliases = []
        if r.get('doi'):
            aliases.append('https://doi.org/'+r['doi'])
        if r.get('pmcid'):
            aliases.append('https://pmc.ncbi.nlm.nih.gov/articles/'+r['pmcid']+'/')
        if key not in graph.records and not any(resource_id(a) in graph.records for a in aliases):
            continue
        put(key,'paper','PubMed',r,url,' · '.join(x for x in ('PMID '+r['id'],r['journal'],r['date'],r['doi']) if x),'referenced')
        graph.records[key][5]['identifier'] = 'pmid:'+r['id']
        for alias in aliases:
            existing(key,alias)


def doi_titles(previous, identifiers):
    """Look up titles of registered resources outside PubMed, including archived datasets."""
    wanted = {k[4:].lower() for k in identifiers if re.fullmatch(r'doi:10[.][0-9]{4,9}/[-._()/:a-zA-Z0-9]+',k)}
    rows = {r['id']:r for r in previous if r['id'] in wanted}
    for provider in ('DataCite','Crossref'):
        remaining = sorted(wanted-rows.keys())
        for start in range(0,len(remaining),12):
            batch=remaining[start:start+12]
            try:
                if provider=='DataCite':
                    data=fetch('https://api.datacite.org/dois',query='doi:('+' OR '.join('"'+x+'"' for x in batch)+')',
                               **{'page[size]':len(batch)})
                    items=((r['id'],r['attributes']['titles'][0]['title'],r['attributes'].get('publisher'))
                           for r in data['data'])
                else:
                    data=fetch('https://api.crossref.org/works',filter=','.join('doi:'+x for x in batch),
                               select='DOI,title,publisher',rows=len(batch))
                    items=((r['DOI'],r['title'][0],r.get('publisher')) for r in data['message']['items'] if r.get('title'))
                for doi,title,publisher in items:
                    if doi.lower() in batch and isinstance(title,str) and title.strip():
                        rows[doi.lower()]=dict(id=doi.lower(),title=title.strip(),publisher=publisher or provider,
                                               provider=provider)
            except (OSError,ValueError,TypeError,KeyError,IndexError) as error:
                print(provider,'metadata unavailable',type(error).__name__,flush=True)
                break
    return [rows[k] for k in sorted(rows)]
