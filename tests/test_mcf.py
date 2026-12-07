"""Unit and integration tests for meeting-corpus-format (mcf)."""

from __future__ import annotations

import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO_ROOT))

from mcf.builder import build_corpus
from mcf.eval_harness import run_eval_suite
from mcf.privacy import scan_repo_for_leaks
from mcf.search import CorpusIndex, LocalOnlyViolationError, assert_loopback_url


class TestMCF(unittest.TestCase):
    def setUp(self) -> None:
        self.fixtures_dir = REPO_ROOT / "fixtures"
        self.source_dir = self.fixtures_dir / "corpus"

    def test_deterministic_build_and_immutability(self) -> None:
        with tempfile.TemporaryDirectory() as tmp1, tempfile.TemporaryDirectory() as tmp2:
            m1 = build_corpus(self.source_dir, Path(tmp1), embed_backend="tfidf")
            m2 = build_corpus(self.source_dir, Path(tmp2), embed_backend="tfidf")
            self.assertEqual(m1["build_hash"], m2["build_hash"])
            self.assertEqual(m1["meetings"], 12)
            self.assertGreater(m1["chunks"], 0)
            self.assertLess(m1["index_bytes"], 46080)
            idx1 = (Path(tmp1) / "INDEX.md").read_text(encoding="utf-8")
            idx2 = (Path(tmp2) / "INDEX.md").read_text(encoding="utf-8")
            self.assertEqual(idx1, idx2)

    def test_local_only_embedding_guardrail(self) -> None:
        assert_loopback_url("http://127.0.0.1:11434")
        assert_loopback_url("http://localhost:11434")
        with self.assertRaises(LocalOnlyViolationError):
            assert_loopback_url("https://api.openai.com/v1/embeddings")
        with self.assertRaises(LocalOnlyViolationError):
            assert_loopback_url("https://embed.example.com")

    def test_search_show_cite_roundtrip(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            out_dir = Path(tmp)
            build_corpus(self.source_dir, out_dir, embed_backend="tfidf")
            with CorpusIndex(out_dir / "index.sqlite") as idx:
                res = idx.search("Stripe Checkout", client="northwind-roasters", limit=5)
                self.assertGreater(len(res["hits"]), 0)
                self.assertEqual(res["hits"][0]["client"], "northwind-roasters")

                hres = idx.search("warehouse gripper python", hybrid=True, limit=5)
                self.assertGreater(len(hres["hits"]), 0)
                self.assertIn("hybrid", hres["mode"])

                m = idx.get_meeting("900001")
                self.assertIsNotNone(m)
                self.assertIn("## Decisions", m["card_md"])
                self.assertIn("## Commitments", m["card_md"])
                self.assertIn("## Key Quotes", m["card_md"])

                cite = idx.resolve_citation("900001#c003", context=1)
                self.assertIsNotNone(cite)
                self.assertEqual(cite["mid"], "900001")
                self.assertTrue(any(t["is_target"] for t in cite["turns"]))

                ts_cite = idx.resolve_citation("900008@04:45", context=1)
                self.assertIsNotNone(ts_cite)
                self.assertEqual(ts_cite["mid"], "900008")

    def test_cli_end_to_end(self) -> None:
        proc = subprocess.run(
            [sys.executable, "-m", "mcf", "--root", str(self.fixtures_dir), "search", "Snowplow BAA", "--json"],
            cwd=str(REPO_ROOT),
            capture_output=True,
            text=True,
            check=True,
        )
        data = json.loads(proc.stdout)
        self.assertGreater(len(data["hits"]), 0)

    def test_synthetic_eval_suite(self) -> None:
        report = run_eval_suite(self.fixtures_dir, REPO_ROOT / "evals" / "synthetic_questions.json")
        self.assertEqual(report["question_count"], 24)
        by_name = {s["strategy"]: s for s in report["summary"]}
        self.assertGreaterEqual(by_name["mcf-bm25"]["accuracy_pct"], 90.0)
        self.assertGreaterEqual(by_name["mcf-hybrid"]["accuracy_pct"], 90.0)
        self.assertLess(by_name["mcf-bm25"]["avg_tokens"], by_name["raw-json"]["avg_tokens"])

    def test_privacy_scanner_passes_on_synthetic_repo(self) -> None:
        scan = scan_repo_for_leaks(REPO_ROOT, private_corpus_dir=None)
        self.assertTrue(scan["clean"], f"Unexpected PII findings: {scan['findings']}")


if __name__ == "__main__":
    unittest.main()
