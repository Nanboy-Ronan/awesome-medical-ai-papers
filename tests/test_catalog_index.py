"""Keep medical collection independent of topic labels and review completeness."""

import csv
import gzip
import io
import json
from pathlib import Path
import sys
import tempfile
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
from build_catalog_index import index_record, load_papers, write_index
from paper_index.pipeline import Rules
from paper_index.sources import Paper

ROOT = Path(__file__).resolve().parents[1]


class CatalogIndex(unittest.TestCase):
    def setUp(self):
        self.rules = Rules(ROOT / "config/medical_topics.json")

    def test_complete_roundtrip_keeps_abstract_only_and_unflagged_papers(self):
        papers = [Paper("ICML", 2025, "Clinical Model", "https://example/html/1"),
                  Paper("ICML", 2025, "General Optimizer", "https://example/html/2", abstract="Clinical patient diagnosis."),
                  Paper("ICML", 2025, "General Image Learning", "https://example/html/3"),
                  Paper("ICML", 2025, "Medical Exclusion", "https://example/html/4"),
                  Paper("ICML", 2025, "Protein Design", "https://example/html/5")]
        excluded = {**papers[3].to_dict(), "decision": "exclude", "reason": "Reviewed outside scope"}
        ledger = {"reviewed": {excluded["id"]: excluded}}
        coverage = {"coverage": [{"venue": "ICML", "year": 2025, "status": "indexed", "paper_count": 5}], "http_sources": []}
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            readme = root / "README.md"
            readme.write_text("### ICML 2025\n- **[Clinical Model](https://example/html/1)** — Summary.\n")
            output = root / "catalog"
            manifest = write_index(papers, coverage, self.rules, ledger, readme, output)
            self.assertEqual(manifest["medical_status_counts"], {"included": 1, "pending_review": 2, "unreviewed": 1, "excluded": 1})
            self.assertEqual({p.identity for p in load_papers(output)}, {p.identity for p in papers})
            rows = [json.loads(line) for line in gzip.decompress((output / "ICML/2025.jsonl.gz").read_bytes()).decode().splitlines()]
            self.assertTrue(all("topics" not in row for row in rows))
            self.assertTrue(all("topic" not in e for row in rows for e in row["screening_evidence"]))
            medical = list(csv.DictReader(io.StringIO(gzip.decompress((output / "medical_index.csv.gz").read_bytes()).decode())))
            self.assertEqual({r["title"] for r in medical}, {"Clinical Model", "General Optimizer", "Protein Design"})
            before = (output / "manifest.json").read_bytes()
            write_index(list(reversed(papers)), coverage, self.rules, ledger, readme, output)
            self.assertEqual((output / "manifest.json").read_bytes(), before)
            (output / "ICML/2025.jsonl.gz").write_bytes(b"corrupt")
            with self.assertRaisesRegex(ValueError, "checksum mismatch"):
                list(load_papers(output))

    def test_stale_exclusion_requires_review(self):
        paper = Paper("ICML", 2025, "Clinical Model", "https://example/html/1")
        review = {**paper.to_dict(), "decision": "exclude", "track": "old-track"}
        row = index_record(paper, self.rules, {paper.identity: review}, set())
        self.assertEqual(row["medical_status"], "pending_review")
        self.assertTrue(row["stale_review"])

    def test_aliases_preserve_prior_ids_and_detect_cycles(self):
        paper = Paper("KDD", 2022, "Full Title: Subtitle", "https://doi.org/10.1145/1.2")
        coverage = {"coverage": [{"venue": "KDD", "year": 2022, "status": "indexed", "paper_count": 1}], "http_sources": []}
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            readme = root / "README.md"
            readme.write_text("")
            output = root / "catalog"
            write_index([paper], coverage, self.rules, {"reviewed": {}}, readme, output,
                        {"legacy": "intermediate", "intermediate": paper.identity})
            rows = [json.loads(line) for line in gzip.decompress((output / "KDD/2022.jsonl.gz").read_bytes()).decode().splitlines()]
            self.assertEqual(rows[0]["alternate_ids"], ["intermediate", "legacy"])
            with self.assertRaisesRegex(ValueError, "cycle"):
                write_index([paper], coverage, self.rules, {"reviewed": {}}, readme, output, {"a": "b", "b": "a"})

    def test_incomplete_catalog_fails_before_writing(self):
        paper = Paper("ICML", 2025, "Clinical Model", "https://example/html/1")
        coverage = {"coverage": [{"venue": "ICML", "year": 2025, "status": "indexed", "paper_count": 2}], "http_sources": []}
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            readme = root / "README.md"
            readme.write_text("")
            output = root / "catalog"
            with self.assertRaisesRegex(ValueError, "count differs"):
                write_index([paper], coverage, self.rules, {"reviewed": {}}, readme, output)
            self.assertFalse(output.exists())


if __name__ == "__main__":
    unittest.main()
