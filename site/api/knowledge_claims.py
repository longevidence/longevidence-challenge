"""Explicit claim provenance. Preserve source, locator and stance independently of review status."""
import re
from work_types import Invalid, choice, objects, text, url

KINDS = ('model','dataset','tool','benchmark','organization','laboratory','funder','paper','assay')
STANCES = ('supports','contradicts','replicates','fails_to_replicate','qualifies','supersedes')
SCHEMA = {'summary':'str', 'resources':[{'kind':'|'.join(KINDS), 'name':'str', 'url':'url',
          'access':'open|restricted|paid|closed|unknown','organization':'str or null','version':'str or null',
          'finding':'str: one verifiable claim','source':'url from sources','locator':'str: page, table or section',
          'target':'optional existing claim ID','stance':'optional, with target: '+'|'.join(STANCES)}]}


def validate(result, task):
    fields = dict(kind=(30,True), name=(200,True), url=(500,True), access=(24,True), organization=(200,False),
                  version=(80,False), finding=(1000,True), source=(500,True), locator=(240,True),
                  target=(80,False), stance=(40,False))
    items = objects(result.get('resources'), 'resources', fields, 1, 25)
    for r in items:
        choice(r['kind'], 'kind', KINDS)
        choice(r['access'], 'access', ('open','restricted','paid','closed','unknown'))
        for field in ('source','url'):
            url(r[field], field)
        if r['target'] or r['stance']:
            choice(r['stance'], 'stance', STANCES)
            if not re.fullmatch(r'C-\d{6,}-[1-9]\d*', r['target'] or ''):
                raise Invalid('target must be a claim ID, e.g. C-000003-1')
    return dict(summary=text(result.get('summary'),'summary',1500), resources=items)


def assertions(kind, r):
    # The order in each immutable result is part of the stable claim ID.
    if kind == 'catalogue':
        yield from r['resources']
    elif kind == 'map':
        yield from r.get('state_of_the_art', [])
    elif kind == 'audit':
        for f in r.get('findings', []):
            yield dict(finding=f['point'], locator=f['location'], source=r['source'], uncertainty=f['uncertainty'])
    elif kind in ('hypothesize','test','replicate'):
        field = {'hypothesize':'statement','test':'decisive_result','replicate':'observed'}[kind]
        yield dict(finding=r[field], locator=field)


def check_links(c, items, sources):
    import json
    for item in items:
        if not any(s['url'] == item['source'] for s in sources):
            raise Invalid('Each finding must cite a URL in sources')
        if item['target']:
            _, sub, idx = item['target'].split('-')
            row = c.execute('SELECT type,result_json FROM work_submissions WHERE id=?', (sub,)).fetchone()
            if not row or sub != f'{int(sub):06}' or int(idx) > len(list(assertions(row['type'],json.loads(row['result_json'])))):
                raise Invalid('Unknown target claim')
