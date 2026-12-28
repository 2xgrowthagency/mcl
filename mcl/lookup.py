"""The private lookup protocol, independent of transport and local CLI output."""

from __future__ import annotations

import json
import re
import sqlite3
import time
from datetime import date
from pathlib import Path
from typing import Any

from mcl import SCHEMA_VERSION
from mcl.formatters import SECTION_HEADINGS, card_section
from mcl.search import CorpusIndex

REQUEST_BYTES = 4096
REPLY_BYTES = 16384
SECTION_CHARS = 2400
QUERY_SECONDS = 3
HASH = re.compile(r"[0-9a-f]{16}")
MID = r"[A-Za-z0-9_-][A-Za-z0-9_.-]{0,127}"
REFERENCE = re.compile(MID + r"(?:#c[0-9]{3,9}|@(?:[0-9]{2,4}:)?[0-9]{2}:[0-5][0-9])")
HIT = ("kind", "cid", "mid", "date", "client", "title", "speaker", "ts", "score", "snippet", "matched_by")
TURN = ("cid", "is_target", "speaker", "ts", "ts_hms", "ts_end", "text")
SEARCH = {"query", "client", "speaker", "attendee", "since", "until", "sort", "kind", "limit", "hybrid"}


def require(condition: bool) -> None:
    if not condition:
        raise ValueError("invalid request")


def _unique(pairs: list) -> dict:
    result = dict(pairs)
    require(len(result) == len(pairs))
    return result


def decode(raw: bytes) -> dict:
    data = json.loads(raw.decode(), object_pairs_hook=_unique)
    require(isinstance(data, dict))
    return data


def encode(data: dict) -> bytes:
    return json.dumps(data, ensure_ascii=False, separators=(",", ":"), allow_nan=False).encode()


def _text(value: Any, limit: int) -> str:
    require(isinstance(value, str) and 0 < len(value) <= limit and value.isprintable() and bool(value.strip()))
    return value


def request(raw: bytes) -> dict:
    require(len(raw) <= REQUEST_BYTES)
    data = decode(raw)
    op = data.get("op")
    if op != "search" or "build_hash" in data:
        require(bool(HASH.fullmatch(_text(data.get("build_hash"), 16))))
    fields = data.keys() - {"op", "build_hash"}
    if op == "search":
        require(fields <= SEARCH)
        _text(data.get("query"), 512)
        for key in fields & {"client", "speaker", "attendee"}:
            _text(data[key], 128)
        for key in fields & {"since", "until"}:
            require(date.fromisoformat(_text(data[key], 10)).isoformat() == data[key])
        require(data.get("kind", "all") in ("all", "card", "chunk"))
        require(data.get("sort", "relevance") in ("relevance", "date"))
        require(type(data.get("hybrid", False)) is bool)
        limit = data.setdefault("limit", 8)
        require(type(limit) is int and 1 <= limit <= 8)
    elif op == "show":
        require(fields == {"mid", "section"})
        require(bool(re.fullmatch(MID, _text(data["mid"], 128))))
        require(_text(data["section"], 16) in SECTION_HEADINGS)
    else:
        require(op == "cite" and fields <= {"citation", "context"})
        require(bool(REFERENCE.fullmatch(_text(data.get("citation"), 150))))
        context = data.setdefault("context", 1)
        require(type(context) is int and 0 <= context <= 2)
    return data


def _lookup(index: CorpusIndex, data: dict, backend: str) -> dict:
    if data["op"] == "search":
        if data.get("hybrid") and backend != "tfidf":
            return {"error": "unsupported_backend"}
        result = index.search(**{k: data[k] for k in data.keys() & SEARCH})
        return {"mode": result["mode"], "hits": [{k: h[k] for k in HIT} for h in result["hits"]]}
    if data["op"] == "show":
        meeting = index.get_meeting(data["mid"])
        if not meeting:
            return {"error": "not_found"}
        # The FTS columns omit inline citations. Extract just the requested Markdown
        # body, never the frontmatter, surrounding sections or local help hints.
        heading = SECTION_HEADINGS[data["section"]]
        card = meeting["card_md"].partition("\n---\n\n# ")[2]
        require(bool(card))
        body = card_section(card, heading).partition("\n")[2].strip()
        truncated = len(body) > SECTION_CHARS
        if truncated:
            # A partial bullet can lose its citation. Include a line ending exactly at the cap.
            body = body[:SECTION_CHARS + 1].rpartition("\n")[0].rstrip()
        return {"mid": data["mid"], "section": data["section"], "text": body, "truncated": truncated}
    result = index.resolve_citation(data["citation"], context=data["context"])
    if not result:
        return {"error": "not_found"}
    return {"citation": result["citation"], "turns": [{k: t[k] for k in TURN} for t in result["turns"]]}


def answer(database: Path, raw: bytes) -> bytes:
    try:
        data = request(raw)
    except (ValueError, RecursionError):
        return encode({"error": "invalid_request"})
    deadline = time.monotonic() + QUERY_SECONDS
    build = {}
    try:
        require(database.is_file() and not database.is_symlink() and not database.parent.is_symlink())
        with CorpusIndex(database, read_only=True) as index:
            index.conn.set_progress_handler(lambda: int(time.monotonic() >= deadline), 1000)
            meta = index.get_meta()
            current = meta["build_hash"]
            require(meta["schema_version"] == SCHEMA_VERSION and bool(HASH.fullmatch(current)))
            build = {"build_hash": current}
            if data.get("build_hash", current) != current:
                return encode({**build, "error": "build_changed"})
            reply = encode({**build, **_lookup(index, data, meta["embed_backend"])})
            if time.monotonic() >= deadline:
                raise TimeoutError
            if len(reply) > REPLY_BYTES:
                return encode({**build, "error": "result_too_large"})
            return reply
    except (sqlite3.Error, OSError, ValueError, KeyError, TypeError, RuntimeError):
        return encode({**build, "error": "unavailable"})
