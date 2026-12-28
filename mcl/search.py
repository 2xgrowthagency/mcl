"""Local-only search engine: SQLite FTS5 BM25 + optional local vector hybrid (RRF).

Strictly local: no hosted embedding or search APIs. Optional neural backends
(Ollama, FastEmbed) enforce loopback-only checks.
"""

from __future__ import annotations

import json
import math
import re
import sqlite3
import time
from collections import Counter
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from mcl.parser import format_ts_short, parse_hms

STOPWORDS = frozenset({
    "a", "an", "and", "are", "as", "at", "be", "been", "being", "by", "did",
    "do", "does", "for", "from", "had", "has", "have", "he", "her", "him",
    "his", "how", "i", "in", "is", "it", "its", "last", "me", "my", "of",
    "on", "or", "our", "out", "she", "so", "that", "the", "their", "them",
    "they", "this", "to", "us", "was", "we", "were", "what", "when", "where",
    "which", "who", "why", "will", "with", "you", "your", "about", "into",
})

WORD_RE = re.compile(r"[a-z0-9][a-z0-9_-]{1,}", re.IGNORECASE)


def tokenize_words(text: str) -> list[str]:
    return [w.lower() for w in WORD_RE.findall(text or "") if w.lower() not in STOPWORDS]


def extract_subword_features(text: str, max_terms: int = 120) -> Counter[str]:
    """Build lightweight word + char-trigram features for zero-dep local vector similarity."""
    words = tokenize_words(text)
    counts: Counter[str] = Counter()
    for w in words:
        counts[f"w:{w}"] += 2
        if len(w) >= 5:
            # Prefix + char-4grams capture morphological variants and typos
            counts[f"p:{w[:4]}"] += 1
            for i in range(len(w) - 3):
                counts[f"g:{w[i:i+4]}"] += 1
    # Bigrams for phrase specificity
    for a, b in zip(words, words[1:]):
        counts[f"b:{a}_{b}"] += 2
    if len(counts) > max_terms:
        return Counter(dict(counts.most_common(max_terms)))
    return counts


def build_fts_query(query: str, mode: str = "and") -> str:
    tokens = [w.lower() for w in WORD_RE.findall(query or "") if w.lower() not in STOPWORDS]
    if not tokens:
        tokens = [w.lower() for w in WORD_RE.findall(query or "")]
    if not tokens:
        return ""
    # Deduplicate preserving order
    seen: set[str] = set()
    uniq = []
    for t in tokens:
        if t not in seen:
            seen.add(t)
            uniq.append(t)
    # Quote tokens with hyphens/special chars, add prefix wildcard on longer terms
    parts = []
    for t in uniq[:12]:
        clean = t.replace('"', "")
        if "-" in clean or "_" in clean:
            parts.append(f'"{clean}"')
        elif len(clean) >= 5:
            parts.append(f"{clean}*")
        else:
            parts.append(clean)
    joiner = " AND " if mode == "and" else " OR "
    return joiner.join(parts)


@dataclass
class SearchHit:
    kind: str  # "card" or "chunk"
    cid: str   # "<mid>" for card or "<mid>#cNNN" for chunk
    mid: str
    date: str
    client: str
    title: str
    speaker: str
    ts: str
    score: float
    snippet: str
    matched_by: str = "bm25"

    def to_dict(self) -> dict[str, Any]:
        return {
            "kind": self.kind,
            "cid": self.cid,
            "mid": self.mid,
            "date": self.date,
            "client": self.client,
            "title": self.title,
            "speaker": self.speaker,
            "ts": self.ts,
            "score": round(self.score, 4),
            "snippet": self.snippet,
            "matched_by": self.matched_by,
        }


def _clean_snippet(raw: str, max_len: int = 160) -> str:
    txt = re.sub(r"\s+", " ", (raw or "")).strip()
    if len(txt) <= max_len:
        return txt
    return txt[:max_len].rsplit(" ", 1)[0] + "..."


