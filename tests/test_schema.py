"""Schema contract, determinism, and local-only build tests for QML v1 (`qml-v1`)."""

from __future__ import annotations

import hashlib
import http.server
import json
import os
import socket
import sqlite3
import sys
import tempfile
import threading
import unittest
import urllib.request
from pathlib import Path
from unittest import mock

REPO_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO_ROOT))

from mcf.builder import build_corpus
from mcf.schema import DEFAULT_SPEC_FILE, load_spec, validate_output_contract
from mcf.search import (
    CorpusIndex,
    LocalOnlyViolationError,
    assert_loopback_url,
    compute_ollama_embedding,
)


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
            mock.patch.object(socket.socket, "connect", side_effect=_forbid_network),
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

    def test_loopback_guard_refuses_off_loopback_dns_resolution(self) -> None:
        # Non-localhost DNS name is refused outright
        with self.assertRaises(LocalOnlyViolationError):
            assert_loopback_url("http://ollama.remote.test:11434")

        # Even `localhost` must be refused if DNS/hosts resolves off-loopback
        fake_remote = [(socket.AF_INET, socket.SOCK_STREAM, 6, "", ("93.184.216.34", 11434))]
        with mock.patch.object(socket, "getaddrinfo", return_value=fake_remote):
            with self.assertRaises(LocalOnlyViolationError):
                assert_loopback_url("http://localhost:11434")

        # Mixed loopback + non-loopback resolution must also be refused
        fake_mixed = [
            (socket.AF_INET, socket.SOCK_STREAM, 6, "", ("127.0.0.1", 11434)),
            (socket.AF_INET, socket.SOCK_STREAM, 6, "", ("198.51.100.10", 11434)),
        ]
        with mock.patch.object(socket, "getaddrinfo", return_value=fake_mixed):
            with self.assertRaises(LocalOnlyViolationError):
                assert_loopback_url("http://localhost:11434")

    def test_ollama_redirects_validated_with_local_stub_server(self) -> None:
        """Local stub server tests: external redirects refused, loopback redirects validated & allowed."""
        received_payloads: list[dict] = []

        class _StubOllamaHandler(http.server.BaseHTTPRequestHandler):
            def log_message(self, format: str, *args) -> None:  # noqa: A002
                pass

            def do_POST(self) -> None:  # noqa: N802
                length = int(self.headers.get("Content-Length", "0"))
                raw = self.rfile.read(length) if length else b"{}"
                port = self.server.server_address[1]

                if self.path == "/ext-302/api/embeddings":
                    self.send_response(302)
                    self.send_header("Location", "https://api.example.com/v1/embeddings")
                    self.end_headers()
                    return
                if self.path == "/ext-307/api/embeddings":
                    self.send_response(307)
                    self.send_header("Location", "http://198.51.100.10:11434/api/embeddings")
                    self.end_headers()
                    return
                if self.path == "/ext-proto-rel/api/embeddings":
                    self.send_response(307)
                    self.send_header("Location", "//evil.example/api/embeddings")
                    self.end_headers()
                    return
                if self.path == "/ext-scheme/api/embeddings":
                    self.send_response(302)
                    self.send_header("Location", "file:///etc/passwd")
                    self.end_headers()
                    return
                if self.path == "/multihop-ext/api/embeddings":
                    self.send_response(307)
                    self.send_header("Location", "/ext-307/api/embeddings")
                    self.end_headers()
                    return
                if self.path == "/loopback-307/api/embeddings":
                    self.send_response(307)
                    self.send_header("Location", f"http://127.0.0.1:{port}/target/api/embeddings")
                    self.end_headers()
                    return
                if self.path == "/loopback-308-rel/api/embeddings":
                    self.send_response(308)
                    self.send_header("Location", "/target/api/embeddings")
                    self.end_headers()
                    return
                if self.path == "/target/api/embeddings":
                    received_payloads.append(json.loads(raw.decode("utf-8")))
                    body = json.dumps({"embedding": [3.0, 4.0]}).encode("utf-8")
                    self.send_response(200)
                    self.send_header("Content-Type", "application/json")
                    self.send_header("Content-Length", str(len(body)))
                    self.end_headers()
                    self.wfile.write(body)
                    return

                self.send_response(404)
                self.end_headers()

        server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), _StubOllamaHandler)
        port = server.server_address[1]
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()

        real_socket_cls = socket.socket
        attempted_hosts: list[str] = []

        class _GuardedSocket(real_socket_cls):
            def connect(self, address):
                host = address[0]
                attempted_hosts.append(host)
                if host not in ("127.0.0.1", "::1"):
                    raise AssertionError(f"Attempted non-loopback connection to {address!r}")
                return super().connect(address)

        try:
            with (
                mock.patch.object(socket, "socket", _GuardedSocket),
                mock.patch.dict(os.environ, {"HTTP_PROXY": "http://198.51.100.99:8080", "HTTPS_PROXY": "http://198.51.100.99:8080"}),
            ):
                # 1. Every external / non-loopback redirect hop MUST be refused with zero external socket attempts
                for prefix in ("ext-302", "ext-307", "ext-proto-rel", "ext-scheme", "multihop-ext"):
                    with self.assertRaises(LocalOnlyViolationError, msg=f"Expected refusal for /{prefix}"):
                        compute_ollama_embedding(
                            "private meeting text",
                            base_url=f"http://127.0.0.1:{port}/{prefix}",
                        )

                # 2. Loopback redirect hops (absolute 307 and relative 308) MUST validate and succeed
                vec_abs = compute_ollama_embedding(
                    "synthetic meeting text",
                    base_url=f"http://127.0.0.1:{port}/loopback-307",
                )
                self.assertAlmostEqual(vec_abs[0], 0.6, places=6)
                self.assertAlmostEqual(vec_abs[1], 0.8, places=6)

                vec_rel = compute_ollama_embedding(
                    "synthetic meeting text 2",
                    base_url=f"http://127.0.0.1:{port}/loopback-308-rel",
                )
                self.assertAlmostEqual(vec_rel[0], 0.6, places=6)
                self.assertAlmostEqual(vec_rel[1], 0.8, places=6)

                self.assertEqual(len(received_payloads), 2)
                self.assertEqual(received_payloads[0]["prompt"], "synthetic meeting text")
                self.assertEqual(received_payloads[1]["prompt"], "synthetic meeting text 2")
                self.assertTrue(all(h == "127.0.0.1" for h in attempted_hosts))
        finally:
            server.shutdown()
            server.server_close()
            thread.join(timeout=5)

    def test_ollama_localhost_toctou_pins_validated_ip_and_blocks_rebinding(self) -> None:
        """Resolver returns loopback at check time and off-loopback at connect time; no off-loopback connect occurs."""
        received_hosts: list[str] = []

        class _StubToctouHandler(http.server.BaseHTTPRequestHandler):
            def log_message(self, format: str, *args) -> None:  # noqa: A002
                pass

            def do_POST(self) -> None:  # noqa: N802
                length = int(self.headers.get("Content-Length", "0"))
                if length:
                    self.rfile.read(length)
                port = self.server.server_address[1]

                if self.path == "/redir-localhost/api/embeddings":
                    self.send_response(307)
                    self.send_header("Location", f"http://localhost:{port}/target/api/embeddings")
                    self.end_headers()
                    return

                if self.path in ("/api/embeddings", "/target/api/embeddings"):
                    received_hosts.append(str(self.headers.get("Host") or ""))
                    body = json.dumps({"embedding": [3.0, 4.0]}).encode("utf-8")
                    self.send_response(200)
                    self.send_header("Content-Type", "application/json")
                    self.send_header("Content-Length", str(len(body)))
                    self.end_headers()
                    self.wfile.write(body)
                    return

                self.send_response(404)
                self.end_headers()

        server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), _StubToctouHandler)
        port = server.server_address[1]
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()

        real_socket_cls = socket.socket
        connect_targets: list[tuple] = []

        class _GuardedSocket(real_socket_cls):
            def connect(self, address):
                connect_targets.append(address)
                if address[0] != "127.0.0.1":
                    raise AssertionError(f"Attempted off-loopback or unresolved connect: {address!r}")
                return super().connect(address)

        def _make_rebinding_resolver():
            calls: list[tuple] = []

            def _getaddrinfo(host, port_arg, *args, **kwargs):
                calls.append((host, port_arg))
                if len(calls) == 1:
                    # Check time: returns loopback
                    return [(socket.AF_INET, socket.SOCK_STREAM, 6, "", ("127.0.0.1", int(port_arg)))]
                # Any second lookup (e.g. at connect time): returns off-loopback IP
                return [(socket.AF_INET, socket.SOCK_STREAM, 6, "", ("198.51.100.42", int(port_arg)))]

            return _getaddrinfo, calls

        try:
            # 1. Direct `localhost` request: must resolve once, connect strictly to 127.0.0.1, set Host: localhost:<port>
            resolver1, calls1 = _make_rebinding_resolver()
            with (
                mock.patch.object(socket, "getaddrinfo", side_effect=resolver1),
                mock.patch.object(socket, "socket", _GuardedSocket),
            ):
                vec = compute_ollama_embedding("toctou direct test", base_url=f"http://localhost:{port}")
                self.assertAlmostEqual(vec[0], 0.6, places=6)
                self.assertAlmostEqual(vec[1], 0.8, places=6)
                self.assertEqual(len(calls1), 1, "Connector must not re-resolve localhost after check")

            # 2. Redirect hop to `localhost`: same resolve-once + pin-IP rule on redirect hop
            resolver2, calls2 = _make_rebinding_resolver()
            with (
                mock.patch.object(socket, "getaddrinfo", side_effect=resolver2),
                mock.patch.object(socket, "socket", _GuardedSocket),
            ):
                vec_redir = compute_ollama_embedding(
                    "toctou redirect test",
                    base_url=f"http://127.0.0.1:{port}/redir-localhost",
                )
                self.assertAlmostEqual(vec_redir[0], 0.6, places=6)
                self.assertAlmostEqual(vec_redir[1], 0.8, places=6)
                self.assertEqual(len(calls2), 1, "Redirect hop must resolve localhost once and pin its IP")

            # 3. Redirect hop where resolver has already flipped off-loopback before hop check -> refused
            off_loopback = [(socket.AF_INET, socket.SOCK_STREAM, 6, "", ("198.51.100.42", port))]
            with (
                mock.patch.object(socket, "getaddrinfo", return_value=off_loopback),
                mock.patch.object(socket, "socket", _GuardedSocket),
            ):
                with self.assertRaises(LocalOnlyViolationError):
                    compute_ollama_embedding(
                        "toctou flipped before hop",
                        base_url=f"http://127.0.0.1:{port}/redir-localhost",
                    )

            self.assertEqual(received_hosts, [f"localhost:{port}", f"localhost:{port}"])
            self.assertTrue(connect_targets)
            self.assertTrue(all(addr[0] == "127.0.0.1" for addr in connect_targets))
        finally:
            server.shutdown()
            server.server_close()
            thread.join(timeout=5)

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
