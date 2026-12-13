#!/usr/bin/env python3
"""Persist complete conference catalogs and medical review state before topic analysis."""

import argparse
from collections import Counter, defaultdict
from dataclasses import fields
import csv
import gzip
import hashlib
import io
import json
from pathlib import Path

from paper_index.pipeline import Rules, read_readme, review_is_stale
from paper_index.sources import Paper, VENUES, YEARS, key, publication_status

ROOT = Path(__file__).resolve().parents[1]
PAPER_FIELDS = {field.name for field in fields(Paper)}


def index_record(paper, rules, reviews, listed):
    metadata = paper.to_dict()
    screening = rules.screen(paper)
    review = reviews.get(paper.identity)
    stale = bool(review and review_is_stale(review, metadata))
    reason = ""
    if stale:
        status, reason = "pending_review", "Existing review metadata differs from the catalog"
    elif review:
        status = "included" if review["decision"] == "include" else "excluded"
        reason = review.get("reason", review.get("summary", ""))
    elif (paper.venue, paper.year, key(paper.title)) in listed:
        status, reason = "included", "Existing curated README entry"
    elif screening["decision"] != "not_flagged":
        status = "pending_review"
    else:
        status = "unreviewed"
    return {**metadata, "publication_status": publication_status(paper.title), "abstract_available": bool(paper.abstract), "medical_status": status, "review_reason": reason,
            "review_method": review.get("review_method", "curation_ledger") if review and not stale else "",
            "screening_decision": screening["decision"], "stale_review": stale,
            "screening_evidence": [{"field": item["field"], "terms": item["terms"]}
                                   for item in screening["evidence"]]}


def load_papers(path):
    if path.is_dir():
        manifest = json.loads((path / "manifest.json").read_text())
        for edition in manifest["editions"]:
            source = path / edition["file"]
            payload = source.read_bytes()
            if hashlib.sha256(payload).hexdigest() != edition["sha256"]:
                raise ValueError(f"Snapshot checksum mismatch for {source}")
            for line in gzip.decompress(payload).decode("utf-8").splitlines():
                row = json.loads(line)
                yield Paper(**{name: row[name] for name in PAPER_FIELDS if name in row})
    else:
        with path.open(encoding="utf-8") as handle:
            for line in handle:
                row = json.loads(line)
                yield Paper(**{name: row[name] for name in PAPER_FIELDS if name in row})


