"""Tests for `mcl build --update`: it must end where a full build ends, wherever an earlier run stopped."""

from __future__ import annotations

import io
import json
import os
import shutil
import sqlite3
import sys
import tempfile
import unittest
from contextlib import redirect_stdout
from pathlib import Path
from unittest import mock

REPO_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO_ROOT))

from mcl import update
from mcl.builder import build_corpus
from mcl.cli import main
from mcl.schema import validate_output_contract
from mcl.search import CorpusIndex
from mcl.update import update_corpus

# Rows by id, so a moved or renumbered row counts as a difference; and every full-text posting.
TABLES = {
    "meta": "SELECT * FROM meta ORDER BY key",
    "meetings": "SELECT rowid, * FROM meetings ORDER BY rowid",
    "chunks": "SELECT * FROM chunks ORDER BY id",
    "sequence": "SELECT * FROM sqlite_sequence",
    "cards_fts": "SELECT rowid, * FROM cards_fts ORDER BY rowid",
    "term_idf": "SELECT rowid, * FROM term_idf ORDER BY rowid",
    "doc_term_weights": "SELECT rowid, * FROM doc_term_weights ORDER BY rowid",
    "chunk postings": "SELECT * FROM temp.chunk_terms",
    "card postings": "SELECT * FROM temp.card_terms",
}


def _database(out: Path) -> dict[str, list]:
    conn = sqlite3.connect(str(out / "index.sqlite"))
    try:
        conn.execute("CREATE VIRTUAL TABLE temp.chunk_terms USING fts5vocab(main, chunks_fts, 'instance')")
        conn.execute("CREATE VIRTUAL TABLE temp.card_terms USING fts5vocab(main, cards_fts, 'instance')")
        conn.execute("INSERT INTO chunks_fts(chunks_fts, rank) VALUES('integrity-check', 1)")
        return {name: conn.execute(sql).fetchall() for name, sql in TABLES.items()}
    finally:
        conn.rollback()
        conn.close()


def _files(out: Path) -> dict[str, bytes]:
    return {
        p.relative_to(out).as_posix(): p.read_bytes()
        for p in out.rglob("*")
        if p.is_file() and p.name not in ("index.sqlite", "manifest.json")
    }


