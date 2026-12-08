"""Local-only search engine: SQLite FTS5 BM25 + optional local vector hybrid (RRF).

Strictly local: no hosted embedding or search APIs. Optional neural backends
(Ollama, FastEmbed) enforce loopback-only checks.
"""

from __future__ import annotations

import ipaddress
import json
import math
import re
import socket
import sqlite3
import time
import urllib.parse
import urllib.request
from collections import Counter
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from mcf.parser import format_ts_short, parse_hms

STOPWORDS = frozenset({
    "a", "an", "and", "are", "as", "at", "be", "been", "being", "by", "did",
    "do", "does", "for", "from", "had", "has", "have", "he", "her", "him",
    "his", "how", "i", "in", "is", "it", "its", "last", "me", "my", "of",
    "on", "or", "our", "out", "she", "so", "that", "the", "their", "them",
    "they", "this", "to", "us", "was", "we", "were", "what", "when", "where",
    "which", "who", "why", "will", "with", "you", "your", "about", "into",
})

WORD_RE = re.compile(r"[a-z0-9][a-z0-9_-]{1,}", re.IGNORECASE)
ALLOWED_LOCAL_HOSTS = frozenset({"127.0.0.1", "localhost", "::1"})
ALLOWED_LOCAL_SCHEMES = frozenset({"http", "https"})


class LocalOnlyViolationError(ValueError):
    """Raised if a remote (non-loopback) endpoint is supplied for local embeddings."""


def _is_loopback_ip(addr: str) -> bool:
    try:
        # Strip optional IPv6 scope zone (e.g. "fe80::1%en0") before parsing
        return ipaddress.ip_address(addr.split("%", 1)[0]).is_loopback
    except ValueError:
        return False


def assert_loopback_url(url: str) -> None:
    """Validate that `url` is strictly an http/https loopback endpoint.

    Allows only:
      - explicit loopback IP literals (`127.0.0.0/8`, `::1`), or
      - `localhost`, verified via DNS/hosts resolution to resolve strictly to loopback IPs.

    Refuses non-http/https schemes, non-loopback IP literals, all DNS names other than
    `localhost`, and any `localhost` entry that resolves off-loopback.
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
        port = parsed.port or (443 if scheme == "https" else 80)
    except ValueError as exc:
        raise LocalOnlyViolationError(f"Refusing invalid embedding endpoint '{url}': {exc}") from exc

    # 1. Explicit IP literal: allow iff strictly loopback (rejects 0.0.0.0, LAN, public, mapped IPs)
    try:
        ip = ipaddress.ip_address(host)
    except ValueError:
        ip = None

    if ip is not None:
        if not ip.is_loopback:
            raise LocalOnlyViolationError(
                f"Refusing non-loopback IP address '{host}' in embedding endpoint '{url}'."
            )
        return

    # 2. DNS name: refuse any hostname other than `localhost`, and verify `localhost` resolves strictly on-loopback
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


class _LoopbackOnlyRedirectHandler(urllib.request.HTTPRedirectHandler):
    """Validate every redirect hop against loopback-only constraints before following."""

    max_redirections = 5

    def _validate_target(self, req: urllib.request.Request, fp: Any, raw_location: str) -> str:
        target = urllib.parse.urljoin(req.full_url, raw_location.strip())
        try:
            assert_loopback_url(target)
        except LocalOnlyViolationError:
            if fp is not None:
                try:
                    fp.close()
                except Exception:
                    pass
            raise
        return target

    def http_error_302(self, req: urllib.request.Request, fp: Any, code: int, msg: str, headers: Any) -> Any:
        raw_loc = headers.get("location") or headers.get("uri")
        if raw_loc:
            self._validate_target(req, fp, raw_loc)
        return super().http_error_302(req, fp, code, msg, headers)

    http_error_301 = http_error_303 = http_error_307 = http_error_308 = http_error_302

    def redirect_request(
        self,
        req: urllib.request.Request,
        fp: Any,
        code: int,
        msg: str,
        headers: Any,
        newurl: str,
    ) -> urllib.request.Request | None:
        target = self._validate_target(req, fp, newurl)
        if code in (307, 308) and req.get_method() == "POST":
            preserved_headers = {
                k: v for k, v in req.headers.items() if k.lower() not in ("host", "content-length")
            }
            return urllib.request.Request(
                target,
                data=req.data,
                headers=preserved_headers,
                method="POST",
                origin_req_host=req.origin_req_host,
                unverifiable=True,
            )
        return super().redirect_request(req, fp, code, msg, headers, target)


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


def compute_ollama_embedding(text: str, model: str = "nomic-embed-text", base_url: str = "http://127.0.0.1:11434") -> list[float]:
    assert_loopback_url(base_url)
    endpoint = base_url.rstrip("/") + "/api/embeddings"
    assert_loopback_url(endpoint)
    payload = json.dumps({"model": model, "prompt": text[:4000]}).encode("utf-8")
    req = urllib.request.Request(endpoint, data=payload, headers={"Content-Type": "application/json"})
    # Disable proxies and validate every redirect hop strictly against loopback constraints
    opener = urllib.request.build_opener(
        urllib.request.ProxyHandler({}),
        _LoopbackOnlyRedirectHandler(),
    )
    with opener.open(req, timeout=15) as resp:
        data = json.loads(resp.read().decode("utf-8"))
    vec = data.get("embedding") or []
    norm = math.sqrt(sum(v * v for v in vec)) or 1.0
    return [v / norm for v in vec]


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
    def __init__(self, db_path: Path):
        self.db_path = db_path
        if not db_path.exists():
            raise FileNotFoundError(
                f"Index not found at {db_path}. Run `qml build` first."
            )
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
        order_clause = "m.date DESC, rank_score ASC" if sort == "date" else "rank_score ASC"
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
            clause = " AND ".join(where)
            # Column weights: mid(0), title(5), client(4), attendees(2), purpose(3), decisions(6),
            # actions(5), commitments(6), takeaways(4), topics(2), quotes(3)
            sql = f"""
                SELECT m.mid, m.date, m.client, m.title,
                       bm25(cards_fts, 0.0, 5.0, 4.0, 2.0, 3.0, 6.0, 5.0, 6.0, 4.0, 2.0, 3.0) AS rank_score,
                       snippet(cards_fts, -1, '', '', '...', 24) AS snip
                FROM cards_fts
                JOIN meetings m ON m.mid = cards_fts.mid
                WHERE {clause}
                ORDER BY {order_clause}
                LIMIT ?
            """
            try:
                rows = self.conn.execute(sql, params + [limit]).fetchall()
            except sqlite3.OperationalError:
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
        order_clause = "m.date DESC, rank_score ASC" if sort == "date" else "rank_score ASC"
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
            clause = " AND ".join(where)
            sql = f"""
                SELECT c.cid, c.mid, c.speaker, c.sec, m.date, m.client, m.title,
                       bm25(chunks_fts, 2.0, 5.0) AS rank_score,
                       snippet(chunks_fts, 1, '', '', '...', 24) AS snip
                FROM chunks_fts
                JOIN chunks c ON c.id = chunks_fts.rowid
                JOIN meetings m ON m.mid = c.mid
                WHERE {clause}
                ORDER BY {order_clause}
                LIMIT ?
            """
            try:
                rows = self.conn.execute(sql, params + [limit]).fetchall()
            except sqlite3.OperationalError:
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
