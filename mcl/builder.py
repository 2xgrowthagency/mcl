"""Deterministic builder: raw corpus/ -> agent/ (INDEX.md, cards/, chunks/, index.sqlite)."""

from __future__ import annotations

import hashlib
import json
import math
import sqlite3
from collections import Counter
from pathlib import Path
from typing import Any, Callable, Iterable

from mcl import SCHEMA_VERSION, SPEC_PATH
from mcl.parser import (
    FREEMAIL_DOMAINS,
    AnnotatedItem,
    ParsedMeeting,
    domain_to_slug,
    load_raw_meeting_dir,
    parse_meeting,
)
from mcl.search import extract_subword_features


class OverlappingRootsError(ValueError):
    """The output directory would overlap the raw corpus."""


def _is_within(inner: Path, outer: Path) -> bool:
    """Whether resolved path ``inner`` is ``outer`` or lies beneath it."""
    if inner.is_relative_to(outer):
        return True
    # resolve() keeps the letter case as typed, so on a case-insensitive
    # filesystem (default macOS APFS) "CORPUS" and "corpus" compare unequal as
    # strings while naming the same directory. Compare directory identity of
    # every existing ancestor too; a path that does not exist yet can only
    # overlap through one of them.
    try:
        outer_stat = outer.stat()
    except OSError:
        return False
    for candidate in (inner, *inner.parents):
        try:
            candidate_stat = candidate.stat()
        except OSError:
            continue
        if (candidate_stat.st_dev, candidate_stat.st_ino) == (outer_stat.st_dev, outer_stat.st_ino):
            return True
    return False


def resolve_roots(source_dir: Path, out_dir: Path) -> tuple[Path, Path]:
    source_dir = source_dir.resolve()
    out_dir = out_dir.resolve()
    if _is_within(out_dir, source_dir) or _is_within(source_dir, out_dir):
        raise OverlappingRootsError("Source and output directories must not overlap.")
    return source_dir, out_dir


def load_aliases(out_dir: Path, client_aliases: dict[str, str] | None) -> dict[str, str]:
    """Explicit aliases plus the optional local clients.json map (never required)."""
    aliases = dict(client_aliases or {})
    alias_file = out_dir / "clients.json"
    if alias_file.exists():
        aliases.update(json.loads(alias_file.read_text(encoding="utf-8")))
    return aliases


def discover_meeting_dirs(source_dir: Path) -> list[Path]:
    dirs: list[Path] = []
    if not source_dir.exists():
        return dirs
    for p in sorted(source_dir.rglob("meeting.json")):
        dirs.append(p.parent)
    return dirs


def meeting_domains(meeting_dir: Path) -> tuple[str, set[str]]:
    """The non-freemail recorder domain and external invitee domains of one meeting."""
    meeting = json.loads((meeting_dir / "meeting.json").read_text(encoding="utf-8"))
    rb = meeting.get("recorded_by") or {}
    recorder = str(rb.get("email_domain") or "").strip().lower()
    external: set[str] = set()
    for inv in meeting.get("calendar_invitees") or []:
        if not isinstance(inv, dict):
            continue
        dom = str(inv.get("email_domain") or "").strip().lower()
        if inv.get("is_external") and dom and dom not in FREEMAIL_DOMAINS:
            external.add(dom)
    return ("" if recorder in FREEMAIL_DOMAINS else recorder), external


def infer_corpus_domains(
    domains: Iterable[tuple[str, Iterable[str]]],
    explicit_internal: set[str] | None = None,
) -> tuple[set[str], set[str]]:
    """Pass 1: infer internal domain(s) and discover all external client slugs."""
    internal_domains = {d.strip().lower() for d in (explicit_internal or set()) if d.strip()}
    recorded_domains: Counter[str] = Counter()
    raw_external_domains: set[str] = set()

    for recorder, external in domains:
        if recorder:
            recorded_domains[recorder] += 1
        raw_external_domains.update(external)

    if not internal_domains and recorded_domains:
        # Take the dominant non-freemail recorder domain (deterministic tie-break)
        top_dom = sorted(recorded_domains.items(), key=lambda kv: (-kv[1], kv[0]))[0][0]
        internal_domains.add(top_dom)

    known_client_slugs: set[str] = set()
    for dom in raw_external_domains:
        if dom not in internal_domains:
            slug = domain_to_slug(dom)
            if slug:
                known_client_slugs.add(slug)

    return internal_domains, known_client_slugs


