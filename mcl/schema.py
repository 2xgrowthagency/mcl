"""Zero-dependency contract validator for MCL v1 (`specs/mcl-v1.schema.json`).

Validates all five MCL output artifacts:
  1. INDEX.md
  2. cards/YYYY/<date>-<id>.md
  3. chunks/YYYY/<date>-<id>.jsonl
  4. index.sqlite
  5. manifest.json
plus cross-artifact consistency and deterministic build_hash integrity.
"""

from __future__ import annotations

import hashlib
import json
import re
import sqlite3
from pathlib import Path
from typing import Any

REPO_ROOT = Path(__file__).resolve().parent.parent
DEFAULT_SPEC_FILE = REPO_ROOT / "specs" / "mcl-v1.schema.json"


def load_spec(spec_path: Path | None = None) -> dict[str, Any]:
    path = spec_path or DEFAULT_SPEC_FILE
    return json.loads(path.read_text(encoding="utf-8"))


def _is_int(val: Any) -> bool:
    return isinstance(val, int) and not isinstance(val, bool)


def _is_num(val: Any) -> bool:
    return isinstance(val, (int, float)) and not isinstance(val, bool)


def _validate_manifest(manifest: Any, spec: dict[str, Any], errors: list[str]) -> None:
    m_spec = spec["$defs"]["manifest"]
    if not isinstance(manifest, dict):
        errors.append("manifest.json: top-level value must be a JSON object")
        return

    req_keys = set(m_spec["required"])
    actual_keys = set(manifest.keys())
    missing = sorted(req_keys - actual_keys)
    extra = sorted(actual_keys - req_keys)
    if missing:
        errors.append(f"manifest.json: missing required keys: {missing}")
    if extra:
        errors.append(f"manifest.json: unexpected keys (additionalProperties=false): {extra}")

    props = m_spec["properties"]
    if manifest.get("schema_version") != props["schema_version"]["const"]:
        errors.append(
            f"manifest.json: schema_version must be {props['schema_version']['const']!r}, "
            f"got {manifest.get('schema_version')!r}"
        )
    if manifest.get("spec") != props["spec"]["const"]:
        errors.append(
            f"manifest.json: spec must be {props['spec']['const']!r}, got {manifest.get('spec')!r}"
        )

    bh = manifest.get("build_hash")
    if not isinstance(bh, str) or not re.fullmatch(props["build_hash"]["pattern"], bh):
        errors.append(f"manifest.json: invalid build_hash {bh!r}")

    for int_field, min_val in (
        ("meetings", 0),
        ("raw_turns", 0),
        ("chunks", 0),
        ("index_bytes", 1),
        ("index_lines", 1),
        ("sqlite_bytes", 1),
    ):
        v = manifest.get(int_field)
        if not _is_int(v) or v < min_val:
            errors.append(f"manifest.json: {int_field} must be integer >= {min_val}, got {v!r}")

    ccr = manifest.get("chunk_compression_ratio")
    if not _is_num(ccr) or ccr < 0:
        errors.append(f"manifest.json: chunk_compression_ratio must be number >= 0, got {ccr!r}")

    ds = manifest.get("date_span")
    if not isinstance(ds, dict) or set(ds.keys()) != {"first", "last"}:
        errors.append(f"manifest.json: date_span must have exact keys ['first', 'last'], got {ds!r}")
    else:
        for k in ("first", "last"):
            dv = ds[k]
            if dv is not None and (not isinstance(dv, str) or not re.fullmatch(r"\d{4}-\d{2}-\d{2}", dv)):
                errors.append(f"manifest.json: date_span.{k} must be YYYY-MM-DD or null, got {dv!r}")

    for list_field in ("clients", "internal_domains"):
        lv = manifest.get(list_field)
        if not isinstance(lv, list) or not all(isinstance(x, str) and x for x in lv):
            errors.append(f"manifest.json: {list_field} must be array of non-empty strings")
        elif lv != sorted(set(lv)):
            errors.append(f"manifest.json: {list_field} must be sorted and deduplicated")

    eb = manifest.get("embed_backend")
    if eb not in props["embed_backend"]["enum"]:
        errors.append(f"manifest.json: invalid embed_backend {eb!r}")

    arts = manifest.get("artifacts")
    expected_arts = spec["artifacts"]
    if arts != expected_arts:
        errors.append(f"manifest.json: artifacts must equal {expected_arts!r}, got {arts!r}")


