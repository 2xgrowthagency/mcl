"""Opt-in, direct, certificate-pinned private lookup sessions."""

from __future__ import annotations

import ipaddress
import os
import re
import socket
import socketserver
import ssl
import sys
import threading
import time
from collections import deque
from pathlib import Path

from mcl.lookup import (
    HASH, HIT, REPLY_BYTES, REQUEST_BYTES, SECTION_CHARS, TURN,
    answer, decode, encode, request, require,
)

NETWORKS = tuple(map(ipaddress.IPv4Network, ("10.0.0.0/8", "172.16.0.0/12", "192.168.0.0/16", "127.0.0.1/32")))
PEER = re.compile(r"[a-zA-Z0-9][a-zA-Z0-9_-]{0,63}")
IO_SECONDS = 5
IDLE_SECONDS = 30
RATE = 120


def address(value: str) -> str:
    ip = ipaddress.IPv4Address(value)
    require(any(ip in net for net in NETWORKS))
    return str(ip)


def _private(path: Path) -> None:
    stat = path.stat()
    require(not path.is_symlink() and stat.st_uid == os.getuid() and not stat.st_mode & 0o077)


def _pins(identity: Path, peer: str | None) -> set[bytes]:
    _private(identity)
    trusted = identity / "trusted"
    _private(trusted)
    if peer is not None:
        require(bool(PEER.fullmatch(peer)))
        files = [trusted / f"{peer}.pem"]
    else:
        files = list(trusted.glob("*.pem"))
    pins = set()
    for path in files:
        require(bool(PEER.fullmatch(path.stem)) and not path.is_symlink())
        pins.add(ssl.PEM_cert_to_DER_cert(path.read_text(encoding="ascii").strip()))
    require(bool(pins) and len(pins) == len(files))
    return pins


def _context(identity: Path, peer: str | None) -> ssl.SSLContext:
    server = peer is None
    context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER if server else ssl.PROTOCOL_TLS_CLIENT)
    context.minimum_version = ssl.TLSVersion.TLSv1_3
    if server:
        context.num_tickets = 0
    else:
        # The name selects one exact certificate, not a DNS name or system trust root.
        context.check_hostname = False
    context.verify_mode = ssl.CERT_REQUIRED
    for cert in _pins(identity, peer):
        context.load_verify_locations(cadata=cert)
    key = identity / "key.pem"
    _private(key)
    context.load_cert_chain(identity / "cert.pem", key, password=b"")
    return context


def _check(sock: ssl.SSLSocket, identity: Path, peer: str | None) -> bytes:
    cert = sock.getpeercert(binary_form=True)
    expires = ssl.cert_time_to_seconds(sock.getpeercert()["notAfter"])
    if cert not in _pins(identity, peer) or time.time() >= expires:
        raise PermissionError
    return cert


def _read(sock: ssl.SSLSocket, length: int, deadline: float) -> bytes:
    result = bytearray()
    while len(result) < length:
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            raise TimeoutError
        sock.settimeout(remaining)
        chunk = sock.recv(length - len(result))
        if not chunk:
            raise EOFError
        result.extend(chunk)
    return bytes(result)


def receive(sock: ssl.SSLSocket, limit: int, *, idle: bool = False) -> bytes:
    # Separate idle time from the absolute frame deadline so a slow sender
    # cannot renew its timeout one byte at a time.
    first = _read(sock, 1, time.monotonic() + (IDLE_SECONDS if idle else IO_SECONDS))
    deadline = time.monotonic() + IO_SECONDS
    size = int.from_bytes(first + _read(sock, 3, deadline), "big")
    require(0 < size <= limit)
    return _read(sock, size, deadline)


def send(sock: ssl.SSLSocket, payload: bytes) -> None:
    sock.settimeout(IO_SECONDS)
    sock.sendall(len(payload).to_bytes(4, "big") + payload)


class _Handler(socketserver.BaseRequestHandler):
    def handle(self) -> None:
        server = self.server
        address(self.client_address[0])
        self.request.settimeout(IO_SECONDS)
        context = _context(server.identity, None)
        with context.wrap_socket(self.request, server_side=True) as sock:
            while True:
                raw = receive(sock, REQUEST_BYTES, idle=True)
                cert = _check(sock, server.identity, None)
                if not server.admit(cert):
                    send(sock, encode({"error": "rate_limited"}))
                    return
                reply = answer(server.database, raw)
                _check(sock, server.identity, None)
                send(sock, reply)


