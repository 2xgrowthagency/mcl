"""Update an existing agent/ layer: parse only what changed, end where a full build would.

The state an update needs lives in two extra tables inside index.sqlite, so it can never
describe a different index than the one it sits in. A plain `mcl build` writes no state.
The new database is a changed copy, swapped in whole; a run stopped at any point leaves
files that no longer match the state, and the next update redoes those meetings.
"""

from __future__ import annotations

import hashlib
import json
import os
import shutil
import sqlite3
import sys
import time
from pathlib import Path
from types import SimpleNamespace
from typing import Any, Iterable

import mcl
from mcl import builder, parser, search
from mcl.parser import ParsedMeeting, client_from_title, domain_to_slug, parse_meeting

RAW_FILES = ("meeting.json", "summary.json", "transcript.json")
CHUNK_COLUMNS = "cid, mid, seq, speaker, external, ts, ts_end, sec, sec_end, turns_json, text"
# A file changed this close to the scan may change again without a new timestamp.
RACY_NS = 2_000_000_000
# Above this share of rewritten chunks, SQLite's own full-text rebuild is faster than row edits.
REINDEX_SHARE = 0.25


def _build_key(source_dir: Path, internal_domains: set[str], aliases: dict[str, str], embed_backend: str) -> str:
    """Changes whenever unchanged meetings could still come out differently."""
    h = hashlib.sha256()
    for module in (mcl, builder, parser, search, sys.modules[__name__]):
        h.update(Path(module.__file__).read_bytes())
    settings = [source_dir.name, sorted(internal_domains), sorted(aliases.items()), embed_backend,
                sys.version, sqlite3.sqlite_version]
    h.update(json.dumps(settings).encode("utf-8"))
    return h.hexdigest()


def _stats(meeting_dir: Path) -> list[Any]:
    """Size and times of each raw file, None for a missing one."""
    stats: list[Any] = []
    for name in RAW_FILES:
        try:
            st = os.stat(f"{meeting_dir}/{name}")
        except FileNotFoundError:
            stats.append(None)
            continue
        stats.append([st.st_size, st.st_mtime_ns, st.st_ctime_ns])
    return stats


def _signature(stats: list[Any], started_ns: int) -> list[Any] | None:
    """`stats`, or None when a file is too fresh for its times to be relied on."""
    return None if any(s and max(s[1:]) > started_ns - RACY_NS for s in stats) else stats


def _raw_hash(meeting_dir: Path) -> str:
    h = hashlib.sha256()
    for name in RAW_FILES:
        path = meeting_dir / name
        data = path.read_bytes() if path.exists() else None
        h.update(f"{name}:{-1 if data is None else len(data)}\n".encode())
        h.update(data or b"")
    return h.hexdigest()


