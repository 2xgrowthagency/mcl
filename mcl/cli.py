"""CLI entry point for `mcl` (Meeting Corpus Lookup) — compact, token-cheap agent interface."""

from __future__ import annotations

import argparse
import json
import os
import sys
import time
from pathlib import Path

from mcl import SCHEMA_VERSION, __version__
from mcl.formatters import (
    format_cite,
    format_index,
    format_search,
    format_show,
    format_stats,
    format_validation,
)
from mcl.search import CorpusIndex


def _resolve_root(explicit_root: str | None) -> Path:
    if explicit_root:
        return Path(explicit_root).expanduser().resolve()
    env_root = os.environ.get("MCL_ROOT")
    if env_root:
        return Path(env_root).expanduser().resolve()
    cwd = Path.cwd().resolve()
    # Walk up briefly if inside a subdirectory of a corpus repo
    # (Path.parents cannot be sliced before Python 3.10)
    for cand in [cwd, *cwd.parents][:4]:
        if (cand / "agent" / "index.sqlite").exists() or (cand / "corpus").exists():
            return cand
    return cwd


def build_parser(prog: str = "mcl") -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(
        prog=prog,
        description="MCL (Meeting Corpus Lookup) — deterministic local meeting index & search CLI",
    )
    p.add_argument(
        "-v",
        "--version",
        action="version",
        version=f"mcl {__version__} ({SCHEMA_VERSION})",
    )
    p.add_argument(
        "--root",
        help="Corpus repository root (default: MCL_ROOT or cwd)",
    )

    sub = p.add_subparsers(dest="cmd")

    # build
    pb = sub.add_parser("build", help="Rebuild agent/ layer deterministically and locally from corpus/")
    pb.add_argument("--source", default="corpus", help="Raw exports directory (default: corpus)")
    pb.add_argument("--out", default="agent", help="Generated agent layer dir (default: agent)")
    pb.add_argument("--internal-domain", action="append", default=[], help="Internal email domain(s)")
    pb.add_argument(
        "--embed",
        choices=["none", "tfidf", "ollama"],
        default="tfidf",
        help="Local vector backend (default: tfidf; strictly local)",
    )
    pb.add_argument("--embed-model", default="nomic-embed-text", help="Local Ollama model name")
    pb.add_argument("--embed-url", default="http://127.0.0.1:11434", help="Loopback-only Ollama URL")
    pb.add_argument(
        "--update",
        action="store_true",
        help="Redo only new, changed and removed meetings; the first run is a full build",
    )
    pb.add_argument("--json", action="store_true", dest="as_json", help="Emit JSON manifest")

    # validate
    pv = sub.add_parser("validate", help="Validate agent/ outputs against the versioned mcl-v1 contract")
    pv.add_argument("--out", default="agent", help="Generated agent layer dir (default: agent)")
    pv.add_argument(
        "--no-sqlite",
        action="store_true",
        help="Do not require index.sqlite to exist (useful on git checkouts where index.sqlite is gitignored)",
    )
    pv.add_argument("--json", action="store_true", dest="as_json", help="Emit JSON validation report")

    # index
    pi = sub.add_parser("index", help="List meetings in compact tabular format")
    pi.add_argument("--client", help="Filter by client slug")
    pi.add_argument("--since", help="Filter date >= YYYY-MM-DD")
    pi.add_argument("--until", help="Filter date <= YYYY-MM-DD")
    pi.add_argument("--external", action="store_true", help="External client meetings only")
    pi.add_argument("--oldest", action="store_true", help="Sort oldest first (default: newest first)")
    pi.add_argument("--limit", type=int, default=30, help="Max rows (default: 30)")
    pi.add_argument("--quiet", action="store_true", help="Omit help hints")
    pi.add_argument("--json", action="store_true", dest="as_json", help="Emit JSON")

    # search
    ps = sub.add_parser("search", help="Search cards and speaker-turn chunks (BM25 or local hybrid)")
    ps.add_argument("query", help="Search query")
    ps.add_argument("--client", help="Filter by client slug")
    ps.add_argument("--speaker", help="Filter transcript chunks by speaker name")
    ps.add_argument("--attendee", help="Filter meetings by attendee name/domain")
    ps.add_argument("--since", help="Filter date >= YYYY-MM-DD")
    ps.add_argument("--until", help="Filter date <= YYYY-MM-DD")
    ps.add_argument("--kind", choices=["all", "card", "chunk"], default="all", help="Search scope")
    ps.add_argument("--hybrid", action="store_true", help="Enable BM25 + local vector RRF hybrid")
    ps.add_argument("--sort", choices=["relevance", "date"], default="relevance", help="Sort order")
    ps.add_argument("--limit", type=int, default=8, help="Max hits (default: 8)")
    ps.add_argument("--quiet", action="store_true", help="Omit help hints")
    ps.add_argument("--json", action="store_true", dest="as_json", help="Emit JSON")

    # show
    psh = sub.add_parser("show", help="Display compact meeting card")
    psh.add_argument("meeting_id", help="Meeting/recording ID")
    psh.add_argument(
        "--section",
        choices=["all", "purpose", "decisions", "actions", "commitments", "takeaways", "topics", "quotes"],
        default="all",
        help="Show only one section",
    )
    psh.add_argument("--full", action="store_true", help="Show complete card without truncation")
    psh.add_argument("--quiet", action="store_true", help="Omit help hints")
    psh.add_argument("--json", action="store_true", dest="as_json", help="Emit JSON")

    # cite
    pc = sub.add_parser("cite", help="Resolve citation ID (<id>#cNNN or <id>@MM:SS) to verbatim transcript")
    pc.add_argument("cite_id", help="Citation ID (e.g. 900001#c007 or 900001@14:22)")
    pc.add_argument("--context", type=int, default=1, help="Surrounding turns ±N (default: 1)")
    pc.add_argument("--quiet", action="store_true", help="Omit help hints")
    pc.add_argument("--json", action="store_true", dest="as_json", help="Emit JSON")

    # stats
    pst = sub.add_parser("stats", help="Show corpus build and index statistics")
    pst.add_argument("--json", action="store_true", dest="as_json", help="Emit JSON")

    for name, description in (
        ("serve", "Serve a fixed local index to paired computers (requires --root)"),
        ("lookup", "Send bounded JSON lines on stdin to a named paired host"),
    ):
        private = sub.add_parser(name, help=description, allow_abbrev=False)
        private.add_argument("--identity", required=True, type=Path, help="Private identity directory")
        private.add_argument("--port", type=int, default=8743)
        if name == "serve":
            private.add_argument("--bind", required=True, help="Local private IPv4 address")
        else:
            private.add_argument("--host", required=True, help="Paired host private IPv4 address")
            private.add_argument("--peer", required=True, help="Trusted host certificate name")

    return p