def _parse_card_frontmatter(text: str) -> tuple[dict[str, Any] | None, list[str], str | None]:
    lines = text.splitlines()
    if not lines or lines[0].strip() != "---":
        return None, [], "missing opening YAML frontmatter delimiter '---'"
    end_idx = None
    for i in range(1, len(lines)):
        if lines[i].strip() == "---":
            end_idx = i
            break
    if end_idx is None:
        return None, [], "missing closing YAML frontmatter delimiter '---'"

    fm: dict[str, Any] = {}
    i = 1
    while i < end_idx:
        line = lines[i]
        if not line.strip():
            i += 1
            continue
        if ":" not in line:
            return None, [], f"invalid frontmatter line {i + 1}: {line!r}"
        key, raw_val = line.split(":", 1)
        key = key.strip()
        val_s = raw_val.strip()
        if val_s == "":
            # YAML block sequence
            items: list[str] = []
            i += 1
            while i < end_idx and lines[i].startswith("  - "):
                item_raw = lines[i][4:].strip()
                items.append(json.loads(item_raw) if item_raw.startswith('"') else item_raw)
                i += 1
            fm[key] = items
            continue
        if val_s == "true":
            fm[key] = True
        elif val_s == "false":
            fm[key] = False
        elif val_s == "[]":
            fm[key] = []
        elif val_s.startswith("[") and val_s.endswith("]"):
            try:
                fm[key] = json.loads(val_s)
            except json.JSONDecodeError as exc:
                return None, [], f"invalid frontmatter array for {key}: {exc}"
        elif val_s.startswith('"') and val_s.endswith('"'):
            try:
                fm[key] = json.loads(val_s)
            except json.JSONDecodeError as exc:
                return None, [], f"invalid frontmatter string for {key}: {exc}"
        else:
            try:
                fm[key] = int(val_s)
            except ValueError:
                fm[key] = val_s
        i += 1

    return fm, lines[end_idx + 1 :], None


def _validate_card(
    card_path: Path,
    out_dir: Path,
    spec: dict[str, Any],
    errors: list[str],
) -> tuple[dict[str, Any] | None, str]:
    c_spec = spec["$defs"]["card"]
    rel = card_path.relative_to(out_dir).as_posix()
    text = card_path.read_text(encoding="utf-8")

    if not re.fullmatch(c_spec["filename_pattern"], card_path.name):
        errors.append(f"{rel}: filename does not match {c_spec['filename_pattern']}")

    fm, body_lines, err = _parse_card_frontmatter(text)
    if err or fm is None:
        errors.append(f"{rel}: {err}")
        return None, text

    req_keys = set(c_spec["required_frontmatter_keys"])
    allowed_keys = req_keys | set(c_spec["optional_frontmatter_keys"])
    missing = sorted(req_keys - set(fm.keys()))
    extra = sorted(set(fm.keys()) - allowed_keys)
    if missing:
        errors.append(f"{rel}: missing frontmatter keys: {missing}")
    if extra:
        errors.append(f"{rel}: unexpected frontmatter keys: {extra}")

    if not isinstance(fm.get("id"), str) or not fm["id"]:
        errors.append(f"{rel}: frontmatter id must be non-empty string")
    if not isinstance(fm.get("date"), str) or not re.fullmatch(r"\d{4}-\d{2}-\d{2}", fm["date"]):
        errors.append(f"{rel}: frontmatter date must be YYYY-MM-DD")
    if not isinstance(fm.get("start"), str) or not re.fullmatch(r"\d{2}:\d{2}Z", fm["start"]):
        errors.append(f"{rel}: frontmatter start must be HH:MMZ")
    if not _is_int(fm.get("duration_min")) or fm["duration_min"] < 0:
        errors.append(f"{rel}: frontmatter duration_min must be int >= 0")
    if not isinstance(fm.get("title"), str) or not fm["title"]:
        errors.append(f"{rel}: frontmatter title must be non-empty string")
    if not isinstance(fm.get("client"), str) or not fm["client"]:
        errors.append(f"{rel}: frontmatter client must be non-empty string")
    if not isinstance(fm.get("external"), bool):
        errors.append(f"{rel}: frontmatter external must be boolean")
    if not isinstance(fm.get("attendees"), list) or not all(isinstance(a, str) for a in fm["attendees"]):
        errors.append(f"{rel}: frontmatter attendees must be list of strings")
    if not isinstance(fm.get("speakers"), list) or not all(isinstance(s, str) for s in fm["speakers"]):
        errors.append(f"{rel}: frontmatter speakers must be list of strings")
    if not isinstance(fm.get("source"), str) or not fm["source"]:
        errors.append(f"{rel}: frontmatter source must be non-empty string")
    if not isinstance(fm.get("chunks"), str) or not fm["chunks"].endswith(".jsonl"):
        errors.append(f"{rel}: frontmatter chunks must be .jsonl path")
    if not _is_int(fm.get("chunk_count")) or fm["chunk_count"] < 0:
        errors.append(f"{rel}: frontmatter chunk_count must be int >= 0")

    # Verify H1 and canonical H2 section order
    h1_lines = [ln for ln in body_lines if ln.startswith("# ")]
    if not h1_lines or not h1_lines[0].startswith(f"# {fm.get('date', '')} | "):
        errors.append(f"{rel}: missing canonical H1 '# <date> | <title>'")

    h2_lines = [ln.strip() for ln in body_lines if ln.startswith("## ")]
    req_sections = c_spec["required_sections"]
    opt_sections = c_spec["optional_sections"]
    if h2_lines[: len(req_sections)] != req_sections:
        errors.append(
            f"{rel}: required sections must appear in exact order {req_sections}, got {h2_lines}"
        )
    trailing = h2_lines[len(req_sections) :]
    if trailing and trailing != opt_sections:
        errors.append(f"{rel}: unexpected trailing sections {trailing}")

    return fm, text