def _sha(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _read_raw(meeting_dir: Path, stats: list[Any], started_ns: int) -> dict[str, Any]:
    """The raw half of a record. Taken before parsing, so a later edit always shows as a change."""
    raw = _raw_hash(meeting_dir)
    recorder, external = builder.meeting_domains(meeting_dir)
    return {"signature": _signature(stats, started_ns), "raw": raw, "recorder": recorder, "external_domains": sorted(external)}


def _untouched(meeting_dir: Path, stats: list[Any], raw: str) -> bool:
    """Whether parsing saw the files that `stats` and `raw` describe.

    An edit undone later, or even before this check, would otherwise leave its output in the index:
    the times show the second case, the hash covers filesystems with coarse times.
    """
    return _stats(meeting_dir) == stats and _raw_hash(meeting_dir) == raw


def _record(raw: dict[str, Any], m: ParsedMeeting, card: bytes, chunks: bytes, aliases: dict[str, str]) -> dict[str, Any]:
    slug = next((s for s in map(domain_to_slug, m.external_domains) if s), "")
    return {
        **raw,
        "mid": m.mid,
        "date": m.date,
        "title": m.title,
        "client": m.client,
        "client_by_title": not slug or aliases.get(slug, slug) == "internal",
        "external": m.external,
        "duration_min": m.duration_min,
        "chunk_count": len(m.chunks),
        "raw_turns": m.raw_turn_count,
        "card_rel": m.card_rel,
        "chunks_rel": m.chunks_rel,
        "card_sha": _sha(card),
        "chunks_sha": _sha(chunks),
    }


def _load_state(db_path: Path, key: str) -> dict[str, dict[str, Any]] | None:
    if not db_path.exists():
        return None
    try:
        conn = sqlite3.connect(f"{db_path.as_uri()}?mode=ro", uri=True)
        try:
            rows = dict(conn.execute("SELECT name, value FROM update_state"))
        finally:
            conn.close()
        return json.loads(rows["meetings"]) if rows["key"] == key else None
    except (sqlite3.Error, KeyError, ValueError):
        return None


def _save_state(conn: sqlite3.Connection, key: str, records: dict[str, Any]) -> None:
    conn.executemany(
        "INSERT OR REPLACE INTO update_state(name, value) VALUES (?, ?)",
        [("key", key), ("meetings", json.dumps(records, separators=(",", ":")))],
    )


def _save_terms(conn: sqlite3.Connection, rows: Iterable[tuple[Any, ...]]) -> None:
    conn.executemany(
        "INSERT OR REPLACE INTO update_terms(mid, terms) VALUES (?, ?)",
        # Term order is kept: it decides the last digit of each weight's float sum
        ((row[0], json.dumps(builder.term_features(builder.card_text(row)), separators=(",", ":"))) for row in rows),
    )


def _full_build(source_dir: Path, out_dir: Path, internal_domains: set[str], client_aliases: dict[str, str] | None,
                embed_backend: str, aliases: dict[str, str], key: str, started_ns: int) -> dict[str, Any]:
    dirs = {d.relative_to(source_dir).as_posix(): d for d in builder.discover_meeting_dirs(source_dir)}
    stats = {rel: _stats(d) for rel, d in dirs.items()}
    raw = {rel: _read_raw(d, stats[rel], started_ns) for rel, d in dirs.items()}

    def add_state(conn: sqlite3.Connection, meetings: list[ParsedMeeting]) -> None:
        if builder.load_aliases(out_dir, client_aliases) != aliases:
            return  # clients.json changed during the build, so the key does not describe it
        # One changed meeting can relabel others, so any change leaves no state and the next update is a full build
        if not all(_untouched(d, stats[rel], raw[rel]["raw"]) for rel, d in dirs.items()):
            return
        records = {}
        for m in meetings:
            rel = m.source_rel[len(source_dir.name) + 1 :] or "."
            if rel not in raw:
                return  # appeared after the scan: leave no state, so the next update is a full build
            card = builder.render_card_markdown(m).encode("utf-8")
            records[rel] = _record(raw[rel], m, card, builder.render_chunks_jsonl(m).encode("utf-8"), aliases)
        conn.execute("CREATE TABLE update_state (name TEXT PRIMARY KEY, value TEXT NOT NULL)")
        conn.execute("CREATE TABLE update_terms (mid TEXT PRIMARY KEY, terms TEXT NOT NULL)")
        _save_state(conn, key, records)
        if embed_backend == "tfidf":
            _save_terms(conn, conn.execute("SELECT * FROM meetings"))

    return builder.build_corpus(source_dir, out_dir, internal_domains, client_aliases, embed_backend=embed_backend,
                                before_commit=add_state)


def _generated(out_dir: Path, rel: str) -> Path:
    return out_dir / rel[len("agent/") :]


def _has_stale_files(out_dir: Path, ordered: list[dict[str, Any]]) -> bool:
    expected = {str(_generated(out_dir, r[k])) for r in ordered for k in ("card_rel", "chunks_rel")}
    for sub, suffix in (("cards", ".md"), ("chunks", ".jsonl")):
        for folder, _, names in os.walk(out_dir / sub):
            if any(n.endswith(suffix) and f"{folder}{os.sep}{n}" not in expected for n in names):
                return True
    return False


def _ordered(records: dict[str, dict[str, Any]]) -> list[dict[str, Any]]:
    return sorted(records.values(), key=lambda r: (r["date"], r["mid"]))


def _positions(ordered: list[dict[str, Any]]) -> dict[str, tuple[int, int, int]]:
    """mid -> (meetings rowid, first chunk id, chunk count), as a full build numbers them."""
    out, first = {}, 1
    for rowid, r in enumerate(ordered, 1):
        out[r["mid"]] = (rowid, first, r["chunk_count"])
        first += r["chunk_count"]
    return out


def _update_rows(conn: sqlite3.Connection, old: list[dict[str, Any]], new: list[dict[str, Any]],
                 parsed: dict[str, tuple[ParsedMeeting, tuple[Any, ...]]]) -> None:
    """Move meetings, chunks and both full-text tables from the old numbering to the new one."""
    old_at, new_at = _positions(old), _positions(new)
    old_sha = {r["mid"]: r["chunks_sha"] for r in old}
    same_chunks = {r["mid"] for r in new if old_sha.get(r["mid"]) == r["chunks_sha"]}
    kept_chunks = {mid for mid in same_chunks if old_at[mid][1] == new_at[mid][1]}
    same_cards = {mid for mid in new_at if mid in old_at and mid not in parsed}
    kept_cards = {mid for mid in same_cards if old_at[mid][0] == new_at[mid][0]}

    span = "SELECT id, speaker, text FROM chunks WHERE id BETWEEN ? AND ? ORDER BY id"
    dropped = [(first, first + n - 1) for mid, (_, first, n) in old_at.items() if n and mid not in kept_chunks]
    added = [(first, first + n - 1) for mid, (_, first, n) in new_at.items() if n and mid not in kept_chunks]
    total = sum(r["chunk_count"] for r in new)
    reindex = sum(b - a + 1 for a, b in dropped + added) > REINDEX_SHARE * total

    conn.execute("CREATE TEMP TABLE moved AS SELECT * FROM chunks WHERE 0")
    for mid in same_chunks - kept_chunks:
        _, first, n = old_at[mid]
        conn.execute(
            f"INSERT INTO moved SELECT id + ?, {CHUNK_COLUMNS} FROM chunks WHERE id BETWEEN ? AND ?",
            (new_at[mid][1] - first, first, first + n - 1),
        )
    for ids in dropped:
        if not reindex:  # an external-content index must be given the old text to forget it
            conn.execute(f"INSERT INTO chunks_fts(chunks_fts, rowid, speaker, text) SELECT 'delete', * FROM ({span})", ids)
        conn.execute("DELETE FROM chunks WHERE id BETWEEN ? AND ?", ids)
    conn.execute("INSERT INTO chunks SELECT * FROM moved")
    conn.execute("DROP TABLE moved")
    for mid, (m, _) in parsed.items():
        if mid not in same_chunks:
            conn.executemany(
                f"INSERT INTO chunks(id, {CHUNK_COLUMNS}) VALUES (?,?,?,?,?,?,?,?,?,?,?,?)",
                ((i, *row) for i, row in enumerate(builder.chunk_rows(m), new_at[mid][1])),
            )
    if reindex:
        conn.execute("INSERT INTO chunks_fts(chunks_fts) VALUES('rebuild')")
    else:
        for ids in added:
            conn.execute(f"INSERT INTO chunks_fts(rowid, speaker, text) {span}", ids)
    conn.execute("DELETE FROM sqlite_sequence WHERE name = 'chunks'")
    if total:
        conn.execute("INSERT INTO sqlite_sequence(name, seq) VALUES ('chunks', ?)", (total,))

    cards = [(new_at[mid][0], conn.execute("SELECT * FROM meetings WHERE rowid = ?", (old_at[mid][0],)).fetchone())
             for mid in same_cards - kept_cards]
    cards += [(new_at[mid][0], row) for mid, (_, row) in parsed.items()]
    for mid, (rowid, _, _) in old_at.items():
        if mid not in kept_cards:
            conn.execute("DELETE FROM meetings WHERE rowid = ?", (rowid,))
            conn.execute("DELETE FROM cards_fts WHERE rowid = ?", (rowid,))
    columns = ", ".join(c[1] for c in conn.execute("PRAGMA table_info(meetings)"))
    for rowid, row in sorted(cards):
        conn.execute(f"INSERT INTO meetings(rowid, {columns}) VALUES (?{',?' * len(row)})", (rowid, *row))
        conn.execute(
            "INSERT INTO cards_fts(rowid, mid, title, client, attendees, purpose, decisions, actions, commitments, "
            "takeaways, topics, quotes) VALUES (?,?,?,?,?,?,?,?,?,?,?,?)",
            (rowid, *builder.card_fts_row(row)),
        )


def update_corpus(
    source_dir: Path,
    out_dir: Path,
    internal_domains: set[str] | None = None,
    client_aliases: dict[str, str] | None = None,
    embed_backend: str = "tfidf",
    embed_model: str = "nomic-embed-text",
    embed_url: str = "http://127.0.0.1:11434",
) -> tuple[dict[str, Any], str]:
    """Bring agent/ up to date with corpus/. Returns the manifest and what was done, in words."""
    started_ns = time.time_ns()
    if embed_backend not in ("none", "tfidf"):
        manifest = builder.build_corpus(source_dir, out_dir, internal_domains, client_aliases,
                                        embed_backend, embed_model, embed_url)
        return manifest, f"full build ({embed_backend} vectors cannot be updated)"
    source_dir, out_dir = builder.resolve_roots(source_dir, out_dir)
    explicit = set(internal_domains or ())
    aliases = builder.load_aliases(out_dir, client_aliases)
    key = _build_key(source_dir, explicit, aliases, embed_backend)
    db_path = out_dir / "index.sqlite"

    def full(why: str) -> tuple[dict[str, Any], str]:
        manifest = _full_build(source_dir, out_dir, explicit, client_aliases, embed_backend, aliases, key, started_ns)
        return manifest, f"full build ({why})"

    old = _load_state(db_path, key)
    if not old:
        return full("no saved state for these settings")
    dirs = {d.relative_to(source_dir).as_posix(): d for d in builder.discover_meeting_dirs(source_dir)}
    if not dirs:
        raise FileNotFoundError(f"No meeting.json files found under {source_dir}")

    records: dict[str, dict[str, Any]] = {}
    dirty: set[str] = set()
    stats = {rel: _stats(d) for rel, d in dirs.items()}
    for rel, d in dirs.items():
        known = old.get(rel)
        if known and known["signature"] and known["signature"] == _signature(stats[rel], started_ns):
            records[rel] = known
            continue
        raw = _read_raw(d, stats[rel], started_ns)
        if known and known["raw"] == raw["raw"]:
            records[rel] = {**known, "signature": raw["signature"]}
        else:
            records[rel] = raw
            dirty.add(rel)
    changed = len(dirty & old.keys())
    added, removed = len(dirty) - changed, len(old.keys() - records.keys())

    def domains(recs: dict[str, dict[str, Any]]) -> tuple[set[str], set[str]]:
        return builder.infer_corpus_domains(((r["recorder"], r["external_domains"]) for r in recs.values()), explicit)

    internal, slugs = domains(records)
    old_internal, old_slugs = domains(old)
    if internal != old_internal:
        return full("the internal domain changed")
    if slugs != old_slugs:
        # A client seen for the first time, or gone, can relabel older meetings through their titles
        dirty.update(rel for rel, r in records.items() if rel not in dirty and r["client_by_title"]
                     and client_from_title(r["title"], slugs, aliases) != r["client"])

    parsed: dict[str, tuple[ParsedMeeting, tuple[Any, ...]]] = {}
    files: dict[str, bytes] = {}
    pending = dirty
    while True:
        for rel in pending:
            m = parse_meeting(dirs[rel], source_dir, internal, slugs, aliases)
            card_md = builder.render_card_markdown(m)
            card, chunks = card_md.encode("utf-8"), builder.render_chunks_jsonl(m).encode("utf-8")
            raw = {k: records[rel][k] for k in ("signature", "raw", "recorder", "external_domains")}
            if not _untouched(dirs[rel], stats[rel], raw["raw"]):
                raw.update(signature=None, raw="")  # matches nothing, so the next update redoes it
            records[rel] = _record(raw, m, card, chunks, aliases)
            parsed[m.mid] = (m, builder.meeting_row(m, card_md))
            files[m.card_rel], files[m.chunks_rel] = card, chunks
        ordered = _ordered(records)
        if len({r["mid"] for r in ordered}) != len(ordered):
            return full("two folders hold the same meeting id")
        if len({r["card_rel"].lower() for r in ordered}) != len(ordered):
            # They share one file where the filesystem ignores case, so neither can be checked alone
            return full("two meeting ids differ only by letter case")
        total_chunks = sum(r["chunk_count"] for r in ordered)
        meetings = [SimpleNamespace(**r) for r in ordered]
        index_md = builder.render_index_markdown(meetings, total_chunks)
        digest = hashlib.sha256(b"INDEX.md\n" + index_md.encode("utf-8"))
        damaged = set()
        for rel, r in sorted(records.items(), key=lambda kv: (kv[1]["date"], kv[1]["mid"])):
            for label, file_rel, sha in (("CARD", r["card_rel"], r["card_sha"]), ("CHUNKS", r["chunks_rel"], r["chunks_sha"])):
                data = files.get(file_rel)
                if data is None:
                    try:
                        data = _generated(out_dir, file_rel).read_bytes()
                    except FileNotFoundError:
                        data = b""
                    if _sha(data) != sha:
                        damaged.add(rel)
                digest.update(f"\n{label}:{file_rel}\n".encode("utf-8"))
                digest.update(data)
        if not damaged:
            break
        pending = damaged

    raw_turns = sum(r["raw_turns"] for r in ordered)
    manifest = builder.compose_manifest(meetings, internal, index_md, digest.hexdigest()[:16], total_chunks,
                                        raw_turns, embed_backend)
    new_db = None
    temp_db = builder.clear_temp_db(out_dir)
    if parsed or removed:
        # Finished before any other file is touched, so a full disk or a lost folder changes nothing
        new_db = temp_db
        shutil.copyfile(db_path, new_db)
        conn = sqlite3.connect(str(new_db), isolation_level=None)
        conn.execute("PRAGMA journal_mode = OFF")
        conn.execute("PRAGMA synchronous = NORMAL")
        conn.execute("BEGIN")
        _update_rows(conn, _ordered(old), ordered, parsed)
        if embed_backend == "tfidf":
            _save_terms(conn, (row for _, row in parsed.values()))
            conn.execute("DELETE FROM update_terms WHERE mid NOT IN (SELECT mid FROM meetings)")
            conn.execute("DELETE FROM term_idf")
            conn.execute("DELETE FROM doc_term_weights")
            builder.write_tfidf(conn, {mid: json.loads(t) for mid, t in conn.execute("SELECT mid, terms FROM update_terms")})
        conn.execute("DELETE FROM meta")
        conn.executemany("INSERT INTO meta(key, value) VALUES (?, ?)", builder.meta_pairs(manifest, embed_model, embed_url))
        _save_state(conn, key, records)
        conn.execute("COMMIT")
        conn.close()
    manifest["sqlite_bytes"] = (new_db or db_path).stat().st_size

    for rel, data in files.items():
        path = _generated(out_dir, rel)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(data)
    if _has_stale_files(out_dir, ordered):
        for sub, suffix, k in (("cards", ".md", "card_rel"), ("chunks", ".jsonl", "chunks_rel")):
            builder.prune_stale_files(out_dir / sub, suffix, {_generated(out_dir, r[k]).resolve() for r in ordered})
    _write_if_different(out_dir / "INDEX.md", index_md.encode("utf-8"))
    if new_db:
        new_db.replace(db_path)
    _write_if_different(out_dir / "manifest.json", builder.render_manifest(manifest))
    return manifest, f"{added} added, {changed} changed, {removed} removed"


def _write_if_different(path: Path, data: bytes) -> None:
    if not path.exists() or path.read_bytes() != data:
        path.write_bytes(data)