def main(argv: list[str] | None = None, prog: str | None = None) -> int:
    resolved_prog = prog or "mcl"
    parser = build_parser(prog=resolved_prog)
    args = parser.parse_args(argv)
    if not args.cmd:
        print(
            f"MCL (Meeting Corpus Lookup) — {SCHEMA_VERSION}\n"
            f"usage: {resolved_prog} [--root DIR] <command> [args]\n"
            "commands[9]:\n"
            "  build, validate, index, search, show, cite, stats, serve, lookup\n"
            "examples:\n"
            f"  {resolved_prog} build --source corpus --out agent\n"
            f"  {resolved_prog} validate --out agent\n"
            f'  {resolved_prog} search "pricing migration" --limit 6\n'
            f'  {resolved_prog} search "checkout switch" --hybrid --client northwind\n'
            f"  {resolved_prog} show 900001 --section decisions\n"
            f"  {resolved_prog} cite 900001#c007 --context 2"
        )
        return 0

    if args.cmd in ("serve", "lookup"):
        from mcl.private import run

        return run(args)

    root = _resolve_root(args.root)

    if args.cmd == "build":
        from mcl.builder import OverlappingRootsError, build_corpus

        src = Path(args.source)
        if not src.is_absolute():
            src = root / src
        out = Path(args.out)
        if not out.is_absolute():
            out = root / out
        options = {
            "source_dir": src,
            "out_dir": out,
            "internal_domains": set(args.internal_domain or []),
            "embed_backend": args.embed,
            "embed_model": args.embed_model,
            "embed_url": args.embed_url,
        }
        t0 = time.perf_counter()
        done = None
        try:
            if args.update:
                from mcl.update import update_corpus

                manifest, done = update_corpus(**options)
            else:
                manifest = build_corpus(**options)
        except OverlappingRootsError:
            print("error: --source and --out must not overlap. Use separate directories.", file=sys.stderr)
            return 1
        elapsed_s = time.perf_counter() - t0
        if args.as_json:
            print(json.dumps(manifest, indent=2))
        else:
            print(format_stats(manifest, elapsed_s=elapsed_s))
            if done:
                print(f"update: {done}")
        return 0

    if args.cmd == "validate":
        from mcl.schema import validate_output_contract

        out = Path(args.out)
        if not out.is_absolute():
            out = root / out
        res = validate_output_contract(out, require_sqlite=not args.no_sqlite)
        if args.as_json:
            print(json.dumps(res, indent=2))
        else:
            print(format_validation(res))
        return 0 if res["valid"] else 1

    db_path = root / "agent" / "index.sqlite"

    if args.cmd == "stats":
        manifest_path = root / "agent" / "manifest.json"
        if not manifest_path.exists():
            print(f"error: manifest not found at {manifest_path}. Run `mcl build` first.", file=sys.stderr)
            return 1
        manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
        if args.as_json:
            print(json.dumps(manifest, indent=2))
        else:
            print(format_stats(manifest))
        return 0

    try:
        idx = CorpusIndex(db_path)
    except FileNotFoundError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1

    with idx:
        if args.cmd == "index":
            rows, total = idx.list_meetings(
                client=args.client,
                since=args.since,
                until=args.until,
                external_only=args.external,
                limit=args.limit,
                newest_first=not args.oldest,
            )
            if args.as_json:
                print(json.dumps({"total": total, "meetings": rows}, indent=2))
            else:
                print(format_index(rows, total, quiet=args.quiet))
            return 0

        if args.cmd == "search":
            res = idx.search(
                query=args.query,
                client=args.client,
                speaker=args.speaker,
                attendee=args.attendee,
                since=args.since,
                until=args.until,
                kind=args.kind,
                hybrid=args.hybrid,
                sort=args.sort,
                limit=args.limit,
            )
            if args.as_json:
                print(json.dumps(res, indent=2))
            else:
                print(format_search(res, quiet=args.quiet))
            return 0

        if args.cmd == "show":
            m = idx.get_meeting(args.meeting_id)
            if not m:
                print(f"error: meeting '{args.meeting_id}' not found", file=sys.stderr)
                return 1
            if args.as_json:
                print(json.dumps(m, indent=2))
            else:
                print(format_show(m, section=args.section, full=args.full, quiet=args.quiet))
            return 0

        if args.cmd == "cite":
            res = idx.resolve_citation(args.cite_id, context=args.context)
            if not res:
                print(f"error: citation '{args.cite_id}' not found", file=sys.stderr)
                return 1
            if args.as_json:
                print(json.dumps(res, indent=2))
            else:
                print(format_cite(res, quiet=args.quiet))
            return 0

    return 0


if __name__ == "__main__":
    raise SystemExit(main())
