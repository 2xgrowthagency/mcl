"""Approved private lookup contract: public fixtures and disposable identities only."""

from __future__ import annotations

import json
import shutil
import socket
import sqlite3
import subprocess
import sys
import tempfile
import threading
import unittest
from contextlib import ExitStack
from pathlib import Path

from mcl.lookup import REPLY_BYTES, REQUEST_BYTES, answer, encode
from mcl.private import Host, RATE, address, connect, receive, send
from mcl.search import CorpusIndex

ROOT = Path(__file__).resolve().parents[1]
FIXTURES = ROOT / "fixtures"
DB = FIXTURES / "agent/index.sqlite"
BUILD = json.loads((FIXTURES / "agent/manifest.json").read_text())["build_hash"]
SEARCH = {"op": "search", "query": "Stripe Checkout", "limit": 6}
SHOW = {"op": "show", "mid": "900001", "section": "decisions", "build_hash": BUILD}
CITE = {"op": "cite", "citation": "900001#c003", "build_hash": BUILD}


def identity(folder: Path, name: str) -> Path:
    path = folder / name
    path.mkdir(mode=0o700)
    (path / "trusted").mkdir(mode=0o700)
    subprocess.run([
        "openssl", "req", "-x509", "-newkey", "ec", "-pkeyopt", "ec_paramgen_curve:prime256v1",
        "-nodes", "-days", "1", "-subj", f"/CN={name}", "-addext", "basicConstraints=critical,CA:FALSE",
        "-keyout", "key.pem", "-out", "cert.pem",
    ], cwd=path, capture_output=True, check=True)
    (path / "key.pem").chmod(0o600)
    return path


def trust(local: Path, remote: Path) -> Path:
    return shutil.copyfile(remote / "cert.pem", local / "trusted" / (remote.name + ".pem"))


class LookupTests(unittest.TestCase):
    def test_fixture_rank_and_exact_evidence(self):
        questions = json.loads((ROOT / "evals/synthetic_questions.json").read_text())["questions"]
        self.assertEqual(len(questions), 24)
        with CorpusIndex(DB) as index:
            for q in questions:
                for hybrid in (False, True):
                    options = {k: q[k] for k in ("query", "speaker", "client", "sort") if k in q}
                    options.update(limit=6, hybrid=hybrid)
                    local = index.search(**options)
                    remote = json.loads(answer(DB, encode({"op": "search", **options})))
                    self.assertEqual(remote, {"build_hash": BUILD, "hits": local["hits"], "mode": local["mode"]}, q["id"])
                    self.assertTrue(remote["hits"], q["id"])
                    cids = [h["cid"] for h in local["hits"] if h["kind"] == "chunk"]
                    for cid in cids or [local["hits"][0]["mid"] + "#c001"]:
                        expected = index.resolve_citation(cid)
                        turns = [{k: t[k] for k in ("cid", "is_target", "speaker", "ts", "ts_hms", "ts_end", "text")}
                                 for t in expected["turns"]]
                        actual = json.loads(answer(DB, encode({**CITE, "citation": cid})))
                        self.assertEqual(actual, {"build_hash": BUILD, "citation": cid, "turns": turns})

    def test_one_section_and_timestamp(self):
        section = json.loads(answer(DB, encode(SHOW)))
        self.assertEqual(section.keys(), {"build_hash", "mid", "section", "text", "truncated"})
        self.assertIn("Stripe Checkout", section["text"])
        self.assertIn("900001#c", section["text"])
        self.assertNotIn("##", section["text"])
        self.assertNotIn("source:", section["text"])
        reply = json.loads(answer(DB, encode({**CITE, "citation": "900001@05:15", "context": 0})))
        self.assertEqual(len(reply["turns"]), 1)
        self.assertEqual(reply["turns"][0]["ts"], "05:15")

    def test_truncated_topics_keep_only_complete_lines(self):
        with CorpusIndex(DB) as index:
            for mid in ("900002", "900005", "900007", "900011"):
                card = index.get_meeting(mid)["card_md"]
                topics = card.split("\n## Topics\n")[1].strip()
                reply = json.loads(answer(DB, encode({**SHOW, "mid": mid, "section": "topics"})))
                self.assertTrue(reply["truncated"])
                self.assertTrue(reply["text"])
                self.assertTrue(topics.startswith(reply["text"] + "\n"), mid)

    def test_reject_invalid_or_excessive_requests(self):
        for bad in [
            {"op": "index"}, {"op": "build"}, {**SEARCH, "path": "index.sqlite"},
            {**SEARCH, "sql": "SELECT * FROM meetings"}, {**SEARCH, "query": ["Stripe"]},
            {**SEARCH, "limit": 9}, {**SEARCH, "limit": -1}, {**SEARCH, "limit": True},
            {**SEARCH, "hybrid": 1}, {**SEARCH, "sort": "desc"}, {**SEARCH, "query": "a" * 513},
            {**SHOW, "mid": "../corpus"}, {**SHOW, "section": "all"}, {**SHOW, "full": True},
            {**CITE, "context": 3}, {**CITE, "context": -1}, {**CITE, "citation": "900001@invalid"},
            {"op": "cite", "citation": CITE["citation"]}, {"op": "show", "mid": "900001", "section": "purpose"},
        ]:
            self.assertEqual(json.loads(answer(DB, encode(bad))), {"error": "invalid_request"}, bad)
        for bad in [b'{}', b'\xff', b'{"op":"build","op":"search","query":"Stripe"}', b'[' * 1500]:
            self.assertEqual(json.loads(answer(DB, bad)), {"error": "invalid_request"})

    def test_read_only_and_fail_closed(self):
        with tempfile.TemporaryDirectory() as tmp:
            db = Path(tmp) / "index.sqlite"
            self.assertEqual(json.loads(answer(db, encode(SEARCH))), {"error": "unavailable"})
            self.assertFalse(db.exists())
            shutil.copyfile(DB, db)
            with CorpusIndex(db, read_only=True) as index:
                with self.assertRaisesRegex(sqlite3.OperationalError, "readonly"):
                    index.conn.execute("DELETE FROM meetings")
            with CorpusIndex(db) as index:
                transcript = " ".join(r[0] for r in index.conn.execute("SELECT text FROM chunks WHERE mid = '900001' ORDER BY seq"))
                index.conn.execute("UPDATE chunks SET text = ? WHERE cid = ?", (transcript, CITE["citation"]))
                index.conn.execute("DROP TABLE chunks_fts")
                index.conn.commit()
            self.assertEqual(json.loads(answer(db, encode(CITE))), {"error": "result_too_large", "build_hash": BUILD})
            self.assertEqual(json.loads(answer(db, encode(SEARCH))), {"error": "unavailable", "build_hash": BUILD})
            db.unlink()
            db.symlink_to(DB)
            self.assertEqual(json.loads(answer(db, encode(SHOW))), {"error": "unavailable"})

    def test_explicit_private_address_only(self):
        for ip in ("0.0.0.0", "localhost", "192.0.2.1", "172.32.0.1", "::1", "10.1", "224.0.0.1"):
            with self.assertRaises(ValueError):
                address(ip)
        for ip in ("127.0.0.1", "10.0.0.2", "172.16.0.1", "192.168.1.1"):
            self.assertEqual(address(ip), ip)


class SessionTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)
        self.host = identity(self.root, "archive")
        self.peer = identity(self.root, "reader")
        self.pin = trust(self.host, self.peer)
        trust(self.peer, self.host)
        (self.root / "agent").mkdir()
        self.db = shutil.copyfile(DB, self.root / "agent/index.sqlite")
        self.server = Host("127.0.0.1", 0, self.host, self.root)
        thread = threading.Thread(target=self.server.serve_forever, args=(0.02,))
        thread.start()
        self.addCleanup(self.server.server_close)
        self.addCleanup(thread.join)
        self.addCleanup(self.server.shutdown)

    def client(self, identity_dir=None):
        return connect(identity_dir or self.peer, "archive", *self.server.server_address)

    def ask(self, sock, request):
        send(sock, encode(request))
        return json.loads(receive(sock, REPLY_BYTES))

    def test_unpaired_wrong_host_and_revoked_session(self):
        other = identity(self.root, "other")
        trust(other, self.host)
        with self.assertRaises((EOFError, OSError)):
            with self.client(other) as sock:
                self.ask(sock, SEARCH)
        with self.client() as sock:
            self.assertEqual(self.ask(sock, SEARCH)["build_hash"], BUILD)
            trust(self.host, other)
            self.pin.unlink()
            with self.assertRaises((EOFError, OSError)):
                self.ask(sock, CITE)
        with self.assertRaises((EOFError, OSError)):
            with self.client() as sock:
                self.ask(sock, SEARCH)
        trust(self.host, self.peer)
        shutil.copyfile(other / "cert.pem", self.peer / "trusted/archive.pem")
        with self.assertRaises(OSError):
            self.client()

    def test_reopen_after_atomic_update(self):
        from mcl.builder import build_corpus

        with self.client() as sock:
            self.assertEqual(self.ask(sock, SEARCH)["build_hash"], BUILD)
            fresh = build_corpus(FIXTURES / "corpus", self.db.parent, internal_domains={"northwind-roasters.test"})
            self.assertNotEqual(fresh["build_hash"], BUILD)
            for follow_up in [SHOW, CITE, {**SEARCH, "build_hash": BUILD}]:
                self.assertEqual(self.ask(sock, follow_up), {"error": "build_changed", "build_hash": fresh["build_hash"]})
            self.assertEqual(self.ask(sock, SEARCH)["build_hash"], fresh["build_hash"])

    def test_frame_and_rate_limits_across_connections(self):
        with self.client() as sock:
            sock.sendall((REQUEST_BYTES + 1).to_bytes(4, "big"))
            with self.assertRaises((EOFError, OSError)):
                receive(sock, REPLY_BYTES)
        with self.client() as sock:
            for _ in range(RATE):
                self.assertEqual(self.ask(sock, SHOW)["section"], "decisions")
        with self.client() as sock:
            self.assertEqual(self.ask(sock, CITE), {"error": "rate_limited"})

    def test_concurrent_agents_share_neither_limits_nor_revocation(self):
        other = identity(self.root, "second")
        trust(other, self.host)
        trust(self.host, other)
        with ExitStack() as sessions:
            readers = [sessions.enter_context(self.client(peer)) for peer in (self.peer, other) * 4]
            for number, sock in enumerate(readers):
                send(sock, encode({**SHOW, "mid": str(900001 + number)}))
            for number, sock in enumerate(readers):
                reply = json.loads(receive(sock, REPLY_BYTES))
                self.assertEqual(reply["mid"], str(900001 + number))
                self.assertEqual(reply["build_hash"], BUILD)
            host, port = self.server.server_address
            ninth = subprocess.run([sys.executable, "-m", "mcl", "lookup", "--identity", other,
                                    "--host", host, "--port", str(port), "--peer", "archive"],
                                   input=encode(SEARCH), capture_output=True, timeout=10)
            self.assertNotEqual(ninth.returncode, 0)
            self.assertEqual(ninth.stdout, b"")
            self.assertEqual(json.loads(ninth.stderr), {"error": "unavailable"})
            for _ in range(RATE - 4):
                self.assertEqual(self.ask(readers[0], SHOW)["section"], "decisions")
            self.assertEqual(self.ask(readers[2], SEARCH), {"error": "rate_limited"})
            self.assertEqual(self.ask(readers[1], SHOW)["section"], "decisions")
            self.pin.unlink()
            with self.assertRaises((EOFError, OSError)):
                self.ask(readers[4], SEARCH)
            self.assertEqual(self.ask(readers[3], CITE)["citation"], CITE["citation"])

    def test_restart_after_host_closes_session(self):
        host, port = self.server.server_address
        with self.client() as sock:
            self.assertEqual(self.ask(sock, SHOW)["section"], "decisions")
            self.pin.unlink()
            with self.assertRaises((EOFError, OSError)):
                self.ask(sock, CITE)
        self.server.shutdown()
        self.server.server_close()
        trust(self.host, self.peer)
        with Host(host, port, self.host, self.root) as restarted:
            self.assertEqual(restarted.server_address, (host, port))
            # A reset rather than a FIN can mask the missing restart option on macOS.
            self.assertTrue(restarted.socket.getsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR))

    def test_local_setup_errors_identify_the_failed_check_without_paths(self):
        host, port = self.server.server_address
        serve = ["--root", self.root, "serve", "--bind", host, "--identity", self.host, "--port", str(port)]
        lookup = ["lookup", "--host", host, "--identity", self.peer, "--peer", "archive"]

        def check(args, hint):
            result = subprocess.run([sys.executable, "-m", "mcl", *args], capture_output=True, timeout=5)
            self.assertNotEqual(result.returncode, 0)
            self.assertEqual(result.stdout, b"")
            self.assertIn(hint, result.stderr.decode())
            self.assertNotIn(str(self.root), result.stderr.decode())

        check(serve, "port")
        check(["--root", self.root, *lookup], "--root")
        check([*lookup, "--host", "0.0.0.0"], "private IPv4")
        check([*lookup, "--peer", "missing"], "trusted")
        self.peer.chmod(0o755)
        check(lookup, "permissions")
        self.db.unlink()
        check(serve, "index")

    def test_cli_uses_only_named_peer_and_no_local_fallback(self):
        host, port = self.server.server_address
        command = [sys.executable, "-m", "mcl", "lookup", "--identity", self.peer,
                   "--host", host, "--port", str(port), "--peer", "archive"]
        proc = subprocess.run(command, input=encode(SHOW), capture_output=True, check=True)
        self.assertEqual(json.loads(proc.stdout)["section"], "decisions")
        self.assertEqual(proc.stderr, b"")
        self.server.shutdown()
        self.server.server_close()
        proc = subprocess.run(command, input=encode(SEARCH), capture_output=True)
        self.assertNotEqual(proc.returncode, 0)
        self.assertEqual(proc.stdout, b"")
        self.assertEqual(json.loads(proc.stderr), {"error": "unavailable"})
