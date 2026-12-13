"""Parse bulk abstracts and verify joins against existing catalog membership."""

from collections import defaultdict
import re
import xml.etree.ElementTree as ET

import yaml

from .pipeline import canonical_url, is_paper_url
from .sources import FetchError, Paper, clean, key, soup

PMLR_VOLUMES = {2022: 162, 2023: 202, 2024: 235, 2025: 267, 2026: 306}
ACM_TRACKS = {
    "Keynote Talks": "keynote",
    "Research Track Full Papers": "research",
    "ADS Track Papers": "applied-data-science",
    "Applied Data Track Full Papers": "applied-data-science",
    "Health Day Papers": "health-day",
    "Tutorial Overviews": "tutorial",
    "Hands On Tutorials": "tutorial",
    "Lecture Style Tutorials": "tutorial",
    "Workshop Summaries": "workshop-summary",
}
OAI = {"o": "http://www.openarchives.org/OAI/2.0/",
       "dc": "http://purl.org/dc/elements/1.1/"}


def parse_pmlr_yaml(document, source, year):
    records = yaml.load(document, Loader=getattr(yaml, "CBaseLoader", yaml.BaseLoader))
    if not isinstance(records, list):
        raise FetchError(f"Unexpected PMLR metadata at {source}")
    papers = []
    prefix = f"https://proceedings.mlr.press/v{PMLR_VOLUMES[year]}/"
    for row in records:
        url = row.get("URL", "").replace("http://", "https://")
        if not url.startswith(prefix) or not row.get("title"):
            raise FetchError(f"PMLR volume or title mismatch at {source}")
        abstract = clean(row.get("abstract", ""))
        authors = [clean(" ".join((a.get("given", ""), a.get("family", ""))))
                   for a in row.get("author", [])]
        papers.append(Paper("ICML", year, clean(row["title"]), url, authors=authors,
                            abstract=abstract, abstract_source=source if abstract else "", sources=[source]))
    return papers


def parse_acm_toc(document, source, year):
    container = soup(document).select_one("#DLcontent")
    if container is None:
        raise FetchError(f"Missing ACM contents at {source}")
    papers = []
    track = None
    for heading in container.find_all(["h2", "h3"], recursive=False):
        if heading.name == "h2":
            label = clean(heading.get_text(" ")).removeprefix("SESSION: ")
            if label not in ACM_TRACKS:
                raise FetchError(f"Unknown ACM section {label!r} at {source}")
            track = ACM_TRACKS[label]
            continue
        anchor = heading.select_one("a.DLtitleLink[href]")
        if not track or anchor is None:
            raise FetchError(f"Unclassified contents entry at {source}")
        doi = re.search(r"10\.1145/[\d.]+", anchor["href"])
        if doi is None:
            raise FetchError(f"Missing ACM paper DOI at {source}")
        authors, abstract = [], ""
        for node in heading.next_siblings:
            if getattr(node, "name", None) in ("h2", "h3"):
                break
            classes = getattr(node, "get", lambda *_: [])("class", [])
            if "DLauthors" in classes:
                authors = [clean(a.get_text(" ")) for a in node.select("li")]
            if "DLabstract" in classes:
                abstract = clean(node.get_text(" "))
        papers.append(Paper("KDD", year, clean(anchor.get_text(" ")),
                            f"https://doi.org/{doi[0]}", track, authors, abstract,
                            source if abstract else "", [source]))
    if not papers or len({p.url for p in papers}) != len(papers):
        raise FetchError(f"Empty or duplicate ACM contents at {source}")
    return papers


def parse_aaai_oai(document, source):
    root = ET.fromstring(document)
    errors = root.findall("o:error", OAI)
    if errors:
        raise FetchError(f"OAI response errors at {source}: " + "; ".join(e.text or "" for e in errors))
    records = root.findall(".//o:record", OAI)
    papers = []
    for record in records:
        header = record.find("o:header", OAI)
        if header is None or header.attrib.get("status") == "deleted":
            continue
        title = clean(record.findtext(".//dc:title", namespaces=OAI))
        identifiers = [n.text or "" for n in record.findall(".//dc:identifier", OAI)]
        url = next((u for u in identifiers if re.fullmatch(
            r"https?://ojs\.aaai\.org/index\.php/AAAI/article/view/\d+", u)), "")
        publication = " ".join(n.text or "" for n in record.findall(".//dc:source", OAI))
        edition = re.search(r"\bAAAI-(\d{2})\b", publication)
        date = record.findtext(".//dc:date", "", OAI)
        year = 2000 + int(edition[1]) if edition else int(date[:4]) if date[:4].isdigit() else 0
        if year < 2022 or year > 2026:
            continue
        if not title or not url:
            raise FetchError(f"Missing AAAI title or article identifier at {source}")
        descriptions = record.findall(".//dc:description", OAI)
        english = [n for n in descriptions if n.attrib.get("{http://www.w3.org/XML/1998/namespace}lang", "en").startswith("en")]
        abstract = clean(soup(" ".join("".join(n.itertext()) for n in english)).get_text(" "))
        authors = [clean(n.text or "") for n in record.findall(".//dc:creator", OAI)]
        papers.append(Paper("AAAI", year, title, url, authors=authors, abstract=abstract,
                            abstract_source=source if abstract else "", sources=[source]))
    token = root.find(".//o:resumptionToken", OAI)
    return papers, len(records), (token.text or "").strip() if token is not None else "", dict(token.attrib) if token is not None else {}


