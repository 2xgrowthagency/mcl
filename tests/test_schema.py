"""Schema contract, determinism, and local-only build tests for QML v1 (`qml-v1`)."""

from __future__ import annotations

import hashlib
import json
import socket
import sqlite3
import sys
import tempfile
import unittest
import urllib.request
from pathlib import Path
from unittest import mock

REPO_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO_ROOT))

from mcf.builder import build_corpus
from mcf.schema import DEFAULT_SPEC_FILE, load_spec, validate_output_contract
from mcf.search import CorpusIndex, LocalOnlyViolationError


def _tree_sha256(root: Path) -> dict[str, str]:
    """Return relative POSIX path -> SHA-256 hex digest for every file under root."""
    out: dict[str, str] = {}
    for p in sorted(root.rglob("*")):
        if p.is_file():
            out[p.relative_to(root).as_posix()] = hashlib.sha256(p.read_bytes()).hexdigest()
    return out


class TestQMLSchemaAndDeterminism(unittest.TestCase):
    def setUp(self) -> None:
        self.fixtures_dir = REPO_ROOT / "fixtures"
        self.source_dir = self.fixtures_dir / "corpus"

    def test_versioned_spec_files_exist_and_valid(self) -> None:
        self.assertTrue(DEFAULT_SPEC_FILE.exists())
        self.assertTrue((REPO_ROOT / "specs" / "qml-v1.md").exists())
        spec = load_spec()
        self.assertEqual(spec["schema_version"], "qml-v1")
        self.assertIn("mcf-v1", spec["compatible_legacy_versions"])
        for section in ("manifest", "chunk", "card", "index_md", "sqlite"):
            self.assertIn(section, spec["$defs"])

    def test_output_contract_passes_for_tfidf_and_none_backends(self) -> None:
        for backend in ("tfidf", "none"):
            with tempfile.TemporaryDirectory() as tmp:
                out_dir = Path(tmp)
                build_corpus(self.source_dir, out_dir, embed_backend=backend)
                res = validate_output_contract(out_dir, require_sqlite=True)
                self.assertTrue(res["valid"], f"backend={backend} errors={res['errors']}")
                self.assertEqual(res["meetings_checked"], 12)
                self.assertGreater(res["chunks_checked"], 0)
                self.assertTrue(res["sqlite_checked"])

    def test_committed_fixtures_pass_schema_contract(self) -> None:
        res = validate_output_contract(self.fixtures_dir / "agent", require_sqlite=True)
        self.assertTrue(res["valid"], f"fixtures/agent errors={res['errors']}")

    def test_byte_for_byte_determinism_all_five_artifacts_and_stale_cleanup(self) -> None:
        with tempfile.TemporaryDirectory() as tmp1, tempfile.TemporaryDirectory() as tmp2:
            d1, d2 = Path(tmp1), Path(tmp2)
            build_corpus(self.source_dir, d1, embed_backend="tfidf")

            # Seed stale generated files + a preserved non-generated file in d2 before building
            stale_card = d2 / "cards" / "2025" / "2025-01-01-999999.md"
            stale_card.parent.mkdir(parents=True, exist_ok=True)
            stale_card.write_text("stale card\n", encoding="utf-8")
            stale_chunk = d2 / "chunks" / "2025" / "2025-01-01-999999.jsonl"
            stale_chunk.parent.mkdir(parents=True, exist_ok=True)
            stale_chunk.write_text("{}\n", encoding="utf-8")
            keep_readme = d2 / "README.md"
            keep_readme.write_text("# Keep me\n", encoding="utf-8")

            build_corpus(self.source_dir, d2, embed_backend="tfidf")

            # Stale files removed, preserved file untouched
            self.assertFalse(stale_card.exists())
            self.assertFalse(stale_chunk.exists())
            self.assertFalse((d2 / "cards" / "2025").exists())
            self.assertTrue(keep_readme.exists())
            keep_readme.unlink()

            # Every single generated file (INDEX.md, cards, chunks, index.sqlite, manifest.json)
            # MUST be byte-for-byte identical across builds.
            h1 = _tree_sha256(d1)
            h2 = _tree_sha256(d2)
            self.assertEqual(set(h1.keys()), set(h2.keys()))
            for rel in sorted(h1.keys()):
                self.assertEqual(h1[rel], h2[rel], f"Non-deterministic output in {rel}")

    def test_build_and_search_make_zero_network_calls(self) -> None:
        def _forbid_network(*args, **kwargs):
            raise AssertionError(f"Network access forbidden in local QML build/search: {args} {kwargs}")

        with (
            mock.patch.object(socket, "create_connection", side_effect=_forbid_network),
            mock.patch.object(urllib.request, "urlopen", side_effect=_forbid_network),
            tempfile.TemporaryDirectory() as tmp,
        ):
            out_dir = Path(tmp)
            manifest = build_corpus(self.source_dir, out_dir, embed_backend="tfidf")
            self.assertEqual(manifest["meetings"], 12)
            with CorpusIndex(out_dir / "index.sqlite") as idx:
                res = idx.search("Stripe Checkout", hybrid=True, limit=5)
                self.assertGreater(len(res["hits"]), 0)

    def test_build_rejects_remote_ollama_url_before_touching_disk(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            out_dir = Path(tmp) / "agent"
            with self.assertRaises(LocalOnlyViolationError):
                build_corpus(
                    self.source_dir,
                    out_dir,
                    embed_backend="ollama",
                    embed_url="https://api.example.com/v1",
                )
            self.assertFalse(out_dir.exists())

    def test_schema_validator_catches_manifest_violations(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            out_dir = Path(tmp)
            build_corpus(self.source_dir, out_dir, embed_backend="tfidf")
            mpath = out_dir / "manifest.json"
            orig = json.loads(mpath.read_text(encoding="utf-8"))

            # Extra volatile key (e.g. built_at) must fail strict manifest contract
            bad = dict(orig)
            bad["built_at"] = "2026-12-07T00:00:00Z"
            mpath.write_text(json.dumps(bad, indent=2) + "\n", encoding="utf-8")
            res = validate_output_contract(out_dir)
            self.assertFalse(res["valid"])
            self.assertTrue(any("unexpected keys" in e for e in res["errors"]))

            # Wrong schema_version must fail
            bad = dict(orig)
            bad["schema_version"] = "mcf-v1"
            mpath.write_text(json.dumps(bad, indent=2) + "\n", encoding="utf-8")
            res = validate_output_contract(out_dir)
            self.assertFalse(res["valid"])
            self.assertTrue(any("schema_version" in e for e in res["errors"]))

    def test_schema_validator_catches_index_card_chunk_and_sqlite_violations(self) -> None:
        # 1. Corrupt INDEX.md header
        with tempfile.TemporaryDirectory() as tmp:
            out_dir = Path(tmp)
            build_corpus(self.source_dir, out_dir, embed_backend="tfidf")
            idx_path = out_dir / "INDEX.md"
            idx_path.write_text(
                idx_path.read_text(encoding="utf-8").replace("qml-v1", "broken-v0", 1),
                encoding="utf-8",
            )
            res = validate_output_contract(out_dir)
            self.assertFalse(res["valid"])
            self.assertTrue(any("INDEX.md: line 1" in e for e in res["errors"]))

        # 2. Corrupt a card by dropping a required section
        with tempfile.TemporaryDirectory() as tmp:
            out_dir = Path(tmp)
            build_corpus(self.source_dir, out_dir, embed_backend="tfidf")
            card = next((out_dir / "cards").rglob("*.md"))
            card.write_text(
                card.read_text(encoding="utf-8").replace("## Commitments", "## Promises"),
                encoding="utf-8",
            )
            res = validate_output_contract(out_dir)
            self.assertFalse(res["valid"])
            self.assertTrue(any("required sections" in e for e in res["errors"]))

        # 3. Corrupt a chunk JSONL record (bad cid)
        with tempfile.TemporaryDirectory() as tmp:
            out_dir = Path(tmp)
            build_corpus(self.source_dir, out_dir, embed_backend="tfidf")
            chunk_file = next((out_dir / "chunks").rglob("*.jsonl"))
            lines = chunk_file.read_text(encoding="utf-8").splitlines()
            obj = json.loads(lines[0])
            obj["cid"] = "wrong#c999"
            lines[0] = json.dumps(obj, separators=(",", ":"))
            chunk_file.write_text("\n".join(lines) + "\n", encoding="utf-8")
            res = validate_output_contract(out_dir)
            self.assertFalse(res["valid"])
            self.assertTrue(any("cid" in e for e in res["errors"]))

        # 4. Corrupt index.sqlite by dropping a required table
        with tempfile.TemporaryDirectory() as tmp:
            out_dir = Path(tmp)
            build_corpus(self.source_dir, out_dir, embed_backend="tfidf")
            conn = sqlite3.connect(str(out_dir / "index.sqlite"))
            conn.execute("DROP TABLE term_idf")
            conn.commit()
            conn.close()
            res = validate_output_contract(out_dir)
            self.assertFalse(res["valid"])
            self.assertTrue(any("missing required table 'term_idf'" in e for e in res["errors"]))


if __name__ == "__main__":
    unittest.main()
