import unittest
import knowledge as kb
import knowledge_api as api
from catalog_links import resource_id


class Commons(unittest.TestCase):
    def setUp(self):
        self.g = kb.Graph()

    def add(self, key, kind, status='open', **meta):
        self.g.add(key, kind, 'Title '+key, 'Text '+key, 'https://example.org/'+key, status, **meta)

    def test_outcome_follows_origin_without_changing_acceptance(self):
        self.add('N-1','question')
        self.add('W-1','submission','agent_accepted',task_type='hypothesize')
        self.add('C-1','claim','agent_accepted',task_type='hypothesize')
        self.add('N-2','hypothesis','falsified')
        self.add('W-2','submission','agent_accepted',task_type='red_team',decision='contradicted')
        self.add('C-other','claim','unreviewed')
        for key in ('N-2','C-1'):
            self.g.link(key,'from_submission','W-1')
            self.g.link(key,'addresses','N-1')
        self.g.link('C-other','addresses','N-1')
        self.g.link('W-2','examines','N-2')
        self.g.finish()
        for key in ('N-2','C-1','W-1','W-2'):
            self.assertEqual(self.g.records[key][5]['outcome'],'falsified')
            self.assertEqual(self.g.records[key][5]['hypothesis'],'N-2')
        self.assertNotIn('outcome',self.g.records['C-other'][5])
        self.assertNotIn('outcome',self.g.records['N-1'][5])
        self.assertEqual(self.g.records['C-1'][4],'agent_accepted')
        self.assertIn(('C-1','prediction_for','N-2'),self.g.edges)

    def test_aliases_preserve_citations_and_do_not_create_self_links(self):
        url = 'https://doi.org/10.1111/example'
        old = self.g.citation('W-1','cites',dict(url=url,note='Table 2'))
        pmid = self.g.citation('W-1','cites',dict(url='https://pubmed.ncbi.nlm.nih.gov/55/'))
        kb.aging_catalog.attach(self.g,{'PubMed':[dict(id='55',title='Article',journal='Journal',
            date='2026',doi='10.1111/EXAMPLE')]},{})
        self.g.finish()
        self.assertNotIn(old,self.g.records)
        self.assertIn(old,self.g.records[pmid][5]['aliases'])
        self.assertEqual(len(self.g.edges['W-1','cites',pmid]),2)
        self.assertFalse(any(a==b for a,r,b in self.g.edges))

    def test_files_are_provenance(self):
        self.add('W-000015','submission')
        url='https://longevidence.org/challenge/api/work/submissions/15/files/screens.csv'
        self.g.citation('W-000030','used',dict(url=url))
        self.g.finish()
        self.assertNotIn(resource_id(url),self.g.records)
        self.assertEqual(self.g.edges['W-000030','used','W-000015'][0]['url'],url)

    def test_question_and_dataset_have_documented_link_only(self):
        self.add('N-000308','question',decides='Compare similar brain regions',
                 reading=[dict(record='D-GSE11882',note='Human brain gene expression by age and sex.')])
        self.add('D-GSE11882','dataset','index_only')
        self.add('D-GSE118825','dataset','index_only')
        self.g.finish()
        self.assertEqual(self.g.records['N-000308'][5]['decides'],'Compare similar brain regions')
        self.assertNotIn('reading',self.g.records['N-000308'][5])
        self.assertTrue(self.g.edges['N-000308','related_dataset','D-GSE11882'][0]['note'])
        self.assertEqual(self.g.records['D-GSE11882'][4],'catalogued')
        self.assertEqual(self.g.records['D-GSE118825'][4],'index_only')
        self.assertFalse(any(b=='D-GSE118825' for a,r,b in self.g.edges))

    def test_guide_is_dropped_when_its_anchor_changes(self):
        guide=dict(topic='Gait',result='No clear winner.',next_step='Repeat in another cohort.',anchor='N-001397',expected='inconclusive',steps=[])
        self.add('N-000306','question',guide=guide)
        self.add('N-000307','question',guide=dict(guide))
        self.add('N-001397','hypothesis','inconclusive')
        self.g.finish()
        self.assertEqual(self.g.records['N-000306'][5]['guide']['label'],'Inconclusive')
        self.g=kb.Graph()
        self.add('N-000306','question',guide=guide)
        self.add('N-001397','hypothesis','falsified')
        self.g.finish()
        self.assertNotIn('guide',self.g.records['N-000306'][5])

    def test_source_names_explain_opaque_identifiers(self):
        examples=[
            ('https://github.com/test/lab/tree/'+'a'*40, 'lab', 'lab'),
            ('https://dailymed.nlm.nih.gov/dailymed/services/v2/spls/123/history.json','DailyMed label history','DailyMed label history'),
            ('https://ftp.ncbi.nlm.nih.gov/geo/series/GSE12nnn/GSE12345/suppl/','GEO','GSE12345'),
            ('https://rest.uniprot.org/uniprotkb/Q86IE7.json','UniProtKB Q86IE7','UniProtKB Q86IE7')]
        for url,note,_ in examples:
            self.g.citation('W-1','cites',dict(url=url,note=note))
        self.g.finish()
        for url,_,name in examples:
            self.assertIn(name,self.g.records[resource_id(url)][1])

    def test_question_search_terms(self):
        self.assertEqual(api.search_terms('Does walking speed predict mortality?'), 'gait speed predict death')
        self.assertEqual(api.search_terms('How does metformin affect aging?'), 'metformin aging')
        self.assertEqual(api.search_terms('GSE11882'), 'gse11882')

    def test_metadata_lookup_checks_the_returned_identifier(self):
        from unittest.mock import patch
        doi='10.5281/zenodo.100'
        response=dict(data=[dict(id='10.1234/other',attributes=dict(titles=[dict(title='Wrong')])),
                            dict(id=doi,attributes=dict(titles=[dict(title='A data archive')],publisher='Zenodo'))])
        with patch.object(kb.aging_catalog,'fetch',return_value=response):
            rows=kb.aging_catalog.doi_titles([],{'doi:'+doi})
        self.assertEqual([(r['id'],r['title']) for r in rows],[(doi,'A data archive')])
        self.g.citation('W-1','cites',dict(url='https://doi.org/'+doi))
        self.g.finish(rows)
        self.assertEqual(self.g.records[resource_id('https://doi.org/'+doi)][1],'A data archive')

    def test_unrelated_pubmed_hits_do_not_become_papers(self):
        from unittest.mock import patch
        with patch.object(kb.aging_catalog,'lookup',return_value=['55']), \
             patch.object(kb.aging_catalog.time,'sleep'), \
             patch.object(kb.aging_catalog,'fetch',return_value={'result':{'uids':['55'],'55':dict(
                 title='Unrelated paper',articleids=[dict(idtype='doi',value='10.1111/different')])}}):
            self.assertEqual(kb.aging_catalog.papers([],{},identifiers={'doi:10.1111/example'}),[])

    def test_status_change_retires_the_brief(self):
        self.add('N-000309','question')
        self.add('N-001398','hypothesis','superseded')
        self.g.finish()
        self.assertNotIn('guide',self.g.records['N-000309'][5])
        self.assertEqual(self.g.records['N-001398'][5]['outcome'],'superseded')

    def test_trial_api_is_canonical_and_files_stay_distinct(self):
        self.add('T-NCT04488601','study')
        url='https://clinicaltrials.gov/api/v2/studies/NCT04488601'
        self.g.citation('W-1','cites',dict(url=url))
        for name in ['a.csv','b.csv']:
            self.g.citation('W-1','used',dict(url='https://example.org/'+name))
        self.g.finish()
        self.assertEqual(self.g.edges['W-1','cites','T-NCT04488601'],[dict(url=url)])
        self.assertEqual(len([v for v in self.g.records.values() if v[0]=='source']),2)

    def test_guide_status_escapes_text(self):
        from knowledge_views import entry
        data=dict(record=dict(id='C-1',kind='claim',title='Title',status='agent_accepted',
                   summary='<script>no</script>',url='https://example.org/',metadata=dict(
                       hypothesis='N-2',outcome='falsified',task_type='hypothesize')),
                   links=dict(items=[],offset=0,next_offset=None))
        page=entry(data)
        self.assertIn('Prediction falsified',page)
        self.assertIn('Submission review',page)
        self.assertNotIn('<script>',page)
        self.assertIn('/knowledge?id=N-2',page)

    def test_goals_follow_evidence_without_crossing_between_questions(self):
        self.add('G-measure','goal',position=0)
        self.add('G-causes','goal',position=1)
        self.add('N-000306','question',goal_tags=['measure'])
        self.add('N-000327','question',goal_tags=['causes'])
        self.add('N-900000','question',goal_tags=['retired-goal'])
        self.add('W-1','submission')
        self.add('D-1','dataset')
        self.add('D-2','dataset')
        self.g.link('N-000306','depends_on','N-000327')
        self.g.link('W-1','addresses','N-000306')
        self.g.link('W-1','used','D-1')
        self.g.link('N-000327','related_dataset','D-1')
        self.g.finish()
        def goals(key):
            return self.g.records[key][5].get('goals',[])
        self.assertEqual(goals('N-000306'),['measure'])
        self.assertEqual(goals('N-000327'),['causes'])
        self.assertEqual(goals('N-900000'),[])
        self.assertEqual(goals('W-1'),['measure'])
        self.assertEqual(goals('D-1'),['measure','causes'])
        self.assertEqual(goals('D-2'),[])

    def test_compressed_views_preserve_html_and_fragment_data(self):
        import gzip
        import json
        from unittest.mock import Mock
        handler=Mock()
        body='<p>Research → trials</p>'*100
        for encoding,compress in [('gzip, br',True),('gzip;q=0',False),('',False)]:
            handler.headers={'Accept-Encoding':encoding}
            for partial in [True,False]:
                api.send_view(handler,body,partial)
                code,data,mime,headers=handler.send.call_args.args
                self.assertEqual(headers['Vary'],'Accept-Encoding')
                self.assertEqual(headers.get('Content-Encoding')=='gzip',compress)
                self.assertEqual(code,200)
                self.assertTrue(mime.startswith('application/json' if partial else 'text/html'))
                raw=(gzip.decompress(data) if compress else data).decode()
                self.assertEqual(json.loads(raw)['html'] if partial else raw,body)
