# Indexing conference proceedings

The collection workflow first enumerates official catalogs, then records medical scope decisions, and then annotates topics for analysis. The persistent catalog retains every indexed paper.

The indexer enumerates each conference catalog **before** screening papers. It
does not use search-engine results as the candidate universe. The default scope
is the README's 11 conference families and the publication years 2022–2026. ACL-family Findings is enabled by default and retains separate track labels.

## Run

Python 3.10+ is required. From the repository root:

```sh
python -m venv .venv
source .venv/bin/activate
python -m pip install -r requirements-index.txt
python scripts/index_papers.py
```

The initial run downloads complete public catalogs and available bulk abstract
exports. Later runs reuse `.cache/proceedings/`. Requests have timeouts, bounded
retries, four workers, and a minimum interval per host. No login or API key is
required. Change `--workers` or `--delay` to reduce load on source websites.

```sh
# A smaller crawl for a particular conference and year.
python scripts/index_papers.py --venues CVPR NeurIPS --years 2025

# Rebuild reports from cached HTTP responses, without network access.
python scripts/index_papers.py --offline

# Apply edited screening rules to the saved full index, without crawling again.
python scripts/index_papers.py --rescreen

# Request missing abstracts for title-matched and broad-review items.
python scripts/index_papers.py --abstracts candidates

# Fetch every accessible missing abstract, including unflagged titles.
# This may require thousands of requests and take much longer.
python scripts/index_papers.py --abstracts all

# Enumerate catalogs first, preserving any previously retrieved abstracts.
python scripts/index_papers.py --catalogs-only

# Opt out of the separately labeled Findings track for a narrower crawl.
python scripts/index_papers.py --no-include-findings

# Refetch source data instead of using the HTTP cache.
python scripts/index_papers.py --refresh

# Isolate a new run from the default data and reports.
python scripts/index_papers.py --data-dir /tmp/paper-data --report-dir /tmp/paper-reports
```

Use the same venue/year/Findings options with `--offline` as with the original
crawl. `--rescreen` instead preserves the original index scope: venue/year
selection cannot add records to an existing local index. A normal crawl replaces
the output index and reports with the requested scope; it does not append to
earlier runs.

## Sources and track boundaries

| Conferences | Catalog membership | Abstracts |
|---|---|---|
| CVPR, ICCV | CVF all-days proceedings, excluding workshop paths | Exact-title join against official virtual-conference exports |
| ECCV | ECVA proceedings, selected by publication year | Official ECCV virtual-conference export when available |
| NeurIPS | Official proceedings, including Datasets and Benchmarks | Official virtual-conference export |
| ICML | PMLR volumes 162, 202, 235, 267, and 306 | Official virtual-conference export |
| ICLR 2024–2026 | Official ICLR proceedings | Official virtual-conference export |
| ICLR 2022–2023 | Official accepted-presentation export; reported as a fallback | Included in the same export |
| ACL, EMNLP, NAACL | Official ACL Anthology XML, main/long/short volumes and separately labeled Findings | Included in XML |
| AAAI | All archive pages covering the requested years, then all technical and special-track volumes | Individual article metadata with `--abstracts candidates` or `all` |
| KDD | Official 2022–2023 proceedings contents; later official accepted lists with tracks | Full 2022–2023 abstracts, verified 2024 DOI links, and supplemental OpenAlex DOI abstracts; source attribution retained |

AAAI mixed special-track volumes retain their article section labels, so senior
member presentations and journal-track material can be reviewed separately.
Co-located IAAI/EAAI and student-only volumes are excluded. ACL-family industry,
demo, and workshop tracks are excluded; Findings is enabled by default and labeled. This is
an explicit curation boundary, not a claim to index every co-located event.

ICCV 2022/2024/2026, ECCV 2023/2025, and NAACL 2023/2026 are marked `not_held`, rather than
reported as fetch failures or empty successful catalogs. NeurIPS 2025 uses the
explicit `vol38-main-conference` route: the bare year route currently serves
Creative AI. Oral and poster presentations of the same paper are deduplicated.

The proceedings catalog determines membership. Extra titles found only in an
abstract export are **not** automatically added. Joins use normalized full
titles; unmatched titles remain in the index with missing abstracts, and the
report shows join counts. This avoids treating withdrawn, renamed, or extra
presentation records as confirmed proceedings papers.

