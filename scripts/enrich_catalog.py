#!/usr/bin/env python3
"""Resume bulk metadata enrichment without changing conference membership."""

import argparse
from copy import deepcopy
from dataclasses import replace
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import datetime, timezone
import hashlib
import json
from pathlib import Path
from urllib.parse import quote, urlencode, urlparse
import xml.etree.ElementTree as ET

from build_catalog_index import load_papers
from paper_index.enrichment import PMLR_VOLUMES, merge_metadata, parse_acm_toc, parse_aaai_oai, parse_pmlr_yaml, parse_openalex
from paper_index.pipeline import parse_abstract, crossref_abstract, is_paper_url
from paper_index.sources import Client, FetchError, Indexer, Paper, VENUES, YEARS, clean, key, soup

ROOT = Path(__file__).resolve().parents[1]
KDD_CONTENTS = {2022: "https://www.kdd.org/kdd2022/toc.html",
                2023: "https://kdd.org/kdd2023/wp-content/uploads/2023/08/toc.html"}
AAAI_START = "https://ojs.aaai.org/index.php/AAAI/oai?verb=ListRecords&metadataPrefix=oai_dc&from=2022-01-01"


def collect_aaai(client, from_date="2022-01-01"):
    url, papers, visited = AAAI_START.replace("2022-01-01", from_date), [], set()
    total, count, page = None, 0, 0
    while url:
        if url in visited:
            raise FetchError("AAAI OAI pagination loop")
        visited.add(url)
        try:
            rows, raw_count, token, attributes = parse_aaai_oai(client.get(url), url)
        except (FetchError, ET.ParseError) as error:
            return papers, {"status": "partial", "error": str(error), "continuation_url": url,
                            "enumerated_records": count, "expected_records": total}
        if total is None and attributes.get("completeListSize"):
            total = int(attributes["completeListSize"])
        if attributes.get("cursor") and int(attributes["cursor"]) != count:
            raise FetchError("AAAI OAI cursor does not match the enumerated records")
        papers.extend(rows)
        count += raw_count
        page += 1
        if page % 10 == 0 or not token:
            print(f"AAAI OAI {page} pages, {count:,}/{total or '?'} records", flush=True)
        url = "https://ojs.aaai.org/index.php/AAAI/oai?verb=ListRecords&resumptionToken=" + quote(token, safe="") if token else ""
    if total is not None and count != total:
        raise FetchError(f"AAAI OAI record count mismatch: {count}/{total}")
    return papers, {"status": "completed", "enumerated_records": count, "expected_records": total}


def collect_pages(client, path, venues=None, years=None):
    report = json.loads(path.read_text())
    if report.get("http_sources"):
        with client.lock:
            for response in report["http_sources"]:
                client.used.setdefault(response["url"], response)
    papers = []
    for row in report["verified"]:
        if (venues is not None and row["venue"] not in venues) or (years is not None and row["year"] not in years):
            continue
        document = client.get(row["source"])
        paper = Paper(row["venue"], row["year"], row["title"], row["url"])
        if paper.identity != row["id"]:
            raise FetchError(f"Verified report identity differs for {row['id']}")
        if row["source"].startswith("https://api.openalex.org/works?"):
            matched = [r for r in json.loads(document)["results"] if (r.get("doi") or "").casefold() == paper.url.casefold()]
            recovered, _ = parse_openalex(json.dumps({"results": matched}), row["source"], [paper])
            abstract = recovered[0].abstract if len(recovered) == 1 else ""
        else:
            abstract = (crossref_abstract(document, paper) if row["source"].startswith("https://api.crossref.org/works/")
                        else parse_abstract(document))
        if hashlib.sha256(abstract.encode()).hexdigest() != row["abstract_sha256"]:
            raise FetchError(f"Verified abstract checksum differs for {row['id']}")
        papers.append(Paper(row["venue"], row["year"], row["title"], row["url"],
                            abstract=abstract, abstract_source=row["source"], sources=[row["source"]]))
    return papers


