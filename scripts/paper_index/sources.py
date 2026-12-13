"""Source-specific parsers. Membership comes from complete official catalogs.

Virtual conference exports supplement abstracts, but do not silently add papers
absent from proceedings. ICLR 2023 has no proceedings.iclr.cc catalog; its
official accepted-presentation export is the explicitly reported fallback.
"""

from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass, field, asdict
from datetime import datetime, timezone
import hashlib
import html
import json
from pathlib import Path
import re
import threading
import time
import unicodedata
from urllib.parse import urljoin, urlparse, parse_qs, urlencode, urlunparse, quote
import xml.etree.ElementTree as ET

from bs4 import BeautifulSoup
import requests


VENUES = ("CVPR", "NeurIPS", "ICML", "ICLR", "ICCV", "ECCV", "ACL", "EMNLP", "NAACL", "AAAI", "KDD")
YEARS = (2022, 2023, 2024, 2025, 2026)


def clean(value: str) -> str:
    return " ".join(html.unescape(value or "").split())


def key(title: str) -> str:
    title = unicodedata.normalize("NFKD", clean(title)).casefold()
    # Preserve word content while ignoring punctuation, accents, and LaTeX markup.
    title = re.sub(r"\\(?:texttt|textbf|mathrm|mathcal|textrm|text|emph)\b", "", title)
    return "".join(c for c in title if c.isalnum())


def publication_status(title: str) -> str:
    """Expose the explicit withdrawal marker retained in a source-list row."""
    return "withdrawn" if re.match(r"^\*{0,2}WITHDRAWN/", title, re.I) else "listed"


def soup(document: str) -> BeautifulSoup:
    return BeautifulSoup(document, "html.parser")


@dataclass
class Paper:
    venue: str
    year: int
    title: str
    url: str
    track: str = "main"
    authors: list[str] = field(default_factory=list)
    abstract: str = ""
    abstract_source: str = ""
    sources: list[str] = field(default_factory=list)
    alternate_urls: list[str] = field(default_factory=list)

    @property
    def identity(self) -> str:
        return f"{self.venue}:{self.year}:{key(self.title)}"

    def to_dict(self) -> dict:
        return {"id": self.identity, **asdict(self)}


def deduplicate(papers: list[Paper]) -> list[Paper]:
    result: dict[str, Paper] = {}
    for paper in papers:
        existing = result.get(paper.identity)
        if existing is None:
            result[paper.identity] = paper
            continue
        if not existing.abstract and paper.abstract:
            existing.abstract = paper.abstract
            existing.abstract_source = paper.abstract_source
        if not existing.authors:
            existing.authors = paper.authors
        existing.sources = sorted(set(existing.sources + paper.sources))
        existing.alternate_urls = sorted(set(existing.alternate_urls + paper.alternate_urls + [paper.url]) - {existing.url})
    return list(result.values())


class FetchError(RuntimeError):
    pass


class Client:
    """Cached, bounded, polite HTTP; blocked/empty pages never count as success."""

    def __init__(self, cache: Path, *, offline=False, refresh=False, delay=0.5, timeout=60):
        self.cache = cache
        self.offline = offline
        self.refresh = refresh
        self.delay = delay
        self.timeout = timeout
        self.lock = threading.Lock()
        self.next_request: dict[str, float] = defaultdict(float)
        self.used: dict[str, dict] = {}
        cache.mkdir(parents=True, exist_ok=True)

    def paths(self, url: str) -> tuple[Path, Path]:
        stem = hashlib.sha256(url.encode()).hexdigest()
        return self.cache / f"{stem}.body", self.cache / f"{stem}.json"

    def get(self, url: str) -> str:
        body, meta = self.paths(url)
        if body.exists() and meta.exists() and (self.offline or not self.refresh):
            # Keep exact line endings: universal-newline text reads would make
            # a valid CRLF response disagree with its recorded checksum.
            document = body.read_bytes().decode("utf-8")
            metadata = json.loads(meta.read_text(encoding="utf-8"))
            if hashlib.sha256(document.encode()).hexdigest() == metadata.get("sha256"):
                with self.lock:
                    self.used[url] = {**metadata, "cached": True}
                return document
            if self.offline:
                raise FetchError(f"Cache checksum mismatch: {url}")
        if self.offline:
            raise FetchError(f"Not cached in offline mode: {url}")
        host = urlparse(url).netloc
        error: Exception | None = None
        for attempt in range(3):
            with self.lock:
                wait = max(0.0, self.next_request[host] - time.monotonic())
                self.next_request[host] = time.monotonic() + wait + self.delay
            time.sleep(wait)
            try:
                response = requests.get(url, timeout=self.timeout, headers={
                    "User-Agent": "awesome-medical-ai-papers-indexer/1.0 (public research metadata)",
                    "Accept": "application/json, application/xml, text/html;q=0.9, */*;q=0.8",
                })
                if response.status_code != 200:
                    raise FetchError(f"HTTP {response.status_code}: {url}")
                document = response.content.decode("utf-8-sig", errors="replace")
                if not document.strip() or any(t in document[:8000].lower() for t in (
                    "making sure you&#39;re not a bot", "just a moment...", "cf-chl-", "access denied")):
                    raise FetchError(f"Empty or access-challenge response: {url}")
                metadata = {"url": url, "resolved_url": response.url,
                            "fetched_at": datetime.now(timezone.utc).isoformat(),
                            "sha256": hashlib.sha256(document.encode()).hexdigest(), "bytes": len(response.content)}
                # Per-URL writes are serialized; readers never see a partial cache pair.
                with self.lock:
                    body.write_bytes(document.encode("utf-8"))
                    meta.write_text(json.dumps(metadata, indent=2) + "\n")
                    self.used[url] = {**metadata, "cached": False}
                return document
            except (requests.RequestException, FetchError) as exc:
                error = exc
                if attempt < 2:
                    time.sleep(2 ** attempt)
        raise FetchError(f"{url}: {error}")


