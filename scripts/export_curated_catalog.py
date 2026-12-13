#!/usr/bin/env python3
"""Export the current reviewed list for browsing independently of historical studies."""

import hashlib
import json
from pathlib import Path

from build_catalog_index import load_papers
from paper_index.curation import validate_ledger
from paper_index.pipeline import read_readme
from paper_index.research import TopicRules, eligible, write_csv
from paper_index.sources import key

ROOT = Path(__file__).resolve().parents[1]


def main():
    papers = list(load_papers(ROOT / "data/catalog"))
    index = {p.identity: p.to_dict() for p in papers}
    ledger = json.loads((ROOT / "data/curation.json").read_text())
    validate_ledger(ledger, index)
    lookup = {(p.venue, p.year, key(p.title)): p for p in papers}
    entries = read_readme(ROOT / "README.md")
    rules_path = ROOT / "config/research_topics.json"
    rules = TopicRules(json.loads(rules_path.read_text()))
    rows, seen = [], set()
    for entry in entries:
        paper = lookup[(entry["venue"], entry["year"], key(entry["title"]))]
        if paper.identity in seen:
            raise ValueError(f"Duplicate curated entry: {paper.identity}")
        seen.add(paper.identity)
        row = paper.to_dict()
        rows.append({**{field: row[field] for field in ("id", "venue", "year", "title", "track")},
                     "url": entry["url"],
                     "domains": "; ".join(rules.labels(paper.title, "domain")),
                     "methods": "; ".join(rules.labels(paper.title, "method")),
                     "abstract_available": bool(paper.abstract), "eligible_research": eligible(row)})
    rows.sort(key=lambda r: (-r["year"], r["venue"], r["id"]))
    output = ROOT / "data/curated"
    output.mkdir(exist_ok=True)
    destination = output / "medical_papers.csv"
    write_csv(destination, rows, list(rows[0]))
    manifest = {"schema_version": 1, "paper_count": len(rows),
                "years": sorted({r["year"] for r in rows}),
                "readme_sha256": hashlib.sha256((ROOT / "README.md").read_bytes()).hexdigest(),
                "catalog_manifest_sha256": hashlib.sha256((ROOT / "data/catalog/manifest.json").read_bytes()).hexdigest(),
                "topic_rules_sha256": hashlib.sha256(rules_path.read_bytes()).hexdigest(),
                "medical_papers_sha256": hashlib.sha256(destination.read_bytes()).hexdigest(),
                "label_basis": "Deterministic title labels for navigation; historical analysis outputs retain their own cohorts."}
    (output / "manifest.json").write_text(json.dumps(manifest, indent=2) + "\n")
    print(f"Exported {len(rows):,} curated papers for {min(manifest['years'])}–{max(manifest['years'])}.")


if __name__ == "__main__":
    main()