def _fmt_cite(item: AnnotatedItem) -> str:
    if item.cid and item.ts:
        return f" [{item.cid} @{item.ts}]"
    if item.cid:
        return f" [{item.cid}]"
    if item.ts:
        return f" [@{item.ts}]"
    return ""


def _yaml_quote(val: str) -> str:
    escaped = (val or "").replace("\\", "\\\\").replace('"', '\\"')
    return f'"{escaped}"'


def render_card_markdown(m: ParsedMeeting, max_topic_bullets: int = 3, max_topics: int = 8) -> str:
    lines: list[str] = ["---"]
    lines.append(f"id: {_yaml_quote(m.mid)}")
    lines.append(f"date: {_yaml_quote(m.date)}")
    lines.append(f"start: {_yaml_quote(m.start_utc)}")
    lines.append(f"duration_min: {m.duration_min}")
    lines.append(f"title: {_yaml_quote(m.title)}")
    if m.meeting_type:
        lines.append(f"type: {_yaml_quote(m.meeting_type)}")
    lines.append(f"client: {_yaml_quote(m.client)}")
    lines.append(f"external: {'true' if m.external else 'false'}")
    if m.attendees:
        lines.append("attendees:")
        for a in m.attendees[:20]:
            tag = f"external: {a['domain']}" if a["external"] and a["domain"] else ("external" if a["external"] else "internal")
            label = f"{a['name']} ({tag})"
            lines.append(f"  - {_yaml_quote(label)}")
    else:
        lines.append("attendees: []")
    sp_list = ", ".join(_yaml_quote(s) for s in m.speakers[:20])
    lines.append(f"speakers: [{sp_list}]")
    lines.append(f"source: {_yaml_quote(m.source_rel)}")
    lines.append(f"chunks: {_yaml_quote(m.chunks_rel)}")
    lines.append(f"chunk_count: {len(m.chunks)}")
    lines.append("---")
    lines.append("")
    lines.append(f"# {m.date} | {m.title}")
    lines.append("")

    lines.append("## Purpose")
    lines.append(m.purpose or "(no summary available)")
    lines.append("")

    lines.append("## Decisions")
    if m.decisions:
        for d in m.decisions:
            lines.append(f"- {d.text}{_fmt_cite(d)}")
    else:
        lines.append("- (none detected)")
    lines.append("")

    lines.append("## Actions")
    if m.actions:
        for a in m.actions:
            owner_prefix = f"**{a.owner}**: " if a.owner else ""
            lines.append(f"- {owner_prefix}{a.text}{_fmt_cite(a)}")
    else:
        lines.append("- (none)")
    lines.append("")

    lines.append("## Commitments")
    if m.commitments:
        for c in m.commitments:
            party = f"**{c.owner}** ({'client' if c.is_external else 'internal'}): " if c.owner else ""
            lines.append(f"- {party}{c.text}{_fmt_cite(c)}")
    else:
        lines.append("- (none detected)")
    lines.append("")

    lines.append("## Key Takeaways")
    if m.takeaways:
        for t in m.takeaways:
            lines.append(f"- {t.text}{_fmt_cite(t)}")
    else:
        lines.append("- (none)")
    lines.append("")

    lines.append("## Key Quotes")
    if m.quotes:
        for q in m.quotes:
            lines.append(f'- [{q.cid} @{q.ts}] **{q.speaker}**: "{q.text}"')
    else:
        lines.append("- (no transcript turns)")
    lines.append("")

    if m.topics:
        lines.append("## Topics")
        for topic_name, items in m.topics[:max_topics]:
            lines.append(f"### {topic_name}")
            for it in items[:max_topic_bullets]:
                lines.append(f"- {it.text}{_fmt_cite(it)}")
        lines.append("")

    return "\n".join(lines)


