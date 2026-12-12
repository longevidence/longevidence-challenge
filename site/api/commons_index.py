"""Public reading paths. Curated links record scope, never an inferred scientific verdict."""
from collections import defaultdict
import hashlib
import html
import re
from urllib.parse import urlsplit, parse_qs, unquote

# Each short account is tied to a specific record and status. Retire it when the
# underlying decision changes. Other questions use the structured research brief.
GUIDES = {
    306: ('N-001397', 'inconclusive', 'Walking speed and mortality',
          'In the NHANES study of adults aged 60–79 who completed a walking test, gait speed showed no clear advantage over the GrimAge2 blood test for predicting death within five years. The longer-term comparison was also inconclusive.',
          'Repeat the comparison in a larger cohort with both measurements and enough deaths in the first five years.',
          [('Prediction','N-001397'),('Test','N-001782'),('Analysis','W-000052'),('Review','W-000053'),('Data gap','N-001783')]),
    309: ('N-001398','falsified','Brain aging and spinal fluid proteins',
          'In the Johns Hopkins cohort, the ratio of C1QB and C1QC to C1R and C1S was predicted to rise by at least 0.20 log₂ units in the older group. The measured difference was −0.017.',
          'Check individual protein changes in another cohort before choosing a marker of brain aging.',
          [('Prediction','N-001398'),('Analysis','W-000045'),('Review','W-000049')]),
    1391: ('N-001705','falsified','Rilonacept and cellular senescence',
           'The proposed marker of inflammation failed to identify a large enough difference in response to rilonacept. The estimated interaction was −0.262 against a threshold of −0.30 or lower.',
           'Separate the response in fibroblasts from the response in endothelial cells. The proposed pattern did not hold across both.',
           [('Prediction','N-001705'),('Analysis','W-000046'),('Review','W-000050')]),
    307: ('N-001400','preregistered','How the TAME trial counts events',
          'A proposed analysis asks how often a temporary change on a cognitive screening test would count as an event in a TAME-like trial. The plan uses six years of Health and Retirement Study follow-up.',
          'Compare event counts with and without screens that returned to normal, keeping other qualifying events in both groups.',
          [('Prediction','N-001400'),('Critique','W-000043'),('Review','W-000044')]),
    313: ('N-001396','available','Comparing cryoprotectant mixtures',
          'The Cryoprotectant Screen Atlas brings together 537 outcomes from six papers across nine biological systems. It lets you compare mixtures under matched exposure and warming conditions.',
          'Choose one tissue and warming protocol. Check which comparisons measure the same endpoint before ranking mixtures.',
          [('Screen atlas','N-001396'),('Review','W-000030')]),
    305: ('N-001399','available','Planning shorter aging trials',
          'The Aging Trial Calculator compares study size and follow-up for death, mobility disability and disability-free survival. It estimates the trade-off between trial duration and the number of participants.',
          'Compare endpoints under the same assumptions, then check whether the earlier outcome predicts later health.',
          [('Calculator','N-001399'),('Review','W-000034'),('Cohort analysis','N-000306')]),
    317: ('W-000021','changes_requested','Coverage of aged tissue samples',
          'The Aged Tissue Atlas reports counts for 39 GEO series and GTEx. Reviewers reproduced the counts and identified a missing list of screened series. The coverage of excluded datasets remains uncertain.',
          'Publish the full screening list or narrow the coverage statement to the included series.',
          [('Atlas submission','W-000021'),('Review','W-000041')]),
    314: ('W-000017','changes_requested','Recovery after freezing',
          'A proposal traces how freeze-tolerant larvae reuse amino acids after thawing. The review found that the original study had already reported a key metabolite pattern.',
          'Separate the published observation from the new prediction about the first twelve hours after thawing.',
          [('Proposal','W-000017'),('Review','W-000029')]),
    1390: ('W-000036','changes_requested','Kidney fibrosis and drug targets',
           'The review reproduced the initial acrivastine analysis, but all five prospective checks failed. The review also found gaps in the search documentation. A separate proposal concerns a different target, DRD2.',
           'Document the missing searches and report each failed check against its original threshold.',
           [('First proposal','W-000036'),('Review','W-000048'),('DRD2 proposal','W-000056')]),
    329: ('C-000005-5','agent_accepted','Metformin and rapamycin in human trials',
          'MET-PREVENT found no improvement in walking speed after four months in older adults with probable sarcopenia and frailty or prefrailty. PEARL found no significant difference in its primary measure of abdominal fat. Neither endpoint answers whether people live longer.',
          'Compare functional outcomes and follow-up across trials. Keep primary endpoints separate from subgroup analyses.',
          [('MET-PREVENT','C-000005-5'),('PEARL','C-000005-3'),('Exercise trial','C-000005-4')]),
    328: ('C-000005-7','agent_accepted','Senolytics in human studies',
          'In a randomized study of 60 postmenopausal women, the groups did not differ significantly on the primary bone resorption marker at 20 weeks. The early changes in a secondary marker need separate consideration.',
          'Check whether changes in markers translate into fewer fractures or better physical function.',
          [('Bone study','C-000005-7'),('Pilot study design','C-000028-1')])
}