def write_index(papers, coverage, rules, ledger, readme, output, aliases=None):
    listed = {(r["venue"], r["year"], key(r["title"])) for r in read_readme(readme)}
    grouped = defaultdict(list)
    identities = set()
    for paper in papers:
        if paper.identity in identities:
            raise ValueError(f"Duplicate catalog identity {paper.identity}")
        identities.add(paper.identity)
        grouped[(paper.venue, paper.year)].append(index_record(paper, rules, ledger["reviewed"], listed))
    reverse_aliases = defaultdict(list)
    for old_id, new_id in (aliases or {}).items():
        visited = {old_id}
        while new_id in (aliases or {}):
            if new_id in visited:
                raise ValueError("Catalog alias cycle")
            visited.add(new_id)
            new_id = aliases[new_id]
        if new_id not in identities:
            raise ValueError(f"Catalog alias target missing: {new_id}")
        reverse_aliases[new_id].append(old_id)
    for rows in grouped.values():
        for row in rows:
            row["alternate_ids"] = sorted(reverse_aliases[row["id"]])
    editions = {(e["venue"], e["year"]): e for e in coverage["coverage"]}
    for edition, rows in grouped.items():
        if edition not in editions or editions[edition]["status"] != "indexed":
            raise ValueError(f"Catalog source coverage is unverified for {edition}")
    for edition, source in editions.items():
        if source["status"] == "indexed" and len(grouped.get(edition, [])) != source["paper_count"]:
            raise ValueError(f"Catalog count differs from coverage for {edition}")
    output.mkdir(parents=True, exist_ok=True)
    manifest = {"schema_version": 1, "paper_count": len(identities), "editions": [],
                "requested_scope": {"venues": list(VENUES), "years": list(YEARS)},
                "coverage_gaps": [{"venue": venue, "year": year,
                                   "status": editions.get((venue, year), {}).get("status", "not_indexed")}
                                  for venue in VENUES for year in YEARS
                                  if editions.get((venue, year), {}).get("status") not in ("indexed", "not_held")],
                "medical_status_counts": {}, "screening_rules_sha256": rules.sha256,
                "source_coverage": coverage["coverage"], "http_sources": coverage["http_sources"],
                "readme_sha256": hashlib.sha256(readme.read_bytes()).hexdigest(),
                "curation_sha256": hashlib.sha256(json.dumps(ledger, sort_keys=True, ensure_ascii=False).encode()).hexdigest(),
                "limitations": ["Medical recall remains unverified. Unreviewed records remain in the complete catalog.",
                                "Pending reviews include title, abstract, broad-domain, and biology-screen matches.",
                                "Coverage applies to the listed venue/year editions. Historical and current-year completeness require reconciliation against the requested edition inventory."]}
    counts = Counter()
    medical_rows = []
    for (venue, year), rows in sorted(grouped.items()):
        rows.sort(key=lambda r: r["id"])
        relative = f"{venue}/{year}.jsonl.gz"
        destination = output / relative
        destination.parent.mkdir(parents=True, exist_ok=True)
        payload = gzip.compress("".join(json.dumps(row, ensure_ascii=False) + "\n" for row in rows).encode(), mtime=0)
        temporary = destination.with_suffix(".tmp")
        temporary.write_bytes(payload)
        temporary.replace(destination)
        statuses = Counter(row["medical_status"] for row in rows)
        counts.update(statuses)
        manifest["editions"].append({"venue": venue, "year": year, "file": relative,
                                     "paper_count": len(rows), "abstract_count": sum(bool(r["abstract"]) for r in rows),
                                     "medical_status_counts": dict(statuses), "sha256": hashlib.sha256(payload).hexdigest()})
        medical_rows.extend(r for r in rows if r["medical_status"] in ("included", "pending_review"))
    manifest["medical_status_counts"] = dict(counts)
    manifest["publication_status_counts"] = dict(Counter(row["publication_status"] for rows in grouped.values() for row in rows))
    manifest["abstract_count"] = sum(e["abstract_count"] for e in manifest["editions"])
    manifest["missing_abstract_count"] = len(identities) - manifest["abstract_count"]
    manifest["catalog_id_sha256"] = hashlib.sha256("\n".join(sorted(identities)).encode()).hexdigest()
    manifest["identity_alias_count"] = len(aliases or {})
    manifest["medical_index_count"] = len(medical_rows)
    buffer = io.StringIO(newline="")
    columns = ["id", "venue", "year", "track", "title", "url", "publication_status", "medical_status", "screening_decision", "stale_review", "review_method", "review_reason", "abstract_available", "abstract_source"]
    writer = csv.DictWriter(buffer, fieldnames=columns, extrasaction="ignore", lineterminator="\n")
    writer.writeheader()
    writer.writerows(medical_rows)
    payload = gzip.compress(buffer.getvalue().encode(), mtime=0)
    (output / "medical_index.csv.gz").write_bytes(payload)
    manifest["medical_index_sha256"] = hashlib.sha256(payload).hexdigest()
    temporary = output / ".manifest.tmp"
    temporary.write_text(json.dumps(manifest, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    temporary.replace(output / "manifest.json")
    return manifest


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--input", type=Path, help="Full JSONL index or existing snapshot directory")
    parser.add_argument("--output", type=Path, default=ROOT / "data/catalog")
    args = parser.parse_args()
    source = args.input or (ROOT / "data/papers.jsonl")
    if not source.exists() and args.input is None:
        source = args.output
    coverage = json.loads((ROOT / "reports/coverage.json").read_text())
    rules = Rules(ROOT / "config/medical_topics.json")
    ledger = json.loads((ROOT / "data/curation.json").read_text())
    # Load an existing snapshot before replacing any of its shards.
    papers = list(load_papers(source))
    aliases_path = ROOT / "data/catalog_aliases.json"
    aliases = json.loads(aliases_path.read_text())["aliases"] if aliases_path.exists() else {}
    result = write_index(papers, coverage, rules, ledger, ROOT / "README.md", args.output, aliases)
    print(json.dumps({"papers": result["paper_count"], "medical_status_counts": result["medical_status_counts"],
                      "editions": len(result["editions"]), "output": str(args.output)}, indent=2))


if __name__ == "__main__":
    main()
