"""Loopback-only Ollama embedding calls, pinned to validated loopback IPs.

Import this module only where the ollama backend is used: http.client and what it
loads (ssl, email, ...) would otherwise slow down the start of every command.
"""

from __future__ import annotations

import http.client
import ipaddress
import json
import math
import socket
import urllib.error
import urllib.parse
from dataclasses import dataclass

ALLOWED_LOCAL_HOSTS = frozenset({"127.0.0.1", "localhost", "::1"})
ALLOWED_LOCAL_SCHEMES = frozenset({"http", "https"})
MAX_OLLAMA_REDIRECTS = 5


class LocalOnlyViolationError(ValueError):
    """Raised if a remote (non-loopback) endpoint is supplied for local embeddings."""


@dataclass(frozen=True)
class _PinnedLoopbackTarget:
    scheme: str
    url: str
    hostname: str
    port: int
    host_header: str
    path_query: str
    pinned_ips: tuple[str, ...]


def _is_loopback_ip(addr: str) -> bool:
    try:
        # Strip optional IPv6 scope zone (e.g. "fe80::1%en0") before parsing
        return ipaddress.ip_address(addr.split("%", 1)[0]).is_loopback
    except ValueError:
        return False


def _format_host_header(hostname: str, explicit_port: int | None) -> str:
    host_part = f"[{hostname}]" if ":" in hostname else hostname
    if explicit_port is not None:
        return f"{host_part}:{explicit_port}"
    return host_part


def _resolve_loopback_target(url: str) -> _PinnedLoopbackTarget:
    """Resolve and validate `url` once, returning pinned loopback IP literal(s).

    Allows only:
      - explicit loopback IP literals (`127.0.0.0/8`, `::1`), or
      - `localhost`, resolved once via `socket.getaddrinfo` and verified to return
        exclusively loopback IPs.

    Refuses non-http/https schemes, non-loopback IP literals, all DNS names other than
    `localhost`, and any `localhost` entry that resolves off-loopback. Callers MUST
    connect directly to `pinned_ips` without re-resolving `hostname` (preventing
    DNS-rebinding / hosts-file TOCTOU).
    """
    parsed = urllib.parse.urlparse(url)
    scheme = (parsed.scheme or "").lower()
    host = (parsed.hostname or "").lower()
    if scheme not in ALLOWED_LOCAL_SCHEMES or not host:
        raise LocalOnlyViolationError(
            f"Refusing non-local embedding endpoint '{url}'. "
            "Only http/https loopback hosts (127.0.0.1, localhost, ::1) are allowed."
        )
    try:
        explicit_port = parsed.port
        port = explicit_port or (443 if scheme == "https" else 80)
    except ValueError as exc:
        raise LocalOnlyViolationError(f"Refusing invalid embedding endpoint '{url}': {exc}") from exc

    host_header = _format_host_header(host, explicit_port)
    path_query = (parsed.path or "/") + (f"?{parsed.query}" if parsed.query else "")

    # 1. Explicit IP literal: allow iff strictly loopback (no DNS lookup)
    try:
        ip = ipaddress.ip_address(host)
    except ValueError:
        ip = None

    if ip is not None:
        if not ip.is_loopback:
            raise LocalOnlyViolationError(
                f"Refusing non-loopback IP address '{host}' in embedding endpoint '{url}'."
            )
        return _PinnedLoopbackTarget(
            scheme=scheme,
            url=url,
            hostname=str(ip),
            port=port,
            host_header=host_header,
            path_query=path_query,
            pinned_ips=(str(ip),),
        )

    # 2. DNS name: refuse any hostname other than `localhost`, and resolve ONCE
    if host != "localhost":
        raise LocalOnlyViolationError(
            f"Refusing non-localhost DNS host '{host}' in embedding endpoint '{url}'. "
            "Only http/https loopback hosts (127.0.0.1, localhost, ::1) are allowed."
        )

    try:
        infos = socket.getaddrinfo(host, port, type=socket.SOCK_STREAM)
    except OSError as exc:
        raise LocalOnlyViolationError(
            f"Refusing embedding endpoint '{url}': failed to verify loopback resolution for '{host}': {exc}"
        ) from exc

    resolved_addrs = [info[4][0] for info in infos if info and info[4]]
    if not resolved_addrs or not all(_is_loopback_ip(addr) for addr in resolved_addrs):
        raise LocalOnlyViolationError(
            f"Refusing embedding endpoint '{url}': host '{host}' resolved to non-loopback address(es) {resolved_addrs}."
        )

    pinned: list[str] = []
    for addr in resolved_addrs:
        norm_ip = str(ipaddress.ip_address(addr.split("%", 1)[0]))
        if norm_ip not in pinned:
            pinned.append(norm_ip)

    return _PinnedLoopbackTarget(
        scheme=scheme,
        url=url,
        hostname=host,
        port=port,
        host_header=host_header,
        path_query=path_query,
        pinned_ips=tuple(pinned),
    )