def collect_title_corrections(client, papers, verified_aliases):
    metadata = []
    for paper in papers:
        proof = verified_aliases[paper.url]
        source = proof["source"]
        document = client.get(source)
        if source.startswith("https://api.crossref.org/works/"):
            row = json.loads(document)["message"]
            title = clean(soup(" ".join(row.get("title", []))).get_text(""))
            subtitle = clean(soup(" ".join(row.get("subtitle", []))).get_text(""))
            title += ": " + subtitle if subtitle else ""
            authors = [clean(" ".join((a.get("given", ""), a.get("family", "")))) for a in row.get("author", [])]
            if (row.get("DOI", "").casefold() != paper.url.split("doi.org/", 1)[-1].casefold()
                    or not authors or sum(any(key(a) in key(b) for b in paper.authors) for a in authors) < min(2, len(authors))):
                raise FetchError(f"Reviewed publisher DOI/authors changed at {source}")
        else:
            tree = soup(document)
            citation = tree.select_one('meta[name="citation_title"]')
            title = citation.get("content", "") if citation else ""
            if source != paper.url:
                raise FetchError(f"Reviewed title source differs from the article at {paper.url}")
        if title != proof.get("source_title"):
            raise FetchError(f"Reviewed official title changed at {source}")
        metadata.append(Paper(paper.venue, paper.year, title, paper.url, sources=[source]))
    return metadata


def collect_kdd2024(client, papers, verified_aliases=None):
    root = "https://api.crossref.org/works/10.1145/3637528"
    parent = json.loads(client.get(root))["message"]
    if parent.get("type") != "proceedings" or parent.get("ISBN") != ["9798400704901"]:
        raise FetchError("KDD 2024 proceedings DOI/ISBN mismatch")
    source = "https://api.crossref.org/works?filter=member:320,from-pub-date:2024-08-24,until-pub-date:2024-08-29,type:proceedings-article&rows=1000&select=DOI,title,subtitle,author,published"
    response = json.loads(client.get(source))["message"]
    if len(response["items"]) != response["total-results"]:
        raise FetchError("KDD 2024 publisher metadata exceeds this complete date-window response")
    catalog = {key(p.title): p for p in papers if p.venue == "KDD" and p.year == 2024}
    metadata = []
    for row in response["items"]:
        if not row["DOI"].startswith("10.1145/3637528."):
            continue
        title = clean(soup(" ".join(row.get("title", []))).get_text(""))
        subtitle = clean(soup(" ".join(row.get("subtitle", []))).get_text(""))
        title += ": " + subtitle if subtitle else ""
        proof = (verified_aliases or {}).get("https://doi.org/" + row["DOI"], {})
        paper = catalog.get(key(title))
        if paper is None and proof.get("source_title") == title and proof.get("source") == source:
            paper = catalog.get(key(proof.get("catalog_title", "")))
        if paper is None:
            continue
        authors = [clean(" ".join((a.get("given", ""), a.get("family", "")))) for a in row.get("author", [])]
        # Conference-list names carry affiliation suffixes; require at least two
        # exact normalized author names as well as the verified title and DOI volume.
        if (not authors or not paper.authors or sum(any(key(a) in key(b) for b in paper.authors) for a in authors) < min(2, len(authors))
                or row["published"]["date-parts"][0][0] != 2024):
            continue
        metadata.append(Paper("KDD", 2024, title if proof else paper.title, "https://doi.org/" + row["DOI"],
                              paper.track, authors, sources=[root, source]))
    return metadata


def collect_openalex(client, papers):
    metadata, batches, requested_papers, originals, identifier_failures = [], [], [], {}, []
    for paper in papers:
        doi_url = paper.url
        if paper.url.startswith("https://aclanthology.org/"):
            try:
                tree = soup(client.get(paper.url))
                citation = tree.select_one('meta[name="citation_title"]')
                doi = tree.select_one('meta[name="citation_doi"]')
                expected = "10.18653/v1/" + urlparse(paper.url).path.strip("/")
                if (citation is None or key(citation.get("content", "")) != key(paper.title)
                        or doi is None or doi.get("content", "").casefold() != expected.casefold()):
                    raise FetchError("Official article DOI/title could not be verified")
                doi_url = "https://doi.org/" + doi["content"]
            except FetchError as error:
                identifier_failures.append({"id": paper.identity, "reason": str(error)})
                continue
        requested_papers.append(replace(paper, url=doi_url))
        originals[paper.identity] = paper
    papers = requested_papers
    for offset in range(0, len(papers), 40):
        requested = papers[offset:offset + 40]
        source = "https://api.openalex.org/works?" + urlencode({
            "filter": "doi:" + "|".join(p.url for p in requested), "per-page": 100,
            "select": "id,doi,title,publication_year,abstract_inverted_index"})
        rows, diagnostics = parse_openalex(client.get(source), source, requested)
        for row in rows:
            original = originals[row.identity]
            if row.url != original.url:
                row.alternate_urls.append(row.url)
                row.url = original.url
                row.sources.append(original.url)
            metadata.append(row)
        batches.append({"source": source, "requested": len(requested), **diagnostics})
        print(f"OpenAlex {min(offset + 40, len(papers)):,}/{len(papers):,} DOI records checked", flush=True)
    return metadata, {"provider": "OpenAlex supplemental metadata; catalog membership and conference year retained",
                      "batches": batches, "identifier_failures": identifier_failures}


