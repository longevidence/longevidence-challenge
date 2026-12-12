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
for r in get('kb/search',q='kidney aging',semantic=1)['items']:
    if r['match']=='related':
        print('Similar topic',r['id'])
        break
else:
    raise AssertionError('No semantic matches returned')
claim = get('kb/record',id='C-000018-1')
assert any(link['id']=='W-000018' and link['relation']=='from_submission' for link in claim['links']['items'])
assert get('kb/search',kind='source',offset=20)['items']
print('Claim attribution and pagination OK')
