"""Verify enrichment identity guards, provenance, and metadata loss recovery."""
import hashlib
import json
from pathlib import Path
import sys
import tempfile
import unittest
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'scripts'))
from paper_index.enrichment import merge_metadata, parse_pmlr_yaml, parse_acm_toc, parse_aaai_oai, parse_openalex
from paper_index.pipeline import crossref_abstract, review_is_stale
from paper_index.sources import Paper, FetchError, publication_status
from paper_index.research import eligible
from enrich_catalog import collect_aaai, collect_pages, collect_kdd2024, collect_title_corrections
from sample_scope_audit import select_sample


class EnrichmentTests(unittest.TestCase):
    def test_pmlr_yaml_names_and_volume_validation(self):
        document = '''- URL: http://proceedings.mlr.press/v162/x22.html
  title: Clinical study
  author:
    - given: No
      family: Null
  abstract: Full abstract
'''
        rows = parse_pmlr_yaml(document, 'yaml', 2022)
        self.assertEqual(rows[0].authors, ['No Null'])
        self.assertEqual(rows[0].abstract_source, 'yaml')
        with self.assertRaises(FetchError):
            parse_pmlr_yaml(document, 'yaml', 2023)

    def test_acm_sections_do_not_turn_tutorials_into_research(self):
        page = '''<div id="DLcontent"><h2>SESSION: Research Track Full Papers</h2>
<h3><a class="DLtitleLink" href="https://dl.acm.org/doi/10.1145/1.2">Study: Subtitle</a></h3>
<ul class="DLauthors"><li>A B</li></ul><div class="DLabstract">An abstract.</div>
<h2>SESSION: Tutorial Overviews</h2>
<h3><a class="DLtitleLink" href="https://dl.acm.org/doi/10.1145/1.3">Overview</a></h3></div>'''
        rows = parse_acm_toc(page, 'toc', 2022)
        self.assertEqual([r.track for r in rows], ['research', 'tutorial'])
        self.assertEqual(rows[0].authors, ['A B'])
        self.assertEqual(rows[0].abstract, 'An abstract.')
        with self.assertRaises(FetchError):
            parse_acm_toc(page.replace('Tutorial Overviews', 'Mystery section'), 'toc', 2022)

    def test_doi_verified_subtitle_and_membership(self):
        p = Paper('KDD', 2022, 'Study', 'https://doi.org/10.1145/1.2')
        old = p.identity
        meta = Paper('KDD', 2022, 'Study: Subtitle', p.url, 'research', abstract='Full abstract', abstract_source='toc', sources=['toc'])
        result = merge_metadata([p], [meta, Paper('KDD', 2022, 'Unknown', 'https://doi.org/10.1145/1.3')], update_tracks=True)
        self.assertEqual(p.title, meta.title)
        self.assertEqual(result['title_corrections'][0]['old_id'], old)
        self.assertEqual(result['unmatched'], 1)
        self.assertEqual(p.abstract_source, 'toc')
        result = merge_metadata([p], [Paper('KDD', 2022, 'Wrong title', p.url, abstract='Wrong')])
        self.assertEqual(len(result['title_conflicts']), 1)
        self.assertEqual(p.abstract, 'Full abstract')

    def test_explicit_title_proof_promotes_shared_link(self):
        p = Paper('KDD', 2023, 'Old title', 'https://kdd.org/list/')
        meta = Paper('KDD', 2023, 'Correct title', 'https://doi.org/10.1145/1.2', sources=['toc'])
        proof = {meta.url: {'catalog_title': p.title, 'source_title': meta.title, 'canonical_title': meta.title, 'source': 'toc', 'reason': 'Authors verified'}}
        result = merge_metadata([p], [meta], verified_aliases=proof)
        self.assertEqual(result['links_resolved'], 1)
        self.assertEqual(p.title, meta.title)
        self.assertIn('https://kdd.org/list/', p.alternate_urls)

    def test_oai_publication_year_deleted_records_and_partial_failure(self):
        xml = '''<OAI-PMH xmlns="http://www.openarchives.org/OAI/2.0/" xmlns:dc="http://purl.org/dc/elements/1.1/"><ListRecords>
<record><header/><metadata><dc:dc><dc:title>Study</dc:title><dc:source>AAAI-22</dc:source><dc:date>2023-01-01</dc:date><dc:identifier>https://ojs.aaai.org/index.php/AAAI/article/view/1</dc:identifier><dc:description>Full abstract</dc:description></dc:dc></metadata></record>
<record><header status="deleted"/></record><resumptionToken cursor="0" completeListSize="4">continue</resumptionToken></ListRecords></OAI-PMH>'''
        rows, count, token, attrs = parse_aaai_oai(xml, 'oai')
        self.assertEqual((len(rows), rows[0].year, count, token), (1, 2022, 2, 'continue'))
        class Client:
            def get(self, url):
                if 'resumptionToken=' in url:
                    raise FetchError('HTTP 500')
                return xml
        rows, diagnostics = collect_aaai(Client())
        self.assertEqual(len(rows), 1)
        self.assertEqual(diagnostics['status'], 'partial')
        self.assertEqual(diagnostics['enumerated_records'], 2)
        with self.assertRaises(FetchError):
            parse_aaai_oai('<OAI-PMH xmlns="http://www.openarchives.org/OAI/2.0/"><error>bad token</error></OAI-PMH>', 'oai')

    def test_supplemental_doi_title_and_inverted_abstract_validation(self):
        p = Paper('KDD', 2025, 'Clinical study', 'https://doi.org/10.1145/1.2')
        row = {'doi': p.url, 'title': p.title, 'publication_year': 2024, 'abstract_inverted_index': {'Patient': [0], 'study': [1]}}
        rows, _ = parse_openalex(json.dumps({'results': [row]}), 'openalex', [p])
        self.assertEqual((rows[0].abstract, rows[0].year), ('Patient study', 2025))
        rows, report = parse_openalex(json.dumps({'results': [{**row, 'title': 'Wrong'}]}), 'openalex', [p])
        self.assertFalse(rows)
        self.assertEqual(len(report['title_conflicts']), 1)
        for index in ({'A': [1]}, {'A': [0], 'B': [0]}):
            with self.assertRaises(FetchError):
                parse_openalex(json.dumps({'results': [{**row, 'abstract_inverted_index': index}]}), 'openalex', [p])

    def test_reviewed_rendered_title_requires_exact_primary_evidence(self):
        paper = Paper('ACL', 2024, r'\textit{GeoHard}', 'https://aclanthology.org/2024.findings-acl.1/')
        proof = {paper.url: {'catalog_title': paper.title, 'source_title': 'GeoHard', 'canonical_title': 'GeoHard', 'source': paper.url, 'reason': 'Verified rendered title'}}
        class Client:
            def get(self, url): return '<meta name="citation_title" content="GeoHard">'
        rows = collect_title_corrections(Client(), [paper], proof)
        result = merge_metadata([paper], rows, verified_aliases=proof)
        self.assertEqual(paper.title, 'GeoHard')
        self.assertEqual(len(result['title_corrections']), 1)
        proof[paper.url]['source_title'] = 'Unverified variant'
        with self.assertRaises(FetchError):
            collect_title_corrections(Client(), [paper], proof)

    def test_publisher_title_revision_checks_authors_and_doi(self):
        paper = Paper('KDD', 2026, 'Accepted title', 'https://doi.org/10.1145/1.2', authors=['A B (Institute)', 'C D (Institute)'])
        source = 'https://api.crossref.org/works/10.1145/1.2'
        proof = {paper.url: {'catalog_title': paper.title, 'source_title': 'Final title', 'canonical_title': 'Final title', 'source': source, 'reason': 'DOI and authors verified'}}
        metadata = {'DOI': '10.1145/1.2', 'title': ['Final title'], 'author': [{'given': 'A', 'family': 'B'}, {'given': 'C', 'family': 'D'}]}
        class Client:
            def get(self, url): return json.dumps({'message': metadata})
        rows = collect_title_corrections(Client(), [paper], proof)
        merge_metadata([paper], rows, verified_aliases=proof)
        self.assertEqual(paper.title, 'Final title')
        metadata['DOI'] = '10.1145/other'
        with self.assertRaises(FetchError):
            collect_title_corrections(Client(), [paper], proof)

    def test_explicit_source_withdrawal_is_visible_and_not_eligible(self):
        paper = {'venue': 'KDD', 'year': 2026, 'title': '**WITHDRAWN/New SUBMISSION ID -- Old title', 'track': 'applied-data-science'}
        self.assertEqual(publication_status(paper['title']), 'withdrawn')
        self.assertFalse(eligible(paper))
        self.assertEqual(publication_status('Ordinary published title'), 'listed')
        self.assertTrue(eligible({**paper, 'title': 'Ordinary published title'}))

    def test_verified_openalex_page_report_replays_json_and_checksum(self):
        paper = Paper('KDD', 2024, 'Study', 'https://doi.org/10.1145/1.2')
        source = 'https://api.openalex.org/works?filter=doi:10.1145/1.2'
        body = json.dumps({'results': [{'doi': paper.url, 'title': paper.title, 'publication_year': 2024, 'abstract_inverted_index': {'Patient': [0], 'data': [1]}}]})
        class Client:
            def get(self, url): return body
        with tempfile.TemporaryDirectory() as d:
            path = Path(d) / 'report.json'
            path.write_text(json.dumps({'verified': [{**paper.to_dict(), 'source': source, 'abstract_sha256': hashlib.sha256(b'Patient data').hexdigest()}]}))
            self.assertEqual(collect_pages(Client(), path)[0].abstract, 'Patient data')
            self.assertFalse(collect_pages(Client(), path, venues=['ACL']))
            altered = json.loads(path.read_text()); altered['verified'][0]['abstract_sha256'] = 'incorrect'
            path.write_text(json.dumps(altered))
            with self.assertRaises(FetchError):
                collect_pages(Client(), path)

    def test_kdd2024_resolves_only_verified_volume_title_and_authors(self):
        paper = Paper('KDD', 2024, 'Study', 'https://kdd.org/catalog/', authors=['A B (Institute)', 'C D (University)'])
        metadata = {'DOI': '10.1145/3637528.1', 'title': ['<i>Study</i>'], 'author': [{'given': 'A', 'family': 'B'}, {'given': 'C', 'family': 'D'}], 'published': {'date-parts': [[2024, 8, 24]]}}
        class Client:
            def get(self, url):
                return json.dumps({'message': {'type': 'proceedings', 'ISBN': ['9798400704901']}} if '?' not in url else {'message': {'items': [metadata], 'total-results': 1}})
        rows = collect_kdd2024(Client(), [paper])
        self.assertEqual(rows[0].url, 'https://doi.org/10.1145/3637528.1')
        metadata['author'][0]['family'] = 'Unknown'
        self.assertFalse(collect_kdd2024(Client(), [paper]))

    def test_audit_sample_is_order_independent_and_keeps_missing_abstracts(self):
        class Rules:
            def screen(self, paper): return {'decision': 'not_flagged'}
        papers = [Paper('CVPR', 2022, 'A', 'a'), Paper('CVPR', 2022, 'B', 'b'), Paper('ICML', 2023, 'C', 'c')]
        first, populations = select_sample(papers, Rules(), {}, set(), 'seed', 1)
        second, _ = select_sample(list(reversed(papers)), Rules(), {}, set(), 'seed', 1)
        self.assertEqual([p.identity for p in first], [p.identity for p in second])
        self.assertEqual(len(first), 2)
        self.assertFalse(any(p.abstract for p in first))
        self.assertEqual(sum(r['unflagged_population'] for r in populations), 3)

    def test_crossref_title_subtitle_and_stale_abstract(self):
        p = Paper('KDD', 2022, 'Study: Subtitle', 'https://doi.org/10.1145/1.2')
        obj = {'DOI': '10.1145/1.2', 'title': ['Study'], 'subtitle': ['Subtitle'], 'abstract': '<p>Patient data</p>'}
        document = json.dumps({'message': obj})
        self.assertEqual(crossref_abstract(document, p), 'Patient data')
        with self.assertRaises(FetchError):
            crossref_abstract(json.dumps({'message': {**obj, 'DOI': '10.1145/1.3'}}), p)
        review = {**p.to_dict(), 'abstract_sha256': hashlib.sha256(b'Patient data').hexdigest()}
        self.assertFalse(review_is_stale(review, {**p.to_dict(), 'abstract': 'Patient data'}))
        self.assertTrue(review_is_stale(review, {**p.to_dict(), 'abstract': 'Changed'}))
        with tempfile.TemporaryDirectory() as d:
            path = Path(d) / 'report.json'
            path.write_text(json.dumps({'verified': [{**p.to_dict(), 'source': 'https://api.crossref.org/works/10.1145/1.2', 'abstract_sha256': review['abstract_sha256']}]}))
            class Client:
                def get(self, url): return document
            self.assertEqual(collect_pages(Client(), path)[0].abstract, 'Patient data')

if __name__ == '__main__':
    unittest.main()
