"""Public reading paths. Curated links record scope, never an inferred scientific verdict."""
from collections import defaultdict
import hashlib
import html
import re
from urllib.parse import urlsplit, parse_qs, unquote

GUIDE_LABELS = {'available':'Resource available','agent_accepted':'Trial findings',
                'falsified':'Prediction falsified','changes_requested':'Revision requested',
                'preregistered':'Test planned','inconclusive':'Inconclusive'}


def pathways(g):
    """Question notes stored on the record: a short account of the latest result, tied to an anchor record and the
    status it had when written (dropped once that status changes), and hand-picked reading with a reason for each."""
    records = g.records
    for key,(kind,_,_,_,_,meta) in list(records.items()):
        guide = meta.pop('guide',None) if kind=='question' else None
        if guide:
            anchor = guide.get('anchor')
            if anchor in records and records[anchor][4]==guide.get('expected') and guide['expected'] in GUIDE_LABELS:
                steps = [(label,target) for label,target in guide.get('steps',[]) if target in records]
                meta['guide'] = dict(topic=guide.get('topic',''),result=guide.get('result',''),next_step=guide.get('next_step',''),
                                     steps=steps,label=GUIDE_LABELS[guide['expected']],anchor=anchor)
                if records[anchor][0]=='hypothesis':
                    records[anchor][5]['guide'] = meta['guide']
                for name,target in steps:
                    if records[target][0]=='claim':
                        g.link(key,'related_claim',target,dict(note=name))
        for item in (meta.pop('reading',None) or []) if kind=='question' else []:
            target = item.get('record')
            if target in records:
                g.link(key,'related_'+records[target][0],target,dict(note=item.get('note','')))


def decisions(g):
    records = g.records
    origins, examines, reviews = {}, {}, {}
    for a,r,b in g.edges:
        if a not in records or b not in records:
            continue
        if r=='from_submission':
            origins[a]=b
        if r=='examines' and records[b][0]=='hypothesis':
            examines[a]=b
        if r=='review':
            reviews[a]=b
    by_work = {work:key for key,work in origins.items() if records[key][0]=='hypothesis'}
    by_work.update(examines)
    for key,work in reviews.items():
        if work in by_work:
            by_work[key]=by_work[work]
    for key,work in origins.items():
        if records[key][0]=='asset':
            records[key][5].update(files=records[work][5].get('files',[]),submission=work)
        if work in by_work and records[key][0] in ('claim','test'):
            by_work[key]=by_work[work]
            g.link(key,'prediction_for' if records[key][5].get('task_type')=='hypothesize'
                   else 'tests_prediction',by_work[work])
    for key,row in records.items():
        target = key if row[0]=='hypothesis' else by_work.get(key)
        if target:
            hyp = records[target]
            row[5].update(hypothesis=target,outcome=hyp[4])
            if 'guide' in hyp[5]:
                row[5]['guide']=hyp[5]['guide']