def _validate_chunk_file(
    chunk_path: Path,
    out_dir: Path,
    expected_mid: str,
    expected_count: int,
    spec: dict[str, Any],
    errors: list[str],
) -> tuple[int, str]:
    ch_spec = spec["$defs"]["chunk"]
    req_keys = set(ch_spec["required"])
    rel = chunk_path.relative_to(out_dir).as_posix()
    raw_text = chunk_path.read_text(encoding="utf-8")
    lines = raw_text.splitlines()

    if len(lines) != expected_count:
        errors.append(f"{rel}: expected {expected_count} chunk lines from card, found {len(lines)}")

    for idx, line in enumerate(lines, start=1):
        try:
            obj = json.loads(line)
        except json.JSONDecodeError as exc:
            errors.append(f"{rel}:{idx}: invalid JSON: {exc}")
            continue
        if not isinstance(obj, dict):
            errors.append(f"{rel}:{idx}: chunk line must be a JSON object")
            continue
        keys = set(obj.keys())
        if keys != req_keys:
            missing = sorted(req_keys - keys)
            extra = sorted(keys - req_keys)
            errors.append(f"{rel}:{idx}: key mismatch (missing={missing}, extra={extra})")
            continue

        if obj["mid"] != expected_mid:
            errors.append(f"{rel}:{idx}: mid {obj['mid']!r} != expected {expected_mid!r}")
        if not _is_int(obj["seq"]) or obj["seq"] != idx:
            errors.append(f"{rel}:{idx}: seq {obj['seq']!r} != 1-indexed line number {idx}")
        expected_cid = f"{expected_mid}#c{idx:03d}"
        if obj["cid"] != expected_cid:
            errors.append(f"{rel}:{idx}: cid {obj['cid']!r} != {expected_cid!r}")
        if not isinstance(obj["speaker"], str) or not obj["speaker"]:
            errors.append(f"{rel}:{idx}: speaker must be non-empty string")
        if not isinstance(obj["external"], bool):
            errors.append(f"{rel}:{idx}: external must be boolean")
        for ts_field in ("ts", "ts_end"):
            if not isinstance(obj[ts_field], str) or not re.fullmatch(r"\d{2}:\d{2}:\d{2}", obj[ts_field]):
                errors.append(f"{rel}:{idx}: {ts_field} must match HH:MM:SS, got {obj[ts_field]!r}")
        if not _is_int(obj["sec"]) or obj["sec"] < 0:
            errors.append(f"{rel}:{idx}: sec must be int >= 0")
        if not _is_int(obj["sec_end"]) or obj["sec_end"] < obj["sec"]:
            errors.append(f"{rel}:{idx}: sec_end must be int >= sec")
        turns = obj["turns"]
        if (
            not isinstance(turns, list)
            or len(turns) != 2
            or not _is_int(turns[0])
            or not _is_int(turns[1])
            or turns[0] < 0
            or turns[1] < turns[0]
        ):
            errors.append(f"{rel}:{idx}: turns must be [start, end] with 0 <= start <= end, got {turns!r}")
        if not isinstance(obj["text"], str) or not obj["text"]:
            errors.append(f"{rel}:{idx}: text must be non-empty string")

    return len(lines), raw_text