def render_index_markdown(meetings: list[ParsedMeeting], total_chunks: int) -> str:
    """Render single-call compact INDEX.md (targeting <44KB & <750 lines for ~500 meetings)."""
    ordered = sorted(meetings, key=lambda m: (m.date, m.mid))
    span = f"{ordered[0].date}..{ordered[-1].date}" if ordered else "empty"
    client_counts = Counter(m.client for m in ordered)
    ext_clients = sorted(
        [(c, n) for c, n in client_counts.items() if c != "internal"],
        key=lambda kv: (-kv[1], kv[0]),
    )

    lines: list[str] = [
        f"# Meeting Corpus Lookup Index ({SCHEMA_VERSION})",
        f"meetings: {len(ordered)} | span: {span} | clients: {len(ext_clients)} | chunks: {total_chunks}",
        "layout: agent/cards/YYYY/<date>-<id>.md | agent/chunks/YYYY/<date>-<id>.jsonl",
        'cli: mcl search "<query>" | mcl show <id> | mcl cite <cid>',
        "",
        "## Clients",
    ]
    client_summary = ", ".join(f"{c}({n})" for c, n in ext_clients)
    if "internal" in client_counts:
        client_summary = (client_summary + ", " if client_summary else "") + f"internal({client_counts['internal']})"
    lines.append(client_summary or "(none)")
    lines.append("")
    lines.append(f"## Meetings[{len(ordered)}]{{id|date|client|ext|min|title}}")

    # Dynamically size title cap so a ~550-meeting index stays under 42KB (single-call readable)
    title_cap = 46 if len(ordered) <= 400 else (34 if len(ordered) <= 650 else 24)
    for m in ordered:
        t = m.title if len(m.title) <= title_cap else (m.title[: title_cap - 1].rstrip() + "…")
        ext_flag = "1" if m.external else "0"
        lines.append(f"{m.mid}|{m.date}|{m.client}|{ext_flag}|{m.duration_min}|{t}")

    lines.append("")
    return "\n".join(lines)


def render_chunks_jsonl(m: ParsedMeeting) -> str:
    return "".join(
        json.dumps(ch.to_dict(), ensure_ascii=False, separators=(",", ":")) + "\n"
        for ch in m.chunks
    )


def meeting_row(m: ParsedMeeting, card_md: str) -> tuple[Any, ...]:
    """Values of one `meetings` row, in table column order."""
    return (
        m.mid,
        m.year,
        m.date,
        m.start_utc,
        m.duration_min,
        m.title,
        m.meeting_type,
        m.client,
        1 if m.external else 0,
        ", ".join(f"{a['name']} ({a['domain']})" for a in m.attendees),
        ", ".join(m.speakers),
        m.purpose,
        "\n".join(d.text for d in m.decisions),
        "\n".join(f"{a.owner or ''}: {a.text}" for a in m.actions),
        "\n".join(f"{c.owner or ''}: {c.text}" for c in m.commitments),
        "\n".join(t.text for t in m.takeaways),
        "\n".join(f"{tname}: " + "; ".join(it.text for it in items) for tname, items in m.topics),
        "\n".join(f"{q.speaker}: {q.text}" for q in m.quotes),
        card_md,
        m.card_rel,
        m.chunks_rel,
        m.source_rel,
        len(m.chunks),
    )


# Positions in a `meetings` row of the cards_fts columns: mid, title, client, attendees,
# purpose, decisions, actions, commitments, takeaways, topics, quotes
CARD_FTS_FIELDS = (0, 5, 7, 9, 11, 12, 13, 14, 15, 16, 17)


def card_fts_row(row: tuple[Any, ...]) -> tuple[Any, ...]:
    return tuple(row[i] for i in CARD_FTS_FIELDS)


