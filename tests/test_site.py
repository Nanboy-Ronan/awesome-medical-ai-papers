"""Check published crawl paths, structured data, and project-subpath URLs."""

import json
import struct
from pathlib import Path
import sys
import tempfile
import unittest
from urllib.parse import urlparse, unquote
import xml.etree.ElementTree as ET

from bs4 import BeautifulSoup

sys.path.insert(0,str(Path(__file__).resolve().parents[1]/"scripts"))
from build_site import Site, load_csv, ROOT, slug
from paper_index.pipeline import read_readme
from paper_index.sources import key


class CatalogSite(unittest.TestCase):
    def test_current_catalog_includes_reviewed_history_and_keeps_study_cohort(self):
        site = Site()
        identities = {(r['venue'], r['year'], key(r['title'])) for r in site.rows}
        self.assertEqual(identities, {(r['venue'], r['year'], key(r['title'])) for r in read_readme(ROOT / 'README.md')})
        self.assertIn(2022, site.years)
        self.assertTrue(any(r['venue'] == 'KDD' and r['year'] == 2026 for r in site.rows))
        study = load_csv(ROOT / 'reports/analysis/medical_papers.csv')
        study_keys = {(r['venue'], int(r['year']), key(r['title'])) for r in study}
        self.assertTrue(study_keys <= identities)
        self.assertEqual(len(study), site.summary['curated_papers'])
        self.assertTrue(all(year in (2023, 2024, 2025) for _, year, _ in study_keys))

    def test_all_internal_paths_resolve_and_titles_are_unique(self):
        with tempfile.TemporaryDirectory() as directory:
            out=Path(directory)
            site=Site(output=out)
            site.build()
            titles=[]
            anchors = {}
            for page in out.rglob("*.html"):
                doc=BeautifulSoup(page.read_text(),"html.parser")
                titles.append(doc.title.string)
                self.assertTrue(doc.find("h1"))
                self.assertEqual(doc.select_one('.repo-cta a')["href"],site.repo)
                self.assertEqual(len(doc.select('link[rel="canonical"]')),1)
                self.assertTrue(doc.select_one('meta[name="description"]')["content"])
                for node in doc.select("[href], [src]"):
                    url=node.get("href",node.get("src",""))
                    if url.startswith(site.base):
                        relative=unquote(url[len(site.base):].split("#")[0].split("?")[0])
                        target=out/relative
                        if target.is_dir():target=target/"index.html"
                        self.assertTrue(target.exists(),f"{page.name}: {url}")
                        fragment = unquote(urlparse(url).fragment)
                        if fragment:
                            if target not in anchors:
                                linked = BeautifulSoup(target.read_text(), 'html.parser')
                                anchors[target] = {node['id'] for node in linked.select('[id]')}
                            self.assertIn(fragment, anchors[target], f"Broken fragment: {url}")
                for schema in doc.select('script[type="application/ld+json"]'):
                    self.assertEqual(json.loads(schema.string)["@context"],"https://schema.org")
            self.assertEqual(len(titles),len(set(titles)))
            sitemap=ET.parse(out/"sitemap.xml")
            self.assertTrue(all(n.text.startswith(site.base) for n in sitemap.findall(".//{*}loc")))
            sitemap_urls = [n.text for n in sitemap.findall('.//{*}loc')]
            public_pages = [p for p in out.rglob('*.html') if p.name != '404.html']
            self.assertEqual(len(sitemap_urls), len(set(sitemap_urls)))
            self.assertEqual(set(sitemap_urls), {BeautifulSoup(p.read_text(), 'html.parser').select_one('link[rel="canonical"]')['href'] for p in public_pages})
            self.assertNotIn(site.url('404.html'), [n.text for n in sitemap.findall('.//{*}loc')])
            missing = BeautifulSoup((out/'404.html').read_text(), 'html.parser')
            self.assertIn('noindex', missing.select_one('meta[name="robots"]')['content'])
            conference=BeautifulSoup((out/"conferences/cvpr/index.html").read_text(),"html.parser")
            self.assertEqual(len(conference.select("article.paper")),sum(r["venue"]=="CVPR" for r in site.rows))
            self.assertEqual(len(json.loads((out/"data/papers.json").read_text())),len(site.rows))
            homepage=BeautifulSoup((out/"index.html").read_text(),"html.parser")
            social = site.config['social_image']
            image_path = out/social['path']
            width, height = struct.unpack('>II', image_path.read_bytes()[16:24])
            self.assertEqual((width, height), (social['width'], social['height']))
            self.assertEqual(homepage.select_one('meta[property="og:image"]')['content'], site.url(social['path']))
            self.assertEqual(int(homepage.select_one('meta[property="og:image:width"]')['content']), width)
            self.assertEqual(int(homepage.select_one('meta[property="og:image:height"]')['content']), height)
            self.assertEqual([n.get_text() for n in homepage.select('#presentation option')],
                             ["All papers", "Oral", "Spotlight", "Highlight"])
            self.assertEqual({n.get_text() for n in homepage.select('#method option')[1:]},
                             {m for r in site.rows for m in r['methods']})
            for venue, year in site.edition_pages:
                path = site.edition_path(venue, year)
                doc = BeautifulSoup((out/path/'index.html').read_text(), 'html.parser')
                expected = [r for r in site.rows if r['venue'] == venue and r['year'] == year]
                self.assertEqual(len(doc.select('article.paper')), len(expected))
                schema = json.loads(doc.select_one('script[type="application/ld+json"]').string)
                self.assertEqual(schema['mainEntity']['numberOfItems'], len(expected))
                self.assertEqual({r['item']['url'] for r in schema['mainEntity']['itemListElement']},
                                 {r['url'] for r in expected})
                download = load_csv(out/f'data/conferences/{slug(venue)}-{year}.csv')
                self.assertEqual({r['id'] for r in download}, {r['id'] for r in expected})
            for method in {m for r in site.rows for m in r['methods']}:
                doc = BeautifulSoup((out/f'methods/{slug(method)}/index.html').read_text(), 'html.parser')
                self.assertEqual(len(doc.select('article.paper')), sum(method in r['methods'] for r in site.rows))
            guide = json.loads((ROOT/'data/science_review.json').read_text())
            doc = BeautifulSoup((out/'reading-guide/index.html').read_text(), 'html.parser')
            self.assertEqual(len(doc.select('article.reading-note')), len(guide['papers']))
            for paper in guide['papers']:
                note = doc.find(id=slug(paper['id']))
                self.assertIsNotNone(note)
                self.assertIn(paper['finding'], note.get_text())
                self.assertIn(paper['scope'], note.get_text())
                if paper.get('pdf_url'):
                    self.assertTrue(note.find('a', href=paper['pdf_url']))


if __name__=="__main__":
    unittest.main()