class Host(socketserver.ThreadingTCPServer):
    daemon_threads = True

    def __init__(self, bind: str, port: int, identity: Path, root: Path):
        self.identity = identity
        self.database = root.resolve(strict=True) / "agent" / "index.sqlite"
        require(self.database.is_file() and self.database.resolve() == self.database)
        _context(identity, None)
        self.slots = threading.BoundedSemaphore(8)
        self.lock = threading.Lock()
        self.recent: dict[bytes, deque] = {}
        super().__init__((address(bind), port), _Handler)

    def admit(self, cert: bytes) -> bool:
        with self.lock:
            now = time.monotonic()
            times = self.recent.setdefault(cert, deque())
            while times and times[0] <= now - 60:
                times.popleft()
            if len(times) >= RATE:
                return False
            times.append(now)
            return True

    def process_request(self, request, client_address):
        if not self.slots.acquire(blocking=False):
            self.shutdown_request(request)
            return
        try:
            super().process_request(request, client_address)
        except Exception:
            self.slots.release()
            raise

    def process_request_thread(self, request, client_address):
        try:
            super().process_request_thread(request, client_address)
        finally:
            self.slots.release()

    def handle_error(self, request, client_address):
        # socketserver's default traceback can disclose request or archive content.
        return


def connect(identity: Path, peer: str, host: str, port: int) -> ssl.SSLSocket:
    target = address(host)
    context = _context(identity, peer)
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as raw:
        raw.settimeout(IO_SECONDS)
        raw.connect((target, port))
        sock = context.wrap_socket(raw)
    try:
        _check(sock, identity, peer)
        return sock
    except Exception:
        sock.close()
        raise


def _validate_reply(data: dict, reply: dict) -> None:
    require(isinstance(reply, dict))
    if "build_hash" in reply:
        require(bool(HASH.fullmatch(reply["build_hash"])))
    if "error" in reply:
        require(reply.keys() <= {"error", "build_hash"})
        require(reply["error"] in ("invalid_request", "rate_limited", "not_found", "build_changed",
                                   "unsupported_backend", "result_too_large", "unavailable"))
        return
    require("build_hash" in reply and reply["build_hash"] == data.get("build_hash", reply["build_hash"]))
    fields = reply.keys() - {"build_hash"}
    if data["op"] == "search":
        require(fields == {"mode", "hits"} and len(reply["hits"]) <= data["limit"])
        require(isinstance(reply["mode"], str) and isinstance(reply["hits"], list))
        for hit in reply["hits"]:
            require(hit.keys() == set(HIT) and type(hit["score"]) in (float, int))
            require(all(isinstance(hit[k], str) for k in HIT if k != "score"))
    elif data["op"] == "show":
        require(fields == {"mid", "section", "text", "truncated"})
        require(reply["mid"] == data["mid"] and reply["section"] == data["section"])
        require(type(reply["truncated"]) is bool and isinstance(reply["text"], str))
        require(len(reply["text"]) <= SECTION_CHARS)
    else:
        require(fields == {"citation", "turns"} and len(reply["turns"]) <= 2 * data["context"] + 1)
        require(isinstance(reply["citation"], str) and isinstance(reply["turns"], list))
        for turn in reply["turns"]:
            require(turn.keys() == set(TURN) and type(turn["is_target"]) is bool)
            require(all(isinstance(turn[k], str) for k in TURN if k != "is_target"))
        require([t["cid"] for t in reply["turns"] if t["is_target"]] == [reply["citation"]])


def _client(args) -> int:
    with connect(args.identity, args.peer, args.host, args.port) as sock:
        while line := sys.stdin.buffer.readline(REQUEST_BYTES + 2):
            raw = line.removesuffix(b"\n")
            try:
                data = request(raw)
            except (ValueError, RecursionError):
                print('{"error":"invalid_request"}', flush=True)
                return 1
            _check(sock, args.identity, args.peer)
            send(sock, raw)
            payload = receive(sock, REPLY_BYTES)
            _check(sock, args.identity, args.peer)
            reply = decode(payload)
            _validate_reply(data, reply)
            sys.stdout.buffer.write(encode(reply) + b"\n")
            sys.stdout.buffer.flush()
            if "error" in reply:
                return 1
    return 0


def run(args) -> int:
    try:
        require(1 <= args.port <= 65535)
        if args.cmd == "serve":
            if not args.root:
                print("error: serve requires --root", file=sys.stderr)
                return 1
            with Host(args.bind, args.port, args.identity, Path(args.root)) as server:
                print("Private lookup ready", file=sys.stderr, flush=True)
                server.serve_forever()
        else:
            require(args.root is None)
            return _client(args)
    except KeyboardInterrupt:
        return 130
    except (OSError, EOFError, ValueError, TypeError, KeyError, AttributeError, RuntimeError):
        print('{"error":"unavailable"}', file=sys.stderr)
        return 1
    return 0
