#!/usr/bin/env python3
"""Cache missing article abstracts and record verified results for a later merge."""

import argparse
from collections import Counter
from datetime import datetime, timezone
import hashlib
import json
from pathlib import Path
import threading
from urllib.parse import urlparse

from build_catalog_index import load_papers
from paper_index.pipeline import Rules, enrich_missing, is_paper_url
from paper_index.sources import Client, FetchError, VENUES, YEARS

ROOT = Path(__file__).resolve().parents[1]


class HarvestClient(Client):
    def __init__(self, cache, editions, **kwargs):
        super().__init__(cache, **kwargs)
        self.editions = editions
        self.harvest_lock = threading.Lock()
        self.failures = Counter()
        self.deferred = set()

    def get(self, url):
        host = urlparse(url).netloc
        edition = self.editions.get(url, (host,))
        body, meta = self.paths(url)
        if not (body.exists() and meta.exists()):
            with self.harvest_lock:
                if host in self.deferred or edition in self.deferred:
                    raise FetchError(f"Source deferred after repeated access failures: {host} {edition}")
        try:
            document = super().get(url)
        except FetchError as error:
            blocked = any(s in str(error).lower() for s in ("http 403", "http 429", "access-challenge"))
            group = host if blocked else edition
            with self.harvest_lock:
                self.failures[group] += 1
                if self.failures[group] >= 8:
                    self.deferred.add(group)
            raise
        with self.harvest_lock:
            self.failures[edition] = 0
            self.failures[host] = 0
        return document


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--venues", nargs="+", choices=VENUES, default=list(VENUES))
    parser.add_argument("--years", nargs="+", type=int, choices=YEARS, default=list(YEARS))
    parser.add_argument("--workers", type=int, default=8)
    parser.add_argument("--offline", action="store_true")
    parser.add_argument("--delay", type=float, default=0.5, help="Minimum seconds between requests to the same host")
    parser.add_argument("--report", type=Path, default=ROOT / "reports/abstract-pages.json")
    args = parser.parse_args()
    if args.workers < 1 or args.delay < 0:
        parser.error("--workers must be positive and delay must be nonnegative")
    source = ROOT / "data/papers.jsonl"
    papers = [p for p in load_papers(source if source.exists() else ROOT / "data/catalog")
              if p.venue in args.venues and p.year in args.years and not p.abstract and is_paper_url(p.url)]
    editions = {p.url: (p.venue, p.year) for p in papers}
    client = HarvestClient(ROOT / ".cache/proceedings", editions, offline=args.offline, timeout=30, delay=args.delay)
    failures = enrich_missing(papers, Rules(ROOT / "config/medical_topics.json"), client, "all", args.workers)
    successful = [{"id": p.identity, "venue": p.venue, "year": p.year, "title": p.title,
                   "url": p.url, "source": p.abstract_source,
                   "abstract_sha256": hashlib.sha256(p.abstract.encode()).hexdigest()}
                  for p in papers if p.abstract]
    report = {"schema_version": 1, "checked_at": datetime.now(timezone.utc).isoformat(),
              "venues": args.venues, "years": args.years, "requested": len(papers),
              "verified_count": len(successful), "failed_count": len(failures),
              "verified": successful, "failures": failures,
              "http_sources": sorted(client.used.values(), key=lambda row: row["url"])}
    temporary = args.report.with_suffix(".tmp")
    temporary.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    temporary.replace(args.report)
    print(f"Verified {len(successful):,}/{len(papers):,} abstract pages. Report {args.report}", flush=True)
    return int(bool(failures))


if __name__ == "__main__":
    raise SystemExit(main())
