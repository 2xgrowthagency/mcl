"""Privacy / leak scanner to verify an open-sourceable repo contains zero real corpus data.

Extracts attendee names, emails, external domains, client slugs, recording IDs,
and Fathom share URLs from a private corpus, then scans every tracked/text file
in a target directory for any match, plus generic PII patterns (real emails,
phone numbers, Fathom URLs).
"""

from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any

from mcl.parser import FREEMAIL_DOMAINS, domain_to_slug

EMAIL_RE = re.compile(r"\b[A-Za-z0-9._%+-]+@([A-Za-z0-9.-]+\.[A-Za-z]{2,})\b")
PHONE_RE = re.compile(r"(?<!\d)(?:\+?1[-.\s]?)?\(?\d{3}\)?[-.\s]\d{3}[-.\s]\d{4}(?!\d)")
FATHOM_URL_RE = re.compile(r"fathom\.video/(?:share|calls)/[A-Za-z0-9_-]+")

SAFE_SYNTHETIC_TLDS = (".test", ".example", ".invalid", ".localhost")
SKIP_DIRS = {".git", "__pycache__", ".pytest_cache", "node_modules"}
TEXT_EXTS = {
    ".md", ".txt", ".py", ".json", ".jsonl", ".toml", ".yaml", ".yml",
    ".sh", ".csv", ".ts", ".js", ".mjs", "",
}


def extract_private_blocklist(private_corpus_dir: Path) -> dict[str, set[str]]:
    """Extract real entity strings from a private corpus/ directory for leak checking."""
    full_names: set[str] = set()
    emails: set[str] = set()
    domains: set[str] = set()
    client_slugs: set[str] = set()
    recording_ids: set[str] = set()
    share_tokens: set[str] = set()

    for mpath in sorted(private_corpus_dir.rglob("meeting.json")):
        data = json.loads(mpath.read_text(encoding="utf-8"))
        rid = str(data.get("recording_id") or mpath.parent.name)
        if len(rid) >= 7:
            recording_ids.add(rid)

        share_url = str(data.get("share_url") or "")
        if "/share/" in share_url:
            tok = share_url.split("/share/", 1)[1].split("?", 1)[0]
            if len(tok) >= 10:
                share_tokens.add(tok)

        rb = data.get("recorded_by") or {}
        if rb.get("email"):
            emails.add(str(rb["email"]).strip().lower())
        if rb.get("email_domain"):
            dom = str(rb["email_domain"]).strip().lower()
            if dom not in FREEMAIL_DOMAINS:
                domains.add(dom)

        for inv in data.get("calendar_invitees") or []:
            if not isinstance(inv, dict):
                continue
            name = str(inv.get("name") or "").strip()
            if len(name) >= 5 and " " in name:
                full_names.add(name.lower())
            email = str(inv.get("email") or "").strip().lower()
            if email:
                emails.add(email)
            dom = str(inv.get("email_domain") or "").strip().lower()
            if dom and dom not in FREEMAIL_DOMAINS:
                domains.add(dom)
                slug = domain_to_slug(dom)
                if len(slug) >= 4:
                    client_slugs.add(slug)

    return {
        "full_names": full_names,
        "emails": emails,
        "domains": domains,
        "client_slugs": client_slugs,
        "recording_ids": recording_ids,
        "share_tokens": share_tokens,
    }


def scan_repo_for_leaks(
    target_dir: Path,
    private_corpus_dir: Path | None = None,
) -> dict[str, Any]:
    """Scan all text files in target_dir for real-corpus strings and real PII patterns."""
    blocklist = extract_private_blocklist(private_corpus_dir) if private_corpus_dir else {}
    findings: list[dict[str, Any]] = []
    files_scanned = 0

    # Precompile whole-word regexes for names & client slugs to avoid noisy substring hits
    name_res = [
        (n, re.compile(r"\b" + re.escape(n) + r"\b", re.IGNORECASE))
        for n in sorted(blocklist.get("full_names", set()))
    ]
    slug_res = [
        (s, re.compile(r"\b" + re.escape(s) + r"\b", re.IGNORECASE))
        for s in sorted(blocklist.get("client_slugs", set()))
    ]

    for path in sorted(target_dir.rglob("*")):
        if any(part in SKIP_DIRS for part in path.parts):
            continue
        if not path.is_file():
            continue
        if path.suffix.lower() not in TEXT_EXTS:
            continue
        try:
            content = path.read_text(encoding="utf-8")
        except UnicodeDecodeError:
            continue
        files_scanned += 1
        rel = str(path.relative_to(target_dir))
        low = content.lower()

        # Generic non-synthetic emails
        for m in EMAIL_RE.finditer(content):
            dom = m.group(1).lower()
            if not any(dom.endswith(tld) for tld in SAFE_SYNTHETIC_TLDS):
                findings.append({"file": rel, "kind": "real_email", "match": m.group(0)})

        # Generic phone numbers
        for m in PHONE_RE.finditer(content):
            findings.append({"file": rel, "kind": "phone_number", "match": m.group(0)})

        # Real Fathom URLs (allow synthetic example token prefix "SYNTH_")
        for m in FATHOM_URL_RE.finditer(content):
            if "SYNTH" not in m.group(0):
                findings.append({"file": rel, "kind": "fathom_url", "match": m.group(0)})

        # Private blocklist exact checks
        for em in blocklist.get("emails", set()):
            if em in low:
                findings.append({"file": rel, "kind": "private_email", "match": em})
        for dom in blocklist.get("domains", set()):
            if dom in low:
                findings.append({"file": rel, "kind": "private_domain", "match": dom})
        for rid in blocklist.get("recording_ids", set()):
            if rid in content:
                findings.append({"file": rel, "kind": "private_recording_id", "match": rid})
        for tok in blocklist.get("share_tokens", set()):
            if tok in content:
                findings.append({"file": rel, "kind": "private_share_token", "match": tok})
        for n, rx in name_res:
            if rx.search(content):
                findings.append({"file": rel, "kind": "private_name", "match": n})
        for s, rx in slug_res:
            if rx.search(content):
                findings.append({"file": rel, "kind": "private_client_slug", "match": s})

    return {
        "target_dir": str(target_dir),
        "files_scanned": files_scanned,
        "blocklist_counts": {k: len(v) for k, v in blocklist.items()},
        "finding_count": len(findings),
        "clean": len(findings) == 0,
        "findings": findings[:50],
    }
