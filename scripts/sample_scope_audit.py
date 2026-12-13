#!/usr/bin/env python3
"""Select an independent, deterministic unflagged sample in every held edition."""
import argparse
from collections import defaultdict
import hashlib
import gzip
import json
from pathlib import Path
from build_catalog_index import load_papers
from paper_index.pipeline import Rules, read_readme
from paper_index.sources import key
ROOT = Path(__file__).resolve().parents[1]


def select_sample(papers, rules, reviews, listed, seed, per_edition, frame=None):
    groups = defaultdict(list)
    for paper in papers:
        if (paper.identity not in reviews and (paper.venue, paper.year, key(paper.title)) not in listed
                and rules.screen(paper)['decision'] == 'not_flagged'):
            groups[(paper.venue, paper.year)].append(paper)
    selected, populations = [], []
    for (venue, year), rows in sorted(groups.items()):
        rows.sort(key=lambda p: hashlib.sha256((seed + '\n' + p.identity).encode()).hexdigest())
        selected.extend(rows[:per_edition])
        if frame is not None:
            frame.extend({"id": p.identity, "venue": p.venue, "year": p.year} for p in rows)
        populations.append({'venue': venue, 'year': year, 'unflagged_population': len(rows), 'sample_count': min(per_edition, len(rows))})
    return selected, populations


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--seed', default='medical-scope-audit-2026-12-13-v1')
    parser.add_argument('--per-edition', type=int, default=1)
    parser.add_argument('--output', type=Path, default=ROOT / 'reports/scope-audit-sample.json')
    args = parser.parse_args()
    if args.per_edition < 1: parser.error('--per-edition must be positive')
    if args.output.exists(): parser.error('Use a new output path to preserve an existing audit sample')
    source = ROOT / 'data/papers.jsonl'
    papers = list(load_papers(source if source.exists() else ROOT / 'data/catalog'))
    rules = Rules(ROOT / 'config/medical_topics.json')
    reviews = json.loads((ROOT / 'data/curation.json').read_text())['reviewed']
    listed = {(r['venue'], r['year'], key(r['title'])) for r in read_readme(ROOT / 'README.md')}
    frame = []
    selected, populations = select_sample(papers, rules, reviews, listed, args.seed, args.per_edition, frame)
    frame.sort(key=lambda r: r["id"])
    frame_path = args.output.with_name(args.output.stem + ".frame.jsonl.gz")
    payload = gzip.compress("".join(json.dumps(r, ensure_ascii=False) + "\n" for r in frame).encode(), mtime=0)
    temporary = frame_path.with_suffix(".tmp")
    temporary.write_bytes(payload)
    temporary.replace(frame_path)
    report = {'schema_version': 1, 'seed': args.seed, 'selection': 'Lowest SHA-256(seed + newline + catalog ID) per venue/year among unflagged, uncurated, unreviewed records; independent of abstract availability.',
              'sampling_frame': {'file': frame_path.name, 'records': len(frame), 'sha256': hashlib.sha256(payload).hexdigest(), 'catalog_abstract_count_at_selection': sum(bool(p.abstract) for p in papers)},
              'screening_rules_sha256': rules.sha256, 'per_edition': args.per_edition, 'populations': populations,
              'limitations': 'Small stratified audit for missed examples; it does not establish exhaustive medical recall.',
              'records': [{**p.to_dict(), 'sample_abstract_sha256': hashlib.sha256(p.abstract.encode()).hexdigest(), 'audit_decision': 'pending'} for p in selected]}
    args.output.write_text(json.dumps(report, ensure_ascii=False, indent=2) + '\n')
    print(f'Selected {len(selected)} records across {len(populations)} editions.')

if __name__ == '__main__': main()
