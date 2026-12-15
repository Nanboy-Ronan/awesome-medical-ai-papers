# Catalog enrichment and scope review

The 2022–2026 catalog has **127,810 source-listed records** across **48 held editions** in eleven conference families. **127,758 have abstracts (99.959%)**, up from 81,863; **52 remain missing**. These are catalog records, not a count of medical papers or a single research track.

Abstract enrichment added **45,895 abstracts**. The catalog preserves all indexed membership, including explicitly labeled nonresearch formats and source withdrawal markers. **119 earlier identities** remain available through verified title aliases.

[Full snapshot and provenance](../data/catalog/manifest.json) · [Medical index](../data/catalog/medical_index.csv.gz) · [Missing abstracts](missing-abstracts.csv) · [Retrieval and review methods](../docs/enrichment.md)

## Medical scope state

| State | Records |
|---|---:|
| included | 1,881 |
| pending_review | 13,148 |
| excluded | 425 |
| unreviewed | 112,356 |

Included records comprise the existing curated list and newly approved scope decisions. Pending records are screening matches or stale reviews; unreviewed records have not been established as nonmedical. The full index contains no analysis topic assignments. Reviewed inclusions appear in README and the searchable catalog. The published 2023–2025 studies retain their original cohort.

## Review history

The initial enrichment batch contains **201 explicit decisions**: **79 inclusions** and **122 exclusions**. It includes abstract reading, full-text checks where necessary, official publication-type checks, and a source withdrawal check. This batch does not resolve the full candidate queue.

[Decision records](scope-review.json) · [Curation ledger](../data/curation.json) · [Full-text followup](../data/scope_followup.json)

| Subsequent cohort | Reviewed | Included | Excluded | Needs full text | Full-text checks |
|---|---:|---:|---:|---:|---:|
| [2026-12-15-cvpr2022](reviews/2026-12-15-cvpr2022.json) | 137 | 64 | 73 | 0 | 14 |

Cohorts freeze their original pending membership against a baseline catalog checksum. Completing one pending cohort does not establish exhaustive recall among its unflagged records. [CVPR 2022 review notes](reviews/2026-12-15-cvpr2022.md) document the first complete pending cohort.

## Independent omission audit

The fixed sample contains **48 unflagged records**, one per held edition. It was drawn independently of abstract availability. The stored eligibility frame and checksum allow the original draw to be replayed after metadata changes.

| Abstract observation | Records |
|---|---:|
| needs_full_text | 4 |
| no_medical_evidence_in_abstract | 42 |
| outside_medical_scope | 2 |

These are limited abstract observations, not validated full-text negatives. The unresolved audit cases require full-text review. A 48-record stratified audit cannot establish exhaustive medical recall.

[Sample, seed, population sizes and evidence](scope-audit-sample.json) · [Stored sampling frame](scope-audit-sample.frame.jsonl.gz)

## Abstracts by conference edition

| Venue | Year | Catalog records | Abstracts | Missing |
|---|---:|---:|---:|---:|
| AAAI | 2022 | 1,319 | 1,319 | 0 |
| AAAI | 2023 | 2,023 | 2,023 | 0 |
| AAAI | 2024 | 2,581 | 2,581 | 0 |
| AAAI | 2025 | 3,239 | 3,239 | 0 |
| AAAI | 2026 | 4,436 | 4,436 | 0 |
| ACL | 2022 | 1,031 | 1,031 | 0 |
| ACL | 2023 | 1,976 | 1,976 | 0 |
| ACL | 2024 | 1,915 | 1,915 | 0 |
| ACL | 2025 | 3,086 | 3,086 | 0 |
| ACL | 2026 | 4,459 | 4,458 | 1 |
| CVPR | 2022 | 2,074 | 2,071 | 3 |
| CVPR | 2023 | 2,353 | 2,353 | 0 |
| CVPR | 2024 | 2,716 | 2,716 | 0 |
| CVPR | 2025 | 2,871 | 2,871 | 0 |
| CVPR | 2026 | 4,042 | 4,042 | 0 |
| ECCV | 2022 | 1,645 | 1,645 | 0 |
| ECCV | 2024 | 2,387 | 2,387 | 0 |
| ECCV | 2026 | 2,834 | 2,834 | 0 |
| EMNLP | 2022 | 1,376 | 1,376 | 0 |
| EMNLP | 2023 | 2,106 | 2,106 | 0 |
| EMNLP | 2024 | 2,271 | 2,271 | 0 |
| EMNLP | 2025 | 3,214 | 3,214 | 0 |
| EMNLP | 2026 | 5,182 | 5,182 | 0 |
| ICCV | 2023 | 2,156 | 2,156 | 0 |
| ICCV | 2025 | 2,701 | 2,701 | 0 |
| ICLR | 2022 | 1,095 | 1,095 | 0 |
| ICLR | 2023 | 1,584 | 1,584 | 0 |
| ICLR | 2024 | 2,260 | 2,260 | 0 |
| ICLR | 2025 | 3,703 | 3,703 | 0 |
| ICLR | 2026 | 5,351 | 5,351 | 0 |
| ICML | 2022 | 1,233 | 1,233 | 0 |
| ICML | 2023 | 1,828 | 1,828 | 0 |
| ICML | 2024 | 2,610 | 2,610 | 0 |
| ICML | 2025 | 3,330 | 3,330 | 0 |
| ICML | 2026 | 6,552 | 6,552 | 0 |
| KDD | 2022 | 534 | 534 | 0 |
| KDD | 2023 | 496 | 496 | 0 |
| KDD | 2024 | 562 | 562 | 0 |
| KDD | 2025 | 771 | 771 | 0 |
| KDD | 2026 | 1,408 | 1,361 | 47 |
| NAACL | 2022 | 651 | 651 | 0 |
| NAACL | 2024 | 858 | 858 | 0 |
| NAACL | 2025 | 1,193 | 1,192 | 1 |
| NeurIPS | 2022 | 2,834 | 2,834 | 0 |
| NeurIPS | 2023 | 3,540 | 3,540 | 0 |
| NeurIPS | 2024 | 4,493 | 4,493 | 0 |
| NeurIPS | 2025 | 5,823 | 5,823 | 0 |
| NeurIPS | 2026 | 9,108 | 9,108 | 0 |

## Source attempts and remaining work

The enrichment JSON retains historical failed or partial source attempts, including the AAAI OAI server error and an uncached optional PMLR source. Later official pages can resolve those gaps; the per-edition table above reports current coverage. OpenAlex abstracts are supplemental metadata, joined by verified identifiers and titles while retaining conference years.

Remaining work is the medical scope review of the pending queue, full-text checks for ambiguous cases, broader checks of unflagged records, and retrieval of the listed abstract gaps. A complete catalog and high abstract coverage do not establish a complete medical subset. Topic sorting and trend analysis follow an explicit reviewed cohort.

[Detailed source attempts and checksums](enrichment.json) · [Conference source coverage](coverage.md) · [Remaining screening queue](candidates.csv)