def card_text(row: tuple[Any, ...]) -> str:
    """The text of a card that local vectors are built from."""
    return " ".join(card_fts_row(row)[1:])


def chunk_rows(m: ParsedMeeting) -> list[tuple[Any, ...]]:
    """Values of one meeting's `chunks` rows, without the id."""
    return [
        (
            ch.cid,
            ch.mid,
            ch.seq,
            ch.speaker,
            1 if ch.external else 0,
            ch.ts,
            ch.ts_end,
            ch.sec,
            ch.sec_end,
            json.dumps(ch.turns, separators=(",", ":")),
            ch.text,
        )
        for ch in m.chunks
    ]


def _create_sqlite_schema(conn: sqlite3.Connection) -> None:
    conn.executescript(
        """
        PRAGMA journal_mode = DELETE;
        PRAGMA synchronous = NORMAL;

        CREATE TABLE meta (
            key TEXT PRIMARY KEY,
            value TEXT NOT NULL
        );

        CREATE TABLE meetings (
            mid TEXT PRIMARY KEY,
            year TEXT NOT NULL,
            date TEXT NOT NULL,
            start_utc TEXT NOT NULL,
            duration_min INTEGER NOT NULL,
            title TEXT NOT NULL,
            meeting_type TEXT NOT NULL,
            client TEXT NOT NULL,
            external INTEGER NOT NULL,
            attendees_text TEXT NOT NULL,
            speakers_text TEXT NOT NULL,
            purpose TEXT NOT NULL,
            decisions_text TEXT NOT NULL,
            actions_text TEXT NOT NULL,
            commitments_text TEXT NOT NULL,
            takeaways_text TEXT NOT NULL,
            topics_text TEXT NOT NULL,
            quotes_text TEXT NOT NULL,
            card_md TEXT NOT NULL,
            card_rel TEXT NOT NULL,
            chunks_rel TEXT NOT NULL,
            source_rel TEXT NOT NULL,
            chunk_count INTEGER NOT NULL
        );

        CREATE INDEX idx_meetings_date ON meetings(date);
        CREATE INDEX idx_meetings_client ON meetings(client);

        CREATE TABLE chunks (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            cid TEXT UNIQUE NOT NULL,
            mid TEXT NOT NULL,
            seq INTEGER NOT NULL,
            speaker TEXT NOT NULL,
            external INTEGER NOT NULL,
            ts TEXT NOT NULL,
            ts_end TEXT NOT NULL,
            sec INTEGER NOT NULL,
            sec_end INTEGER NOT NULL,
            turns_json TEXT NOT NULL,
            text TEXT NOT NULL
        );

        CREATE INDEX idx_chunks_mid_seq ON chunks(mid, seq);
        CREATE INDEX idx_chunks_speaker ON chunks(speaker);

        CREATE VIRTUAL TABLE cards_fts USING fts5(
            mid UNINDEXED,
            title,
            client,
            attendees,
            purpose,
            decisions,
            actions,
            commitments,
            takeaways,
            topics,
            quotes,
            tokenize = 'porter unicode61'
        );

        CREATE VIRTUAL TABLE chunks_fts USING fts5(
            speaker,
            text,
            content = 'chunks',
            content_rowid = 'id',
            tokenize = 'porter unicode61'
        );

        CREATE TABLE term_idf (
            term TEXT PRIMARY KEY,
            idf REAL NOT NULL
        );

        CREATE TABLE doc_term_weights (
            term TEXT NOT NULL,
            mid TEXT NOT NULL,
            weight REAL NOT NULL
        );

        CREATE INDEX idx_dtw_term ON doc_term_weights(term);

        CREATE TABLE dense_vectors (
            mid TEXT PRIMARY KEY,
            vec_json TEXT NOT NULL
        );
        """
    )


def term_features(text: str) -> Counter[str]:
    return extract_subword_features(text, max_terms=160)