Official source descriptions: [CVF](https://openaccess.thecvf.com/menu),
[NeurIPS proceedings](https://proceedings.neurips.cc/),
[PMLR](https://proceedings.mlr.press/),
[ICLR proceedings](https://proceedings.iclr.cc/),
[ACL Anthology metadata](https://aclanthology.org/info/development/),
[AAAI proceedings](https://ojs.aaai.org/index.php/AAAI/issue/archive),
[ECVA](https://www.ecva.net/papers.php), and
[KDD](https://www.kdd.org/kdd2025/).

## Outputs

| File | Purpose |
|---|---|
| `data/papers.jsonl` | Every indexed paper, including unflagged and out-of-scope records; title, venue/year/track, available authors/abstracts, official links, and provenance |
| `data/screened.jsonl` | Every paper plus its rule decision, manual decision when present, matching terms, score, topics, and README reconciliation |
| `data/curation.json` | Reviewed inclusion/exclusion decisions, summaries, provenance, DOI verification, and corrections to old entries |
| `reports/candidates.md` | Unlisted candidates and broader review items, grouped by conference/year, with evidence and abstract excerpts |
| `reports/candidates.csv` | The same review queue in a spreadsheet-friendly form |
| `reports/coverage.md` | Human-readable source coverage, counts, limitations, and unmatched/misplaced README entries |
| `reports/coverage.json` | Machine-readable coverage, errors, parameters, rule/README hashes, and source response hashes/timestamps |
| `.cache/proceedings/` | Raw HTTP responses and fetch metadata for reproducibility and offline runs |

Large JSONL files and raw responses are ignored by Git; the scripts, rules,
curation ledger, and review reports can be committed. The indexer writes no
changes to README and does not commit or push anything.

## Screening and review

Edit [`config/medical_topics.json`](../config/medical_topics.json) to extend
medical terms and dataset names. The rules cover medical imaging, pathology,
clinical NLP/EHR, physiological signals, and surgical AI. Short abbreviations
use word boundaries: `CT` must not match the middle of `contrastive`.

- `candidate`: the title matches a specific medical-domain rule.
- `review`: only the abstract matches, or a broad term such as microscopy,
  wearable, or brain appears. General ML methods with medical evaluations stay
  here for scope review.
- `out_of_scope`: the title describes pure biology, such as protein design or
  molecular generation, without an explicit clinical application in the title.
  These records are retained; the rule can be overridden during manual review.
- `not_flagged`: no current rule matched. The record remains available for
  alternative screening, sampling, or a later full-abstract pass.

The score is an explainable ranking heuristic, **not** a relevance probability.
No score cutoff discards flagged papers from the queue. A paper is considered
already listed only after an exact normalized title match. Paper-specific URL
aliases are also checked, but a different title sharing a URL is retained as a
metadata conflict instead of being silently suppressed. Fuzzy matches remain in
the queue as possible duplicates. A shared conference catalog URL never makes
different titles count as duplicates. Exact matches in a
different README year or conference are reported as placement mismatches.

Before adding candidates, confirm the published title and track, read the
abstract, check scope, resolve possible duplicates, and write a concise summary.
KDD records without a supplied DOI need a paper-specific link before inclusion.

## Applying reviewed additions

The current README was expanded from 207 to 1,430 entries using the proceedings
index: 1,226 new papers, 19 corrected existing entries, and 3 entries archived
in the [metadata audit](metadata-audit.md). The ledger records 1,245 approved
records (including correction targets) and 230 exclusions. Broader and
abstract-only candidates still need review; the count is not a recall guarantee.

Only explicit `include` decisions in `data/curation.json` can add papers. A
record contains its stable catalog ID, official title, conference, publication
year, track, sources, and a concise summary. Exclusions have a reason. Existing
exact-title entries are preserved even if they predate the ledger. KDD DOI
overrides retain the accepted-list URL and exact-title/year publisher metadata.
Corrections identify an old entry and an approved replacement; archives retain
the original entry and verification sources. No fuzzy match is auto-merged.

After building the full local index, run:

```sh
# Validate decisions and preview counts without editing.
python scripts/apply_curation.py --check

# Apply approved records and regenerate the metadata audit.
python scripts/apply_curation.py

# Reconcile the updated README and remove known exclusions from the pending queue.
python scripts/index_papers.py --rescreen --offline
```

The applicator validates each approved record against `data/papers.jsonl`,
requires a paper-specific link, preserves the conference → year → topic layout,
and updates the count table. Repeated runs produce the same README. It performs
no network requests, commits, or pushes. New additions need a new explicit review
decision; screening scores alone never approve them.

The indexer loads the ledger by default (`--curation PATH` selects another).
Manual decisions remain separate from rule decisions in the full screened
index. Excluded records leave the pending queue but remain in the index; an
approved unlisted record remains visible even if the rules do not flag it.
Metadata changes invalidate a matching decision and are counted as stale in
coverage output, instead of silently suppressing the record.

## Coverage limits and failure behavior

The index reduces search omissions; keyword rules cannot prove that no relevant
paper is missing. In particular:

- Abstract coverage is reported for every edition. Titles without abstracts are
  searched by title only; `--abstracts all` can reduce that gap where the source
  exposes paper-specific metadata.
- KDD accepted-list sources remain distinguished from full proceedings contents.
  The enrichment workflow resolves older shared links with publisher metadata
  and retains track types, title variants, and abstract provenance.
- An `indexed` catalog means its configured source pages were parsed. An
  independently stated total is checked when the source supplies one; otherwise
  the report explicitly says `no_independent_total`.
- A required catalog/issue failure, count mismatch, pagination loop, or
  suspiciously small result marks the edition `failed` and makes the command
  exit nonzero. Partial data and reports are still written, with that failure
  visible. Missing optional bulk abstracts are warnings, not successful abstract
  coverage.
- Source formats and URLs may change. Extend the relevant parser and regression
  tests when that happens. Refresh the cache to discover source updates.

## Tests

```sh
python -m unittest discover -s tests -v
```

Tests run offline and cover track boundaries, pagination, oral/poster
deduplication, abstract-only matches, biology exclusions, README fuzzy matching,
shared catalog links, URL aliases, and visible failure reports.

## NeurIPS 2026 accepted-paper snapshot

The 2026 import uses the official [accepted-presentation export](https://neurips.cc/static/virtual/data/neurips-2026-orals-posters.json)
and [abstract export](https://neurips.cc/static/virtual/data/neurips-2026-abstracts.json).
At import, the proceedings archive listed editions through 2025. Membership for
2026 therefore comes from the public conference presentation catalog. Records
across Sydney, Atlanta, and Paris are deduplicated by normalized full title.
The source contains 9,275 presentation rows and 9,108 unique titles, all with
abstracts. Repeated titles had no conflicting nonempty paper links. Export
pagination and declared row counts are validated. An independent accepted-paper
total has yet to be reconciled with this snapshot.

The retained tracks comprise 7,892 main, 970 evaluations and datasets, 137
position, 87 journal-to-conference, 16 MLRC, and 6 Bridging the Future titles.
The full catalog preserves these track boundaries. The README adds 308 reviewed
medical papers from the main, evaluations and datasets, and position tracks,
with short summaries. Broad and abstract-only screening items remain available
in the review queue, so medical curation completeness remains unverified.

The committed files in [`data/neurips2026/`](../data/neurips2026/) support later
analysis from a fresh checkout.

- `papers.jsonl.gz` contains every unique catalog paper, including titles,
  authors, full available abstracts, tracks, official links, alternate links,
  and provenance. Each line follows the existing `Paper.to_dict()` schema.
- `medical_papers.csv` contains the 308 reviewed medical entries with derived
  domain and method labels, using the existing research topic rules.
- `manifest.json` records track counts, source timestamps and hashes, coverage
  limitations, and checksums for the reusable files.

Read the complete snapshot directly in Python.

```python
import gzip
import json

with gzip.open("data/neurips2026/papers.jsonl.gz", "rt", encoding="utf-8") as handle:
    papers = [json.loads(line) for line in handle]
```

To refresh the import into an existing local index and rebuild the snapshot,
run the following commands. `--append` replaces the requested editions while
retaining earlier editions. A failed requested edition cancels the append
before the existing outputs are written. The initial import supported only the NeurIPS
2026 year option. The current default crawl covers all eleven conference families in 2022–2026.

```sh
python scripts/index_papers.py --venues NeurIPS --years 2026 --append --refresh
python scripts/apply_curation.py
python scripts/index_papers.py --rescreen --offline
python scripts/export_edition.py --venue NeurIPS --year 2026 --output data/neurips2026
python scripts/build_site.py
```

The published research studies keep their 2023–2025 comparison window. The site
loads the additional medical CSV into its searchable catalog and 2026 browse
page. Future 2026 trend studies need corresponding conference coverage and
explicit denominator choices.


## Persistent catalog and medical index

Run `python scripts/build_catalog_index.py` after a crawl, abstract enrichment,
or scope-review update. The committed [`data/catalog/`](../data/catalog/)
snapshot contains all 127,810 currently indexed records across 48 held editions.
Its scope is 2022–2026 for eleven conference families, including separately
labeled ACL-family Findings. The requested inventory has 55 venue/year pairs,
with seven marked `not_held`. This snapshot makes the data reusable from a
fresh checkout.

Each venue/year has a compressed JSONL shard containing titles, authors,
abstracts when available, tracks, official and alternate links, source URLs,
and medical scope state. The manifest includes source coverage, source response
hashes, abstract counts, file checksums, and scope-review counts. A paper with no
current keyword match remains in this complete catalog. Medical scope review
and topic classification have independent outputs. Of the 127,810 records,
127,758 have abstracts and 52 currently lack an indexed abstract.

| Medical status | Meaning | Current count |
|---|---|---:|
| `included` | Explicit inclusion or an existing curated README entry | 1,881 |
| `pending_review` | A screening match or stale decision requiring scope review | 13,148 |
| `excluded` | An explicit reviewed exclusion | 425 |
| `unreviewed` | No current screening match and no reviewed scope decision | 112,356 |

The compressed `medical_index.csv.gz` provides the 15,029 included or pending
records for review, sorted by conference, year, and stable catalog identity.
Rule-level biology exclusions remain pending until an explicit review resolves
scope. Existing abstract-only matches are included in this queue. The full
shards retain the excluded and unreviewed records for later retrieval and
recall checks. A pending record can ultimately be unrelated to medicine.

The catalog and medical index contain no analysis topic assignments. Topic
rules in `config/research_topics.json` are applied downstream, after selecting
an explicit scope cohort. Pending and unreviewed counts must accompany any
claim of medical coverage. Missing abstracts remain a retrieval gap.

The initial enrichment pass added 45,895 abstracts and 79 approved medical records.
The subsequent [CVPR 2022 review](../reports/reviews/2026-12-15-cvpr2022.md)
resolved all 137 of that edition’s pending records, adding 64 inclusions and
73 exclusions, with 14 full-text dataset checks. Unflagged records still require
recall checks.
The [progress report](../reports/enrichment.md) separates those additions from
the remaining review queue, the fixed omission audit, and the 52 abstract gaps.
Publication type and withdrawal status are retained separately from medical
scope. The manifest records 119 title-identity aliases, and each affected shard
retains the prior IDs.

The snapshot can be validated and rebuilt without the ignored local JSONL.

```sh
python scripts/build_catalog_index.py --input data/catalog
```

The builder checks source coverage and counts, rejects duplicate identities,
checks shard hashes when loading a snapshot, and preserves all papers regardless
of screening decision. Rebuilds use deterministic compression and ordering.
Read complete records directly for additional searches.

```python
import gzip
import json

with gzip.open("data/catalog/NeurIPS/2025.jsonl.gz", "rt", encoding="utf-8") as handle:
    papers = [json.loads(line) for line in handle]
```

Collection proceeds by the 2022–2026 conference/year inventory, recording each
held edition, catalog source, track boundary, count check, and abstract coverage.
The manifest exposes uncovered or failed editions in `coverage_gaps`. Medical
completeness additionally requires broad candidate review and checks of
unflagged records. Missing abstracts and unresolved tracks remain explicit.

ECCV 2026 uses its official accepted-presentation export because the ECVA archive
has no 2026 records at retrieval. KDD 2022 and 2023 now use the official full
proceedings contents for full titles, individual DOI links, abstracts, and track
labels. KDD 2022 retains all 534 proceedings records, explicitly separating 459
research/ADS/Health Day papers from 75 keynote, tutorial, and workshop-summary
records. KDD 2023 retains the existing 496 research and ADS papers.

The earlier KDD 2022 Crossref inventory is retained as source provenance and as
an importer fallback. That path verifies the proceedings DOI and ISBN, enumerates
the ACM 2022 proceedings-article inventory, and selects the volume's DOI prefix.
Fallback records remain unclassified until a section source resolves their type.
KDD 2024's 562 accepted-list records now have publisher-verified independent DOI
links. Supplemental OpenAlex abstracts use exact DOI/title joins and retain the
conference year. [Enrichment methods](enrichment.md) describe these sources,
identity aliases, recovery steps, scope reviews, and omission sampling.

`--catalogs-only` skips optional bulk abstract downloads while retaining
available abstracts from the previous output index, matched within the same
conference and year. The existing published topic studies retain their
2023–2025 comparison window. Broader topic sorting and trend analysis can use
the new index after choosing and reviewing a medical cohort.

## Synchronize the reviewed browse catalog

After scope decisions are approved, run `scripts/apply_curation.py` to update
README, `scripts/build_taxonomy.py` for the overview figure,
`index_papers.py --rescreen --offline` to refresh an existing local JSONL index,
and rebuild the full catalog. Then run `scripts/export_curated_catalog.py` and
`scripts/build_site.py`. The complete browse CSV is stored in
`data/curated/medical_papers.csv`, with input and output checksums in its
manifest. It contains reviewed entries across 2022–2026.

Website navigation labels use the existing title rules. The published
2023–2025 analyses retain their original cohort and data files; publishing
new reviewed papers does not expand those studies automatically.
