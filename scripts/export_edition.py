#!/usr/bin/env python3
"""Save an indexed edition and its curated medical subset for reuse."""

import argparse
from collections import Counter
import gzip
import hashlib
import json
from pathlib import Path

from paper_index.pipeline import read_readme
from paper_index.research import TopicRules, eligible, write_csv
from paper_index.sources import key

ROOT = Path(__file__).resolve().parents[1]


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--venue", required=True)
    parser.add_argument("--year", required=True, type=int)
    parser.add_argument("--output", required=True, type=Path)
    args = parser.parse_args()
    papers = [json.loads(line) for line in (ROOT / "data/papers.jsonl").open()]
    papers = sorted((p for p in papers if (p["venue"], p["year"]) == (args.venue, args.year)),
                    key=lambda p: p["id"])
    coverage = json.loads((ROOT / "reports/coverage.json").read_text())
    edition = next(r for r in coverage["coverage"] if (r["venue"], r["year"]) == (args.venue, args.year))
    if edition["status"] != "indexed" or len(papers) != edition["paper_count"]:
        raise ValueError("An export requires a successfully indexed, complete edition")
    curated = {(r["venue"], r["year"], key(r["title"])) for r in read_readme(ROOT / "README.md")}
    rules_path = ROOT / "config/research_topics.json"
    rules = TopicRules(json.loads(rules_path.read_text()))
    medical = []
    for p in papers:
        if (p["venue"], p["year"], key(p["title"])) in curated:
            medical.append({**{k: p[k] for k in ("id", "venue", "year", "title", "url", "track")},
                            "domains": "; ".join(rules.labels(p["title"], "domain")),
                            "methods": "; ".join(rules.labels(p["title"], "method")),
                            "abstract_available": bool(p["abstract"]), "eligible_research": eligible(p)})
    if not medical:
        raise ValueError("No curated medical papers in this edition")
    args.output.mkdir(parents=True, exist_ok=True)
    payload = "".join(json.dumps(p, ensure_ascii=False) + "\n" for p in papers).encode()
    snapshot = args.output / "papers.jsonl.gz"
    snapshot.write_bytes(gzip.compress(payload, mtime=0))
    write_csv(args.output / "medical_papers.csv", medical, list(medical[0]))
    manifest = {"schema_version": 1, "venue": args.venue, "year": args.year,
                "paper_count": len(papers), "abstract_count": sum(bool(p["abstract"]) for p in papers),
                "curated_medical_count": len(medical), "tracks": dict(Counter(p["track"] for p in papers)),
                "coverage": edition,
                "http_sources": [r for r in coverage["http_sources"] if r["url"] in edition["sources"]],
                "files": {name: hashlib.sha256((args.output / name).read_bytes()).hexdigest()
                          for name in ("papers.jsonl.gz", "medical_papers.csv")},
                "uncompressed_sha256": hashlib.sha256(payload).hexdigest(),
                "topic_rules_sha256": hashlib.sha256(rules_path.read_bytes()).hexdigest()}
    (args.output / "manifest.json").write_text(json.dumps(manifest, indent=2, ensure_ascii=False) + "\n")
    print(f"Exported {len(papers):,} papers and {len(medical):,} curated medical records to {args.output}")


if __name__ == "__main__":
    main()