def assert_loopback_url(url: str) -> None:
    """Validate that `url` is strictly an http/https loopback endpoint."""
    _resolve_loopback_target(url)


def _connect_pinned_loopback_socket(target: _PinnedLoopbackTarget, timeout: float | None) -> socket.socket:
    """Connect directly to an already-validated numeric loopback IP (never re-resolves DNS)."""
    last_err: OSError | None = None
    for ip_literal in target.pinned_ips:
        ip_obj = ipaddress.ip_address(ip_literal)
        if not ip_obj.is_loopback:
            raise LocalOnlyViolationError(f"Refusing non-loopback pinned IP '{ip_literal}'.")
        family = socket.AF_INET6 if ip_obj.version == 6 else socket.AF_INET
        sock = socket.socket(family, socket.SOCK_STREAM)
        try:
            if timeout is not None:
                sock.settimeout(timeout)
            sock.connect((ip_literal, target.port))
            return sock
        except OSError as exc:
            sock.close()
            last_err = exc
        except Exception:
            sock.close()
            raise
    assert last_err is not None
    raise last_err


class _PinnedLoopbackHTTPConnection(http.client.HTTPConnection):
    def __init__(self, target: _PinnedLoopbackTarget, timeout: float = 15.0) -> None:
        super().__init__(host=target.hostname, port=target.port, timeout=timeout)
        self._target = target

    def connect(self) -> None:
        self.sock = _connect_pinned_loopback_socket(self._target, self.timeout)


class _PinnedLoopbackHTTPSConnection(http.client.HTTPSConnection):
    def __init__(self, target: _PinnedLoopbackTarget, timeout: float = 15.0) -> None:
        super().__init__(host=target.hostname, port=target.port, timeout=timeout)
        self._target = target

    def connect(self) -> None:
        raw_sock = _connect_pinned_loopback_socket(self._target, self.timeout)
        try:
            self.sock = self._context.wrap_socket(raw_sock, server_hostname=self._target.hostname)
        except Exception:
            raw_sock.close()
            raise


def compute_ollama_embedding(text: str, model: str = "nomic-embed-text", base_url: str = "http://127.0.0.1:11434") -> list[float]:
    base_parsed = urllib.parse.urlparse(base_url)
    endpoint = urllib.parse.urlunparse(
        (
            base_parsed.scheme,
            base_parsed.netloc,
            base_parsed.path.rstrip("/") + "/api/embeddings",
            "",
            "",
            "",
        )
    )
    # Resolve once, verify strictly loopback, and pin exact IP literal(s) (zero TOCTOU, no proxies)
    target = _resolve_loopback_target(endpoint)
    method = "POST"
    body: bytes | None = json.dumps({"model": model, "prompt": text[:4000]}).encode("utf-8")

    for _ in range(MAX_OLLAMA_REDIRECTS + 1):
        conn: http.client.HTTPConnection = (
            _PinnedLoopbackHTTPSConnection(target, timeout=15.0)
            if target.scheme == "https"
            else _PinnedLoopbackHTTPConnection(target, timeout=15.0)
        )
        headers = {"Host": target.host_header}
        if body is not None:
            headers["Content-Type"] = "application/json"
        try:
            conn.request(method, target.path_query, body=body, headers=headers)
            resp = conn.getresponse()
            raw_body = resp.read()
            status = resp.status
            reason = resp.reason
            location = resp.getheader("Location") or resp.getheader("URI")
            resp_headers = resp.headers
        finally:
            conn.close()

        if status in (301, 302, 303, 307, 308) and location:
            next_url = urllib.parse.urljoin(target.url, location.strip())
            # Validate and pin the redirect target BEFORE opening any connection
            target = _resolve_loopback_target(next_url)
            if status in (301, 302, 303) and method == "POST":
                method = "GET"
                body = None
            continue

        if 200 <= status < 300:
            data = json.loads(raw_body.decode("utf-8"))
            vec = data.get("embedding") or []
            norm = math.sqrt(sum(v * v for v in vec)) or 1.0
            return [v / norm for v in vec]

        raise urllib.error.HTTPError(target.url, status, reason, resp_headers, None)

    raise urllib.error.HTTPError(target.url, 310, "Too many redirects", None, None)