def _validate_index_md(
    index_path: Path,
    manifest: dict[str, Any],
    spec: dict[str, Any],
    errors: list[str],
) -> tuple[list[tuple[str, str]], str]:
    idx_spec = spec["$defs"]["index_md"]
    text = index_path.read_text(encoding="utf-8")
    lines = text.splitlines()

    if len(lines) < 9:
        errors.append(f"INDEX.md: too short ({len(lines)} lines)")
        return [], text

    if lines[0] != idx_spec["header_line"]:
        errors.append(f"INDEX.md: line 1 must be {idx_spec['header_line']!r}, got {lines[0]!r}")

    m_sum = re.fullmatch(idx_spec["summary_pattern"], lines[1])
    if not m_sum:
        errors.append(f"INDEX.md: line 2 does not match summary pattern: {lines[1]!r}")
    else:
        idx_meetings = int(m_sum.group(1))
        idx_span = m_sum.group(2)
        idx_clients = int(m_sum.group(3))
        idx_chunks = int(m_sum.group(4))
        if idx_meetings != manifest.get("meetings"):
            errors.append(f"INDEX.md: meetings count {idx_meetings} != manifest {manifest.get('meetings')}")
        if idx_clients != len(manifest.get("clients", [])):
            errors.append(
                f"INDEX.md: clients count {idx_clients} != manifest {len(manifest.get('clients', []))}"
            )
        if idx_chunks != manifest.get("chunks"):
            errors.append(f"INDEX.md: chunks count {idx_chunks} != manifest {manifest.get('chunks')}")
        ds = manifest.get("date_span") or {}
        expected_span = f"{ds['first']}..{ds['last']}" if ds.get("first") and ds.get("last") else "empty"
        if idx_span != expected_span:
            errors.append(f"INDEX.md: span {idx_span!r} != manifest {expected_span!r}")

    if lines[2] != idx_spec["layout_line"]:
        errors.append(f"INDEX.md: line 3 must be {idx_spec['layout_line']!r}, got {lines[2]!r}")
    if lines[3] != idx_spec["cli_line"]:
        errors.append(f"INDEX.md: line 4 must be {idx_spec['cli_line']!r}, got {lines[3]!r}")

    if "## Clients" not in lines:
        errors.append("INDEX.md: missing '## Clients' section")

    table_idx = None
    declared_rows = None
    for i, ln in enumerate(lines):
        m_th = re.fullmatch(idx_spec["table_heading_pattern"], ln)
        if m_th:
            table_idx = i
            declared_rows = int(m_th.group(1))
            break
    if table_idx is None:
        errors.append("INDEX.md: missing '## Meetings[N]{id|date|client|ext|min|title}' table heading")
        return [], text

    row_lines = [ln for ln in lines[table_idx + 1 :] if ln.strip()]
    if declared_rows != len(row_lines):
        errors.append(f"INDEX.md: declared {declared_rows} rows, found {len(row_lines)}")
    if declared_rows != manifest.get("meetings"):
        errors.append(f"INDEX.md: table row count {declared_rows} != manifest {manifest.get('meetings')}")

    parsed_rows: list[tuple[str, str]] = []
    row_re = re.compile(idx_spec["row_pattern"])
    for r_i, ln in enumerate(row_lines, start=1):
        rm = row_re.fullmatch(ln)
        if not rm:
            errors.append(f"INDEX.md: row {r_i} invalid format: {ln!r}")
            continue
        mid, date_str = rm.group(1), rm.group(2)
        parsed_rows.append((date_str, mid))

    if parsed_rows != sorted(parsed_rows):
        errors.append("INDEX.md: meeting rows must be sorted ascending by (date, id)")

    return parsed_rows, text