def write_tfidf(conn: sqlite3.Connection, doc_feats: dict[str, dict[str, int]]) -> None:
    """Weigh every card. Each weight depends on the whole archive, so all rows are written."""
    df: Counter[str] = Counter()
    for feats in doc_feats.values():
        for term in feats:
            df[term] += 1

    n_docs = max(1, len(doc_feats))
    idf: dict[str, float] = {}
    for term, freq in df.items():
        # Skip ultra-rare char grams in large corpora only if needed, keep all words
        if n_docs >= 50 and freq == 1 and term.startswith("g:"):
            continue
        idf[term] = math.log((n_docs + 1.0) / (freq + 1.0)) + 1.0

    conn.executemany(
        "INSERT INTO term_idf(term, idf) VALUES (?, ?)",
        sorted(idf.items()),
    )
    weight_rows: list[tuple[str, str, float]] = []
    for mid in sorted(doc_feats.keys()):
        feats = doc_feats[mid]
        raw_w = {
            t: (1.0 + math.log(cnt)) * idf[t]
            for t, cnt in feats.items()
            if t in idf
        }
        norm = math.sqrt(sum(v * v for v in raw_w.values())) or 1.0
        for t in sorted(raw_w.keys()):
            weight_rows.append((t, mid, raw_w[t] / norm))
    weight_rows.sort()
    conn.executemany(
        "INSERT INTO doc_term_weights(term, mid, weight) VALUES (?, ?, ?)",
        weight_rows,
    )


def _build_local_vectors(
    conn: sqlite3.Connection,
    meetings: list[ParsedMeeting],
    card_docs: dict[str, str],
    embed_backend: str,
    embed_model: str = "nomic-embed-text",
    embed_url: str = "http://127.0.0.1:11434",
) -> None:
    if embed_backend == "none":
        return

    if embed_backend == "tfidf":
        write_tfidf(conn, {m.mid: term_features(card_docs[m.mid]) for m in meetings})
        return

    if embed_backend == "ollama":
        from mcl.loopback import assert_loopback_url, compute_ollama_embedding

        assert_loopback_url(embed_url)
        rows = []
        for m in sorted(meetings, key=lambda x: (x.date, x.mid)):
            vec = compute_ollama_embedding(card_docs[m.mid], model=embed_model, base_url=embed_url)
            rows.append((m.mid, json.dumps(vec, separators=(",", ":"))))
        conn.executemany("INSERT INTO dense_vectors(mid, vec_json) VALUES (?, ?)", rows)
        return

    raise ValueError(f"Unsupported embed backend: {embed_backend}. Use none, tfidf, or ollama.")


def prune_stale_files(root_dir: Path, suffix: str, expected_paths: set[Path]) -> None:
    """Remove stale generated files in cards/ or chunks/ and prune empty subdirectories."""
    if not root_dir.exists():
        return
    for existing in sorted(root_dir.rglob(f"*{suffix}")):
        if existing.is_file() and existing.resolve() not in expected_paths:
            existing.unlink()
    # Prune now-empty subdirectories bottom-up
    for sub in sorted(root_dir.rglob("*"), key=lambda p: len(p.parts), reverse=True):
        if sub.is_dir():
            try:
                sub.rmdir()
            except OSError:
                pass


def clear_temp_db(out_dir: Path) -> Path:
    """Remove what a stopped build left behind and return the path for a new temp database.

    A leftover rollback journal must go too: SQLite would replay it into the new file.
    """
    tmp_db = out_dir / "index.sqlite.tmp"
    for suffix in ("", "-journal", "-wal", "-shm"):
        stale = out_dir / f"index.sqlite.tmp{suffix}"
        if stale.exists():
            stale.unlink()
    return tmp_db


def meta_pairs(manifest: dict[str, Any], embed_model: str, embed_url: str) -> list[tuple[str, str]]:
    backend = manifest["embed_backend"]
    return sorted(
        {
            "schema_version": SCHEMA_VERSION,
            "build_hash": manifest["build_hash"],
            "embed_backend": backend,
            "embed_model": embed_model if backend == "ollama" else backend,
            "embed_url": embed_url if backend == "ollama" else "local-sqlite",
            "meetings": str(manifest["meetings"]),
            "chunks": str(manifest["chunks"]),
            "raw_turns": str(manifest["raw_turns"]),
        }.items()
    )