def parse_cvf(document: str, url: str, venue: str, year: int) -> list[Paper]:
    result = []
    for node in soup(document).select("dt.ptitle"):
        anchor = node.find("a", href=True)
        if not anchor:
            raise FetchError(f"Paper title without a link in {url}")
        target = urljoin(url, anchor["href"])
        # Exclude workshops even if linked from the main catalog.
        if venue != "ECCV" and f"/content/{venue}{year}/html/" not in target:
            continue
        if venue == "ECCV" and f"eccv_{year}/" not in target:
            continue
        author_node = node.find_next_sibling("dd")
        inputs = author_node.select('input[name="query_author"]') if author_node else []
        authors = [clean(n.get("value", "")) for n in inputs]
        if not authors and venue == "ECCV" and author_node:
            authors = clean(author_node.get_text(" ")).split(", ")
        result.append(Paper(venue, year, clean(anchor.get_text(" ")), target, authors=authors, sources=[url]))
    return deduplicate(result)


def parse_neural(document: str, url: str, venue: str, year: int) -> tuple[list[Paper], int | None]:
    tree = soup(document)
    result = []
    for li in tree.select(".paper-list li"):
        anchor = li.select_one('a[href*="/hash/"]')
        if anchor is None:
            raise FetchError(f"Unparsed proceedings list item in {url}")
        target = urljoin(url, anchor["href"])
        if "Creative_AI" in target:
            continue
        track = "datasets-and-benchmarks" if "Datasets_and_Benchmarks" in target else "main"
        authors = li.select_one(".paper-authors") or li.find("span")
        result.append(Paper(venue, year, clean(anchor.get_text(" ")), target, track,
                            clean(authors.get_text(" ")).split(", ") if authors else [], sources=[url]))
    declared = re.search(r"\b([\d,]+) papers\b", tree.get_text(" ", strip=True))
    return deduplicate(result), int(declared[1].replace(",", "")) if declared else None


def parse_pmlr(document: str, url: str, year: int) -> list[Paper]:
    result = []
    for node in soup(document).select("div.paper"):
        title = node.select_one(".title")
        anchor = next((a for a in node.select("a[href]") if a.get_text(strip=True) == "abs"), None)
        if title is None or anchor is None:
            raise FetchError(f"Unparsed PMLR paper block in {url}")
        authors = node.select_one(".authors")
        result.append(Paper("ICML", year, clean(title.get_text(" ")), urljoin(url, anchor["href"]),
                            authors=clean(authors.get_text(" ")).split(", ") if authors else [], sources=[url]))
        if year == 2026 and result[-1].title.lower().startswith("position:"):
            result[-1].track = "position"
    return deduplicate(result)


