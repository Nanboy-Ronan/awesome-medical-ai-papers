# Abstract enrichment and medical scope review

The 2022–2026 catalog retains every indexed paper before medical filtering.
Abstract enrichment adds metadata to that membership. It does not admit papers
from search results, change their conference year, or assign analysis topics.
The reusable output is [the catalog snapshot](../data/catalog/manifest.json).

## Retrieval and identity checks

`scripts/enrich_catalog.py` joins these sources to the existing catalog:

- PMLR volume YAML for ICML, including complete abstracts and author names.
- Official virtual-conference metadata and abstract exports. The legacy ICLR
  2022 `eventmedia` field supplies 1,095 independent OpenReview links. Additional oral,
  journal, or other unmatched entries do not expand catalog membership.
- AAAI's OAI feed, with conference year taken from the publication series rather
  than the modification date. Pagination cursors and record counts are checked.
  A persistent server error leaves the harvest marked partial; successful pages
  remain usable. Individual article pages fill the remaining gaps.
- Official KDD 2022 and 2023 full proceedings contents, with DOI, full title,
  author list, abstract, and section type. KDD 2022's 534 records comprise 253
  research, 196 ADS, 10 Health Day, 39 tutorial, 33 workshop-summary, and 3
  keynote records. Nonresearch formats remain searchable but are excluded from
  research-only counts and explicitly excluded from the medical cohort.
- Publisher-deposited KDD 2024 metadata, verified against proceedings DOI
  `10.1145/3637528` and ISBN `9798400704901`. The date-window response is checked
  for complete enumeration. DOI prefix, exact normalized title or an explicit
  reviewed variant, publication year, and matching authors resolve the 562
  existing accepted-list records to independent DOI links.
- Public OpenAlex DOI batches for supplemental KDD and ACL-family abstracts.
  ACL identifiers must match the DOI supplied by the official article page. Exact DOI and
  normalized title must match. Inverted abstract positions must be unique and
  contiguous. Provider publication years never replace the conference year.
  These abstracts remain explicitly attributed to a secondary metadata source.

Missing subtitles in the original KDD 2022 registry metadata and verified title
variants receive backward-compatible IDs in
[`catalog_aliases.json`](../data/catalog_aliases.json). The snapshot stores the
previous identities in `alternate_ids`. Explicit title proofs and their source
URLs are in [`metadata_review.json`](../data/metadata_review.json). A shared
catalog URL alone cannot resolve a paper. Rendered ACL title markup and final
publisher title revisions are verified separately from abstract retrieval. The
source-listed KDD 2026 withdrawal marker is retained with `publication_status`
set to `withdrawn` and excluded from eligible research counts. Other records
use `listed`, which does not independently certify final publication.

The page harvester caches successful official article responses and records
abstract checksums. The merge verifies those checksums again. Crossref responses
must match both DOI and full title, including subtitles. HTML citation titles
are checked when provided. Existing nonempty abstracts are retained.

Every successful response has a source URL, retrieval time, response hash, and
byte count. [The enrichment report](../reports/enrichment.json) records source
attempts, partial failures, title conflicts, and join outcomes. Failed or
incomplete historical attempts remain visible even when later sources fill the
gap. A completed request can still leave some titles or abstracts unmatched.

## Reproduce and resume

Install `requirements-index.txt`. Start from `data/papers.jsonl` if available;
otherwise enrichment loads the committed `data/catalog` shards and verifies
their checksums. Do not run two dataset-writing import or merge commands
simultaneously. Page harvesters write only cache bodies and their own reports,
so they can run while unrelated sources are being collected.

```sh
python scripts/enrich_catalog.py --stages pmlr virtual aaai kdd titles
python scripts/enrich_catalog.py --stages openalex --venues KDD ACL EMNLP NAACL
python scripts/fetch_missing_abstracts.py --venues CVPR ICCV --workers 16 --report reports/abstract-pages-cvf.json
python scripts/enrich_catalog.py --stages pages --offline
python scripts/index_papers.py --rescreen --offline
python scripts/build_catalog_index.py
python scripts/report_collection_progress.py
```

`--years` and `--venues` constrain enrichment joins. `--offline` requires cached
responses; missing or checksum-invalid cache entries remain errors. The OAI
harvest accepts `--aaai-from YYYY-MM-DD` for a recovery query by modification
date. Existing provenance is retained when rescreening. Resolved historical
abstract-fetch failures leave the active missing-abstract list.

## Scope decisions and omission audit

An abstract review identifies the actual task, evaluated data, and medical
relevance. A passing healthcare example does not establish an evaluated medical
application. Generic methods with actual clinical, physiological, neuroimaging,
or healthcare validation can qualify. Pure molecular discovery and genomics
remain outside the repository's stated scope, with their records preserved.

Reviewed decisions in [`curation.json`](../data/curation.json) include a reason
or summary, review method, source, and abstract checksum. If that abstract or
its identifying metadata changes, the review becomes stale and returns to the
pending queue. [`scope_followup.json`](../data/scope_followup.json) retains cases
requiring a full-text check. Approved records are synchronized to README and the searchable browse catalog.
Title labels support navigation; trend studies use a separately defined cohort.

Subsequent reviews freeze complete conference/year pending cohorts in
[`reports/reviews/`](../reports/reviews/), retaining the baseline commit, source
shard checksum, selected identities, reviewed abstract checksums and per-paper
reasons. The [CVPR 2022 cohort](../reports/reviews/2026-12-15-cvpr2022.md)
resolves all 137 of its baseline pending records: 64 inclusions and 73 exclusions.
Fourteen decisions additionally check full-text experimental datasets, with
official PDF URLs, checksums, sections and page numbers. Resolving a pending
cohort does not establish recall among that edition's unflagged records.

[`sample_scope_audit.py`](../scripts/sample_scope_audit.py) selects unflagged,
uncurated, unreviewed records by a fixed SHA-256 ranking independently of abstract
availability, stratified by venue and year. The full eligibility frame is saved
with a checksum so the draw can be replayed after abstract updates. The selected
IDs, population sizes,
seed, abstract hashes, and limited review observations are recorded in
[the audit sample](../reports/scope-audit-sample.json). The sample is preserved
when later metadata arrives. A small audit cannot establish exhaustive recall;
no medical evidence in an abstract is not a full-text exclusion.

Medical completeness remains a separate review task after catalog enumeration
and abstract retrieval. Included, excluded, pending, and unreviewed records
remain distinguishable. The new index has no analysis topic assignments, and
the published 2023–2025 research studies retain their original cohort.