def compose_manifest(
    meetings: list[ParsedMeeting],
    internal_domains: set[str],
    index_md: str,
    build_hash: str,
    total_chunks: int,
    total_raw_turns: int,
    embed_backend: str,
) -> dict[str, Any]:
    """The manifest of `meetings` in (date, mid) order; the caller sets sqlite_bytes."""
    return {
        "schema_version": SCHEMA_VERSION,
        "spec": SPEC_PATH,
        "build_hash": build_hash,
        "meetings": len(meetings),
        "raw_turns": total_raw_turns,
        "chunks": total_chunks,
        "chunk_compression_ratio": round(total_raw_turns / max(1, total_chunks), 2),
        "date_span": {
            "first": meetings[0].date if meetings else None,
            "last": meetings[-1].date if meetings else None,
        },
        "clients": sorted({m.client for m in meetings if m.client != "internal"}),
        "internal_domains": sorted(internal_domains),
        "index_bytes": len(index_md.encode("utf-8")),
        "index_lines": len(index_md.splitlines()),
        "sqlite_bytes": 0,
        "embed_backend": embed_backend,
        "artifacts": {
            "index": "INDEX.md",
            "cards_dir": "cards",
            "chunks_dir": "chunks",
            "sqlite": "index.sqlite",
            "manifest": "manifest.json",
        },
    }


def render_manifest(manifest: dict[str, Any]) -> bytes:
    return (json.dumps(manifest, indent=2, ensure_ascii=False) + "\n").encode("utf-8")