def merge_metadata(papers, metadata, *, update_tracks=False, verified_aliases=None):
    by_title = {(p.venue, p.year, key(p.title)): p for p in papers}
    by_url = defaultdict(list)
    for paper in papers:
        for url in [paper.url, *paper.alternate_urls]:
            if is_paper_url(url):
                by_url[(paper.venue, paper.year, canonical_url(url))].append(paper)
    result = {"matched": 0, "abstracts_added": 0, "unmatched": 0, "links_resolved": 0,
              "title_conflicts": [], "title_corrections": [], "track_changes": []}
    for row in metadata:
        candidates = by_url.get((row.venue, row.year, canonical_url(row.url)), [])
        paper = by_title.get((row.venue, row.year, key(row.title)))
        proof = (verified_aliases or {}).get(row.url, {})
        if paper is None and not candidates and proof.get("source_title") == row.title and proof.get("source") in row.sources:
            verified = by_title.get((row.venue, row.year, key(proof.get("catalog_title", ""))))
            if verified is not None:
                candidates = [verified]
        if candidates and not any(key(p.title) == key(row.title) for p in candidates):
            candidate = candidates[0] if len(candidates) == 1 else None
            verified_typo = bool(candidate and proof.get("source_title") == row.title
                                 and proof.get("catalog_title") == candidate.title
                                 and proof.get("source") in row.sources)
            prefix, separator, _ = row.title.partition(":")
            restored_subtitle = bool(candidate and update_tracks and separator
                                     and key(prefix) == key(candidate.title)
                                     and row.url.startswith("https://doi.org/10.1145/"))
            adopt_verified_title = verified_typo and proof.get("canonical_title") == row.title
            if restored_subtitle or adopt_verified_title:
                old_id, old_title = candidate.identity, candidate.title
                candidate.title = row.title
                by_title[(candidate.venue, candidate.year, key(candidate.title))] = candidate
                result["title_corrections"].append({"old_id": old_id, "id": candidate.identity,
                                                     "old_title": old_title, "title": candidate.title,
                                                     "url": row.url, "source": row.sources[0],
                                                     "reason": proof["reason"] if adopt_verified_title else "Official proceedings contents restores the subtitle omitted from the registry title field"})
            if verified_typo or restored_subtitle:
                paper = candidate
            else:
                result["title_conflicts"].append({"source_title": row.title, "url": row.url,
                                                   "catalog_titles": [p.title for p in candidates]})
                continue
        if paper is None:
            result["unmatched"] += 1
            continue
        if candidates and paper not in candidates:
            result["title_conflicts"].append({"source_title": row.title, "url": row.url,
                                               "catalog_titles": [p.title for p in candidates]})
            continue
        result["matched"] += 1
        if row.abstract and not paper.abstract:
            paper.abstract, paper.abstract_source = row.abstract, row.abstract_source
            result["abstracts_added"] += 1
        if not paper.authors:
            paper.authors = row.authors
        if is_paper_url(row.url) and not is_paper_url(paper.url):
            paper.alternate_urls.append(paper.url)
            paper.url = row.url
            result["links_resolved"] += 1
        paper.sources = sorted(set(paper.sources + row.sources))
        paper.alternate_urls = sorted(set(paper.alternate_urls + row.alternate_urls + [row.url]) - {paper.url})
        if update_tracks and paper.track != row.track:
            result["track_changes"].append({"id": paper.identity, "title": paper.title,
                                            "old_track": paper.track, "track": row.track, "source": row.sources[0]})
            paper.track = row.track
    return result


def parse_openalex(document, source, requested):
    """Recover supplemental abstracts only for verified catalog DOI/title pairs."""
    import json
    obj = json.loads(document)
    results = obj.get("results")
    if not isinstance(results, list):
        raise FetchError(f"Unexpected OpenAlex response at {source}")
    by_doi = {canonical_url(p.url).casefold(): p for p in requested}
    papers, rejected, seen, year_differences = [], [], set(), []
    for row in results:
        doi = canonical_url(row.get("doi") or "").casefold()
        paper = by_doi.get(doi)
        if paper is None or doi in seen:
            raise FetchError(f"Unexpected or duplicate OpenAlex DOI: {doi}")
        seen.add(doi)
        if key(row.get("title") or "") != key(paper.title):
            rejected.append({"id": paper.identity, "doi": doi, "reason": "title mismatch",
                             "source_title": row.get("title")})
            continue
        if row.get("publication_year") != paper.year:
            year_differences.append({"id": paper.identity, "catalog_year": paper.year,
                                     "provider_year": row.get("publication_year")})
        inverted = row.get("abstract_inverted_index")
        if not inverted:
            continue
        positions = {}
        for word, offsets in inverted.items():
            for offset in offsets:
                if type(offset) is not int or offset < 0 or offset in positions:
                    raise FetchError(f"Invalid OpenAlex abstract positions for {doi}")
                positions[offset] = word
        if set(positions) != set(range(len(positions))):
            raise FetchError(f"Noncontiguous OpenAlex abstract positions for {doi}")
        abstract = clean(" ".join(positions[i] for i in range(len(positions))))
        papers.append(Paper(paper.venue, paper.year, paper.title, paper.url,
                            abstract=abstract, abstract_source=source, sources=[source]))
    return papers, {"returned": len(results), "missing_dois": sorted(set(by_doi) - seen),
                    "title_conflicts": rejected, "provider_year_differences": year_differences}