# These records were selected individually. Do not equate topic similarity or
# registry status with an outcome. Keep a reason on every catalogue link.
READING = {
    308: [('D-GSE11882','Human brain gene expression by age and sex.'),
          ('D-GSE184901','A study of gene regulation in brain aging.')],
    317: [('D-GSE11882','A source of human brain tissue data across ages.')],
    324: [('D-GSE286302','Mouse methylation measurements across tissues in a circadian rhythm study.')],
    326: [('T-NCT06433427','Registry entry for a study of mitochondrial dysfunction in frailty.')],
    327: [('D-GSE146573','Compares gene expression in young and senescent fibroblasts.'),
          ('D-GSE108278','Growing and senescent cells provide a comparison for marker selection.')],
    328: [('R-e69f20fa3617d47e98b51227','Original report of the randomized bone metabolism study.'),
          ('T-NCT06399809','Fisetin study with mobility and senescence outcomes.'),
          ('T-NCT07918261','Trial registration focused on systemic senescence.')],
    329: [('R-1d7b5e3757b85259e226ff56','MET-PREVENT trial report with the four-month walking test.'),
          ('R-9b6f01b89416d33532e97a1e','PEARL trial report with the primary abdominal fat outcome.'),
          ('T-NCT04488601','PEARL trial registration for the human rapamycin study.'),
          ('T-NCT02432287','The MILES metformin study.'),
          ('T-NCT02570672','Trial of metformin for frailty prevention in older adults.'),
          ('T-NCT02308228','Study of metformin alongside strength training.')],
    333: [('C-000027-4','The TRIIM study investigated thymus regeneration.'),
          ('T-NCT04375657','Registry entry for the TRIIM extension.'),
          ('D-GSE231906','Human thymus and blood measurements at single-cell resolution.')],
    335: [('D-GSE276957','Methylation data from reprogrammed cells of centenarians and their offspring.')],
    332: [('C-000005-1','Mouse survival in a multisite rapamycin study.')],
    1068:[('T-NCT05141981','Sarcopenia among people with hip fractures.'),
          ('T-NCT07056478','Intervention study in people with a hip fracture and sarcopenia.')],
    1391:[('D-GSE108278','Series used to check the proposed IL-1 response.')],
    1393:[('T-NCT03996538','Vaccine response in older adults receiving metformin.')]
}

NEXT = {
    308:'Compare tissue from similar brain regions and separate normal aging from diagnosed disease.',
    310:'Compare the same matrix components across ages and look for experiments that reversed the measured changes.',
    311:'Compare survival of the graft and recipient, donor availability and complications of long-term treatment.',
    316:'Identify trials with stored samples, dated measurements and follow-up on health outcomes.',
    319:'Check whether changes in cellular stress coincide with improvements in whole-animal function.',
    325:'Compare proteins measured in the same tissues at similar stages of life across species.',
    330:'Separate changes in the number of stem cells from changes in their ability to repair each tissue.',
    333:'Compare thymus size with the production of new T cells in the same participants.'
}


