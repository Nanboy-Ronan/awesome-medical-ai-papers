#!/usr/bin/env python3
"""Build complete conference catalogs, then screen and reconcile with README."""

from __future__ import annotations

import argparse
import hashlib
from collections import defaultdict
from concurrent.futures import ThreadPoolExecutor, as_completed
import json
from pathlib import Path
import sys

from paper_index.sources import Client, Indexer, Paper, VENUES, YEARS, deduplicate, supplement
from paper_index.pipeline import Rules, enrich_missing, write_reports


ROOT = Path(__file__).resolve().parents[1]


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--years", nargs="+", type=int, choices=YEARS, default=list(YEARS))
    parser.add_argument("--venues", nargs="+", choices=VENUES, default=list(VENUES))
    parser.add_argument("--readme", type=Path, default=ROOT / "README.md")
    parser.add_argument("--rules", type=Path, default=ROOT / "config/medical_topics.json")
    parser.add_argument("--curation", type=Path, default=ROOT / "data/curation.json",
                        help="Manual review ledger; known exclusions leave the pending queue")
    parser.add_argument("--cache-dir", type=Path, default=ROOT / ".cache/proceedings")
    parser.add_argument("--data-dir", type=Path, default=ROOT / "data")
    parser.add_argument("--report-dir", type=Path, default=ROOT / "reports")
    parser.add_argument("--workers", type=int, default=4)
    parser.add_argument("--delay", type=float, default=0.5, help="Minimum seconds between requests per host")
    parser.add_argument("--offline", action="store_true", help="Use cached responses only; missing responses remain failures")
    parser.add_argument("--refresh", action="store_true", help="Refetch HTTP data instead of using cache")
    parser.add_argument("--include-findings", action=argparse.BooleanOptionalAction, default=True, help="Include separately labeled ACL/EMNLP/NAACL Findings (default: enabled)")
    parser.add_argument("--abstracts", choices=("none", "candidates", "all"), default="none",
                        help="Extra per-paper abstract fetches; bulk abstracts are always used. 'all' can require many thousands of requests")
    parser.add_argument("--rescreen", action="store_true", help="Reuse existing data/papers.jsonl, skipping catalog crawling; cannot expand its coverage")
    parser.add_argument("--append", action="store_true", help="Replace requested editions while retaining the existing index and coverage")
    parser.add_argument("--catalogs-only", action="store_true", help="Enumerate membership without optional bulk abstract downloads")
    args = parser.parse_args(argv)
    if args.append and args.rescreen:
        parser.error("--append and --rescreen cannot be combined")
    if args.workers < 1 or args.delay < 0:
        parser.error("--workers must be positive and --delay must be nonnegative")
    if args.offline and args.refresh:
        parser.error("--offline and --refresh cannot be combined")
    client = Client(args.cache_dir, offline=args.offline, refresh=args.refresh, delay=args.delay)
    rules = Rules(args.rules)
    curation = json.loads(args.curation.read_text(encoding="utf-8")) if args.curation.exists() else None
    papers = []
    coverage = []
    if args.rescreen:
        # Retain the original crawl coverage and source provenance.
        prior = json.loads((args.report_dir / "coverage.json").read_text(encoding="utf-8"))
        coverage = prior["coverage"]
        for row in prior.get("http_sources", []):
            client.used[row["url"]] = row
        for line in (args.data_dir / "papers.jsonl").read_text(encoding="utf-8").splitlines():
            row = json.loads(line)
            row.pop("id", None)
            papers.append(Paper(**row))
    else:
        proof_path = ROOT / "data/metadata_review.json"
        metadata_reviews = json.loads(proof_path.read_text()).get("title_aliases", {}) if proof_path.exists() else {}
        indexer = Indexer(client, include_findings=args.include_findings, supplement_abstracts=not args.catalogs_only,
                          metadata_reviews=metadata_reviews)
        with ThreadPoolExecutor(max_workers=args.workers) as pool:
            jobs = {pool.submit(indexer.index, v, y): (v, y) for v in dict.fromkeys(args.venues) for y in sorted(set(args.years))}
            for future in as_completed(jobs):
                venue, year = jobs[future]
                try:
                    rows, status = future.result()
                except Exception as exc:
                    rows, status = [], {"venue": venue, "year": year, "status": "failed", "sources": [], "notes": [], "error": str(exc)}
                papers.extend(rows)
                coverage.append(status)
                print(f"{venue} {year}: {status['status']}, {len(rows):,} papers, "
                      f"{sum(bool(p.abstract) for p in rows):,} abstracts" + (f" — {status['error']}" if status.get("error") else ""), flush=True)
    if args.catalogs_only and not args.rescreen and (args.data_dir / "papers.jsonl").exists():
        previous_by_edition = defaultdict(list)
        current_by_edition = defaultdict(list)
        for line in (args.data_dir / "papers.jsonl").read_text(encoding="utf-8").splitlines():
            row = json.loads(line)
            row.pop("id", None)
            previous_by_edition[(row["venue"], row["year"])].append(Paper(**row))
        for paper in papers:
            current_by_edition[(paper.venue, paper.year)].append(paper)
        for edition, rows in current_by_edition.items():
            supplement(rows, previous_by_edition[edition])
    if args.append:
        if any(row["status"] == "failed" for row in coverage):
            print("Append cancelled because a requested edition failed; existing outputs retained.", file=sys.stderr)
            return 1
        prior = json.loads((args.report_dir / "coverage.json").read_text(encoding="utf-8"))
        replaced = {(v, y) for v in args.venues for y in args.years}
        for line in (args.data_dir / "papers.jsonl").read_text(encoding="utf-8").splitlines():
            row = json.loads(line)
            if (row["venue"], row["year"]) not in replaced:
                row.pop("id", None)
                papers.append(Paper(**row))
        coverage.extend(row for row in prior["coverage"] if (row["venue"], row["year"]) not in replaced)
        for row in prior.get("http_sources", []):
            client.used.setdefault(row["url"], row)
    papers = deduplicate(papers)
    failures = enrich_missing(papers, rules, client, args.abstracts, args.workers)
    coverage.sort(key=lambda e: (VENUES.index(e["venue"]), e["year"]))
    options = {k: str(v) if isinstance(v, Path) else v for k, v in vars(args).items()}
    # Paths in the report stay portable across checkouts.
    for field in ("readme", "rules", "curation", "cache_dir", "data_dir", "report_dir"):
        try:
            options[field] = str(Path(options[field]).relative_to(ROOT))
        except ValueError:
            pass
    if curation is not None:
        options["curation_sha256"] = hashlib.sha256(args.curation.read_bytes()).hexdigest()
    if args.rescreen or args.append:
        original_options = prior.get("options", {})
        while "original_index_options" in original_options:
            original_options = original_options["original_index_options"]
        options["original_index_options"] = original_options
        failures = prior.get("abstract_fetch_failures", []) + failures
    enriched = args.report_dir / "enrichment.json"
    if (args.rescreen or args.append) and enriched.exists():
        for row in json.loads(enriched.read_text()).get("http_sources", []):
            client.used.setdefault(row["url"], row)
    if args.rescreen or args.append:
        for path in sorted(args.report_dir.glob("abstract-pages*.json")):
            failures.extend(json.loads(path.read_text()).get("failures", []))
        aliases_path = args.data_dir / "catalog_aliases.json"
        aliases = json.loads(aliases_path.read_text())["aliases"] if aliases_path.exists() else {}
        resolved = []
        for failure in failures:
            identity, seen = failure["id"], set()
            while identity in aliases:
                if identity in seen:
                    raise ValueError("Abstract failure identity alias cycle")
                seen.add(identity)
                identity = aliases[identity]
            resolved.append({**failure, "id": identity})
        failures = resolved
    missing_ids = {p.identity for p in papers if not p.abstract}
    failures = list({(r["id"], r["url"], r["error"]): r for r in failures if r["id"] in missing_ids}.values())
    report = write_reports(papers, coverage, rules, args.readme, args.data_dir, args.report_dir, client, failures, options, curation)
    print(f"Indexed {report['paper_count']:,} unique papers; {report['abstract_count']:,} abstracts; "
          f"{report['candidate_count']:,} unlisted screening items; {report['failed_editions']} failed editions.")
    print(f"Coverage: {args.report_dir / 'coverage.md'}\nCandidates: {args.report_dir / 'candidates.md'}")
    # Reports are useful even after a failure; automation must still see failure.
    return 1 if report["failed_editions"] else 0


if __name__ == "__main__":
    sys.exit(main())