def save_papers(papers, path):
    temporary = path.with_name(".enriched-papers.jsonl.tmp")
    with temporary.open("w", encoding="utf-8") as handle:
        for paper in papers:
            handle.write(json.dumps(paper.to_dict(), ensure_ascii=False) + "\n")
    temporary.replace(path)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--stages", nargs="+", choices=("pmlr", "virtual", "aaai", "kdd", "pages", "openalex", "titles"),
                        default=["pmlr", "virtual", "aaai", "kdd", "titles"])
    parser.add_argument("--years", nargs="+", type=int, choices=YEARS, default=list(YEARS))
    parser.add_argument("--venues", nargs="+", choices=VENUES, default=list(VENUES))
    parser.add_argument("--workers", type=int, default=4)
    parser.add_argument("--offline", action="store_true")
    parser.add_argument("--refresh", action="store_true")
    parser.add_argument("--aaai-from", default="2022-01-01", help="OAI modification-date boundary for a recovery harvest")
    args = parser.parse_args()
    if args.offline and args.refresh:
        parser.error("--offline and --refresh cannot be combined")
    if args.workers < 1:
        parser.error("--workers must be positive")
    input_path = ROOT / "data/papers.jsonl"
    papers = list(load_papers(input_path if input_path.exists() else ROOT / "data/catalog"))
    identities = {p.identity for p in papers}
    if len(identities) != len(papers):
        raise ValueError("Duplicate catalog identities")
    before = sum(bool(p.abstract) for p in papers)
    client = Client(ROOT / ".cache/proceedings", offline=args.offline, refresh=args.refresh)
    indexer = Indexer(client)
    aliases_path = ROOT / "data/catalog_aliases.json"
    aliases = json.loads(aliases_path.read_text()) if aliases_path.exists() else {"schema_version": 1, "aliases": {}, "corrections": []}
    proof_path = ROOT / "data/metadata_review.json"
    verified_aliases = json.loads(proof_path.read_text()).get("title_aliases", {}) if proof_path.exists() else {}
    report_path = ROOT / "reports/enrichment.json"
    report = json.loads(report_path.read_text()) if report_path.exists() else {"schema_version": 1, "jobs": {}}
    report.setdefault("baseline_abstract_count", sum(e["abstract_count"] for e in json.loads((ROOT / "data/catalog/manifest.json").read_text())["editions"]))
    jobs = {}
    if "pmlr" in args.stages and "ICML" in args.venues:
        for year in args.years:
            if any(p.venue == "ICML" and p.year == year and not p.abstract for p in papers):
                source = f"https://proceedings.mlr.press/v{PMLR_VOLUMES[year]}/assets/bib/citeproc.yaml"
                jobs[f"pmlr:{year}"] = (lambda u=source, y=year: parse_pmlr_yaml(client.get(u), u, y), False)
    if "virtual" in args.stages:
        for venue in ("CVPR", "ICCV", "ECCV", "NeurIPS", "ICLR"):
            if venue not in args.venues:
                continue
            for year in args.years:
                if any(p.venue == venue and p.year == year and (not p.abstract or not is_paper_url(p.url)) for p in papers):
                    jobs[f"virtual:{venue}:{year}"] = (lambda v=venue, y=year: indexer.virtual_catalog(v, y)[0], False)
    if "aaai" in args.stages and "AAAI" in args.venues and any(p.venue == "AAAI" and not p.abstract for p in papers):
        jobs[f"aaai:oai:{args.aaai_from}"] = (lambda: collect_aaai(client, args.aaai_from), False)
    if "kdd" in args.stages and "KDD" in args.venues:
        for year in args.years:
            if year == 2024:
                jobs["kdd:crossref-links:2024"] = (lambda: collect_kdd2024(client, papers, verified_aliases), False)
            if year in KDD_CONTENTS:
                source = KDD_CONTENTS[year]
                jobs[f"kdd:toc:{year}"] = (lambda u=source, y=year: parse_acm_toc(client.get(u), u, y), True)
    if "titles" in args.stages:
        selected = [p for p in papers if p.venue in args.venues and p.year in args.years
                    and p.url in verified_aliases and ((is_paper_url(p.url) and verified_aliases[p.url]["source"] == p.url)
                    or verified_aliases[p.url]["source"].startswith("https://api.crossref.org/works/"))]
        if selected:
            jobs["titles:official_articles"] = (lambda rows=selected: collect_title_corrections(client, rows, verified_aliases), False)
    if "openalex" in args.stages:
        for year in args.years:
            selected = [p for p in papers if p.year == year and p.venue in args.venues
                        and not p.abstract and p.url.startswith(("https://doi.org/", "https://aclanthology.org/"))]
            if selected:
                jobs[f"openalex:{','.join(sorted(args.venues))}:{year}"] = (lambda rows=selected: collect_openalex(client, rows), False)
    if "pages" in args.stages:
        for path in sorted((ROOT / "reports").glob("abstract-pages*.json")):
            jobs[f"pages:{path.name}"] = (lambda p=path: collect_pages(client, p, args.venues, args.years), False)
    with ThreadPoolExecutor(max_workers=args.workers) as pool:
        pending = {pool.submit(function): (name, tracks) for name, (function, tracks) in jobs.items()}
        for future in as_completed(pending):
            name, tracks = pending[future]
            try:
                metadata = future.result()
                diagnostics = {}
                if name.startswith(("aaai:oai:", "openalex:")):
                    metadata, diagnostics = metadata
                staged_papers, staged_aliases = deepcopy(papers), deepcopy(aliases)
                outcome = merge_metadata(staged_papers, metadata, update_tracks=tracks, verified_aliases=verified_aliases)
                for correction in outcome["title_corrections"]:
                    staged_aliases["aliases"][correction["old_id"]] = correction["id"]
                    staged_aliases["corrections"].append(correction)
                expected_ids = set()
                for identity in identities:
                    seen = set()
                    while identity in staged_aliases["aliases"]:
                        if identity in seen:
                            raise ValueError("Catalog identity alias cycle")
                        seen.add(identity)
                        identity = staged_aliases["aliases"][identity]
                    expected_ids.add(identity)
                if {p.identity for p in staged_papers} != expected_ids or len(staged_papers) != len(expected_ids):
                    raise ValueError("Metadata join changed membership outside verified title corrections")
                temporary_aliases = aliases_path.with_suffix(".tmp")
                temporary_aliases.write_text(json.dumps(staged_aliases, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
                temporary_aliases.replace(aliases_path)
                outcome.update({"status": diagnostics.get("status", "completed"), "metadata_records": len(metadata)})
                if diagnostics:
                    outcome["harvest"] = diagnostics
                save_papers(staged_papers, input_path)
                papers, aliases = staged_papers, staged_aliases
                print(name, json.dumps({k: v for k, v in outcome.items() if k not in ("title_conflicts", "title_corrections", "track_changes", "harvest")}), flush=True)
            except Exception as error:
                outcome = {"status": "failed", "error": str(error)}
                print(name, str(error), flush=True)
            if name in report["jobs"]:
                report.setdefault("previous_attempts", []).append({"job": name, **report["jobs"][name]})
            report["jobs"][name] = {**outcome, "checked_at": datetime.now(timezone.utc).isoformat()}
            prior_sources = {r["url"]: r for r in report.get("http_sources", [])}
            prior_sources.update(client.used)
            report["http_sources"] = sorted(prior_sources.values(), key=lambda r: r["url"])
            report["paper_count"] = len(papers)
            report["abstract_count"] = sum(bool(p.abstract) for p in papers)
            report["missing_abstract_count"] = len(papers) - report["abstract_count"]
            report["catalog_id_sha256"] = hashlib.sha256("\n".join(sorted(p.identity for p in papers)).encode()).hexdigest()
            temporary = report_path.with_suffix(".tmp")
            temporary.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
            temporary.replace(report_path)
    after = sum(bool(p.abstract) for p in papers)
    print(f"Abstracts {before:,} -> {after:,}. Catalog records {len(papers):,}.", flush=True)
    return int(any(report["jobs"][name]["status"] != "completed" for name in jobs))


if __name__ == "__main__":
    raise SystemExit(main())
