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
