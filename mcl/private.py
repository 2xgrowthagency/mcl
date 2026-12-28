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

from mcl.lookup import HASH, REPLY_BYTES, REQUEST_BYTES, answer, decode, encode, request, require

NETWORKS = tuple(map(ipaddress.IPv4Network, ("10.0.0.0/8", "172.16.0.0/12", "192.168.0.0/16", "127.0.0.1/32")))
PEER = re.compile(r"[a-zA-Z0-9][a-zA-Z0-9_-]{0,63}")
IO_SECONDS = 5
IDLE_SECONDS = 30
RATE = 120


class SetupError(ValueError):
    """A fixed, local diagnostic; never include arguments or exception details."""


def address(value: str) -> str:
    try:
        ip = ipaddress.IPv4Address(value)
        require(any(ip in net for net in NETWORKS))
    except ValueError:
        raise SetupError("use a private IPv4 address or 127.0.0.1") from None
    return str(ip)


def _private(path: Path) -> None:
    stat = path.stat()
    if path.is_symlink() or stat.st_uid != os.getuid() or stat.st_mode & 0o077:
        raise PermissionError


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
    try:
        for cert in _pins(identity, peer):
            context.load_verify_locations(cadata=cert)
    except PermissionError:
        raise SetupError("check identity and trusted directory ownership and permissions (700)") from None
    except (ValueError, OSError):
        raise SetupError("check the identity, peer name and trusted certificates") from None
    key = identity / "key.pem"
    try:
        _private(key)
        context.load_cert_chain(identity / "cert.pem", key, password=b"")
    except PermissionError:
        raise SetupError("check key.pem ownership and permissions (600)") from None
    except (ValueError, OSError):
        raise SetupError("check cert.pem and its matching key.pem") from None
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
    allow_reuse_address = True

    def __init__(self, bind: str, port: int, identity: Path, root: Path):
        self.identity = identity
        bind = address(bind)
        try:
            self.database = root.resolve(strict=True) / "agent" / "index.sqlite"
            require(self.database.is_file() and self.database.resolve() == self.database)
        except (OSError, ValueError, RuntimeError):
            raise SetupError("check --root for a local agent/index.sqlite without symlinks") from None
        _context(identity, None)
        self.slots = threading.BoundedSemaphore(8)
        self.lock = threading.Lock()
        self.recent: dict[bytes, deque] = {}
        try:
            super().__init__((bind, port), _Handler)
        except OSError:
            raise SetupError("cannot bind; check the local interface and choose a free port") from None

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
            if "error" not in reply:
                current = reply["build_hash"]
                require(bool(HASH.fullmatch(current)) and current == data.get("build_hash", current))
            sys.stdout.buffer.write(encode(reply) + b"\n")
            sys.stdout.buffer.flush()
            if "error" in reply:
                return 1
    return 0


def run(args) -> int:
    try:
        if not 1 <= args.port <= 65535:
            raise SetupError("choose a port from 1 to 65535")
        if not ssl.HAS_TLSv1_3:
            raise SetupError("use Python with TLS 1.3 support")
        if args.cmd == "serve":
            if not args.root:
                raise SetupError("serve requires --root")
            with Host(args.bind, args.port, args.identity, Path(args.root)) as server:
                print("Private lookup ready", file=sys.stderr, flush=True)
                server.serve_forever()
        else:
            if args.root is not None:
                raise SetupError("lookup does not accept --root")
            return _client(args)
    except SetupError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1
    except KeyboardInterrupt:
        return 130
    except (OSError, EOFError, ValueError, TypeError, KeyError, AttributeError, RuntimeError):
        print('{"error":"unavailable"}', file=sys.stderr)
        return 1
    return 0