def source_label(url, identifier):
    u = urlsplit(url)
    host = u.hostname.removeprefix('www.')
    path = unquote(u.path).strip('/')
    fields = parse_qs(u.query)
    if identifier:
        namespace, value = identifier.split(':',1)
        return value, {'doi':'DOI','pmcid':'PubMed Central','geo':'NCBI GEO','pmid':'PubMed',
                       'bioproject':'NCBI BioProject','arxiv':'arXiv'}.get(namespace, namespace)
    if host=='ncbi.nlm.nih.gov' and path=='geo/query/acc.cgi' and fields.get('acc'):
        return fields['acc'][0]+(' samples' if fields.get('targ')==['gsm'] else ' record'),'NCBI GEO'
    if host=='ncbi.nlm.nih.gov' and path=='sra' and fields.get('term'):
        return fields['term'][0], 'Sequence Read Archive'
    if host=='ftp.ncbi.nlm.nih.gov' and path.endswith('/suppl'):
        return path.split('/')[-2]+' supplementary files','NCBI GEO'
    if host in ('github.com','api.github.com'):
        revision=re.fullmatch(r'(?:repos/)?([^/]+/[^/]+)/(tree|commits?)/([a-f0-9]{40})',path)
        if revision:
            label='source code' if revision[2]=='tree' else 'commit'
            return f'{revision[1]} · {label} {revision[3][:8]}','GitHub'
    if host=='unsolvedscience.org' and path=='problems' and u.fragment:
        return 'Unsolved Science · '+u.fragment,'Unsolved Science'
    if host=='genomics.senescence.info' and path.startswith('drugs/'):
        return 'DrugAge data' if path.startswith('drugs/data/') else 'DrugAge database','HAGR'
    if host=='rest.uniprot.org' and path.startswith('uniprotkb/'):
        return 'UniProtKB '+path.split('/')[-1].removesuffix('.json'),'UniProt'
    if host=='files.rcsb.org' and path.endswith('.cif'):
        return 'PDB '+path.split('/')[-1][:-4],'RCSB Protein Data Bank'
    if host=='ebi.ac.uk' and path=='merops':
        return 'MEROPS','EMBL-EBI'
    if host=='dailymed.nlm.nih.gov':
        if path.endswith('/history.json'):
            return 'DailyMed label history · '+path.split('/')[-2][:8],'DailyMed'
        if fields.get('setid'):
            return 'DailyMed drug label · '+fields['setid'][0][:8],'DailyMed'
    if host=='ncbi.nlm.nih.gov' and path.endswith('/unicode') and '/pmcoa.cgi/' in path:
        return path.split('/')[-2]+' full text','PubMed Central'
    if host=='massive.ucsd.edu' and fields.get('task'):
        return 'MassIVE dataset · '+fields['task'][0][:8],'MassIVE'
    if host=='data.mendeley.com' and path.endswith('/files'):
        return 'Dataset files · '+path.split('/')[-2],'Mendeley Data'
    if host=='assets.claude.com' and path.endswith('.pdf'):
        return 'Anthropic document · '+path.split('/')[-1][:8],'Anthropic'
    if host=='mhraproducts4853.blob.core.windows.net':
        return 'MHRA product document · '+path.split('/')[-1][:8],'MHRA'
    if host=='ebi.ac.uk' and path.startswith('chembl/api/data/'):
        return 'ChEMBL '+path.split('/')[-2]+' '+path.split('/')[-1].removesuffix('.json'),'ChEMBL'
    if host=='pubchem.ncbi.nlm.nih.gov' and path.startswith('rest/pug/'):
        return 'PubChem · '+' '.join(path.split('/')[2:-1]),'PubChem'
    if host=='patents.google.com' and path.startswith('patent/'):
        return 'Patent '+path.split('/')[1],'Google Patents'
    if host=='zenodo.org' and path.endswith('/content'):
        return path.split('/')[-2].replace('_',' '),'Zenodo'
    if host=='openlongevity.org' and 'research_roadmap' in path:
        return 'Research Roadmap for Increasing Human Longevity','Open Longevity'
    if host=='amaranth.foundation' and 'bottleneck' in path:
        return 'Bottlenecks of Aging','Amaranth Foundation'
    if host=='cdc.gov' and 'nhanes' in path.lower():
        return 'National Health and Nutrition Examination Survey','CDC'
    file = fields.get('file',[path.split('/')[-1]])[0]
    for name in ('accession','study_id','ID','id','setid','prefix'):
        if fields.get(name):
            file = fields[name][0]
            break
    if not file:
        return host,'Website'
    if re.fullmatch(r'[0-9]+|(?:index|default)\.html?', file, re.I):
        file = ' '.join(path.split('/')[-2:])
    return html.unescape(file.replace('_',' ')).strip()[:240],host