def _validate_sqlite(
    db_path: Path,
    manifest: dict[str, Any],
    spec: dict[str, Any],
    errors: list[str],
) -> None:
    sq_spec = spec["$defs"]["sqlite"]
    if not db_path.exists():
        errors.append(f"index.sqlite: file missing at {db_path}")
        return

    conn = sqlite3.connect(str(db_path))
    try:
        jmode = conn.execute("PRAGMA journal_mode").fetchone()[0]
        if str(jmode).lower() != sq_spec["journal_mode"]:
            errors.append(f"index.sqlite: journal_mode must be {sq_spec['journal_mode']!r}, got {jmode!r}")

        existing_tables = {
            r[0]
            for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table'").fetchall()
        }
        for tname, expected_cols in sq_spec["tables"].items():
            if tname not in existing_tables:
                errors.append(f"index.sqlite: missing required table {tname!r}")
                continue
            cols = [r[1] for r in conn.execute(f"PRAGMA table_info({tname})").fetchall()]
            if cols != expected_cols:
                errors.append(f"index.sqlite: table {tname!r} columns mismatch: expected {expected_cols}, got {cols}")

        existing_indexes = {
            r[0]
            for r in conn.execute("SELECT name FROM sqlite_master WHERE type='index'").fetchall()
        }
        for idx_name in sq_spec["indexes"]:
            if idx_name not in existing_indexes:
                errors.append(f"index.sqlite: missing required index {idx_name!r}")

        if "meta" in existing_tables:
            meta = dict(conn.execute("SELECT key, value FROM meta").fetchall())
            for mk in sq_spec["required_meta_keys"]:
                if mk not in meta:
                    errors.append(f"index.sqlite: missing meta key {mk!r}")
            if meta.get("schema_version") != manifest.get("schema_version"):
                errors.append(
                    f"index.sqlite: meta.schema_version {meta.get('schema_version')!r} "
                    f"!= manifest {manifest.get('schema_version')!r}"
                )
            if meta.get("build_hash") != manifest.get("build_hash"):
                errors.append(
                    f"index.sqlite: meta.build_hash {meta.get('build_hash')!r} "
                    f"!= manifest {manifest.get('build_hash')!r}"
                )
            if meta.get("meetings") != str(manifest.get("meetings")):
                errors.append(
                    f"index.sqlite: meta.meetings {meta.get('meetings')!r} != {manifest.get('meetings')!r}"
                )
            if meta.get("chunks") != str(manifest.get("chunks")):
                errors.append(
                    f"index.sqlite: meta.chunks {meta.get('chunks')!r} != {manifest.get('chunks')!r}"
                )

        if "meetings" in existing_tables:
            m_cnt = conn.execute("SELECT COUNT(*) FROM meetings").fetchone()[0]
            if m_cnt != manifest.get("meetings"):
                errors.append(f"index.sqlite: meetings row count {m_cnt} != manifest {manifest.get('meetings')}")
        if "chunks" in existing_tables:
            c_cnt = conn.execute("SELECT COUNT(*) FROM chunks").fetchone()[0]
            if c_cnt != manifest.get("chunks"):
                errors.append(f"index.sqlite: chunks row count {c_cnt} != manifest {manifest.get('chunks')}")
        if "cards_fts" in existing_tables:
            cf_cnt = conn.execute("SELECT COUNT(*) FROM cards_fts").fetchone()[0]
            if cf_cnt != manifest.get("meetings"):
                errors.append(f"index.sqlite: cards_fts row count {cf_cnt} != manifest {manifest.get('meetings')}")
        if "chunks_fts" in existing_tables:
            chf_cnt = conn.execute("SELECT COUNT(*) FROM chunks_fts").fetchone()[0]
            if chf_cnt != manifest.get("chunks"):
                errors.append(f"index.sqlite: chunks_fts row count {chf_cnt} != manifest {manifest.get('chunks')}")
    finally:
        conn.close()


