import unittest
from unittest.mock import patch

import aging_catalog
import knowledge as kb
from catalog_links import resource_id

SEARCH = 'https://www.ebi.ac.uk/europepmc/webservices/rest/search?query='
LOOKUP = (SEARCH + '%28EXT_ID%3A34594039+OR+EXT_ID%3A39024449+OR+EXT_ID%3A39256582%29'
          '+AND+SRC%3AMED&format=json&pageSize=1000&resultType=core')
PUBMED = 'https://pubmed.ncbi.nlm.nih.gov/'


class CitationQueries(unittest.TestCase):
    def test_batch_is_three_papers_with_original_provenance(self):
        graph = kb.Graph()
        item = dict(url=LOOKUP, read='abstract', note='Study abstracts')
        graph.citation('W-000036', 'cites', item)
        graph.citation('W-000036', 'cites', item)
        graph.citation('W-000036', 'cites', dict(url=PUBMED+'34594039/'))
        ids = ['34594039', '39024449', '39256582']
        self.assertEqual(set(graph.records), {resource_id(PUBMED+i+'/') for i in ids})
        self.assertEqual(len(graph.edges), 3)
        former = 'R-f6f6849bbbead240e12ea720'
        self.assertEqual(resource_id(LOOKUP), former)
        for i in ids:
            evidence = graph.edges['W-000036', 'cites', resource_id(PUBMED+i+'/')]
            self.assertEqual(evidence[0], dict(item, lookup_id=former))
            self.assertEqual(len(evidence), 2 if i=='34594039' else 1)
        self.assertNotIn('lookup_id', item)
        result = dict(uids=ids, **{i:dict(title='Study '+i, source='Journal', pubdate='2026') for i in ids})
        with patch.object(aging_catalog, 'fetch', return_value={'result':result}) as fetch, \
                patch.object(aging_catalog.time, 'sleep'):
            rows = aging_catalog.papers([], {}, graph.cited_pmids())
        self.assertEqual(fetch.call_args.kwargs['id'], ','.join(ids))
        aging_catalog.attach(graph, {'PubMed':rows}, {})
        for i in ids:
            row = graph.records[resource_id(PUBMED+i+'/')]
            self.assertEqual(row[:2], ('paper','Study '+i))
            self.assertIn('Journal', row[2])

    def test_search_does_not_assert_citations(self):
        for url in (SEARCH+'aging', SEARCH+'EXT_ID:123+AND+NOT+EXT_ID:456',
                    SEARCH+'EXT_ID:123+AND+SRC:PAT', SEARCH+'EXT_ID:123&query=other',
                    'https://eutils.ncbi.nlm.nih.gov/entrez/eutils/esearch.fcgi?db=pubmed&term=aging',
                    'https://clinicaltrials.gov/api/v2/studies?query.term=aging',
                    'https://www.ebi.ac.uk/chembl/api/data/activity.json?limit=1',
                    'https://www.encodeproject.org/search/?type=Experiment',
                    'https://longevidence.org/api/kb/search?q=aging'):
            with self.subTest(url=url):
                graph = kb.Graph()
                graph.citation('W-1','used',dict(url=url))
                self.assertFalse(graph.records)
                self.assertFalse(graph.edges)

    def test_specific_lookups_and_resources(self):
        graph = kb.Graph()
        graph.citation('W-1','used',dict(url=SEARCH+'EXT_ID:123+AND+SRC:MED'))
        graph.citation('W-1','used',dict(url=SEARCH+'PMCID:PMC987'))
        graph.citation('W-1','used',dict(url='https://eutils.ncbi.nlm.nih.gov/entrez/eutils/efetch.fcgi?db=pubmed&id=123,456'))
        self.assertEqual({r[1] for r in graph.records.values()}, {'pmid:123','pmid:456','pmcid:PMC987'})
        self.assertEqual(len(graph.edges['W-1','used',resource_id(PUBMED+'123/')]), 2)
        for url in ('https://example.org/study?id=1', 'https://example.org/study?id=2',
                    'https://www.ncbi.nlm.nih.gov/geo/query/acc.cgi?acc=GSE123&targ=gsm&view=brief',
                    'https://www.ncbi.nlm.nih.gov/sra?term=SRP123',
                    'https://clinicaltrials.gov/api/v2/studies/NCT123?format=json'):
            graph.citation('W-1','used',dict(url=url))
            self.assertEqual(graph.records[resource_id(url)][3], url)
        self.assertEqual(len(graph.records), 8)

    def test_bookmark_shows_resolved_publications(self):
        import knowledge_views
        from unittest.mock import Mock
        db = Mock()
        db.execute.return_value.fetchone.return_value = None
        db.execute.return_value.fetchall.return_value = [
            dict(id='R-1', title='A paper', kind='paper', status='referenced', summary='Journal')]
        html = knowledge_views.browser(db, {'id':resource_id(LOOKUP)}, '')
        self.assertIn('A paper', html)
        self.assertIn('/knowledge?id=R-1', html)
        db.execute.return_value.fetchall.return_value = []
        with self.assertRaises(LookupError):
            knowledge_views.browser(db, {'id':resource_id(LOOKUP)}, '')

    def test_catalogue_search_does_not_create_a_resource(self):
        graph = kb.Graph()
        url = SEARCH+'aging'
        graph.claims(dict(type='catalogue',id=1,program_id='age',status='submitted',question_id=1),
                     dict(resources=[dict(kind='paper',name='Study',url=url,source=url,finding='Finding')]),
                     'W-000001','https://longevidence.org/challenge')
        self.assertEqual(list(graph.records), ['C-000001-1'])
        self.assertEqual(graph.records['C-000001-1'][5]['resource'], 'Study')

    def test_geo_views_stay_distinct_without_raw_parameters(self):
        graph = kb.Graph()
        base = 'https://www.ncbi.nlm.nih.gov/geo/query/acc.cgi?acc=GSE123&targ='
        for options in ('self&form=text&view=full', 'gsm&form=text&view=brief'):
            graph.citation('W-1','used',dict(url=base+options))
        titles = {r[1] for r in graph.records.values()}
        self.assertEqual(len(titles), 2)
        self.assertTrue(all('GSE123' in title and '?' not in title for title in titles))
