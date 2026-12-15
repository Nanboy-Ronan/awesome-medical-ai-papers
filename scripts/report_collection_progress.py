#!/usr/bin/env python3
"""Describe catalog and review completeness without assigning research topics."""
from collections import Counter
import csv
import json
from pathlib import Path
from build_catalog_index import load_papers
from paper_index.sources import publication_status
ROOT = Path(__file__).resolve().parents[1]


def main():
    manifest = json.loads((ROOT / 'data/catalog/manifest.json').read_text())
    enrichment = json.loads((ROOT / 'reports/enrichment.json').read_text())
    reviews = json.loads((ROOT / 'reports/scope-review.json').read_text())
    batches = [(path, json.loads(path.read_text()))
               for path in sorted((ROOT / 'reports/reviews').glob('*.json'))]
    audit = json.loads((ROOT / 'reports/scope-audit-sample.json').read_text())
    coverage = json.loads((ROOT / 'reports/coverage.json').read_text())
    failures = {}
    for row in coverage.get('abstract_fetch_failures', []):
        failures.setdefault(row['id'], set()).add(row['error'])
    missing = []
    for paper in load_papers(ROOT / 'data/catalog'):
        if not paper.abstract:
            missing.append({'id': paper.identity, 'venue': paper.venue, 'year': paper.year,
                            'title': paper.title, 'url': paper.url, 'track': paper.track,
                            'publication_status': publication_status(paper.title),
                            'source_outcome': ' | '.join(sorted(failures.get(paper.identity, {'No abstract from the verified primary and supplemental metadata sources'})))})
    destination = ROOT / 'reports/missing-abstracts.csv'
    with destination.open('w', newline='', encoding='utf-8') as handle:
        columns = ['id', 'venue', 'year', 'title', 'url', 'track', 'publication_status', 'source_outcome']
        writer = csv.DictWriter(handle, fieldnames=columns, lineterminator='\n')
        writer.writeheader()
        writer.writerows(sorted(missing, key=lambda r: r['id']))
    n = manifest['paper_count']
    a = sum(e['abstract_count'] for e in manifest['editions'])
    states = manifest['medical_status_counts']
    baseline = enrichment['baseline_abstract_count']
    lines = ['# Catalog enrichment and scope review', '',
             f'The 2022–2026 catalog has **{n:,} source-listed records** across **{len(manifest["editions"])} held editions** in eleven conference families. '
             f'**{a:,} have abstracts ({100*a/n:.3f}%)**, up from {baseline:,}; **{n-a:,} remain missing**. '
             'These are catalog records, not a count of medical papers or a single research track.', '',
             f'Abstract enrichment added **{a-baseline:,} abstracts**. The catalog preserves all indexed membership, including explicitly labeled nonresearch formats and source withdrawal markers. '
             f'**{manifest.get("identity_alias_count", 0)} earlier identities** remain available through verified title aliases.', '',
             '[Full snapshot and provenance](../data/catalog/manifest.json) · [Medical index](../data/catalog/medical_index.csv.gz) · '
             '[Missing abstracts](missing-abstracts.csv) · [Retrieval and review methods](../docs/enrichment.md)', '',
             '## Medical scope state', '', '| State | Records |', '|---|---:|',
             *[f'| {name} | {states.get(name, 0):,} |' for name in ('included', 'pending_review', 'excluded', 'unreviewed')], '',
             'Included records comprise the existing curated list and newly approved scope decisions. Pending records are screening matches or stale reviews; unreviewed records have not been established as nonmedical. '
             'The full index contains no analysis topic assignments. Reviewed inclusions appear in README and the searchable catalog. The published 2023–2025 studies retain their original cohort.', '',
             '## Review history', '',
             f'The initial enrichment batch contains **{len(reviews["records"])} explicit decisions**: '
             f'**{reviews["new_decisions"].get("include", 0)} inclusions** and **{reviews["new_decisions"].get("exclude", 0)} exclusions**. '
             'It includes abstract reading, full-text checks where necessary, official publication-type checks, and a source withdrawal check. '
             'This batch does not resolve the full candidate queue.', '',
             '[Decision records](scope-review.json) · [Curation ledger](../data/curation.json) · [Full-text followup](../data/scope_followup.json)', '',
             '| Subsequent cohort | Reviewed | Included | Excluded | Needs full text | Full-text checks |',
             '|---|---:|---:|---:|---:|---:|',
             *[f'| [{batch["batch_id"]}](reviews/{path.name}) | {len(batch["records"])} | '
               f'{Counter(r["decision"] for r in batch["records"])["include"]} | '
               f'{Counter(r["decision"] for r in batch["records"])["exclude"]} | '
               f'{Counter(r["decision"] for r in batch["records"])["needs_full_text"]} | '
               f'{sum("full_text_evidence" in r for r in batch["records"])} |'
               for path, batch in batches], '',
             'Cohorts freeze their original pending membership against a baseline catalog checksum. '
             'Completing one pending cohort does not establish exhaustive recall among its unflagged records. '
             '[CVPR 2022 review notes](reviews/2026-12-15-cvpr2022.md) document the first complete pending cohort.', '',
             '## Independent omission audit', '',
             f'The fixed sample contains **{len(audit["records"])} unflagged records**, one per held edition. '
             'It was drawn independently of abstract availability. The stored eligibility frame and checksum allow the original draw to be replayed after metadata changes.', '',
             '| Abstract observation | Records |', '|---|---:|',
             *[f'| {name} | {count} |' for name, count in sorted(Counter(r['audit_decision'] for r in audit['records']).items())], '',
             'These are limited abstract observations, not validated full-text negatives. The unresolved audit cases require full-text review. '
             'A 48-record stratified audit cannot establish exhaustive medical recall.', '',
             '[Sample, seed, population sizes and evidence](scope-audit-sample.json) · [Stored sampling frame](scope-audit-sample.frame.jsonl.gz)', '',
             '## Abstracts by conference edition', '', '| Venue | Year | Catalog records | Abstracts | Missing |', '|---|---:|---:|---:|---:|',
             *[f'| {e["venue"]} | {e["year"]} | {e["paper_count"]:,} | {e["abstract_count"]:,} | {e["paper_count"]-e["abstract_count"]:,} |' for e in manifest['editions']], '',
             '## Source attempts and remaining work', '',
             'The enrichment JSON retains historical failed or partial source attempts, including the AAAI OAI server error and an uncached optional PMLR source. '
             'Later official pages can resolve those gaps; the per-edition table above reports current coverage. '
             'OpenAlex abstracts are supplemental metadata, joined by verified identifiers and titles while retaining conference years.', '',
             'Remaining work is the medical scope review of the pending queue, full-text checks for ambiguous cases, broader checks of unflagged records, and retrieval of the listed abstract gaps. '
             'A complete catalog and high abstract coverage do not establish a complete medical subset. Topic sorting and trend analysis follow an explicit reviewed cohort.', '',
             '[Detailed source attempts and checksums](enrichment.json) · [Conference source coverage](coverage.md) · [Remaining screening queue](candidates.csv)', '']
    (ROOT / 'reports/enrichment.md').write_text('\n'.join(lines), encoding='utf-8')
    print(f'Wrote collection report and {len(missing)} missing-abstract records.')


if __name__ == '__main__':
    main()