def consolidate(g,titles):
    bibliography={r["id"]:r for r in titles}
    records = g.records
    targets = defaultdict(set)
    notes = defaultdict(list)
    workflow = set()
    for (a,r,b),links in g.edges.items():
        if r=='listed_as' and a in records and b in records and records[a][0]=='source':
            targets[a].add(b)
        for link in links:
            text = link.get('note') or link.get('name') or link.get('what')
            if isinstance(text,str) and text.strip() and '://' not in text:
                notes[b].append((a,text.strip()))
    for key,(kind,title,summary,url,status,meta) in list(records.items()):
        if kind!='source':
            continue
        if key in targets:
            continue
        u=urlsplit(url)
        if (u.hostname=='api.github.com' and u.path.endswith('/commits')) or (
                u.hostname=='api.figshare.com' and u.path=='/v2/articles' and u.query):
            workflow.add(key)
        if u.path.rstrip('/').endswith(('/graphql','/api/v2/version','/chembl/api/data/status',
                                         '/chembl/api/data/status.json','/europepmc/webservices/rest')):
            workflow.add(key)
        if u.hostname in ('clinicaltrials.gov','www.clinicaltrials.gov'):
            trial=re.fullmatch(r'/(?:api/v2/studies|study)/(NCT[0-9]+)/?',u.path)
            if trial and 'T-'+trial[1] in records:
                targets[key].add('T-'+trial[1])
                continue
        if u.hostname=='longevidence.org':
            sub=re.fullmatch(r'/challenge/api/work/(submissions|nodes)/(\d+)(?:/files/[^/]+)?/?',u.path)
            if sub:
                owner=('W-' if sub[1]=='submissions' else 'N-')+sub[2].zfill(6)
                if owner in records:
                    targets[key].add(owner)
                    continue
            if u.path.startswith(('/challenge/api/','/challenge/t/','/challenge/p/')):
                workflow.add(key)
        if u.hostname=='www.ncbi.nlm.nih.gov' and u.path=='/geo/query/acc.cgi':
            acc=parse_qs(u.query).get('acc',[''])[0].upper()
            if 'D-'+acc in records:
                targets[key].add('D-'+acc)
                continue
        label,publisher=source_label(url,meta.get('identifier'))
        note = 'Reference from '+publisher if publisher!='Website' else 'Website listed in the cited research.'
        if notes[key]:
            origin,description=min(notes[key],key=lambda item:(len(item[1]),item))
            note=origin+' · '+description
        doi=(meta.get('identifier') or '').removeprefix('doi:')
        if doi in bibliography:
            citation=bibliography[doi]
            label=html.unescape(re.sub('<[^>]+>', '',citation['title']))
            publisher=citation['publisher']
            note=publisher+' · DOI '+doi
            meta['catalog']=citation['provider']
        if label.lower().strip() in ('json','en','csv','data','pdf','content','graphql','commits'):
            label=publisher+' · '+label
        g.add(key,kind,label,note[:500],url,status,**meta,publisher=publisher)
    merged = {key:next(iter(dest)) for key,dest in targets.items() if len(dest)==1}
    for key,target in sorted(merged.items()):
        records[target][5].setdefault('aliases',[]).append(key)
        del records[key]
    edges,g.edges=g.edges,{}
    for (a,r,b),links in edges.items():
        src,dst=merged.get(a,a),merged.get(b,b)
        if b in workflow or src==dst:
            if src in records and links:
                records[src][5].setdefault('reference_links',[]).extend(links)
            continue
        g.link(src,r,dst)
        for item in links:
            g.link(src,r,dst,item)
            if 'url' in item and re.match(r'https://www.ebi.ac.uk/europepmc/webservices/rest/PMC\d+/fullTextXML$',item['url']) and dst in records:
                old='R-'+hashlib.sha256(item['url'].encode()).hexdigest()[:24]
                ids=records[dst][5].setdefault('aliases',[])
                if old not in ids:
                    ids.append(old)
    for key in workflow:
        del records[key]


def project(g,titles=()):
    consolidate(g,titles)
    pathways(g)
    decisions(g)
    assign_goals(g)
    # Catalogue import precedes the reader guides and citation merges.
    for a,_,b in g.edges:
        if a in g.records and b in g.records:
            for key in (a,b):
                row=g.records[key]
                if row[4]=='index_only':
                    g.records[key]=(*row[:4],'catalogued',row[5])


def assign_goals(g):
    """Questions carry their goals from the workflow database (goal_tags). Work addressing a question and the sources
    that work used inherit them; a shared citation must not convey its other topics back to the citing work."""
    order = {key[2:]:meta.get('position',0) for key,(kind,_,_,_,_,meta) in g.records.items() if kind=='goal'}
    goals = defaultdict(set)
    for key,(kind,_,_,_,_,meta) in g.records.items():
        if kind=='question':
            goals[key].update(t for t in meta.pop('goal_tags',[]) if t in order)
    for a,relation,b in g.edges:
        if relation=='addresses' and b in goals and g.records[b][0]=='question' and a in g.records:
            if g.records[a][0]!='question':
                goals[a].update(goals[b])
    sources=defaultdict(set)
    for a,relation,b in g.edges:
        if a in goals and b in g.records and g.records[b][0] not in ('question','program','goal') and (
                relation.startswith('related_') or relation in ('cites','used','requires','describes','catalogues')):
            sources[b].update(goals[a])
    for key,items in sources.items():
        goals[key].update(items)
    for key,items in goals.items():
        if items:
            g.records[key][5]['goals']=sorted(items,key=order.get)