def parse_virtual(document: str, url: str, venue: str, year: int) -> tuple[list[Paper], int]:
    obj = json.loads(document)
    records = obj["results"] if isinstance(obj, dict) else obj
    if isinstance(obj, dict) and (obj.get("next") or obj.get("count", len(records)) != len(records)):
        raise FetchError(f"Incomplete/paginated virtual export: {url}")
    result = []
    for row in records:
        if row.get("eventtype", "").lower() not in ("poster", "oral", "spotlight"):
            continue
        title = clean(row.get("name") or row.get("title", ""))
        if not title:
            raise FetchError(f"Missing title in virtual export: {url}")
        review_links = {media.get("uri", "").replace("openreview.net/pdf?id=", "openreview.net/forum?id=")
                        for media in row.get("eventmedia", [])
                        if re.fullmatch(r"https://openreview\.net/(?:forum|pdf)\?id=[A-Za-z0-9_-]+", media.get("uri") or "")}
        if len(review_links) > 1:
            raise FetchError(f"Conflicting paper links in virtual export: {title}")
        target = row.get("paper_url") or next(iter(review_links), "") or urljoin(url, row.get("virtualsite_url", ""))
        abstract = clean(row.get("abstract", ""))
        result.append(Paper(venue, year, title, target,
                            authors=[clean(a.get("fullname", "")) for a in row.get("authors", [])],
                            abstract=abstract, abstract_source=url if abstract else "", sources=[url]))
    return deduplicate(result), len(records)


def parse_neurips_2026(document: str, abstracts: dict[str, str], url: str,
                       abstract_url: str) -> tuple[list[Paper], int]:
    """The public accepted-presentation catalog precedes the 2026 proceedings."""
    obj = json.loads(document)
    records = obj["results"]
    if obj.get("next") or obj["count"] != len(records):
        raise FetchError(f"Incomplete/paginated accepted export: {url}")
    tracks = {
        "https://openreview.net/group?id=NeurIPS.cc/2026/Conference": "main",
        "https://openreview.net/group?id=NeurIPS.cc/2026/Evaluations_and_Datasets_Track": "evaluations-and-datasets",
        "https://openreview.net/group?id=NeurIPS.cc/2026/Position_Paper_Track": "position",
        "journal-track/NeurIPS_2026-Posters_TMLR.xlsx": "journal-to-conference-tmlr",
        "journal-track/NeurIPS_2026-Posters_JMLR.xlsx": "journal-to-conference-jmlr",
        "journal-track/NeurIPS_2026-Posters_AoS.xlsx": "journal-to-conference-aos",
        "neurips2026-bridging-the-future": "bridging-the-future",
        "mlrc-2026": "mlrc",
    }
    result = []
    for row in records:
        if row.get("eventtype", "").lower() not in ("poster", "oral", "spotlight"):
            raise FetchError(f"Unexpected event type in accepted export: {row.get('id')}")
        title = clean(row.get("name", ""))
        track = tracks.get(row.get("sourceurl"))
        if not title or track is None or not row.get("virtualsite_url", "").startswith("/virtual/2026/"):
            raise FetchError(f"Missing title, paper link, or unknown track: {row.get('id')}")
        virtual = urljoin("https://neurips.cc", row["virtualsite_url"])
        target = row.get("paper_url") or virtual
        abstract = clean(abstracts.get(str(row["id"]), ""))
        result.append(Paper("NeurIPS", 2026, title, target, track,
                            authors=[clean(a["fullname"]) for a in row.get("authors", [])],
                            abstract=abstract, abstract_source=abstract_url if abstract else "",
                            sources=[url, virtual], alternate_urls=[virtual] if target != virtual else []))
    return deduplicate(result), len(records)


def parse_acl(document: str, url: str, venue: str, year: int, include_findings=False) -> list[Paper]:
    root = ET.fromstring(document)
    if root.attrib.get("id") != f"{year}.{venue.lower()}":
        raise FetchError(f"Unexpected ACL collection at {url}")
    result = []
    allowed = {"long", "short", "main"}
    if include_findings:
        allowed.add("findings")
    for volume in root.findall("volume"):
        volume_id = volume.attrib["id"]
        if volume_id not in allowed:
            continue
        for node in volume.findall("paper"):
            title = clean("".join(node.find("title").itertext()))
            paper_id = f"{year}.{venue.lower()}-{volume_id}.{node.attrib['id']}"
            abstract_node = node.find("abstract")
            abstract = clean("".join(abstract_node.itertext())) if abstract_node is not None else ""
            authors = [clean(" ".join("".join(n.itertext()) for n in author)) for author in node.findall("author")]
            result.append(Paper(venue, year, title, f"https://aclanthology.org/{paper_id}/", volume_id, authors,
                                abstract, url if abstract else "", [url]))
    return deduplicate(result)


def parse_aaai_archive(document: str, url: str) -> tuple[list[tuple[int, str, str]], str | None]:
    tree = soup(document)
    issues = []
    for a in tree.select("a.title[href]"):
        label = clean(a.get_text(" "))
        match = re.search(r"AAAI-(\d{2})\b", label)
        if match:
            issues.append((2000 + int(match[1]), urljoin(url, a["href"]), label))
    next_page = tree.select_one("a.next[href]")
    return issues, urljoin(url, next_page["href"]) if next_page else None


