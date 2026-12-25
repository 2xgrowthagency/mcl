"""Unit and integration tests for MCL (Meeting Corpus Lookup)."""

from __future__ import annotations

import itertools
import json
import os
import subprocess
import sys
import tempfile
import unittest
from contextlib import redirect_stderr
from io import StringIO
from pathlib import Path
from unittest import mock

REPO_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO_ROOT))

from mcl import SCHEMA_VERSION
from mcl.builder import build_corpus
from mcl.cli import main
from mcl.eval_harness import run_eval_suite
from mcl.loopback import LocalOnlyViolationError, assert_loopback_url
from mcl.privacy import scan_repo_for_leaks
from mcl.search import CorpusIndex


class TestMCL(unittest.TestCase):
    def setUp(self) -> None:
        self.fixtures_dir = REPO_ROOT / "fixtures"
        self.source_dir = self.fixtures_dir / "corpus"

    def test_build_rejects_overlapping_roots_before_writing(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            alias = Path(tmp) / "alias"
            alias.symlink_to(self.source_dir, target_is_directory=True)
            for source, output in (
                (self.source_dir, self.source_dir),
                (self.source_dir, self.source_dir / "agent"),
                (self.source_dir, self.fixtures_dir),
                (self.source_dir, alias / "agent"),
                (alias, self.fixtures_dir),
            ):
                with (
                    self.subTest(source=source, output=output),
                    mock.patch.object(Path, "mkdir", side_effect=AssertionError("unexpected mkdir")),
                    mock.patch.object(Path, "write_bytes", side_effect=AssertionError("unexpected write")),
                    self.assertRaisesRegex(ValueError, "must not overlap"),
                ):
                    build_corpus(source, output)

    def test_build_rejects_case_variant_roots_on_case_insensitive_filesystem(self) -> None:
        # From the PR #2 QA finding: on default macOS APFS, --out CORPUS/agent
        # wrote the agent layer inside a raw corpus/ folder.
        if not (self.fixtures_dir / "CORPUS").exists():
            self.skipTest("fixtures live on a case-sensitive filesystem")
        for output in (
            self.fixtures_dir / "CORPUS",
            self.fixtures_dir / "CORPUS" / "agent",
            self.fixtures_dir / "Corpus" / "new" / "deep",
            REPO_ROOT / "FIXTURES",
        ):
            with (
                self.subTest(output=output),
                mock.patch.object(Path, "mkdir", side_effect=AssertionError("unexpected mkdir")),
                mock.patch.object(Path, "write_bytes", side_effect=AssertionError("unexpected write")),
                self.assertRaisesRegex(ValueError, "must not overlap"),
            ):
                build_corpus(self.source_dir, output)

    def test_cli_reports_overlapping_build_roots(self) -> None:
        stderr = StringIO()
        with redirect_stderr(stderr), mock.patch.object(Path, "mkdir", side_effect=AssertionError):
            result = main(["--root", str(self.fixtures_dir), "build", "--out", "agent/../corpus"])
        self.assertEqual(result, 1)
        self.assertIn("--source and --out must not overlap", stderr.getvalue())

    def test_build_accepts_sibling_roots(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            meeting = root / "corpus" / "2026" / "1"
            meeting.mkdir(parents=True)
            (meeting / "meeting.json").write_text('{"recording_id": "1"}', encoding="utf-8")
            manifest = build_corpus(root / "corpus", root / "agent", embed_backend="none")
            self.assertEqual(manifest["meetings"], 1)
            self.assertTrue((root / "agent" / "index.sqlite").is_file())

    def test_deterministic_build_and_immutability(self) -> None:
        with tempfile.TemporaryDirectory() as tmp1, tempfile.TemporaryDirectory() as tmp2:
            m1 = build_corpus(self.source_dir, Path(tmp1), embed_backend="tfidf")
            m2 = build_corpus(self.source_dir, Path(tmp2), embed_backend="tfidf")
            self.assertEqual(m1["schema_version"], SCHEMA_VERSION)
            self.assertEqual(m1, m2)
            self.assertEqual(m1["meetings"], 12)
            self.assertGreater(m1["chunks"], 0)
            self.assertLess(m1["index_bytes"], 46080)
            idx1 = (Path(tmp1) / "INDEX.md").read_text(encoding="utf-8")
            idx2 = (Path(tmp2) / "INDEX.md").read_text(encoding="utf-8")
            self.assertEqual(idx1, idx2)

    def test_equal_length_client_names_get_the_same_label_in_every_build(self) -> None:
        def meeting(mid: int, title: str, client_domain: str | None) -> dict:
            invitees = [{"name": "Devon Brooks", "email_domain": "studio-alpha.test", "is_external": False}]
            if client_domain:
                invitees.append({"name": "Hannah Ortiz", "email_domain": client_domain, "is_external": True})
            return {
                "recording_id": mid,
                "title": title,
                "created_at": "2026-02-23T18:30:00Z",
                "recorded_by": {"email_domain": "studio-alpha.test"},
                "calendar_invitees": invitees,
            }

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            for data in (
                meeting(1, "Kickoff", "northwind.test"),
                meeting(2, "Kickoff", "cedarline.test"),
                meeting(3, "Northwind and Cedarline planning", None),
            ):
                meeting_dir = root / "corpus" / "2026" / str(data["recording_id"])
                meeting_dir.mkdir(parents=True)
                (meeting_dir / "meeting.json").write_text(json.dumps(data), encoding="utf-8")

            # Set order follows the hash seed, which is fixed per process, so each
            # build needs its own; one seed alone could match by luck.
            build_hashes = set()
            for seed in range(8):
                subprocess.run(
                    [sys.executable, "-m", "mcl", "--root", str(root), "build", "--embed", "none"],
                    cwd=str(REPO_ROOT),
                    env={**os.environ, "PYTHONHASHSEED": str(seed)},
                    capture_output=True,
                    check=True,
                )
                manifest = json.loads((root / "agent" / "manifest.json").read_text(encoding="utf-8"))
                build_hashes.add(manifest["build_hash"])
                card = next((root / "agent" / "cards").rglob("*-3.md")).read_text(encoding="utf-8")
                with self.subTest(seed=seed):
                    self.assertIn('client: "cedarline"\n', card)
            self.assertEqual(len(build_hashes), 1)

    def test_build_runs_without_the_python_310_write_text_newline_argument(self) -> None:
        # This signature is Python 3.9's, so newer Pythons catch a regression too.
        def write_text_39(path: Path, data: str, encoding: str | None = None, errors: str | None = None) -> int:
            with path.open("w", encoding=encoding, errors=errors) as f:
                return f.write(data)

        with tempfile.TemporaryDirectory() as tmp, mock.patch.object(Path, "write_text", write_text_39):
            out = Path(tmp)
            self.assertEqual(build_corpus(self.source_dir, out, embed_backend="none")["meetings"], 12)
            for pattern in ("INDEX.md", "manifest.json", "cards/*/*.md", "chunks/*/*.jsonl"):
                self.assertTrue(list(out.glob(pattern)), pattern)

    def test_build_without_root_finds_the_archive_from_a_subfolder(self) -> None:
        # Path.parents cannot be sliced before Python 3.10, so only a run on 3.9
        # catches a slice here.
        env = {k: v for k, v in os.environ.items() if k != "MCL_ROOT"}
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            meeting_dir = root / "corpus" / "2026" / "1"
            meeting_dir.mkdir(parents=True)
            (meeting_dir / "meeting.json").write_text('{"recording_id": "1"}', encoding="utf-8")
            proc = subprocess.run(
                [sys.executable, str(REPO_ROOT / "bin" / "mcl"), "build", "--embed", "none"],
                cwd=str(meeting_dir),
                env=env,
                capture_output=True,
                text=True,
            )
            self.assertEqual(proc.returncode, 0, proc.stderr)
            self.assertTrue((root / "agent" / "manifest.json").is_file())

    def test_local_only_embedding_guardrail(self) -> None:
        assert_loopback_url("http://127.0.0.1:11434")
        assert_loopback_url("http://localhost:11434")
        assert_loopback_url("http://[::1]:11434")
        for bad in (
            "https://api.openai.com/v1/embeddings",
            "https://embed.example.com",
            "http://ollama.internal.test:11434",
            "http://127.0.0.1.evil.test:11434",
            "http://0.0.0.0:11434",
            "http://169.254.169.254:11434",
            "http://198.51.100.10:11434",
            "http://[::]:11434",
            "http://[::ffff:8.8.8.8]:11434",
            "ftp://localhost:11434",
            "file:///etc/passwd",
        ):
            with self.assertRaises(LocalOnlyViolationError, msg=f"Expected refusal for {bad}"):
                assert_loopback_url(bad)

    def test_search_loads_no_network_modules(self) -> None:
        # Not listed: urllib.parse, which pathlib itself imports before Python 3.13
        network = ["http.client", "socket", "ssl", "urllib.error", "urllib.request", "mcl.loopback"]
        code = (
            "import sys; from mcl.cli import main; "
            "main(['--root', 'fixtures', 'search', 'Stripe Checkout', '--hybrid']); "
            f"print([m for m in {network} if m in sys.modules], file=sys.stderr)"
        )
        proc = subprocess.run(
            [sys.executable, "-c", code], cwd=str(REPO_ROOT), capture_output=True, text=True
        )
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertIn("900001", proc.stdout)
        self.assertEqual(proc.stderr.strip(), "[]")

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

    def test_search_rows_match_the_plain_query_through_ties_and_date_cuts(self) -> None:
        # The plain form joins and sorts every match, so it is the reference for order and ties.
        filters_sql = """
            AND m.date >= :since AND m.date <= :until AND :client IN ('', m.client)
            AND m.attendees_text LIKE '%' || :attendee || '%'
        """
        plain = {
            "chunk": f"""
                SELECT c.cid, bm25(chunks_fts, 2.0, 5.0) AS score,
                       snippet(chunks_fts, 1, '', '', '...', 24) AS snip, m.date
                FROM chunks_fts JOIN chunks c ON c.id = chunks_fts.rowid JOIN meetings m ON m.mid = c.mid
                WHERE chunks_fts MATCH :match {filters_sql} AND c.speaker LIKE '%' || :speaker || '%'
            """,
            "card": f"""
                SELECT m.mid, bm25(cards_fts, 0.0, 5.0, 4.0, 2.0, 3.0, 6.0, 5.0, 6.0, 4.0, 2.0, 3.0) AS score,
                       snippet(cards_fts, -1, '', '', '...', 24) AS snip, m.date
                FROM cards_fts JOIN meetings m ON m.mid = cards_fts.mid
                WHERE cards_fts MATCH :match {filters_sql}
            """,
        }
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            # Dates fall as ids rise, so rows follow dates only because the builder sorts them.
            # Each day's first meeting scores best, where a cut at the newest rows would miss it.
            for mid in range(100, 130):
                topic = "Budget" if mid < 109 else "Roadmap"
                opening = f"{topic} {topic}" if mid % 3 == 1 else topic
                meeting = root / "corpus" / "2026" / str(mid)
                meeting.mkdir(parents=True)
                (meeting / "meeting.json").write_text(json.dumps({
                    "recording_id": mid,
                    "title": f"{opening} review",
                    "created_at": f"2026-03-{20 - (mid - 100) // 3}T10:00:00Z",
                    "recorded_by": {"email_domain": "studio-alpha.test"},
                    "calendar_invitees": [
                        {"name": "Devon", "email_domain": "studio-alpha.test", "is_external": False},
                        {
                            "name": "Hannah" if mid % 2 else "Marcus",
                            "email_domain": "northwind.test" if mid % 2 else "cedarline.test",
                            "is_external": True,
                        },
                    ],
                }), encoding="utf-8")
                (meeting / "transcript.json").write_text(json.dumps({"transcript": [
                    {"speaker": speaker, "timestamp": ts, "text": f"{text} looks fine."}
                    for speaker, ts, text in (
                        ("Devon", "00:01:00", opening), ("Hannah", "00:02:00", topic), ("Devon", "00:03:00", topic),
                    )
                ]}), encoding="utf-8")
            build_corpus(root / "corpus", root / "agent", embed_backend="none")

            everything = {"since": "", "until": "9999", "client": "", "attendee": "", "speaker": ""}
            ties, cut_days = set(), set()
            with CorpusIndex(root / "agent" / "index.sqlite") as idx:
                for kind, sort, (query, mode, match), filters in itertools.product(
                    ("chunk", "card"),
                    ("relevance", "date"),
                    (("budget", "and", "budget*"), ("budget zebra", "or", "budget* OR zebra*")),
                    (
                        {}, {"client": "northwind"}, {"attendee": "hannah"}, {"speaker": "devon"},
                        {"since": "2026-03-19"}, {"until": "2026-03-19"}, {"client": "nobody"},
                    ),
                ):
                    if kind == "card" and "speaker" in filters:
                        continue
                    order = "m.date DESC, score" if sort == "date" else "score"
                    rows = idx.conn.execute(
                        f"{plain[kind]} ORDER BY {order}, {kind}s_fts.rowid",
                        {**everything, **filters, "match": match},
                    ).fetchall()
                    expected = [(r[0], -r["score"], r["snip"], r["date"], f"bm25-{mode}") for r in rows]
                    args = dict.fromkeys(("client", "attendee", "since", "until"))
                    if kind == "chunk":
                        args["speaker"] = None
                    find = idx._bm25_chunks if kind == "chunk" else idx._bm25_cards
                    for limit in range(1, len(rows) + 2):
                        with self.subTest(kind=kind, sort=sort, query=query, filters=filters, limit=limit):
                            hits = find(query, limit=limit, sort=sort, **{**args, **filters})
                            self.assertEqual(
                                [(h.cid, h.score, h.snippet, h.date, h.matched_by) for h in hits], expected[:limit]
                            )
                        if limit < len(rows):
                            last, following = rows[limit - 1], rows[limit]
                            if last["score"] == following["score"]:
                                ties.add((kind, sort))
                            elif sort == "date" and last["date"] == following["date"]:
                                cut_days.add(kind)
            # Without these the comparison above would not reach the hard cases.
            self.assertEqual(len(ties), 4)
            self.assertEqual(cut_days, {"chunk", "card"})

    def test_card_citations_resolve_to_the_selected_chunk(self) -> None:
        # The first three turns merge. At 08:10 the next speaker's start is closer.
        turns = [
            ("A", "07:26"), ("A", "07:48"), ("A", "08:10"),
            ("B", "08:27"), ("C", "08:47"), ("D", "01:00:10"),
        ]
        # Summary time in seconds, selected chunk, displayed lookup time.
        cases = [
            ("Merged end", 490, "c001", "07:26"),
            ("Five-second grace", 495, "c001", "07:26"),
            ("Gap", 496, "c002", "08:27"),
            ("Exact start", 507, "c002", "08:27"),
            ("Midpoint tie", 517, "c002", "08:27"),
            ("After an hour", 3610, "c004", "01:00:10"),
        ]
        markdown = "## Key Takeaways\n" + "\n".join(
            f"- [{label}](https://example.invalid/?timestamp={sec})" for label, sec, _, _ in cases
        )
        with tempfile.TemporaryDirectory() as tmp:
            source = Path(tmp) / "corpus"
            meeting = source / "2026" / "12345"
            meeting.mkdir(parents=True)
            files = {
                "meeting.json": {"recording_id": 12345},
                "summary.json": {"summary": {"markdown_formatted": markdown}},
                "transcript.json": {"transcript": [
                    {"speaker": speaker, "timestamp": ts, "text": f"Turn at {ts}."}
                    for speaker, ts in turns
                ]},
            }
            for name, data in files.items():
                (meeting / name).write_text(json.dumps(data), encoding="utf-8")
            before = {p: p.read_bytes() for p in meeting.iterdir()}
            out = Path(tmp) / "agent"
            build_corpus(source, out, embed_backend="none")
            self.assertEqual(before, {p: p.read_bytes() for p in meeting.iterdir()})

            card = next((out / "cards").rglob("*.md")).read_text(encoding="utf-8")
            with CorpusIndex(out / "index.sqlite") as idx:
                self.assertEqual(card, idx.get_meeting("12345")["card_md"])
                self.assertEqual(idx.resolve_citation("12345@08:10")["citation"], "12345#c002")
                for label, _, chunk, ts in cases:
                    with self.subTest(label=label):
                        cid = f"12345#{chunk}"
                        self.assertIn(f"- {label} [{cid} @{ts}]", card)
                        by_id = idx.resolve_citation(cid, context=0)
                        self.assertEqual(by_id["citation"], cid)
                        self.assertEqual(idx.resolve_citation(f"12345@{ts}", context=0), by_id)

    def test_bin_mcl_module_and_env_root_end_to_end(self) -> None:
        proc = subprocess.run(
            [str(REPO_ROOT / "bin" / "mcl"), "--root", str(self.fixtures_dir), "search", "Snowplow BAA", "--json"],
            cwd=str(REPO_ROOT),
            capture_output=True,
            text=True,
            check=True,
        )
        data = json.loads(proc.stdout)
        self.assertGreater(len(data["hits"]), 0)

        proc_mod = subprocess.run(
            [sys.executable, "-m", "mcl", "--version"],
            cwd=str(REPO_ROOT),
            capture_output=True,
            text=True,
            check=True,
        )
        self.assertIn("mcl-v1", proc_mod.stdout)

        env = dict(os.environ)
        env["MCL_ROOT"] = str(self.fixtures_dir)
        proc_env = subprocess.run(
            [str(REPO_ROOT / "bin" / "mcl"), "stats", "--json"],
            cwd=str(REPO_ROOT),
            env=env,
            capture_output=True,
            text=True,
            check=True,
        )
        stats = json.loads(proc_env.stdout)
        self.assertEqual(stats["schema_version"], "mcl-v1")

    def test_cli_validate_and_help_text(self) -> None:
        proc_help = subprocess.run(
            [str(REPO_ROOT / "bin" / "mcl")],
            cwd=str(REPO_ROOT),
            capture_output=True,
            text=True,
            check=True,
        )
        self.assertIn("MCL (Meeting Corpus Lookup)", proc_help.stdout)
        self.assertIn("mcl build", proc_help.stdout)

        proc_val = subprocess.run(
            [str(REPO_ROOT / "bin" / "mcl"), "--root", str(self.fixtures_dir), "validate", "--json"],
            cwd=str(REPO_ROOT),
            capture_output=True,
            text=True,
            check=True,
        )
        val = json.loads(proc_val.stdout)
        self.assertTrue(val["valid"], val.get("errors"))

    def test_synthetic_eval_suite_and_length_conditions(self) -> None:
        # Verify realistic 30/60/90-minute word budgets (~130-150 wpm)
        word_ranges = {30: (4000, 4500), 60: (8000, 9000), 90: (12000, 13500)}
        counts_by_dur = {30: 0, 60: 0, 90: 0}
        with CorpusIndex(self.fixtures_dir / "agent" / "index.sqlite") as idx:
            rows, _ = idx.list_meetings(limit=50)
            for row in rows:
                dur = int(row["duration_min"])
                self.assertIn(dur, word_ranges)
                counts_by_dur[dur] += 1
                t_path = self.source_dir / "2026" / row["mid"] / "transcript.json"
                turns = json.loads(t_path.read_text(encoding="utf-8"))["transcript"]
                words = sum(len(t["text"].split()) for t in turns)
                lo, hi = word_ranges[dur]
                self.assertTrue(lo <= words <= hi, f"{row['mid']} ({dur}m) has {words} words outside [{lo}, {hi}]")
        self.assertEqual(counts_by_dur, {30: 4, 60: 4, 90: 4})

        report = run_eval_suite(self.fixtures_dir, REPO_ROOT / "evals" / "synthetic_questions.json")
        self.assertEqual(report["question_count"], 24)
        by_name = {s["strategy"]: s for s in report["summary"]}
        self.assertGreaterEqual(by_name["mcl-bm25"]["accuracy_pct"], 90.0)
        self.assertGreaterEqual(by_name["mcl-hybrid"]["accuracy_pct"], 90.0)
        self.assertLess(by_name["mcl-bm25"]["avg_tokens"], by_name["raw-json"]["avg_tokens"])
        self.assertEqual(sorted(report["by_duration"].keys()), ["30", "60", "90"])

    def test_privacy_scanner_passes_on_synthetic_repo(self) -> None:
        scan = scan_repo_for_leaks(REPO_ROOT, private_corpus_dir=None)
        self.assertTrue(scan["clean"], f"Unexpected PII findings: {scan['findings']}")


if __name__ == "__main__":
    unittest.main()