class CorpusIndex:
    def __init__(self, db_path: Path, *, read_only: bool = False):
        self.db_path = db_path
        if not db_path.exists():
            raise FileNotFoundError(
                f"Index not found at {db_path}. Run `mcl build` first."
            )
        self.read_only = read_only
        if read_only:
            # Builds publish complete single-file indexes by rename. Pin this inode for
            # the entire request, without locks, sidecars or disk-backed sort data.
            uri = db_path.absolute().as_uri() + "?mode=ro&immutable=1"
            self.conn = sqlite3.connect(uri, uri=True)
            self.conn.execute("PRAGMA temp_store=MEMORY")
        else:
            self.conn = sqlite3.connect(str(db_path))
        self.conn.row_factory = sqlite3.Row

    def close(self) -> None:
        self.conn.close()

    def __enter__(self) -> "CorpusIndex":
        return self

    def __exit__(self, *args: Any) -> None:
        self.close()

    def get_meta(self) -> dict[str, str]:
        try:
            rows = self.conn.execute("SELECT key, value FROM meta").fetchall()
            return {r["key"]: r["value"] for r in rows}
        except sqlite3.OperationalError:
            return {}

    def list_meetings(
        self,
        client: str | None = None,
        since: str | None = None,
        until: str | None = None,
        external_only: bool = False,
        limit: int = 50,
        newest_first: bool = True,
    ) -> tuple[list[dict[str, Any]], int]:
        where = ["1=1"]
        params: list[Any] = []
        if client:
            where.append("LOWER(client) = LOWER(?)")
            params.append(client)
        if since:
            where.append("date >= ?")
            params.append(since)
        if until:
            where.append("date <= ?")
            params.append(until)
        if external_only:
            where.append("external = 1")
        clause = " AND ".join(where)
        total = self.conn.execute(f"SELECT COUNT(*) FROM meetings WHERE {clause}", params).fetchone()[0]
        order = "date DESC, mid DESC" if newest_first else "date ASC, mid ASC"
        rows = self.conn.execute(
            f"SELECT mid, date, client, external, duration_min, title, meeting_type, chunk_count, card_rel "
            f"FROM meetings WHERE {clause} ORDER BY {order} LIMIT ?",
            params + [limit],
        ).fetchall()
        return [dict(r) for r in rows], int(total)

    def _fts_rows(
        self,
        fts: str,
        ranked: str,
        details: str,
        joins: str,
        day_start: str,
        where: list[str],
        params: list[Any],
        limit: int,
        sort: str,
    ) -> list[sqlite3.Row]:
        """Top rows of one FTS query; equal scores stay in rowid order.

        where[0] must be the MATCH; only the filters after it need the joins.
        Filters go before the ranking: FTS5's own ORDER BY rank reads every match
        out of order when a filter keeps few rows, which is slower.
        """

        def best(where: list[str], params: list[Any]) -> list[sqlite3.Row]:
            return self.conn.execute(
                f"""
                SELECT {fts}.*, {details}
                FROM (
                    SELECT {fts}.rowid AS rowid, {ranked}
                    FROM {fts} {joins if len(where) > 1 else ""}
                    WHERE {" AND ".join(where)}
                    ORDER BY rank_score, {fts}.rowid
                    LIMIT ?
                ) AS {fts} {joins}
                ORDER BY rank_score, {fts}.rowid
                """,
                params + [limit],
            ).fetchall()

        if sort != "date":
            return best(where, params)

        # The builder assigns rowids in (date, mid) order, so the newest matches have the
        # highest rowids. The cut can fall inside a day, whose other matches may score better.
        rows = self.conn.execute(
            f"""
            SELECT {fts}.rowid AS rowid, {ranked}, {details}
            FROM {fts} {joins}
            WHERE {" AND ".join(where)}
            ORDER BY {fts}.rowid DESC
            LIMIT ?
            """,
            params + [limit],
        ).fetchall()
        if len(rows) == limit:
            last = rows[-1]
            rows += best(
                where + [f"{fts}.rowid >= ({day_start})", f"{fts}.rowid < ?"],
                params + [last["date"], last["rowid"]],
            )
        rows.sort(key=lambda r: (r["rank_score"], r["rowid"]))
        rows.sort(key=lambda r: r["date"], reverse=True)
        return rows[:limit]

    def _bm25_cards(
        self,
        query: str,
        client: str | None,
        attendee: str | None,
        since: str | None,
        until: str | None,
        limit: int,
        sort: str = "relevance",
    ) -> list[SearchHit]:
        hits: list[SearchHit] = []
        for mode in ("and", "or"):
            fts_q = build_fts_query(query, mode=mode)
            if not fts_q:
                return []
            where = ["cards_fts MATCH ?"]
            params: list[Any] = [fts_q]
            if client:
                where.append("LOWER(m.client) = LOWER(?)")
                params.append(client)
            if attendee:
                where.append("LOWER(m.attendees_text) LIKE LOWER(?)")
                params.append(f"%{attendee}%")
            if since:
                where.append("m.date >= ?")
                params.append(since)
            if until:
                where.append("m.date <= ?")
                params.append(until)
            # Column weights: mid(0), title(5), client(4), attendees(2), purpose(3), decisions(6),
            # actions(5), commitments(6), takeaways(4), topics(2), quotes(3)
            ranked = """
                cards_fts.mid AS mid,
                bm25(cards_fts, 0.0, 5.0, 4.0, 2.0, 3.0, 6.0, 5.0, 6.0, 4.0, 2.0, 3.0) AS rank_score,
                snippet(cards_fts, -1, '', '', '...', 24) AS snip
            """
            try:
                rows = self._fts_rows(
                    "cards_fts",
                    ranked=ranked,
                    details="m.date, m.client, m.title",
                    joins="CROSS JOIN meetings m ON m.mid = cards_fts.mid",
                    day_start="SELECT MIN(rowid) FROM meetings WHERE date = ?",
                    where=where,
                    params=params,
                    limit=limit,
                    sort=sort,
                )
            except sqlite3.OperationalError:
                if self.read_only:
                    raise
                rows = []
            if rows:
                for r in rows:
                    hits.append(
                        SearchHit(
                            kind="card",
                            cid=r["mid"],
                            mid=r["mid"],
                            date=r["date"],
                            client=r["client"],
                            title=r["title"],
                            speaker="card",
                            ts="--:--",
                            score=max(0.01, -float(r["rank_score"])),
                            snippet=_clean_snippet(r["snip"]),
                            matched_by=f"bm25-{mode}",
                        )
                    )
                break
        return hits

    def _bm25_chunks(
        self,
        query: str,
        client: str | None,
        speaker: str | None,
        attendee: str | None,
        since: str | None,
        until: str | None,
        limit: int,
        sort: str = "relevance",
    ) -> list[SearchHit]:
        hits: list[SearchHit] = []
        for mode in ("and", "or"):
            fts_q = build_fts_query(query, mode=mode)
            if not fts_q:
                return []
            where = ["chunks_fts MATCH ?"]
            params: list[Any] = [fts_q]
            if client:
                where.append("LOWER(m.client) = LOWER(?)")
                params.append(client)
            if speaker:
                where.append("LOWER(c.speaker) LIKE LOWER(?)")
                params.append(f"%{speaker}%")
            if attendee:
                where.append("LOWER(m.attendees_text) LIKE LOWER(?)")
                params.append(f"%{attendee}%")
            if since:
                where.append("m.date >= ?")
                params.append(since)
            if until:
                where.append("m.date <= ?")
                params.append(until)
            ranked = """
                bm25(chunks_fts, 2.0, 5.0) AS rank_score,
                snippet(chunks_fts, 1, '', '', '...', 24) AS snip
            """
            try:
                rows = self._fts_rows(
                    "chunks_fts",
                    ranked=ranked,
                    details="c.cid, c.mid, c.speaker, c.sec, m.date, m.client, m.title",
                    joins="CROSS JOIN chunks c ON c.id = chunks_fts.rowid CROSS JOIN meetings m ON m.mid = c.mid",
                    day_start="SELECT MIN(id) FROM meetings CROSS JOIN chunks USING (mid) WHERE date = ?",
                    where=where,
                    params=params,
                    limit=limit,
                    sort=sort,
                )
            except sqlite3.OperationalError:
                if self.read_only:
                    raise
                rows = []
            if rows:
                for r in rows:
                    hits.append(
                        SearchHit(
                            kind="chunk",
                            cid=r["cid"],
                            mid=r["mid"],
                            date=r["date"],
                            client=r["client"],
                            title=r["title"],
                            speaker=r["speaker"],
                            ts=format_ts_short(r["sec"]),
                            score=max(0.01, -float(r["rank_score"])),
                            snippet=_clean_snippet(r["snip"]),
                            matched_by=f"bm25-{mode}",
                        )
                    )
                break
        return hits

    def _local_vector_cards(
        self,
        query: str,
        client: str | None,
        attendee: str | None,
        since: str | None,
        until: str | None,
        limit: int,
    ) -> list[SearchHit]:
        """Query local TF-IDF + char-ngram sparse vectors (or local Ollama dense vectors)."""
        meta = self.get_meta()
        backend = meta.get("embed_backend", "none")
        if backend == "none":
            return []

        where = ["1=1"]
        params: list[Any] = []
        if client:
            where.append("LOWER(m.client) = LOWER(?)")
            params.append(client)
        if attendee:
            where.append("LOWER(m.attendees_text) LIKE LOWER(?)")
            params.append(f"%{attendee}%")
        if since:
            where.append("m.date >= ?")
            params.append(since)
        if until:
            where.append("m.date <= ?")
            params.append(until)
        clause = " AND ".join(where)

        if backend == "tfidf":
            q_feats = extract_subword_features(query)
            if not q_feats:
                return []
            placeholders = ",".join("?" for _ in q_feats)
            idf_rows = self.conn.execute(
                f"SELECT term, idf FROM term_idf WHERE term IN ({placeholders})",
                list(q_feats.keys()),
            ).fetchall()
            q_vec: dict[str, float] = {}
            for r in idf_rows:
                term = r["term"]
                q_vec[term] = (1.0 + math.log(q_feats[term])) * float(r["idf"])
            if not q_vec:
                return []
            q_norm = math.sqrt(sum(v * v for v in q_vec.values())) or 1.0
            for k in q_vec:
                q_vec[k] /= q_norm

            # Inverted index lookup over doc_term_weights for sub-10ms local vector scoring
            t_placeholders = ",".join("?" for _ in q_vec)
            rows = self.conn.execute(
                f"""
                SELECT d.mid, d.term, d.weight, m.date, m.client, m.title, m.purpose
                FROM doc_term_weights d
                JOIN meetings m ON m.mid = d.mid
                WHERE d.term IN ({t_placeholders}) AND {clause}
                """,
                list(q_vec.keys()) + params,
            ).fetchall()
            scores: dict[str, float] = {}
            info: dict[str, sqlite3.Row] = {}
            for r in rows:
                mid = r["mid"]
                scores[mid] = scores.get(mid, 0.0) + float(r["weight"]) * q_vec[r["term"]]
                if mid not in info:
                    info[mid] = r
            ranked = sorted(scores.items(), key=lambda kv: kv[1], reverse=True)[:limit]
            return [
                SearchHit(
                    kind="card",
                    cid=mid,
                    mid=mid,
                    date=info[mid]["date"],
                    client=info[mid]["client"],
                    title=info[mid]["title"],
                    speaker="card",
                    ts="--:--",
                    score=sc,
                    snippet=_clean_snippet(info[mid]["purpose"] or info[mid]["title"]),
                    matched_by="vec-tfidf",
                )
                for mid, sc in ranked
                if sc > 0.02
            ]

        if backend == "ollama":
            from mcl.loopback import compute_ollama_embedding

            model = meta.get("embed_model", "nomic-embed-text")
            base_url = meta.get("embed_url", "http://127.0.0.1:11434")
            q_dense = compute_ollama_embedding(query, model=model, base_url=base_url)
            rows = self.conn.execute(
                f"""
                SELECT v.mid, v.vec_json, m.date, m.client, m.title, m.purpose
                FROM dense_vectors v
                JOIN meetings m ON m.mid = v.mid
                WHERE {clause}
                """,
                params,
            ).fetchall()
            scored = []
            for r in rows:
                d_vec = json.loads(r["vec_json"])
                dot = sum(a * b for a, b in zip(q_dense, d_vec))
                scored.append((dot, r))
            scored.sort(key=lambda x: x[0], reverse=True)
            return [
                SearchHit(
                    kind="card",
                    cid=r["mid"],
                    mid=r["mid"],
                    date=r["date"],
                    client=r["client"],
                    title=r["title"],
                    speaker="card",
                    ts="--:--",
                    score=sc,
                    snippet=_clean_snippet(r["purpose"] or r["title"]),
                    matched_by="vec-ollama",
                )
                for sc, r in scored[:limit]
            ]

        return []

    def search(
        self,
        query: str,
        client: str | None = None,
        speaker: str | None = None,
        attendee: str | None = None,
        since: str | None = None,
        until: str | None = None,
        kind: str = "all",
        hybrid: bool = False,
        sort: str = "relevance",
        limit: int = 10,
    ) -> dict[str, Any]:
        t0 = time.perf_counter()
        pool = max(limit * 3, 25)

        card_hits: list[SearchHit] = []
        chunk_hits: list[SearchHit] = []
        vec_hits: list[SearchHit] = []

        if kind in ("all", "card") and not speaker:
            card_hits = self._bm25_cards(query, client, attendee, since, until, pool, sort=sort)
        if kind in ("all", "chunk") or speaker:
            chunk_hits = self._bm25_chunks(query, client, speaker, attendee, since, until, pool, sort=sort)
        if hybrid and kind in ("all", "card") and not speaker:
            vec_hits = self._local_vector_cards(query, client, attendee, since, until, pool)

        # Reciprocal Rank Fusion (k=60) across active retrieval legs
        rrf_k = 60.0
        fused_scores: dict[str, float] = {}
        hit_map: dict[str, SearchHit] = {}
        hit_sources: dict[str, set[str]] = {}

        def _add_leg(hits: list[SearchHit], weight: float, tag: str) -> None:
            for rank, h in enumerate(hits, start=1):
                key = h.cid
                fused_scores[key] = fused_scores.get(key, 0.0) + weight / (rrf_k + rank)
                if key not in hit_map:
                    hit_map[key] = h
                hit_sources.setdefault(key, set()).add(tag)

        if hybrid and vec_hits:
            _add_leg(card_hits, 1.15, "bm25-card")
            _add_leg(vec_hits, 1.0, "vec")
            _add_leg(chunk_hits, 0.9, "bm25-chunk")
            mode_label = f"hybrid({self.get_meta().get('embed_backend', 'tfidf')}+bm25)"
        else:
            if kind == "card":
                _add_leg(card_hits, 1.0, "bm25-card")
            elif kind == "chunk" or speaker:
                _add_leg(chunk_hits, 1.0, "bm25-chunk")
            else:
                _add_leg(card_hits, 1.15, "bm25-card")
                _add_leg(chunk_hits, 0.95, "bm25-chunk")
            mode_label = "bm25"

        merged: list[SearchHit] = []
        for key, sc in fused_scores.items():
            h = hit_map[key]
            h.score = sc * 100.0
            h.matched_by = "+".join(sorted(hit_sources[key]))
            merged.append(h)

        if sort == "date":
            merged.sort(key=lambda h: (h.date, h.score), reverse=True)
        else:
            merged.sort(key=lambda h: (h.score, h.date), reverse=True)

        # Deduplicate excessive chunks from the same meeting unless chunk-only
        if kind == "all" and not speaker:
            per_mid: Counter[str] = Counter()
            deduped: list[SearchHit] = []
            for h in merged:
                cap = 2 if h.kind == "chunk" else 1
                key_cap = f"{h.mid}:{h.kind}"
                if per_mid[key_cap] < cap:
                    per_mid[key_cap] += 1
                    deduped.append(h)
            merged = deduped

        elapsed_ms = round((time.perf_counter() - t0) * 1000, 2)
        return {
            "query": query,
            "mode": mode_label,
            "total": len(merged),
            "elapsed_ms": elapsed_ms,
            "hits": [h.to_dict() for h in merged[:limit]],
        }

    def get_meeting(self, mid: str) -> dict[str, Any] | None:
        row = self.conn.execute("SELECT * FROM meetings WHERE mid = ?", (mid,)).fetchone()
        return dict(row) if row else None

    def resolve_citation(self, cite_ref: str, context: int = 1) -> dict[str, Any] | None:
        """Resolve <mid>#c<NNN> or <mid>@MM:SS / <mid>@HH:MM:SS with ±context turns."""
        cite_ref = cite_ref.strip()
        target_row = None
        if "#c" in cite_ref:
            mid, cpart = cite_ref.split("#c", 1)
            try:
                seq = int(cpart)
            except ValueError:
                return None
            target_row = self.conn.execute(
                "SELECT * FROM chunks WHERE mid = ? AND seq = ?", (mid, seq)
            ).fetchone()
        elif "@" in cite_ref:
            mid, ts_part = cite_ref.split("@", 1)
            sec = parse_hms(ts_part)
            target_row = self.conn.execute(
                "SELECT * FROM chunks WHERE mid = ? ORDER BY ABS(sec - ?) ASC LIMIT 1",
                (mid, sec),
            ).fetchone()
        else:
            return None

        if not target_row:
            return None

        mid = target_row["mid"]
        seq = int(target_row["seq"])
        meeting = self.get_meeting(mid)
        ctx_rows = self.conn.execute(
            "SELECT cid, mid, seq, speaker, external, ts, ts_end, sec, turns_json, text "
            "FROM chunks WHERE mid = ? AND seq BETWEEN ? AND ? ORDER BY seq ASC",
            (mid, max(1, seq - context), seq + context),
        ).fetchall()
        return {
            "citation": target_row["cid"],
            "mid": mid,
            "date": meeting["date"] if meeting else "",
            "client": meeting["client"] if meeting else "",
            "title": meeting["title"] if meeting else "",
            "target_seq": seq,
            "turns": [
                {
                    "cid": r["cid"],
                    "seq": r["seq"],
                    "is_target": r["seq"] == seq,
                    "speaker": r["speaker"],
                    "external": bool(r["external"]),
                    "ts": format_ts_short(r["sec"]),
                    "ts_hms": r["ts"],
                    "ts_end": r["ts_end"],
                    "turns": json.loads(r["turns_json"]),
                    "text": r["text"],
                }
                for r in ctx_rows
            ],
        }