def parse_aaai_issue(document: str, url: str, year: int) -> list[Paper]:
    tree = soup(document)
    result = []
    for node in tree.select(".obj_article_summary"):
        a = node.select_one(".title a[href]")
        if a is None:
            raise FetchError(f"Article without title/link in {url}")
        # Article section is the accurate track, even inside a mixed volume.
        section = node.find_parent("div", class_="section")
        heading = section.find(["h2", "h3"]) if section else None
        track = clean(heading.get_text(" ")) if heading else "technical"
        authors = node.select_one(".authors")
        result.append(Paper("AAAI", year, clean(a.get_text(" ")), urljoin(url, a["href"]), track,
                            clean(authors.get_text(" ")).split(", ") if authors else [], sources=[url]))
    return deduplicate(result)


def parse_kdd(document: str, url: str, year: int, track: str) -> list[Paper]:
    tree = soup(document)
    result = []
    if year == 2023:
        nodes = tree.select(".entry-content h5")
        for node in nodes:
            title = clean(node.get_text(" "))
            if len(title) < 12:
                continue
            author = node.find_next_sibling("p")
            result.append(Paper("KDD", year, title, url, track,
                                [clean(author.get_text(" "))] if author else [], sources=[url]))
    else:
        for cell in tree.select("table td"):
            strong = cell.find("strong")
            if not strong:
                continue
            title = clean(strong.get_text(" "))
            if len(title) < 12:
                continue
            doi = re.search(r"10\.1145/[\d.]+", cell.get_text(" "))
            target = f"https://doi.org/{doi[0].rstrip('.')}" if doi else url
            title_row = cell.find_parent("tr")
            author_row = title_row.find_next_sibling("tr") if title_row else None
            author_text = clean(author_row.get_text(" ")) if author_row else ""
            if author_row and author_row.find("strong"):
                author_text = ""
            result.append(Paper("KDD", year, title, target, track,
                                [clean(a) for a in author_text.split(";")] if author_text else [], sources=[url]))
    return deduplicate(result)


def parse_kdd_2026(document: str, url: str) -> tuple[list[Paper], int]:
    tracks = {"rtp": "research", "ads": "applied-data-science", "dtb": "datasets-and-benchmarks",
              "ais": "ai-for-sciences", "bsi": "blue-sky-ideas"}
    result = []
    raw_count = 0
    for cycle in (1, 2):
        matches = list(re.finditer(rf"const cycle{cycle}Papers\s*=\s*", document))
        if len(matches) != 1:
            raise FetchError(f"Missing or duplicate KDD acceptance cycle {cycle}")
        rows, _ = json.JSONDecoder().raw_decode(document[matches[0].end():])
        if not isinstance(rows, list) or len(rows) < 10:
            raise FetchError(f"Incomplete KDD acceptance cycle {cycle}")
        raw_count += len(rows)
        for row in rows:
            if row.get("track") not in tracks or not row.get("title") or not row.get("url"):
                raise FetchError(f"Unrecognized KDD paper metadata in cycle {cycle}")
            result.append(Paper("KDD", 2026, clean(row["title"]), row["url"], tracks[row["track"]],
                                [clean(a) for a in row.get("authors", "").split(";") if clean(a)], sources=[url]))
    return deduplicate(result), raw_count


def supplement(papers: list[Paper], abstracts: list[Paper]) -> int:
    by_title = {key(p.title): p for p in abstracts}
    matched = 0
    for paper in papers:
        other = by_title.get(key(paper.title))
        if other is None:
            continue
        matched += 1
        if other.abstract and not paper.abstract:
            paper.abstract = other.abstract
            paper.abstract_source = other.abstract_source
        if not paper.authors:
            paper.authors = other.authors
        paper.sources = sorted(set(paper.sources + other.sources))
        if other.url != paper.url:
            paper.alternate_urls = sorted(set(paper.alternate_urls + [other.url]))
    return matched


def bulk_url(venue: str, year: int) -> str:
    domains = {"CVPR": "cvpr.thecvf.com", "ICCV": "iccv.thecvf.com", "ECCV": "eccv.ecva.net",
               "NeurIPS": "neurips.cc", "ICLR": "iclr.cc", "ICML": "icml.cc"}
    return f"https://{domains[venue]}/static/virtual/data/{venue.lower()}-{year}-orals-posters.json"


def edition_exists(venue: str, year: int) -> bool:
    return not ((venue == "ICCV" and year % 2 == 0) or (venue == "ECCV" and year % 2 == 1)
                or (venue == "NAACL" and year in (2023, 2026)))


