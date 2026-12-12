"""Read-only production checks. Run with Python 3 and the public Challenge base URL."""
import json
import sys
import urllib.parse
import urllib.request

base = (sys.argv[1] if len(sys.argv)>1 else 'https://longevidence.org').rstrip('/')


def get(path, **params):
    with urllib.request.urlopen(base+('/challenge/api/' if path.startswith('work/') else '/api/')+path+'?'+urllib.parse.urlencode(params),timeout=20) as r:
        return json.load(r)


stats = get('kb/stats')
assert stats['total'] and stats['links'] and stats['vectors']
print(stats['total'],'records,',stats['links'],'links,',stats['vectors'],'embeddings')
for t in (93,339,340):
    knowledge = get('work/tasks/'+str(t))['knowledge']
    related = knowledge['linked']+knowledge['similar_topics']
    assert related and len({r['id'] for r in related})==len(related)
    print(t,knowledge['id'],len(related),'distinct context records')
for query,key in [('gait speed','W-000018'), ('Cryoprotectant Screen Atlas','W-000015'),
                  ('Tahoe-100M','A-dataset-tahoe-100m'), ('Aged Tissue Atlas','W-000021')]:
    hits = get('kb/search',q=query)['items']
    assert key in [r['id'] for r in hits], (query,key)
    print(query, key, 'rank',1+[r['id'] for r in hits].index(key))
# Exact text hits rank before semantic suggestions, possibly across many pages.
offset = 0
while True:
    page = get('kb/search',q='kidney aging',semantic=1,offset=offset)
    related = next((r for r in page['items'] if r['match']=='related'),None)
    if related:
        print('Similar topic',related['id'],'at page offset',offset)
        break
    if page['next_offset'] is None or page['next_offset'] <= offset:
        raise AssertionError('No semantic matches returned')
    offset = page['next_offset']
graph = get('kb/graph')
nodes = graph['nodes']
assert len(nodes)==len({n['id'] for n in nodes}) and nodes
assert all(0<=a<len(nodes) and rel and 0<=b<len(nodes) for a,rel,b in graph['links'])
assert any(nodes[a]['kind']=='dataset' and nodes[b]['kind']=='paper' and rel=='described_by'
           for a,rel,b in graph['links'])
assert any(nodes[a]['kind']=='study' and nodes[b]['kind']=='paper' and rel=='reports_results_in'
           for a,rel,b in graph['links'])
print('Map snapshot, dataset and study citations OK')
claim = get('kb/record',id='C-000018-1')
assert any(link['id']=='W-000018' and link['relation']=='from_submission' for link in claim['links']['items'])
assert get('kb/search',kind='source',offset=20)['items']
print('Claim attribution and pagination OK')
for query,expected in [('GSE11882','D-GSE11882'),('gait speed','N-000306'),
                       ('Does walking speed predict mortality?','N-000306'),
                       ('How does metformin affect aging?','N-000329')]:
    hits=get('kb/search',q=query)['items']
    assert hits[0]['id']==expected, (query,hits[:1])
for claim,hyp in [('C-000020-1','N-001398'),('C-000033-1','N-001705'),('C-000018-1','N-001397')]:
    meta=get('kb/record',id=claim)['record']['metadata']
    assert meta['hypothesis']==hyp
    assert meta['outcome']==get('kb/record',id=hyp)['record']['status']
    assert get('kb/context',id=claim)['outcome']==meta['outcome']
assert get('kb/record',id='R-0e30e1a0402b30e7f4aec478')['record']['kind']=='paper'
assert 'screens.csv' in get('kb/record',id='N-001396')['record']['metadata']['files']
assert any(x['kind']=='study' for x in get('kb/record',id='N-000329')['links']['items'])
assert all(n['summary'].strip() and n['title'].strip() and not n['title'].lower().startswith(('http://','https://'))
           for n in nodes)
assert all(nodes[i]['status']!='index_only' for a,_,b in graph['links'] for i in (a,b))
assert get('kb/record',id='N-000308')['record']['metadata']['decides']
print('Outcomes, natural-language rankings, exact identifiers, files and reading paths OK')
questions=[n for n in nodes if n['kind']=='question']
assert all(len(n.get('goals') or [])==1 for n in questions)
for goal in ['measure','causes','treat','repair','health']:
    expected={n['id'] for n in questions if goal in n['goals']}
    found=set()
    offset=0
    while offset is not None:
        result=get('kb/search',kind='question',goal=goal,offset=offset)
        found.update(r['id'] for r in result['items'])
        offset=result['next_offset']
    assert expected and found==expected,goal
print(len(questions),'questions mapped to five research goals. Map and list agree.')
