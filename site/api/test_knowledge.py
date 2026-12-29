import json
import sqlite3
import unittest

import engine
import knowledge as kb


class Index(unittest.TestCase):
    def test_refresh_locks_before_schema_and_each_embedding_batch(self):
        from contextlib import contextmanager
        from unittest.mock import MagicMock, patch

        transactions = []
        batches = iter([[dict(id=i, title='A', summary='B')] for i in (1, 2)] + [[]])

        @contextmanager
        def connect(*args, **kwargs):
            c = MagicMock(read_only=False)
            c.execute.return_value.fetchone.return_value = None
            c.execute.return_value.fetchall.side_effect = lambda: (
                next(batches) if 'FOR UPDATE' in c.execute.call_args.args[0] else [])
            yield c
            transactions.append((c.read_only, [call.args[0] for call in c.execute.call_args_list]))

        modules = {name: MagicMock() for name in ('psycopg', 'psycopg.rows', 'psycopg.types.json')}
        modules['psycopg'].connect = connect
        with patch.dict('sys.modules', modules), patch('sys.argv', ['knowledge.py', '--feeds', '--catalog']), \
                patch.object(kb, 'challenge_graph', return_value=kb.Graph()), patch.object(kb, 'get_catalog', return_value={}), \
                patch.object(kb.aging_catalog, 'update', return_value=[]), patch.object(kb.aging_catalog, 'doi_titles', return_value=[]), \
                patch.object(kb, 'MODEL', 'test'), patch.object(kb, 'embedding', return_value='[]'):
            kb.refresh()
        lock = 'SELECT pg_advisory_xact_lock(761410)'
        for read_only, sql in transactions:
            if read_only:
                self.assertNotIn(lock, sql)
            else:
                self.assertEqual(sql[0], lock)
        writes = [sql for _, sql in transactions if any('UPDATE kb_record SET embedding' in q for q in sql)]
        self.assertEqual(len(writes), 2)
        for sql in writes:
            self.assertIn('FOR UPDATE', sql[1])

    def test_graph(self):
        db = sqlite3.connect(':memory:')
        self.addCleanup(db.close)
        db.row_factory = sqlite3.Row
        engine.migrate(db)
        q = engine.create_node(db, 'age', 'question', 'A?', 'open', {})
        item = {'name':'Study', 'url':'https://example.org/study?v=2', 'version':'2'}
        q2 = engine.create_node(db, 'age', 'question', 'B?', 'open',
                                {'depends_on':[q], 'sources':[dict(item, note='Question source')]})
        task = engine.create_task(db, 'map', 'age', 'A map', 'test', question_id=q2)
        db.execute("""INSERT INTO work_submissions
            (task_id,type,program_id,result_json,report_md,sources_json,method_json,digest,status,ip_hash,created_at,updated_at)
            VALUES(?,'map','age','{}','hidden',?,?,'digest','unreviewed','private','today','today')""",
                   (task, json.dumps([dict(item, read='data')]), json.dumps({'data':[item]})))
        g = kb.Graph()
        g.challenge(db, 'https://example.org')
        self.assertIn(('N-000002','depends_on','N-000001'), g.edges)
        self.assertIn(('W-000001','addresses','N-000002'), g.edges)
        resources = [k for k in g.records if k.startswith('R-')]
        self.assertEqual(len(resources), 1)
        self.assertEqual(g.records[resources[0]][:2], ('source','example.org/study?v=2'))
        self.assertEqual(g.edges['W-000001','used',resources[0]], [item])
        self.assertNotIn('private', str(g.records))
        self.assertNotIn('hidden', str(g.records))
        db.execute("UPDATE work_submissions SET status='rejected'")
        changed = kb.Graph()
        changed.challenge(db, 'https://example.org')
        self.assertEqual(changed.records['W-000001'][4], 'rejected')
        self.assertEqual(changed.records[resources[0]][0], 'source')

    def test_source_identity(self):
        for url in ('file:///etc/passwd','javascript:alert(1)','https://u:pw@example.org',None):
            self.assertIsNone(kb.url_key(url))
        self.assertEqual(kb.url_key('https://EXAMPLE.org'), 'https://example.org/')
        self.assertNotEqual(kb.url_key('https://host/?id=1'), kb.url_key('https://host/?id=2'))

    def test_catalog(self):
        g = kb.Graph()
        g.annotate({'dataset':[dict(id='d',name='Study',assay='A',url='https://annotate.bio/datasets/d')],
                    'assay':[dict(id='a',name='A',url='https://annotate.bio/assays/a')]})
        self.assertIn(('A-dataset-d','uses_assay','A-assay-a'), g.edges)

    def test_identifiers(self):
        from catalog_links import resource_id
        self.assertEqual(resource_id('https://doi.org/10.1111/U'),
                         resource_id('http://dx.doi.org/10.1111/u'))
        self.assertNotEqual(resource_id('https://arxiv.org/abs/1234.56789v1'),
                            resource_id('https://arxiv.org/abs/1234.56789v2'))
        self.assertNotEqual(resource_id('https://pmc.ncbi.nlm.nih.gov/articles/PMC123/'),
                            resource_id('https://pmc.ncbi.nlm.nih.gov/articles/PMC123/bin/table.xls'))

    def test_mcp(self):
        from knowledge_mcp import rpc
        def call(method, **params):
            return rpc(dict(jsonrpc='2.0', id=3, method=method, params=params),lambda op,args:[op,args])
        self.assertIn('tools',call('initialize')['result']['capabilities'])
        self.assertIsNone(rpc(dict(jsonrpc='2.0',method='notifications/initialized'),None))
        self.assertEqual(call('tools/call',name='get_record',arguments={})['error']['code'],-32602)
        self.assertEqual(call('tools/call',name='search_knowledge',arguments={'offset':True})['error']['code'],-32602)
        data = call('tools/call',name='get_record',arguments={'id':'W-000001'})
        self.assertEqual(json.loads(data['result']['content'][0]['text']),['record',{'id':'W-000001'}])

    def test_source_tool(self):
        from knowledge_mcp import rpc
        from sources_seed import seed_baseline_sources
        db = sqlite3.connect(':memory:')
        self.addCleanup(db.close)
        db.row_factory = sqlite3.Row
        engine.migrate(db)
        seed_baseline_sources(db)
        def dispatch(op, args):
            self.assertEqual(op, 'sources')
            return engine.source_directory(db, args)
        result = rpc(dict(jsonrpc='2.0', id=2, method='tools/call',
                          params=dict(name='list_research_sources', arguments={'category':'aging'})), dispatch)
        rows = json.loads(result['result']['content'][0]['text'])['sources']
        self.assertTrue(rows and all(r['category']=='aging' for r in rows))

    def test_graph_unavailable_claim_still_gets_search_links(self):
        from unittest.mock import patch
        import knowledge_api as api
        packet = {'program':{'id':'aging'}}
        with patch.object(kb,'DSN','offline'), patch.object(kb,'connect',side_effect=OSError), self.assertLogs(level='ERROR'):
            api.packet(packet,'https://example.org')
        self.assertIn('search',packet['knowledge'])

    def test_internal_links_point_to_records(self):
        g = kb.Graph()
        g.citation('N-000311','cites',{'url':'https://longevidence.org/challenge/w/21'})
        self.assertIn(('N-000311','cites','W-000021'),g.edges)

    def test_agent_materials_share_routes(self):
        from pathlib import Path
        root = Path(__file__).parent.parent/'dist'/'challenge'
        import json
        prompt = root/'releases'/json.loads((root/'releases'/'current.json').read_text())['version']/'prompt'
        for file in ('join.txt', 'worker prompt'):
            text = (root/file).read_text() if file == 'join.txt' else ''.join(p.read_text() for p in sorted(prompt.glob('*.txt')))
            for item in (kb.PAGE,kb.API+'/search','/mcp','task.knowledge','catalogue','similar_topics',
                         'task.recommended_sources','method.discovered_sources','list_research_sources','lit:<source>'):
                self.assertIn(item,text)
            self.assertNotIn('/challenge/api/kb',text)

    def test_graph_metadata_selection(self):
        import aging_catalog as aging
        from catalog_links import resource_id
        g = kb.Graph()
        url = 'https://pubmed.ncbi.nlm.nih.gov/55/'
        rid = g.citation('C-1', 'cites', {'url':url})
        trial = dict(id='NCT123',title='Study',study='Interventional',sponsor='Sponsor',conditions=['Aging'],
                     classes=['DRUG'],status='completed',pmids=['55'])
        dataset = dict(id='GSE1',title='Dataset',organism='Mouse',assay='RNA',samples=7,date='2020',pmids=['55'])
        aging.attach(g,{'ClinicalTrials.gov':[trial,dict(trial,id='NCT3',classes=['BEHAVIORAL'])],
                        'GEO':[dataset,dict(dataset,id='GSE2',pmids=[])],
                        'Biolearn':[dict(id='GSE1',title='Library entry')],
                        'PubMed':[dict(id='55',title='Paper',journal='Journal',date='2021',doi=None)]},
                        {'GEO':'today'})
        self.assertIn(('D-GSE1','described_by',rid),g.edges)
        self.assertIn(('T-NCT123','reports_results_in',rid),g.edges)
        self.assertIn(('B-GSE1','same_accession','D-GSE1'),g.edges)
        self.assertNotIn('T-NCT3',g.records)
        self.assertEqual(g.records['D-GSE1'][5]['retrieved'],'today')
        self.assertEqual(g.records['D-GSE2'][4],'index_only')
        self.assertEqual(g.records[resource_id(url)][0:2],('paper','Paper'))
        self.assertIn(('C-1','cites',rid),g.edges)

    def test_trial_pages_and_scope(self):
        import aging_catalog as aging
        from unittest.mock import patch
        def study(n,title):
            return dict(protocolSection=dict(identificationModule=dict(nctId=n,briefTitle=title),
                statusModule=dict(overallStatus='COMPLETED'),conditionsModule=dict(conditions=['Frailty']),
                sponsorCollaboratorsModule=dict(leadSponsor=dict(name='Example'))))
        pages = [dict(studies=[study('NCT2','Frailty biomarkers')],totalCount=2,nextPageToken='next'),
                 dict(studies=[study('NCT3','Wellness retreats')])]
        with patch.object(aging,'fetch',side_effect=pages), patch.object(aging.time,'sleep'):
            self.assertEqual([x['id'] for x in aging.clinical([])],['NCT2'])