class Indexer:
    def __init__(self, client: Client, *, include_findings=False, supplement_abstracts=True, metadata_reviews=None):
        self.client = client
        self.include_findings = include_findings
        self.supplement_abstracts = supplement_abstracts
        self.metadata_reviews = metadata_reviews or {}
        self.aaai_lock = threading.Lock()
        self.aaai_issues: list[tuple[int, str, str]] | None = None
        self.aaai_archives: list[str] = []

    def virtual_catalog(self, venue: str, year: int) -> tuple[list[Paper], int]:
        url = bulk_url(venue, year)
        document = self.client.get(url)
        obj = json.loads(document)
        if isinstance(obj, dict) and obj.get("next"):
            # Request the full export through the pagination endpoint supplied by the source.
            next_url = obj["next"].replace("http://", "https://")
            parts = urlparse(next_url)
            query = parse_qs(parts.query)
            query.update({"limit": [str(obj["count"])], "offset": ["0"]})
            page_url = urlunparse(parts._replace(query=urlencode(query, doseq=True)))
            records, visited = [], set()
            while page_url:
                if page_url in visited or len(visited) >= 200:
                    raise FetchError(f"Virtual export pagination loop at {page_url}")
                visited.add(page_url)
                page = json.loads(self.client.get(page_url))
                if page.get("count") != obj["count"]:
                    raise FetchError(f"Virtual export count changed at {page_url}")
                records.extend(page["results"])
                page_url = page.get("next")
                if page_url:
                    page_url = urljoin(next_url, page_url).replace("http://", "https://")
            obj = {**obj, "results": records, "next": None}
            document = json.dumps(obj)
        papers, raw_count = parse_virtual(document, url, venue, year)
        if self.supplement_abstracts and papers and any(not p.abstract for p in papers):
            abstract_url = url.replace("orals-posters", "abstracts")
            try:
                abstracts = json.loads(self.client.get(abstract_url))
                obj = json.loads(document)
                records = obj["results"] if isinstance(obj, dict) else obj
                by_title = {key(p.title): p for p in papers}
                for row in records:
                    paper = by_title.get(key(row.get("name") or row.get("title", "")))
                    abstract = abstracts.get(str(row.get("id")), "")
                    if paper and not paper.abstract and isinstance(abstract, str) and abstract:
                        paper.abstract, paper.abstract_source = clean(abstract), abstract_url
                        paper.sources = sorted(set(paper.sources + [abstract_url]))
            except (FetchError, ValueError, KeyError, AttributeError):
                # Counts in coverage retain missing abstract visibility.
                pass
        return papers, raw_count

    def kdd_2022_metadata(self) -> tuple[list[Paper], dict]:
        root_url = "https://api.crossref.org/works/10.1145/3534678"
        parent = json.loads(self.client.get(root_url))["message"]
        if parent.get("type") != "proceedings" or parent.get("ISBN") != ["9781450393850"]:
            raise FetchError("Unexpected KDD 2022 proceedings metadata")
        # Child records omit the ISBN. Enumerate the publisher/year DOI inventory,
        # then select this proceedings' DOI prefix without a ranked search cutoff.
        base = "https://api.crossref.org/works?filter=member:320,from-pub-date:2022-01-01,until-pub-date:2022-12-31,type:proceedings-article&select=DOI&rows=1000"
        urls, target_dois, seen, total = [root_url], set(), set(), None
        cursor = "*"
        while total is None or len(seen) < total:
            url = base + "&cursor=" + quote(cursor, safe="")
            urls.append(url)
            data = json.loads(self.client.get(url))["message"]
            if total is None:
                total = data["total-results"]
            if data["total-results"] != total or not data["items"]:
                raise FetchError("Incomplete or changing ACM 2022 DOI inventory")
            before = len(seen)
            for row in data["items"]:
                doi = row["DOI"]
                seen.add(doi)
                if doi.startswith("10.1145/3534678."):
                    target_dois.add(doi)
            if len(seen) - before != len(data["items"]):
                raise FetchError("Duplicate DOI or pagination loop in ACM 2022 inventory")
            cursor = data.get("next-cursor", "")
            if not cursor and len(seen) < total:
                raise FetchError("Missing ACM 2022 continuation cursor")
        metadata_url = "https://api.crossref.org/works?filter=member:320,from-pub-date:2022-08-14,until-pub-date:2022-08-14,type:proceedings-article&rows=1000&select=DOI,title,subtitle,author,abstract,published,container-title,type"
        urls.append(metadata_url)
        data = json.loads(self.client.get(metadata_url))["message"]
        metadata = {r["DOI"]: r for r in data["items"] if r["DOI"] in target_dois}
        metadata_sources = {doi: metadata_url for doi in metadata}
        for doi in sorted(target_dois - metadata.keys()):
            url = "https://api.crossref.org/works/" + doi
            urls.append(url)
            metadata[doi] = json.loads(self.client.get(url))["message"]
            metadata_sources[doi] = url
        papers = []
        for doi, row in sorted(metadata.items()):
            if row["DOI"] != doi or row["published"]["date-parts"][0][0] != 2022:
                raise FetchError("KDD 2022 publisher metadata membership mismatch")
            abstract = clean(soup(row.get("abstract", "")).get_text(" "))
            title = clean(row["title"][0])
            subtitle = clean(" ".join(row.get("subtitle", [])))
            if subtitle:
                title += ": " + subtitle
            papers.append(Paper("KDD", 2022, title, f"https://doi.org/{doi}",
                                "proceedings-unclassified",
                                [clean(" ".join((a.get("given", ""), a.get("family", "")))) for a in row.get("author", [])],
                                abstract, metadata_sources[doi] if abstract else "", [root_url, metadata_sources[doi]]))
        if len(papers) < 100 or len(deduplicate(papers)) != len(target_dois):
            raise FetchError("Incomplete or duplicate KDD 2022 proceedings records")
        return papers, {"sources": urls, "expected_count": len(target_dois),
                        "metadata_inventory_count": total,
                        "catalog_kind": "publisher_deposited_proceedings_metadata"}

    def discover_aaai(self, oldest: int = 2022) -> list[tuple[int, str, str]]:
        with self.aaai_lock:
            if self.aaai_issues is not None:
                return self.aaai_issues
            issues = []
            page = "https://ojs.aaai.org/index.php/AAAI/issue/archive"
            visited = set()
            while page:
                if page in visited or len(visited) >= 40:
                    raise FetchError("AAAI archive pagination loop/limit")
                visited.add(page)
                self.aaai_archives.append(page)
                found, next_page = parse_aaai_archive(self.client.get(page), page)
                issues.extend(found)
                # Archive is newest first; stop only once a strictly older year appears.
                if found and min(y for y, _, _ in found) < oldest:
                    break
                page = next_page
            self.aaai_issues = list(dict.fromkeys(issues))
            return self.aaai_issues

    def index(self, venue: str, year: int) -> tuple[list[Paper], dict]:
        coverage = {"venue": venue, "year": year, "status": "not_held" if not edition_exists(venue, year) else "failed",
                    "sources": [], "notes": [], "expected_count": None, "catalog_kind": "official_proceedings"}
        if not edition_exists(venue, year):
            return [], coverage
        papers: list[Paper] = []
        try:
            if venue in ("CVPR", "ICCV"):
                url = f"https://openaccess.thecvf.com/{venue}{year}?day=all"
                coverage["sources"].append(url)
                papers = parse_cvf(self.client.get(url), url, venue, year)
            elif venue == "ECCV":
                url = "https://www.ecva.net/papers.php"
                coverage["sources"].append(url)
                papers = parse_cvf(self.client.get(url), url, venue, year)
                if year == 2026 and not papers:
                    url = bulk_url(venue, year)
                    coverage["sources"].append(url)
                    papers, raw_count = self.virtual_catalog(venue, year)
                    coverage["catalog_kind"] = "official_accepted_presentations"
                    coverage["raw_presentation_count"] = raw_count
                    coverage["notes"].append("ECVA archive has no 2026 papers at retrieval; official ECCV 2026 accepted-presentation export supplies membership.")
            elif venue == "NeurIPS" and year == 2026:
                url = bulk_url(venue, year)
                abstract_url = url.replace("orals-posters", "abstracts")
                coverage["sources"].extend([url, abstract_url])
                papers, raw_count = parse_neurips_2026(
                    self.client.get(url), json.loads(self.client.get(abstract_url)), url, abstract_url)
                coverage["catalog_kind"] = "official_accepted_presentations"
                coverage["raw_presentation_count"] = raw_count
                coverage["notes"].append("2026 proceedings unavailable at import; official accepted presentations across all sites, deduplicated by normalized title. Named journal and other presentation tracks are retained separately. Count is export consistency only, without an independent accepted-paper total.")
            elif venue in ("NeurIPS", "ICLR") and not (venue == "ICLR" and year in (2022, 2023)):
                domain = "proceedings.neurips.cc" if venue == "NeurIPS" else "proceedings.iclr.cc"
                url = f"https://{domain}/paper_files/paper/{year}"
                # In 2025 the bare NeurIPS year route points to Creative AI.
                if venue == "NeurIPS" and year == 2025:
                    url += "/vol38-main-conference"
                coverage["sources"].append(url)
                papers, declared = parse_neural(self.client.get(url), url, venue, year)
                coverage["expected_count"] = declared
                if declared is not None and declared != len(papers):
                    raise FetchError(f"Catalog says {declared} papers but parsed {len(papers)}")
            elif venue == "ICLR":
                url = bulk_url(venue, year)
                coverage["sources"].append(url)
                papers, raw_count = self.virtual_catalog(venue, year)
                coverage["catalog_kind"] = "official_accepted_presentations"
                coverage["notes"].append("ICLR 2022–2023 have no proceedings.iclr.cc year catalogs; uses official accepted presentations, deduplicating oral/poster entries.")
                coverage["raw_presentation_count"] = raw_count
            elif venue == "ICML":
                volume = {2022: 162, 2023: 202, 2024: 235, 2025: 267, 2026: 306}[year]
                url = f"https://proceedings.mlr.press/v{volume}/"
                coverage["sources"].append(url)
                papers = parse_pmlr(self.client.get(url), url, year)
                if self.supplement_abstracts:
                    from .enrichment import parse_pmlr_yaml, merge_metadata
                    metadata_url = url + "assets/bib/citeproc.yaml"
                    try:
                        metadata = parse_pmlr_yaml(self.client.get(metadata_url), metadata_url, year)
                        merge_metadata(papers, metadata)
                        coverage["sources"].append(metadata_url)
                    except (FetchError, ValueError) as exc:
                        coverage["notes"].append(f"PMLR bulk abstract metadata unavailable: {exc}")
            elif venue in ("ACL", "EMNLP", "NAACL"):
                url = f"https://raw.githubusercontent.com/acl-org/acl-anthology/master/data/xml/{year}.{venue.lower()}.xml"
                coverage["sources"].append(url)
                papers = parse_acl(self.client.get(url), url, venue, year)
                if self.include_findings:
                    findings = f"https://raw.githubusercontent.com/acl-org/acl-anthology/master/data/xml/{year}.findings.xml"
                    coverage["sources"].append(findings)
                    papers += self.index_findings(findings, venue, year)
            elif venue == "AAAI":
                issues = self.discover_aaai()
                selected = [(u, label) for y, u, label in issues if y == year]
                # Mixed special-track volumes are retained, with section-level labels.
                # Co-located IAAI/EAAI and student-only volumes are explicitly excluded.
                selected = [(u, label) for u, label in selected if re.match(r"AAAI-\d+ (?:Technical|Special)", label)]
                if len(selected) < 10:
                    raise FetchError(f"Only {len(selected)} AAAI issues discovered; archive may be incomplete")
                numbers = {int(m[1]) for _, label in selected
                           if (m := re.search(r"Technical Tracks? (\d+)\b", label))}
                if not numbers or numbers != set(range(1, max(numbers) + 1)):
                    raise FetchError(f"Gap in AAAI technical volume numbering: {sorted(numbers)}")
                coverage["archive_pages"] = self.aaai_archives.copy()
                coverage["notes"].append("Includes technical and special-track volumes, retaining section labels; excludes co-located IAAI/EAAI and student-only volumes.")
                for url, _ in selected:
                    coverage["sources"].append(url)
                    part = parse_aaai_issue(self.client.get(url), url, year)
                    if not part:
                        raise FetchError(f"No articles in AAAI issue: {url}")
                    papers.extend(part)
                coverage["issue_count"] = len(selected)
            elif venue == "KDD" and year in (2022, 2023):
                from .enrichment import parse_acm_toc
                url = ("https://www.kdd.org/kdd2022/toc.html" if year == 2022 else
                       "https://kdd.org/kdd2023/wp-content/uploads/2023/08/toc.html")
                coverage["sources"].append(url)
                try:
                    contents = parse_acm_toc(self.client.get(url), url, year)
                    for paper in contents:
                        proof = self.metadata_reviews.get(paper.url, {})
                        if proof.get("source") == url and proof.get("source_title") == paper.title and proof.get("canonical_title"):
                            paper.title = proof["canonical_title"]
                    papers = contents if year == 2022 else [p for p in contents if p.track in ("research", "applied-data-science")]
                    coverage["catalog_kind"] = "official_proceedings_contents"
                    coverage["proceedings_record_count"] = len(contents)
                    coverage["notes"].append("Official full proceedings contents provides complete titles, DOI links, abstracts, and publication sections. KDD 2022 retains all formats with explicit labels; KDD 2023 membership remains research and ADS.")
                except (FetchError, ValueError) as exc:
                    if year != 2022:
                        raise
                    papers, metadata_coverage = self.kdd_2022_metadata()
                    coverage.update(metadata_coverage)
                    coverage["notes"].append(f"Official contents unavailable ({exc}); ACM-deposited Crossref metadata fallback retains unclassified proceedings records.")
            elif venue == "KDD" and year == 2026:
                url = "https://kdd2026.kdd.org/papers/"
                coverage["sources"].append(url)
                papers, raw_count = parse_kdd_2026(self.client.get(url), url)
                coverage["catalog_kind"] = "official_accepted_paper_lists"
                coverage["raw_presentation_count"] = raw_count
                coverage["notes"].append("Both February and July acceptance cycles; research, ADS, datasets and benchmarks, AI for sciences, and blue-sky ideas tracks retained separately.")
            elif venue == "KDD":
                coverage["catalog_kind"] = "official_accepted_paper_lists"
                tracks = [("research", "research-track-papers"), ("applied-data-science", "ads-track-papers" if year == 2023 else "applied-data-science-track-papers")]
                if year == 2025:
                    tracks = [("research", "research-track-papers-2"), ("applied-data-science", "applied-data-science-ads-track-papers-2"), ("datasets-and-benchmarks", "datasets-and-benchmarks-track-papers-2")]
                for track, slug in tracks:
                    url = f"https://{'www.' if year == 2025 else ''}kdd.org/kdd{year}/{slug}/" + ("index.html" if year == 2023 else "")
                    coverage["sources"].append(url)
                    part = parse_kdd(self.client.get(url), url, year, track)
                    if len(part) < 10:
                        raise FetchError(f"Too few KDD {track} papers: {len(part)} at {url}")
                    papers.extend(part)
                coverage["notes"].append("Official Research/ADS lists, plus Datasets & Benchmarks in 2025; papers without a supplied DOI link to the catalog and need paper-specific link verification.")
            papers = deduplicate(papers)
            if len(papers) < 100:
                raise FetchError(f"Suspiciously small catalog ({len(papers)} papers)")
            coverage["status"] = "indexed"
            if self.supplement_abstracts and any(not p.abstract for p in papers) and venue in ("CVPR", "ICCV", "ECCV", "NeurIPS", "ICML", "ICLR") and not ((venue == "ICLR" and year in (2022, 2023)) or (venue == "NeurIPS" and year == 2026)):
                url = bulk_url(venue, year)
                coverage["supplement_url"] = url
                try:
                    supplemental, raw_count = self.virtual_catalog(venue, year)
                    matched = supplement(papers, supplemental)
                    coverage["supplement_unique_count"] = len(supplemental)
                    coverage["supplement_raw_count"] = raw_count
                    coverage["supplement_matched_count"] = matched
                    if matched < len(papers):
                        coverage["notes"].append(f"Bulk abstracts matched {matched}/{len(papers)} proceedings titles; unmatched titles remain indexed.")
                except (FetchError, ValueError, KeyError) as exc:
                    coverage["notes"].append(f"Abstract supplement unavailable: {exc}")
        except (FetchError, ValueError, KeyError, ET.ParseError) as exc:
            coverage["status"] = "failed"
            coverage["error"] = str(exc)
        coverage["paper_count"] = len(papers)
        coverage["abstract_count"] = sum(bool(p.abstract) for p in papers)
        coverage["count_check"] = ("matches_declared_total" if coverage["status"] == "indexed" and coverage["expected_count"] is not None
                                   else "no_independent_total" if coverage["status"] == "indexed" else "not_verified")
        return papers, coverage

    def index_findings(self, url: str, venue: str, year: int) -> list[Paper]:
        root = ET.fromstring(self.client.get(url))
        expected = f"{year}.findings"
        if root.attrib.get("id") != expected:
            raise FetchError(f"Unexpected Findings collection: {url}")
        result = []
        for volume in root.findall("volume"):
            if volume.attrib["id"] != venue.lower():
                continue
            for node in volume.findall("paper"):
                title = clean("".join(node.find("title").itertext()))
                a = node.find("abstract")
                abstract = clean("".join(a.itertext())) if a is not None else ""
                result.append(Paper(venue, year, title, f"https://aclanthology.org/{expected}-{venue.lower()}.{node.attrib['id']}/",
                                    "findings", authors=[clean(" ".join("".join(n.itertext()) for n in author)) for author in node.findall("author")],
                                    abstract=abstract, abstract_source=url if abstract else "", sources=[url]))
        return result