def build_corpus(
    source_dir: Path,
    out_dir: Path,
    internal_domains: set[str] | None = None,
    client_aliases: dict[str, str] | None = None,
    embed_backend: str = "tfidf",
    embed_model: str = "nomic-embed-text",
    embed_url: str = "http://127.0.0.1:11434",
    before_commit: Callable[[sqlite3.Connection, list[ParsedMeeting]], None] | None = None,
) -> dict[str, Any]:
    """Build the entire agent/ layer deterministically and locally from raw corpus/.

    `before_commit` may add tables to the new database (see mcl.update).
    """
    source_dir, out_dir = resolve_roots(source_dir, out_dir)

    if embed_backend == "ollama":
        from mcl.loopback import assert_loopback_url

        assert_loopback_url(embed_url)
    elif embed_backend not in ("none", "tfidf"):
        raise ValueError(f"Unsupported embed backend: {embed_backend}. Use none, tfidf, or ollama.")

    meeting_dirs = discover_meeting_dirs(source_dir)
    if not meeting_dirs:
        raise FileNotFoundError(f"No meeting.json files found under {source_dir}")

    aliases = load_aliases(out_dir, client_aliases)

    inferred_internal, known_slugs = infer_corpus_domains(map(meeting_domains, meeting_dirs), internal_domains)

    parsed_meetings: list[ParsedMeeting] = []
    for mdir in meeting_dirs:
        parsed_meetings.append(
            parse_meeting(
                mdir,
                corpus_root=source_dir,
                internal_domains=inferred_internal,
                known_client_slugs=known_slugs,
                client_aliases=aliases,
            )
        )

    parsed_meetings.sort(key=lambda m: (m.date, m.mid))

    # Write cards and chunks deterministically (and clean any stale generated files)
    # as bytes: LF on every platform, and Path.write_text(newline=) needs Python 3.10
    out_dir.mkdir(parents=True, exist_ok=True)
    total_chunks = 0
    total_raw_turns = 0
    card_md_by_mid: dict[str, str] = {}
    chunks_jsonl_by_mid: dict[str, str] = {}
    card_text_by_mid: dict[str, str] = {}
    expected_card_paths: set[Path] = set()
    expected_chunk_paths: set[Path] = set()

    for m in parsed_meetings:
        total_chunks += len(m.chunks)
        total_raw_turns += m.raw_turn_count

        card_path = out_dir / "cards" / m.year / f"{m.date}-{m.mid}.md"
        card_path.parent.mkdir(parents=True, exist_ok=True)
        card_md = render_card_markdown(m)
        card_path.write_bytes(card_md.encode("utf-8"))
        card_md_by_mid[m.mid] = card_md
        expected_card_paths.add(card_path.resolve())

        chunk_path = out_dir / "chunks" / m.year / f"{m.date}-{m.mid}.jsonl"
        chunk_path.parent.mkdir(parents=True, exist_ok=True)
        chunks_jsonl = render_chunks_jsonl(m)
        chunk_path.write_bytes(chunks_jsonl.encode("utf-8"))
        chunks_jsonl_by_mid[m.mid] = chunks_jsonl
        expected_chunk_paths.add(chunk_path.resolve())

    prune_stale_files(out_dir / "cards", ".md", expected_card_paths)
    prune_stale_files(out_dir / "chunks", ".jsonl", expected_chunk_paths)

    # Write top-level INDEX.md
    index_md = render_index_markdown(parsed_meetings, total_chunks)
    index_path = out_dir / "INDEX.md"
    index_path.write_bytes(index_md.encode("utf-8"))

    # Build SQLite index atomically via temp file (journal_mode=DELETE -> single deterministic file)
    db_path = out_dir / "index.sqlite"
    tmp_db = clear_temp_db(out_dir)
    for stale in (
        out_dir / "index.sqlite-wal",
        out_dir / "index.sqlite-shm",
    ):
        if stale.exists():
            stale.unlink()
    conn = sqlite3.connect(str(tmp_db))
    _create_sqlite_schema(conn)

    for m in parsed_meetings:
        row = meeting_row(m, card_md_by_mid[m.mid])
        card_text_by_mid[m.mid] = card_text(row)
        conn.execute(f"INSERT INTO meetings VALUES ({','.join('?' * len(row))})", row)
        conn.execute("INSERT INTO cards_fts VALUES (?,?,?,?,?,?,?,?,?,?,?)", card_fts_row(row))
        conn.executemany(
            "INSERT INTO chunks(cid, mid, seq, speaker, external, ts, ts_end, sec, sec_end, turns_json, text) "
            "VALUES (?,?,?,?,?,?,?,?,?,?,?)",
            chunk_rows(m),
        )

    # Populate external-content chunks_fts in one fast pass (avoids duplicating raw transcript text)
    conn.execute("INSERT INTO chunks_fts(chunks_fts) VALUES('rebuild')")

    _build_local_vectors(
        conn,
        parsed_meetings,
        card_text_by_mid,
        embed_backend=embed_backend,
        embed_model=embed_model,
        embed_url=embed_url,
    )

    # Compute deterministic content hash over INDEX.md, all cards, and all chunk JSONL files
    digest = hashlib.sha256()
    digest.update(b"INDEX.md\n")
    digest.update(index_md.encode("utf-8"))
    for m in parsed_meetings:
        digest.update(f"\nCARD:{m.card_rel}\n".encode("utf-8"))
        digest.update(card_md_by_mid[m.mid].encode("utf-8"))
        digest.update(f"\nCHUNKS:{m.chunks_rel}\n".encode("utf-8"))
        digest.update(chunks_jsonl_by_mid[m.mid].encode("utf-8"))
    build_hash = digest.hexdigest()[:16]

    manifest = compose_manifest(
        parsed_meetings, inferred_internal, index_md, build_hash, total_chunks, total_raw_turns, embed_backend
    )
    conn.executemany("INSERT INTO meta(key, value) VALUES (?, ?)", meta_pairs(manifest, embed_model, embed_url))
    if before_commit is not None:
        before_commit(conn, parsed_meetings)
    conn.commit()
    conn.close()
    manifest["sqlite_bytes"] = tmp_db.stat().st_size
    tmp_db.replace(db_path)

    (out_dir / "manifest.json").write_bytes(render_manifest(manifest))
    return manifest
