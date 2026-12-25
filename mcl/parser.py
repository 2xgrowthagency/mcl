"""Deterministic parser for raw Fathom-format meeting exports.

Extracts compact cards (purpose, decisions, actions, commitments, takeaways,
topics, grounded verbatim quotes) and merged speaker-turn chunks with stable
citation IDs (<meeting_id>#c<NNN>).
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Any

FREEMAIL_DOMAINS = frozenset({
    "gmail.com",
    "googlemail.com",
    "yahoo.com",
    "hotmail.com",
    "outlook.com",
    "live.com",
    "icloud.com",
    "me.com",
    "mac.com",
    "protonmail.com",
    "proton.me",
    "hey.com",
    "aol.com",
    "msn.com",
    "fastmail.com",
})

LINK_RE = re.compile(r"\[([^\]]+)\]\((https?://[^)\s]+)\)")
TS_PARAM_RE = re.compile(r"[?&]timestamp=(\d+(?:\.\d+)?)")
BOLD_OWNER_RE = re.compile(r"^\*\*([^*:]+?):?\*\*:?\s*(.*)$")

DECISION_RE = re.compile(
    r"\b("
    r"decid(?:ed|e|ing)|decision|agreed|agree(?:s|ment)?|approv(?:ed|al)|"
    r"confirm(?:ed|ing)?|finaliz(?:ed|ing)|select(?:ed|ing)|chos(?:e|en)|"
    r"locked\s+in|settled\s+on|aligned\s+on|greenlit|signed\s+off|"
    r"going\s+with|opted\s+(?:for|to)|resolved\s+to|concluded\s+to|"
    r"will\s+(?:switch|migrate|move|pause|launch|adopt|keep|drop|replace|use|proceed|prioritize|focus|shift|roll\s+out)"
    r")\b",
    re.IGNORECASE,
)

COMMITMENT_RE = re.compile(
    r"\b("
    r"commit(?:ted|s|ment)?|promis(?:ed|e)|agreed\s+to|pledg(?:ed|e)|"
    r"will\s+(?:send|share|provide|deliver|review|prepare|submit|create|finalize|schedule|follow\s+up|update|supply|sign|approve|test|confirm)|"
    r"by\s+(?:monday|tuesday|wednesday|thursday|friday|saturday|sunday|eod|eow|end\s+of|next\s+week|tomorrow|"
    r"jan(?:uary)?|feb(?:ruary)?|mar(?:ch)?|apr(?:il)?|may|jun(?:e)?|jul(?:y)?|aug(?:ust)?|sep(?:t|tember)?|oct(?:ober)?|nov(?:ember)?|dec(?:ember)?)"
    r")\b",
    re.IGNORECASE,
)


@dataclass
class Chunk:
    cid: str
    mid: str
    seq: int
    speaker: str
    external: bool
    ts: str
    ts_end: str
    sec: int
    sec_end: int
    turns: list[int]
    text: str

    def to_dict(self) -> dict[str, Any]:
        return {
            "cid": self.cid,
            "mid": self.mid,
            "seq": self.seq,
            "speaker": self.speaker,
            "external": self.external,
            "ts": self.ts,
            "ts_end": self.ts_end,
            "sec": self.sec,
            "sec_end": self.sec_end,
            "turns": self.turns,
            "text": self.text,
        }


@dataclass
class AnnotatedItem:
    text: str
    sec: int | None = None
    cid: str | None = None
    ts: str | None = None
    owner: str | None = None
    is_external: bool = False


@dataclass
class QuoteItem:
    cid: str
    ts: str
    sec: int
    speaker: str
    text: str


@dataclass
class ParsedMeeting:
    mid: str
    year: str
    date: str
    start_utc: str
    duration_min: int
    title: str
    meeting_type: str
    client: str
    external: bool
    attendees: list[dict[str, Any]]
    speakers: list[str]
    source_rel: str
    card_rel: str
    chunks_rel: str
    purpose: str
    decisions: list[AnnotatedItem]
    actions: list[AnnotatedItem]
    commitments: list[AnnotatedItem]
    takeaways: list[AnnotatedItem]
    topics: list[tuple[str, list[AnnotatedItem]]]
    quotes: list[QuoteItem]
    chunks: list[Chunk]
    raw_turn_count: int = 0
    has_summary: bool = True
    external_domains: list[str] = field(default_factory=list)


def parse_hms(ts: str | None) -> int:
    if not ts:
        return 0
    parts = str(ts).strip().split(":")
    try:
        if len(parts) == 3:
            return int(parts[0]) * 3600 + int(parts[1]) * 60 + int(float(parts[2]))
        if len(parts) == 2:
            return int(parts[0]) * 60 + int(float(parts[1]))
        return int(float(parts[0]))
    except (ValueError, IndexError):
        return 0


def format_ts_short(sec: int | None) -> str:
    if sec is None or sec < 0:
        return "00:00"
    sec = int(sec)
    h, rem = divmod(sec, 3600)
    m, s = divmod(rem, 60)
    if h > 0:
        return f"{h:02d}:{m:02d}:{s:02d}"
    return f"{m:02d}:{s:02d}"


def format_ts_hms(sec: int) -> str:
    sec = max(0, int(sec))
    h, rem = divmod(sec, 3600)
    m, s = divmod(rem, 60)
    return f"{h:02d}:{m:02d}:{s:02d}"


def clean_one_line(text: str) -> str:
    return re.sub(r"\s+", " ", (text or "").replace("|", "/")).strip()


def domain_to_slug(domain: str | None) -> str:
    if not domain:
        return ""
    d = domain.strip().lower()
    if d.startswith("www."):
        d = d[4:]
    if d in FREEMAIL_DOMAINS:
        return ""
    parts = d.split(".")
    if len(parts) >= 2:
        # Handle two-part TLDs like .co.uk, .com.au
        if len(parts) >= 3 and parts[-2] in {"co", "com", "org", "net", "gov", "edu"} and len(parts[-1]) == 2:
            root = parts[-3]
        else:
            root = parts[-2]
    else:
        root = parts[0]
    slug = re.sub(r"[^a-z0-9-]+", "-", root).strip("-")
    return slug


def strip_markdown_link(text: str) -> tuple[str, int | None]:
    """Strip [label](https://fathom.video/...timestamp=N) and return (clean_text, sec)."""
    ts_found: int | None = None

    def _repl(match: re.Match[str]) -> str:
        nonlocal ts_found
        label, url = match.group(1), match.group(2)
        if ts_found is None:
            m_ts = TS_PARAM_RE.search(url)
            if m_ts:
                ts_found = int(float(m_ts.group(1)))
        return label

    cleaned = LINK_RE.sub(_repl, text)
    cleaned = re.sub(r"\s+", " ", cleaned).strip()
    return cleaned, ts_found


def parse_iso_dt(val: str | None) -> datetime | None:
    if not val:
        return None
    s = val.strip()
    if s.endswith("Z"):
        s = s[:-1] + "+00:00"
    try:
        return datetime.fromisoformat(s)
    except ValueError:
        return None


def compute_duration_min(meeting: dict[str, Any], chunks: list[Chunk]) -> int:
    start = parse_iso_dt(meeting.get("recording_start_time") or meeting.get("scheduled_start_time"))
    end = parse_iso_dt(meeting.get("recording_end_time") or meeting.get("scheduled_end_time"))
    if start and end and end >= start:
        mins = round((end - start).total_seconds() / 60)
        if mins > 0:
            return int(mins)
    if chunks:
        return max(1, round(chunks[-1].sec_end / 60))
    return 0


def build_speaker_chunks(
    mid: str,
    raw_turns: list[dict[str, Any]],
    external_emails: set[str],
    external_names: set[str],
    max_chars: int = 700,
    max_gap_sec: int = 30,
) -> list[Chunk]:
    """Deterministically merge consecutive same-speaker turns into citation-addressable chunks."""
    chunks: list[Chunk] = []
    cur_speaker: str | None = None
    cur_external = False
    cur_sec_start = 0
    cur_sec_end = 0
    cur_turn_start = 0
    cur_turn_end = 0
    cur_parts: list[str] = []
    cur_len = 0

    def _flush() -> None:
        if not cur_parts or cur_speaker is None:
            return
        seq = len(chunks) + 1
        cid = f"{mid}#c{seq:03d}"
        chunks.append(
            Chunk(
                cid=cid,
                mid=mid,
                seq=seq,
                speaker=cur_speaker,
                external=cur_external,
                ts=format_ts_hms(cur_sec_start),
                ts_end=format_ts_hms(cur_sec_end),
                sec=cur_sec_start,
                sec_end=cur_sec_end,
                turns=[cur_turn_start, cur_turn_end],
                text=" ".join(cur_parts).strip(),
            )
        )

    for idx, turn in enumerate(raw_turns):
        if not isinstance(turn, dict):
            continue
        text = re.sub(r"\s+", " ", str(turn.get("text") or "")).strip()
        if not text:
            continue
        sp_obj = turn.get("speaker")
        if isinstance(sp_obj, dict):
            speaker = str(sp_obj.get("display_name") or "Unknown").strip() or "Unknown"
            email = str(sp_obj.get("matched_calendar_invitee_email") or "").strip().lower()
        else:
            speaker = str(sp_obj or "Unknown").strip() or "Unknown"
            email = ""

        sec = parse_hms(turn.get("timestamp"))
        is_ext = (email in external_emails) or (speaker.lower() in external_names)

        should_split = (
            cur_speaker is None
            or speaker != cur_speaker
            or (sec - cur_sec_end) > max_gap_sec
            or (cur_len + len(text) + 1) > max_chars
        )
        if should_split:
            _flush()
            cur_speaker = speaker
            cur_external = is_ext
            cur_sec_start = sec
            cur_sec_end = sec
            cur_turn_start = idx
            cur_turn_end = idx
            cur_parts = [text]
            cur_len = len(text)
        else:
            cur_sec_end = max(cur_sec_end, sec)
            cur_turn_end = idx
            cur_parts.append(text)
            cur_len += len(text) + 1

    _flush()
    return chunks


def resolve_chunk_for_sec(chunks: list[Chunk], sec: int | None) -> Chunk | None:
    if not chunks or sec is None:
        return None
    # First check exact span match
    for ch in chunks:
        if ch.sec <= sec <= ch.sec_end + 5:
            return ch
    # Otherwise nearest chunk start
    best = min(chunks, key=lambda c: abs(c.sec - sec))
    if abs(best.sec - sec) <= 180:
        return best
    return chunks[0]


def parse_summary_markdown(
    md: str,
    chunks: list[Chunk],
    external_first_names: set[str],
) -> tuple[
    str,
    list[AnnotatedItem],
    list[AnnotatedItem],
    list[AnnotatedItem],
    list[AnnotatedItem],
    list[tuple[str, list[AnnotatedItem]]],
]:
    """Parse Fathom Enhanced markdown into structured sections with chunk citations."""
    purpose_lines: list[str] = []
    takeaways: list[AnnotatedItem] = []
    topics: list[tuple[str, list[AnnotatedItem]]] = []
    actions: list[AnnotatedItem] = []

    section = ""
    current_topic: str | None = None
    current_topic_items: list[AnnotatedItem] = []
    current_owner: str | None = None

    def _make_item(raw_text: str, owner: str | None = None) -> AnnotatedItem | None:
        cleaned, sec = strip_markdown_link(raw_text)
        cleaned = re.sub(r"^(?:[-•]|\*(?!\*))\s*", "", cleaned).strip()
        if not cleaned:
            return None
        ch = resolve_chunk_for_sec(chunks, sec)
        cid = ch.cid if ch else None
        # Keep the summary offset in sec, but pair the ID with its chunk start for nearest-start lookup.
        ts = format_ts_short(ch.sec if ch else sec) if sec is not None else None
        is_ext = False
        if owner:
            own_low = owner.strip().lower()
            first = own_low.split()[0] if own_low else ""
            is_ext = (own_low in external_first_names) or (first in external_first_names)
        return AnnotatedItem(text=cleaned, sec=sec, cid=cid, ts=ts, owner=owner, is_external=is_ext)

    for raw_line in (md or "").splitlines():
        stripped = raw_line.strip()
        if not stripped:
            continue

        if stripped.startswith("## "):
            if current_topic is not None:
                topics.append((current_topic, current_topic_items))
                current_topic = None
                current_topic_items = []
            heading = stripped[3:].strip().lower()
            if "purpose" in heading:
                section = "purpose"
            elif "takeaway" in heading:
                section = "takeaways"
            elif "topic" in heading:
                section = "topics"
            elif "next step" in heading or "action" in heading:
                section = "actions"
                current_owner = None
            else:
                section = "other"
            continue

        if stripped.startswith("### "):
            if section == "topics":
                if current_topic is not None:
                    topics.append((current_topic, current_topic_items))
                t_title, _ = strip_markdown_link(stripped[4:].strip())
                current_topic = t_title.strip("* ")
                current_topic_items = []
            continue

        if section == "purpose":
            txt, _ = strip_markdown_link(stripped)
            if txt:
                purpose_lines.append(txt)
            continue

        if section == "takeaways":
            if stripped.startswith(("-", "*")):
                item = _make_item(stripped[1:].strip())
                if item:
                    takeaways.append(item)
            continue

        if section == "topics":
            if stripped.startswith(("-", "*")):
                if current_topic is None:
                    current_topic = "General"
                item = _make_item(stripped[1:].strip())
                if item and len(item.text) > 3:
                    # Skip bare subheading labels like "**Brand Story USPs:**" with no content
                    if re.fullmatch(r"\*\*[^*]+:?\*\*", item.text):
                        continue
                    current_topic_items.append(item)
            continue

        if section == "actions":
            if stripped.startswith(("-", "*")):
                indent = len(raw_line) - len(raw_line.lstrip(" "))
                body = stripped[1:].strip()
                cleaned, sec = strip_markdown_link(body)
                m_own = BOLD_OWNER_RE.match(cleaned)
                if m_own and indent <= 3:
                    owner_name = m_own.group(1).strip()
                    rest = m_own.group(2).strip()
                    current_owner = owner_name
                    if rest:
                        item = _make_item(body, owner=owner_name)
                        if item:
                            item.text = rest
                            actions.append(item)
                else:
                    owner_for_item = current_owner
                    if m_own and not current_owner:
                        owner_for_item = m_own.group(1).strip()
                        cleaned = m_own.group(2).strip() or cleaned
                    item = _make_item(body, owner=owner_for_item)
                    if item:
                        actions.append(item)

    if current_topic is not None:
        topics.append((current_topic, current_topic_items))

    purpose = " ".join(purpose_lines).strip()

    # Extract decisions (deduplicated) from takeaways + topics
    decisions: list[AnnotatedItem] = []
    seen_dec: set[str] = set()
    for candidate in takeaways + [it for _, items in topics for it in items]:
        if DECISION_RE.search(candidate.text):
            norm = re.sub(r"\W+", " ", candidate.text.lower()).strip()[:80]
            if norm not in seen_dec:
                seen_dec.add(norm)
                decisions.append(candidate)
        if len(decisions) >= 8:
            break

    # Extract commitments: external attendee actions first, then explicit commitment-signaled items
    commitments: list[AnnotatedItem] = []
    seen_com: set[str] = set()
    for act in actions:
        if act.is_external or COMMITMENT_RE.search(act.text):
            norm = re.sub(r"\W+", " ", act.text.lower()).strip()[:80]
            if norm not in seen_com:
                seen_com.add(norm)
                commitments.append(act)
    for candidate in takeaways + [it for _, items in topics for it in items]:
        if len(commitments) >= 8:
            break
        if COMMITMENT_RE.search(candidate.text):
            norm = re.sub(r"\W+", " ", candidate.text.lower()).strip()[:80]
            if norm not in seen_com:
                seen_com.add(norm)
                commitments.append(candidate)

    return purpose, decisions, actions, commitments, takeaways, topics


def extract_key_quotes(
    chunks: list[Chunk],
    decisions: list[AnnotatedItem],
    commitments: list[AnnotatedItem],
    takeaways: list[AnnotatedItem],
    max_quotes: int = 5,
) -> list[QuoteItem]:
    """Pull verbatim transcript quotes anchored to high-signal timestamps."""
    if not chunks:
        return []
    chunk_by_cid = {c.cid: c for c in chunks}
    quotes: list[QuoteItem] = []
    used_cids: set[str] = set()

    def _pick_substantive(anchor: Chunk) -> Chunk | None:
        # Prefer the exact anchored chunk first, then immediately following turns, then preceding turn
        idx = anchor.seq - 1
        order = [idx, idx + 1, idx + 2, idx - 1]
        candidates = [chunks[i] for i in order if 0 <= i < len(chunks)]
        for c in candidates:
            if c.cid not in used_cids and len(c.text) >= 40:
                return c
        if anchor.cid not in used_cids and len(anchor.text) >= 15:
            return anchor
        return None

    def _trim_quote(text: str, limit: int = 220) -> str:
        text = re.sub(r"\s+", " ", text).strip()
        if len(text) <= limit:
            return text
        cut = text[:limit].rsplit(" ", 1)[0]
        return cut.rstrip(" ,;:") + "..."

    for item in decisions + commitments + takeaways:
        if len(quotes) >= max_quotes:
            break
        if not item.cid or item.cid not in chunk_by_cid:
            continue
        chosen = _pick_substantive(chunk_by_cid[item.cid])
        if not chosen:
            continue
        used_cids.add(chosen.cid)
        quotes.append(
            QuoteItem(
                cid=chosen.cid,
                ts=format_ts_short(chosen.sec),
                sec=chosen.sec,
                speaker=chosen.speaker,
                text=_trim_quote(chosen.text),
            )
        )

    # Fallback if summary had no timestamp links (e.g. missing summary)
    if not quotes:
        step = max(1, len(chunks) // max_quotes)
        for ch in chunks[::step]:
            if len(quotes) >= max_quotes:
                break
            if len(ch.text) >= 40 and ch.cid not in used_cids:
                used_cids.add(ch.cid)
                quotes.append(
                    QuoteItem(
                        cid=ch.cid,
                        ts=format_ts_short(ch.sec),
                        sec=ch.sec,
                        speaker=ch.speaker,
                        text=_trim_quote(ch.text),
                    )
                )

    return quotes


def load_raw_meeting_dir(meeting_dir: Path) -> tuple[dict[str, Any], dict[str, Any], dict[str, Any]]:
    meeting = json.loads((meeting_dir / "meeting.json").read_text(encoding="utf-8"))
    summary_path = meeting_dir / "summary.json"
    summary = json.loads(summary_path.read_text(encoding="utf-8")) if summary_path.exists() else {}
    transcript_path = meeting_dir / "transcript.json"
    transcript = json.loads(transcript_path.read_text(encoding="utf-8")) if transcript_path.exists() else {}
    return meeting, summary, transcript


def client_from_title(title: str, known_client_slugs: set[str], client_aliases: dict[str, str] | None = None) -> str:
    """The client whose discovered slug a meeting title names, or "internal"."""
    title_low = title.lower()
    # Longest slug first to prefer specific matches, then by name: set order
    # changes with each process's hash seed, so length alone leaves ties random.
    for slug in sorted(known_client_slugs, key=lambda s: (-len(s), s)):
        if len(slug) < 4:
            continue
        pattern = r"\b" + re.escape(slug.replace("-", " ")) + r"\b|\b" + re.escape(slug) + r"\b"
        if re.search(pattern, title_low):
            return (client_aliases or {}).get(slug, slug)
    return "internal"


def parse_meeting(
    meeting_dir: Path,
    corpus_root: Path,
    internal_domains: set[str],
    known_client_slugs: set[str],
    client_aliases: dict[str, str] | None = None,
) -> ParsedMeeting:
    """Parse one raw meeting directory into a complete ParsedMeeting model."""
    meeting, summary, transcript = load_raw_meeting_dir(meeting_dir)
    mid = str(meeting.get("recording_id") or meeting_dir.name)
    year = meeting_dir.parent.name

    raw_dt = (
        meeting.get("recording_start_time")
        or meeting.get("scheduled_start_time")
        or meeting.get("created_at")
        or f"{year}-01-01T00:00:00Z"
    )
    dt = parse_iso_dt(raw_dt)
    date_str = dt.strftime("%Y-%m-%d") if dt else f"{year}-01-01"
    start_utc = dt.strftime("%H:%MZ") if dt else "00:00Z"

    title = clean_one_line(meeting.get("title") or meeting.get("meeting_title") or f"Meeting {mid}")
    meeting_type = clean_one_line(meeting.get("meeting_type") or "")

    # Attendees & external/internal classification
    attendees: list[dict[str, Any]] = []
    external_emails: set[str] = set()
    external_names: set[str] = set()
    external_domains: list[str] = []

    for inv in meeting.get("calendar_invitees") or []:
        if not isinstance(inv, dict):
            continue
        name = clean_one_line(inv.get("name") or inv.get("matched_speaker_display_name") or "")
        email = str(inv.get("email") or "").strip().lower()
        dom = str(inv.get("email_domain") or (email.split("@")[1] if "@" in email else "")).strip().lower()
        is_ext = bool(inv.get("is_external"))
        if dom and internal_domains and dom in internal_domains:
            is_ext = False
        elif dom and internal_domains and dom not in internal_domains:
            is_ext = True
        if is_ext:
            if email:
                external_emails.add(email)
            if name:
                external_names.add(name.lower())
                external_names.add(name.lower().split()[0])
            if dom and dom not in external_domains:
                external_domains.append(dom)
        attendees.append({
            "name": name or email.split("@")[0] or "Unknown",
            "domain": dom,
            "external": is_ext,
        })

    has_external = bool(external_domains) or meeting.get("calendar_invitees_domains_type") == "one_or_more_external"

    # Client resolution (Pass 2)
    client = "internal"
    for dom in external_domains:
        slug = domain_to_slug(dom)
        if slug:
            client = (client_aliases or {}).get(slug, slug)
            break

    if client == "internal":
        client = client_from_title(title, known_client_slugs, client_aliases)

    raw_turns = transcript.get("transcript") or []
    chunks = build_speaker_chunks(mid, raw_turns, external_emails, external_names)
    duration_min = compute_duration_min(meeting, chunks)

    speakers = sorted({c.speaker for c in chunks if c.speaker and c.speaker != "Unknown"})

    md = ((summary.get("summary") or {}) if isinstance(summary.get("summary"), dict) else {}).get(
        "markdown_formatted"
    ) or ""
    has_summary = bool(md.strip())

    purpose, decisions, actions, commitments, takeaways, topics = parse_summary_markdown(
        md, chunks, external_names
    )

    if not purpose and chunks:
        # Fallback purpose from opening transcript text
        opening = " ".join(c.text for c in chunks[:3])
        purpose = (opening[:200].rsplit(" ", 1)[0] + "...") if len(opening) > 200 else opening

    quotes = extract_key_quotes(chunks, decisions, commitments, takeaways)

    source_rel = (
        meeting_dir.relative_to(corpus_root.parent).as_posix()
        if corpus_root.parent in meeting_dir.parents
        else meeting_dir.as_posix()
    )
    stem = f"{date_str}-{mid}"
    card_rel = f"agent/cards/{year}/{stem}.md"
    chunks_rel = f"agent/chunks/{year}/{stem}.jsonl"

    return ParsedMeeting(
        mid=mid,
        year=year,
        date=date_str,
        start_utc=start_utc,
        duration_min=duration_min,
        title=title,
        meeting_type=meeting_type,
        client=client,
        external=has_external,
        attendees=attendees,
        speakers=speakers,
        source_rel=source_rel,
        card_rel=card_rel,
        chunks_rel=chunks_rel,
        purpose=purpose,
        decisions=decisions,
        actions=actions,
        commitments=commitments,
        takeaways=takeaways,
        topics=topics,
        quotes=quotes,
        chunks=chunks,
        raw_turn_count=len(raw_turns),
        has_summary=has_summary,
        external_domains=external_domains,
    )