def pathways(g):
    records = g.records
    for number,goal in NEXT.items():
        key=f'N-{number:06}'
        if key in records and not records[key][5].get('decides'):
            records[key][5]['decides']=goal
    for number, (anchor, expected, topic, result, next_step, steps) in GUIDES.items():
        key = f'N-{number:06}'
        if key not in records or anchor not in records or records[anchor][4] != expected:
            continue
        steps = [(label, target) for label,target in steps if target in records]
        label = {'available':'Resource available','agent_accepted':'Trial findings',
                 'falsified':'Prediction falsified','changes_requested':'Revision requested',
                 'preregistered':'Test planned','inconclusive':'Inconclusive'}[expected]
        guide = dict(topic=topic,result=result,next_step=next_step,steps=steps,label=label,anchor=anchor)
        records[key][5]['guide'] = guide
        if records[anchor][0] == 'hypothesis':
            records[anchor][5]['guide'] = guide
        for name, target in steps:
            if records[target][0]=='claim':
                g.link(key,'related_claim',target,dict(note=name))
    for number, items in READING.items():
        key = f'N-{number:06}'
        for target,note in items:
            if key in records and target in records:
                g.link(key,'related_'+records[target][0],target,dict(note=note))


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


# Each question has one primary goal. Shared evidence may serve several goals.
# The reading order here is editorial. Only recorded dependencies become edges.
GOALS = {
    'measure': dict(name='Measure aging', aim='Find early signs that predict future health',
        why='An aging trial could finish sooner if an early measurement reliably predicted who would stay healthy. Comparing measurements in the same people helps researchers decide which ones deserve a trial.',
        decision='Does a change in the measure during treatment predict a change in survival or independence?',
        example=306, questions=(305,306,307,309,316,324,1066,1071,1074,1075,1079,1080)),
    'causes': dict(name='Find causes', aim='Separate causes of aging from signs of aging',
        why='Tissue samples, long-term studies and comparisons across species can show which changes come before a loss of function. Those clues help researchers choose what to try changing.',
        decision='If we change the suspected cause, does the tissue regain function?',
        example=317, questions=(308,310,315,317,318,319,320,322,323,325,326,327,330,333,334,335,1063,1064,1067,1072,1073)),
    'treat': dict(name='Test treatments', aim='Choose which treatments to investigate',
        why='Researchers compare proposed treatments with existing experiments and human genetic evidence. A failed prediction can rule out a reason to pursue a drug and point to a better test.',
        decision='Which candidates produce a repeatable benefit large enough to justify a human study?',
        example=1391, questions=(332,336,337,338,339,1065,1390,1391,1392,1393,1394,1395)),
    'repair': dict(name='Repair damage', aim='Restore the function of aging tissues and organs',
        why='Reversing damage means getting a tissue to work again. Comparing how tissues survive preservation can help researchers choose ways to bank organs for people who need a transplant.',
        decision='After repair or replacement, does the organ keep working over time?',
        example=313, questions=(311,312,313,314,331)),
    'health': dict(name='Protect health', aim='Find out what helps people stay healthy',
        why='Trial registrations show what researchers planned to measure. Comparing them with published results tells us whether an intervention helped people walk, live independently or avoid disease.',
        decision='Do the benefits last, and which groups of people experience them?',
        example=329, questions=(321,328,329,1068,1069,1070,1076,1077,1078,1081,1082)),
}


def assign_goals(g):
    primary = {f'N-{i:06}':goal for goal,info in GOALS.items() for i in info['questions']}
    defaults = {'aging-mechanisms':'causes','aging-interventions':'treat','aging-wedges':'treat',
                'mp-02-frontier':'repair','mp-06-frontier':'repair'}
    goals = defaultdict(set)
    for key,(kind,_,_,_,_,meta) in g.records.items():
        if kind=='question':
            goal=primary.get(key) or defaults.get(meta.get('program')) or {
                'measurement':'measure','mechanism':'causes','intervention':'treat'}.get(meta.get('layer'))
            if goal:
                goals[key].add(goal)
    # First collect the work addressing each question, then its actual sources.
    # A shared citation must not convey its other topics back to the citing work.
    for a,relation,b in g.edges:
        if relation=='addresses' and b in goals and g.records[b][0]=='question' and a in g.records:
            if g.records[a][0]!='question':
                goals[a].update(goals[b])
    sources=defaultdict(set)
    for a,relation,b in g.edges:
        if a in goals and b in g.records and g.records[b][0] not in ('question','program') and (
                relation.startswith('related_') or relation in ('cites','used','requires','describes','catalogues')):
            sources[b].update(goals[a])
    for key,items in sources.items():
        goals[key].update(items)
    for key,items in goals.items():
        g.records[key][5]['goals']=[goal for goal in GOALS if goal in items]