class TestUpdate(unittest.TestCase):
    def setUp(self) -> None:
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.corpus = self.root / "corpus"
        self.out = self.root / "agent"
        self.year = self.corpus / "2026"
        shutil.copytree(REPO_ROOT / "fixtures" / "corpus", self.corpus)

    def edit(self, mid: str, **fields: object) -> None:
        path = self.year / mid / "meeting.json"
        path.write_text(json.dumps({**json.loads(path.read_text(encoding="utf-8")), **fields}), encoding="utf-8")

    def assert_same_as_full_build(self, embed: str = "tfidf") -> None:
        fresh = self.root / "fresh"
        shutil.rmtree(fresh, ignore_errors=True)
        expected = build_corpus(self.corpus, fresh, embed_backend=embed)
        got_files, want_files = _files(self.out), _files(fresh)
        self.assertEqual(sorted(got_files), sorted(want_files))
        self.assertEqual([name for name in want_files if got_files[name] != want_files[name]], [])
        got, want = _database(self.out), _database(fresh)
        for table in TABLES:
            # not assertEqual: its difference report takes minutes on tables this long
            self.assertTrue(got[table] == want[table], f"{table} differs from a full build")
        manifest = json.loads((self.out / "manifest.json").read_text(encoding="utf-8"))
        # The one permitted difference: an edited database file is laid out differently
        self.assertEqual({**manifest, "sqlite_bytes": 0}, {**expected, "sqlite_bytes": 0})
        self.assertEqual(validate_output_contract(self.out)["errors"], [])

    def change_everything(self) -> None:
        """One new, one retitled, one re-dated, one shorter and one removed meeting; the new one brings a new client."""
        shutil.copytree(self.year / "900003", self.year / "900099")
        self.edit("900099", recording_id=900099, recording_start_time="2026-02-15T10:00:00Z",
                  calendar_invitees=[{"name": "Ines Roy", "email_domain": "bluefjord.test", "is_external": True}])
        # 900006 is the internal meeting: naming the new client relabels it
        self.edit("900006", title="Bluefjord hand-over notes")
        self.edit("900002", recording_start_time="2026-03-20T10:00:00Z")
        path = self.year / "900005" / "transcript.json"
        data = json.loads(path.read_text(encoding="utf-8"))
        data["transcript"] = data["transcript"][:40]
        path.write_text(json.dumps(data), encoding="utf-8")
        shutil.rmtree(self.year / "900001")

    def test_update_matches_a_full_build_for_every_kind_of_change(self) -> None:
        # Whatever its size, a change is applied both ways: row by row, and with a full-text rebuild
        for embed, reindex_share in (("tfidf", 100), ("tfidf", 0), ("none", 100)):
            with (
                self.subTest(embed=embed, reindex_share=reindex_share),
                mock.patch("mcl.update.REINDEX_SHARE", reindex_share),
            ):
                shutil.rmtree(self.out, ignore_errors=True)
                self.assertIn("full build", update_corpus(self.corpus, self.out, embed_backend=embed)[1])
                self.assert_same_as_full_build(embed)
                self.change_everything()
                self.assertEqual(update_corpus(self.corpus, self.out, embed_backend=embed)[1],
                                 "1 added, 3 changed, 1 removed")
                self.assert_same_as_full_build(embed)
                shutil.rmtree(self.corpus)
                shutil.copytree(REPO_ROOT / "fixtures" / "corpus", self.corpus)

    def test_a_new_client_relabels_an_older_untouched_meeting(self) -> None:
        self.edit("900006", title="Bluefjord hand-over notes")
        update_corpus(self.corpus, self.out)
        self.edit("900012", calendar_invitees=[{"name": "Ines Roy", "email_domain": "bluefjord.test", "is_external": True}])
        self.assertEqual(update_corpus(self.corpus, self.out)[1], "0 added, 1 changed, 0 removed")
        with CorpusIndex(self.out / "index.sqlite") as idx:
            self.assertEqual(idx.get_meeting("900006")["client"], "bluefjord")
        self.assert_same_as_full_build()

    def test_update_recovers_from_a_stop_at_every_write(self) -> None:
        update_corpus(self.corpus, self.out)
        ready = self.root / "ready"
        shutil.copytree(self.out, ready)
        self.change_everything()

        class Stopped(BaseException):
            pass

        def stop_at(n: int) -> bool:
            """Run an update that ends at its nth write, a file write leaving half the bytes. False: it finished."""
            calls = 0

            def step() -> bool:
                nonlocal calls
                calls += 1
                return calls == n

            real_write, real_replace, real_unlink, real_copy = Path.write_bytes, Path.replace, Path.unlink, shutil.copyfile

            def write_bytes(path: Path, data: bytes) -> int:
                if step():
                    real_write(path, data[: len(data) // 2])
                    raise Stopped
                return real_write(path, data)

            def before(real):
                def call(*args, **kwargs):
                    if step():
                        raise Stopped
                    return real(*args, **kwargs)
                return call

            def after(real):
                def call(*args, **kwargs):
                    result = real(*args, **kwargs)
                    if step():
                        raise Stopped
                    return result
                return call

            with (
                mock.patch.object(Path, "write_bytes", write_bytes),
                mock.patch.object(Path, "replace", before(real_replace)),
                mock.patch.object(Path, "unlink", before(real_unlink)),
                mock.patch.object(shutil, "copyfile", after(real_copy)),
            ):
                try:
                    update_corpus(self.corpus, self.out)
                except Stopped:
                    return True
            return False

        n = 1
        while True:
            shutil.rmtree(self.out)
            shutil.copytree(ready, self.out)
            if not stop_at(n):
                break
            with self.subTest(stopped_at_write=n):
                with CorpusIndex(self.out / "index.sqlite") as idx:
                    self.assertTrue(idx.search("Stripe Checkout")["hits"])
                update_corpus(self.corpus, self.out)
                self.assert_same_as_full_build()
            n += 1
        self.assertGreater(n, 12)  # five changed meetings, the database, the index page and the manifest

    def test_an_edit_made_during_a_run_and_then_undone_leaves_no_trace(self) -> None:
        # Found in review: the undone file matched the hash taken before the edit
        path = self.year / "900003" / "meeting.json"
        real_parse, edited = update.parse_meeting, []

        def edit_first(*args, **kwargs):
            if not edited:
                edited.append(True)
                self.edit("900003", title="Temporary title")
            return real_parse(*args, **kwargs)

        for target, prepare in (
            ("mcl.builder.parse_meeting", lambda: None),
            ("mcl.update.parse_meeting", lambda: self.edit("900003", duration="99")),
        ):
            with self.subTest(target=target):
                prepare()
                before = path.read_bytes()
                edited.clear()
                with mock.patch(target, edit_first):
                    update_corpus(self.corpus, self.out)
                self.assertIn("Temporary title", (self.out / "INDEX.md").read_text(encoding="utf-8"))
                path.write_bytes(before)
                update_corpus(self.corpus, self.out)
                self.assert_same_as_full_build()

    def test_an_edit_undone_within_the_same_run_leaves_no_trace(self) -> None:
        # Found in review: by the end of the run the content was the original again
        path = self.year / "900003" / "meeting.json"
        real_parse, edited = update.parse_meeting, []

        def edit_and_undo(meeting_dir, *args, **kwargs):
            if edited or meeting_dir.name != "900003":
                return real_parse(meeting_dir, *args, **kwargs)
            edited.append(True)
            before = path.read_bytes()
            self.edit("900003", title="Temporary title")
            try:
                return real_parse(meeting_dir, *args, **kwargs)
            finally:
                path.write_bytes(before)

        for target in ("mcl.builder.parse_meeting", "mcl.update.parse_meeting"):
            with self.subTest(target=target):
                edited.clear()
                self.edit("900003", duration=target)
                with mock.patch(target, edit_and_undo):
                    update_corpus(self.corpus, self.out)
                self.assertIn("Temporary title", (self.out / "INDEX.md").read_text(encoding="utf-8"))
                update_corpus(self.corpus, self.out)
                self.assert_same_as_full_build()

    def test_an_undone_edit_during_a_full_build_does_not_leave_other_meetings_relabeled(self) -> None:
        # Found in review: the short-lived client was gone from the edited meeting but kept by another one
        self.edit("900006", title="Bluefjord hand-over notes")
        path = self.year / "900012" / "meeting.json"
        before, real_build = path.read_bytes(), build_corpus

        def edit_first(*args, **kwargs):
            self.edit("900012", calendar_invitees=[{"name": "Ines Roy", "email_domain": "bluefjord.test", "is_external": True}])
            return real_build(*args, **kwargs)

        with mock.patch("mcl.builder.build_corpus", edit_first):
            update_corpus(self.corpus, self.out)
        path.write_bytes(before)
        update_corpus(self.corpus, self.out)
        self.assert_same_as_full_build()

    def test_ids_that_differ_only_by_case_stay_equal_to_a_full_build(self) -> None:
        for folder, mid in (("900003", "abc"), ("900004", "ABC")):
            self.edit(folder, recording_id=mid, recording_start_time="2026-02-15T10:00:00Z")
        for _ in range(3):
            update_corpus(self.corpus, self.out)
            # File comparison only: the shared file cannot satisfy the output contract on such a disk
            build_corpus(self.corpus, self.root / "fresh")
            self.assertEqual(_files(self.out), _files(self.root / "fresh"))

    def test_leftover_temp_database_is_removed_when_nothing_changed(self) -> None:
        update_corpus(self.corpus, self.out)
        (self.out / "index.sqlite.tmp").write_bytes(b"stopped copy")
        update_corpus(self.corpus, self.out)
        self.assert_same_as_full_build()

    def test_leftover_temp_journal_is_not_replayed_into_the_new_database(self) -> None:
        update_corpus(self.corpus, self.out)
        self.edit("900012", title="Harborlight closing review")
        # The journal a full build has on disk just before it commits
        journals = []

        def stop(conn: sqlite3.Connection, _meetings: list) -> None:
            conn.execute("PRAGMA cache_size = 1")
            conn.execute("UPDATE chunks SET text = text || ' '")
            journals.append((self.root / "stopped" / "index.sqlite.tmp-journal").read_bytes())

        build_corpus(self.corpus, self.root / "stopped", before_commit=stop)
        (self.out / "index.sqlite.tmp-journal").write_bytes(journals[0])
        update_corpus(self.corpus, self.out)
        self.assert_same_as_full_build()

    def test_damaged_missing_and_extra_generated_files_are_repaired(self) -> None:
        update_corpus(self.corpus, self.out)
        cards, chunks = sorted((self.out / "cards" / "2026").iterdir()), sorted((self.out / "chunks" / "2026").iterdir())
        before = cards[0].stat()
        cards[0].write_bytes(cards[0].read_bytes()[::-1])
        os.utime(cards[0], ns=(before.st_atime_ns, before.st_mtime_ns))
        chunks[1].unlink()
        (self.out / "cards" / "2025").mkdir()
        (self.out / "cards" / "2025" / "2025-01-01-1.md").write_text("stale", encoding="utf-8")
        (self.out / "INDEX.md").write_text("half", encoding="utf-8")
        (self.out / "README.md").write_text("keep me", encoding="utf-8")
        update_corpus(self.corpus, self.out)
        self.assertTrue((self.out / "README.md").exists())
        (self.out / "README.md").unlink()
        self.assert_same_as_full_build()

    def test_cli_update_says_what_it_did(self) -> None:
        def build(*args: str) -> str:
            stdout = io.StringIO()
            with redirect_stdout(stdout):
                self.assertEqual(main(["--root", str(self.root), "build", "--update", *args]), 0)
            return stdout.getvalue().splitlines()[-1]

        self.assertEqual(build(), "update: full build (no saved state for these settings)")
        self.assertEqual(build(), "update: 0 added, 0 changed, 0 removed")
        self.assertEqual(build("--embed", "none"), "update: full build (no saved state for these settings)")


if __name__ == "__main__":
    unittest.main()