def validate_output_contract(
    out_dir: Path,
    *,
    require_sqlite: bool = True,
    spec_path: Path | None = None,
) -> dict[str, Any]:
    """Validate a built MCL agent/ directory against the versioned mcl-v1 contract."""
    out_dir = out_dir.resolve()
    spec = load_spec(spec_path)
    errors: list[str] = []

    manifest_path = out_dir / "manifest.json"
    index_path = out_dir / "INDEX.md"
    cards_dir = out_dir / "cards"
    chunks_dir = out_dir / "chunks"
    db_path = out_dir / "index.sqlite"

    if not manifest_path.exists():
        errors.append("manifest.json: missing")
        return {"valid": False, "schema_version": spec["schema_version"], "errors": errors}

    try:
        manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    except json.JSONDecodeError as exc:
        errors.append(f"manifest.json: invalid JSON: {exc}")
        return {"valid": False, "schema_version": spec["schema_version"], "errors": errors}

    _validate_manifest(manifest, spec, errors)

    if not index_path.exists():
        errors.append("INDEX.md: missing")
        index_md = ""
        index_rows: list[tuple[str, str]] = []
    else:
        index_rows, index_md = _validate_index_md(index_path, manifest, spec, errors)
        actual_idx_bytes = index_path.stat().st_size
        actual_idx_lines = len(index_md.splitlines())
        if actual_idx_bytes != manifest.get("index_bytes"):
            errors.append(f"manifest.json: index_bytes {manifest.get('index_bytes')} != disk {actual_idx_bytes}")
        if actual_idx_lines != manifest.get("index_lines"):
            errors.append(f"manifest.json: index_lines {manifest.get('index_lines')} != disk {actual_idx_lines}")

    card_files = sorted(cards_dir.rglob("*.md")) if cards_dir.exists() else []
    chunk_files = sorted(chunks_dir.rglob("*.jsonl")) if chunks_dir.exists() else []

    if len(card_files) != manifest.get("meetings"):
        errors.append(f"cards/: found {len(card_files)} card files, manifest declares {manifest.get('meetings')}")
    if len(chunk_files) != manifest.get("meetings"):
        errors.append(f"chunks/: found {len(chunk_files)} chunk files, manifest declares {manifest.get('meetings')}")

    total_chunks_verified = 0
    card_records: list[tuple[str, str, str, str, str, str]] = []

    for cpath in card_files:
        fm, card_text = _validate_card(cpath, out_dir, spec, errors)
        if not fm:
            continue
        mid = str(fm.get("id", ""))
        date_str = str(fm.get("date", ""))
        year_dir = cpath.parent.name
        expected_chunk_path = out_dir / "chunks" / year_dir / f"{date_str}-{mid}.jsonl"
        if not expected_chunk_path.exists():
            errors.append(f"chunks/: missing chunk file {expected_chunk_path.relative_to(out_dir).as_posix()} for card {mid}")
            chunk_text = ""
        else:
            cnt, chunk_text = _validate_chunk_file(
                expected_chunk_path,
                out_dir,
                expected_mid=mid,
                expected_count=int(fm.get("chunk_count", 0)),
                spec=spec,
                errors=errors,
            )
            total_chunks_verified += cnt

        card_rel = f"agent/cards/{year_dir}/{date_str}-{mid}.md"
        chunks_rel = f"agent/chunks/{year_dir}/{date_str}-{mid}.jsonl"
        card_records.append((date_str, mid, card_rel, card_text, chunks_rel, chunk_text))

    if total_chunks_verified != manifest.get("chunks"):
        errors.append(
            f"chunks/: total verified chunk lines {total_chunks_verified} != manifest {manifest.get('chunks')}"
        )

    card_keys = sorted((r[0], r[1]) for r in card_records)
    if index_rows and card_keys != index_rows:
        errors.append("INDEX.md: meeting (date, id) entries do not match cards/ on disk")

    # Verify deterministic build_hash integrity
    if index_md and card_records:
        card_records.sort(key=lambda r: (r[0], r[1]))
        digest = hashlib.sha256()
        digest.update(b"INDEX.md\n")
        digest.update(index_md.encode("utf-8"))
        for _, _, card_rel, card_text, chunks_rel, chunk_text in card_records:
            digest.update(f"\nCARD:{card_rel}\n".encode("utf-8"))
            digest.update(card_text.encode("utf-8"))
            digest.update(f"\nCHUNKS:{chunks_rel}\n".encode("utf-8"))
            digest.update(chunk_text.encode("utf-8"))
        recomputed = digest.hexdigest()[:16]
        if recomputed != manifest.get("build_hash"):
            errors.append(
                f"manifest.json: build_hash {manifest.get('build_hash')!r} != recomputed {recomputed!r}"
            )

    if require_sqlite or db_path.exists():
        _validate_sqlite(db_path, manifest, spec, errors)
        if db_path.exists():
            actual_db_bytes = db_path.stat().st_size
            if actual_db_bytes != manifest.get("sqlite_bytes"):
                errors.append(
                    f"manifest.json: sqlite_bytes {manifest.get('sqlite_bytes')} != disk {actual_db_bytes}"
                )

    return {
        "valid": len(errors) == 0,
        "schema_version": manifest.get("schema_version") or spec["schema_version"],
        "build_hash": manifest.get("build_hash"),
        "meetings_checked": len(card_files),
        "chunks_checked": total_chunks_verified,
        "sqlite_checked": require_sqlite or db_path.exists(),
        "error_count": len(errors),
        "errors": errors,
    }
