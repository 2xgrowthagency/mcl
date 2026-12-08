#!/usr/bin/env python3
"""Generate 12 100% synthetic Fathom-format fixture meetings for testing and evals.

Seeded and deterministic. Meetings span three realistic length conditions
(4x 30 min, 4x 60 min, 4x 90 min) at ~140 spoken words per minute (~4.2k, ~8.4k,
and ~12.6k words) with speaker turns, timestamps, summaries, and action items in
the same shape as real exports.

All people, companies, domains (*.test), URLs (SYNTH_*), and transcripts are
completely fictional.
"""

from __future__ import annotations

import json
import random
from pathlib import Path
from typing import Any

FIXTURES_ROOT = Path(__file__).resolve().parent / "corpus" / "2026"
GENERATOR_SEED = 20261207
TARGET_WPM = 140

# Balanced length conditions: 4 meetings (8 eval questions) per condition
MEETING_CONDITIONS: dict[int, tuple[int, str]] = {
    900001: (30, "ecommerce"),
    900003: (30, "logistics"),
    900008: (30, "ecommerce"),
    900010: (30, "robotics"),
    900002: (60, "healthcare"),
    900004: (60, "ecommerce"),
    900006: (60, "internal"),
    900011: (60, "healthcare"),
    900005: (90, "robotics"),
    900007: (90, "healthcare"),
    900009: (90, "logistics"),
    900012: (90, "logistics"),
}

# Synthetic, tool-neutral operational discussion vocabularies (zero real names/clients,
# and free of cross-meeting evaluation anchor terms).
_THEME_PHRASES: dict[str, dict[str, list[str]]] = {
    "ecommerce": {
        "openers": [
            "Looking at the storefront telemetry dashboard from the last two sprints,",
            "On the merchandising operations board we noticed a few patterns worth unpacking:",
            "Before we jump to the next agenda item, let me share context from the weekly fulfillment standup.",
            "From the support queue triage earlier this morning,",
            "Walking through the catalog staging checklist with the operations team,",
            "Comparing our desktop and mobile funnel instrumentation across regional cohorts,",
        ],
        "bodies": [
            "page rendering stayed well below our latency budget even during the weekend promotional spike, though image compression on seasonal banners can still be trimmed by another twenty percent.",
            "bundle inventory sync between the warehouse spreadsheet and the storefront cache ran cleanly on the hourly cron, with only two minor SKU formatting warnings in the logs.",
            "returning buyers spent noticeably longer on the tasting notes tab than first-time visitors, which suggests our visual hierarchy is helping repeat orders move quickly.",
            "automated smoke checks in the staging environment caught a CSS layout shift on compact tablet viewports before it ever reached the release candidate branch.",
            "customer service tickets around address edits dropped steadily after we added clearer confirmation copy on the order summary email template.",
            "regional shipping zone tables need a routine quarterly audit so rural surcharge tiers stay aligned with our updated fulfillment partner schedule.",
            "gift note character limits caused a few truncated packing slips during peak volume, so expanding the thermal label field width is on the next maintenance sprint.",
            "our weekly cohort retention chart shows steady week-four reorders across single-origin packs, while gift samplers taper off as expected after holiday promotions.",
            "QA sign-off on the account portal password reset flow went smoothly once we standardized rate-limit headers across the staging reverse proxy.",
            "merchandising previews now rebuild in under forty seconds on the continuous integration runner after splitting static asset hashing from template linting.",
        ],
        "followups": [
            "That lines up with what the warehouse coordinator flagged during Tuesday's inventory review.",
            "Makes sense—let's keep that telemetry panel pinned on the weekly dashboard so everyone sees the same baseline.",
            "Good catch on the staging alerts; catching those layout glitches early saves a lot of back-and-forth on release day.",
            "I will leave a quick note in the sprint backlog so QA can re-verify it during the next regression sweep.",
            "Right, and once the seasonal photography lands we can rerun the lighthouse audit on both mobile and desktop.",
            "Appreciate the thorough breakdown; let's keep the operations checklist lightweight so nothing slips between syncs.",
        ],
        "topics": [
            ("Storefront Performance & Asset Caching", [
                "Observed stable storefront p95 response times under weekend promotional traffic.",
                "Noted opportunity to trim seasonal hero banner image payloads by roughly 20%.",
                "Reviewed static asset caching headers across the staging CDN edge nodes.",
                "Verified mobile viewport layout checks remain green in automated regression suites.",
                "Logged follow-up maintenance item to audit unused font weights in the storefront bundle.",
                "Compared desktop and mobile scroll-depth baselines across recent buyer cohorts.",
            ]),
            ("Catalog & Inventory Sync Hygiene", [
                "Reviewed hourly catalog synchronization logs between warehouse sheets and storefront cache.",
                "Flagged two minor SKU label formatting warnings for cleanup in the next sprint.",
                "Walked through quarterly review schedule for regional shipping zone tables.",
                "Checked packing slip character wrapping for long customer gift messages.",
                "Verified staging inventory fixtures mirror current seasonal product categories.",
                "Reviewed archive cleanup cadence for retired seasonal SKUs.",
            ]),
            ("Support Queue & Order Notifications", [
                "Observed lower ticket volume around shipping address edits after copy updates.",
                "Reviewed transactional email rendering across major desktop and mobile mail clients.",
                "Checked escalation handoff steps between frontline support and engineering on-call.",
                "Walked through weekly cohort retention notes from the merchandising dashboard.",
                "Documented staging test cases for order status webhooks and retry backoff.",
                "Confirmed release checklist includes verification of packing slip printouts.",
            ]),
        ],
    },
    "healthcare": {
        "openers": [
            "Reviewing the clinic operations summary from this week's regional check-in,",
            "From the compliance engineering review we ran on the staging environment,",
            "Looking at appointment scheduling throughput across the metro locations,",
            "On the intake portal accessibility audit we completed earlier this week,",
            "Sharing a quick status update from the front-desk workflow shadowing session,",
            "Walking through the quarterly uptime and alerting report for patient scheduling,",
        ],
        "bodies": [
            "form validation feedback on mobile browsers reduced incomplete intake submissions noticeably, especially for returning patients updating insurance details.",
            "role-based access logs in the staging portal were audited line by line, confirming that support staff views only surface non-sensitive operational status fields.",
            "appointment reminder SMS delivery rates remained above ninety-eight percent across all regional clinics, with carrier throttling alerts staying quiet all month.",
            "synthetic test fixtures for the scheduling calendar now cover multi-provider split shifts and holiday closures without touching any production records.",
            "front-desk staff reported fewer manual callback handoffs after we clarified clinic parking and check-in instructions on the confirmation screen.",
            "log retention rotation scripts ran cleanly across staging containers, pruning debug artifacts automatically after seven days as required by internal policy.",
            "keyboard navigation and screen-reader labels passed our internal accessibility checklist across the location finder and hours directory pages.",
            "regional clinic managers asked for a simpler weekly utilization summary showing open morning slots versus afternoon demand by zip code.",
            "database backup restoration drills completed within our recovery time target during the scheduled weekend maintenance window.",
            "network egress policies on the staging cluster were reviewed to verify that third-party font and script hosts remain blocked by default.",
        ],
        "followups": [
            "That matches the feedback we heard from the clinic coordinators during Thursday's walkthrough.",
            "Great to see the backup drill and log rotation both staying completely routine.",
            "Let's keep the accessibility test cases part of every pull request check going forward.",
            "Agreed—having clean synthetic fixtures makes staging verification much faster for the whole team.",
            "Thanks for walking through the regional slot utilization numbers; that helps us prioritize the next UX sprint.",
            "I will include those front-desk notes in the quarterly operational review packet.",
        ],
        "topics": [
            ("Intake Portal UX & Accessibility", [
                "Reviewed mobile form validation improvements and lower incomplete submission rates.",
                "Verified keyboard navigation and screen-reader labels across location directory pages.",
                "Reviewed updated parking and check-in copy on appointment confirmation views.",
                "Logged minor spacing refinements for older tablet screens used at clinic check-in desks.",
                "Checked browser compatibility matrix for current regional clinic workstations.",
                "Observed steady completion times across first-time and returning visitor flows.",
            ]),
            ("Staging Security & Log Hygiene", [
                "Audited role-based access views in the staging environment for least-privilege boundaries.",
                "Verified automated seven-day log rotation scripts on staging application containers.",
                "Reviewed weekend backup restoration drill timings against internal recovery targets.",
                "Checked egress allowlists to confirm external script and font hosts stay blocked.",
                "Reviewed synthetic test dataset coverage for multi-provider scheduling edge cases.",
                "Noted routine dependency patching window scheduled for next maintenance cycle.",
            ]),
            ("Regional Clinic Operations & Scheduling", [
                "Reviewed SMS appointment reminder delivery stability across regional carriers.",
                "Walked through morning versus afternoon slot utilization trends across metro clinics.",
                "Discussed front-desk callback handoff notes from recent clinic shadowing sessions.",
                "Reviewed holiday hours calendar propagation across public directory listings.",
                "Checked alert thresholds for scheduling API latency during Monday morning peaks.",
                "Summarized clinic coordinator requests for the upcoming quarterly operations sync.",
            ]),
        ],
    },
    "logistics": {
        "openers": [
            "Looking across the dispatch operations board from the past two weeks,",
            "Reviewing the broker portal latency graphs from peak morning volume,",
            "From our routine warehouse dock scheduling sync earlier this morning,",
            "Walking through the regional corridor capacity report with the operations desk,",
            "Checking the staging integration test suite for shipment status webhooks,",
            "Comparing quote turnaround metrics across our Northeast and Midwest corridors,",
        ],
        "bodies": [
            "broker search filters for liftgate and appointment delivery accessorials held steady under peak Monday morning traffic with zero timeout spikes on the gateway.",
            "automated retry queues handled intermittent upstream carrier maintenance windows gracefully, draining delayed status updates within ninety seconds once endpoints recovered.",
            "dock appointment lead times improved across three regional cross-dock hubs after dispatchers standardized cut-off notices in the broker confirmation view.",
            "load-weight validation rules caught malformed pallet dimension entries before submission, cutting down manual dispatcher corrections by nearly a third.",
            "synthetic shipment replay tests verified that duplicate webhook deliveries remain idempotent across concurrent worker processes in staging.",
            "corridor transit-time estimates tracked within half a day of realized delivery timestamps across standard dry-van routes during the winter weather stretch.",
            "broker onboarding documentation now walks through multi-stop quote formatting with concrete JSON payload examples and clear error code descriptions.",
            "monitoring alerts on worker queue depth remained green throughout the end-of-month volume surge, giving us comfortable headroom for Q2 growth.",
            "billing export reconciliation scripts matched ninety-nine point six percent of linehaul invoices automatically, flagging only manual detention adjustments for review.",
            "dashboard pagination queries dropped from four hundred milliseconds to thirty-five milliseconds after adding a composite index on dispatch date and corridor code.",
        ],
        "followups": [
            "Dispatch leads will appreciate seeing fewer manual dimension fixes in the morning queue.",
            "Nice improvement on dashboard pagination—brokers notice immediately when the table snaps open.",
            "Let's keep those replay tests running nightly so idempotency regressions never sneak in.",
            "Good to know the retry queue absorbed the weekend carrier maintenance window cleanly.",
            "Makes sense to keep corridor transit estimates calibrated every month as seasonal volume shifts.",
            "I will capture those broker documentation notes for the next portal release changelog.",
        ],
        "topics": [
            ("Broker Portal Throughput & Indexing", [
                "Observed stable gateway latency during Monday morning broker quoting peaks.",
                "Noted query speedup on dispatch table pagination after composite index tuning.",
                "Reviewed accessorial filter usage for liftgate and appointment delivery options.",
                "Checked worker queue depth headroom during end-of-month shipping surges.",
                "Verified error message clarity for malformed pallet dimension inputs.",
                "Reviewed broker onboarding docs and example payload formatting.",
            ]),
            ("Carrier Webhook Resilience & Replay Testing", [
                "Reviewed automatic retry queue drain behavior during carrier maintenance windows.",
                "Verified idempotency of duplicate shipment status webhooks in staging replay runs.",
                "Checked alerting thresholds for delayed tracking updates across regional corridors.",
                "Logged maintenance task to archive resolved dead-letter test fixtures.",
                "Reviewed structured logging fields used by on-call engineers during triage.",
                "Confirmed synthetic corridor test datasets cover multi-stop route variations.",
            ]),
            ("Corridor Transit & Invoice Reconciliation", [
                "Reviewed dry-van transit-time accuracy against realized delivery timestamps.",
                "Observed high automatic match rates on linehaul billing export reconciliation.",
                "Discussed manual detention adjustment review flow with the operations desk.",
                "Reviewed cross-dock cut-off notice clarity across Northeast and Midwest hubs.",
                "Tracked reduction in manual dispatcher corrections after input validation updates.",
                "Noted quarterly schedule for refreshing seasonal corridor capacity tables.",
            ]),
        ],
    },
    "robotics": {
        "openers": [
            "Walking through the hardware-in-the-loop lab bench results from this week,",
            "Looking at the developer portal analytics and quickstart completion funnel,",
            "From the firmware release engineering standup earlier today,",
            "Reviewing the integration test matrix across our supported edge compute images,",
            "Sharing notes from the field applications engineering walkthrough yesterday,",
            "Checking build artifact sizes and container pull times on the CI runners,",
        ],
        "bodies": [
            "calibration routine repeatability stayed within sub-millimeter tolerances across twelve hours of continuous pick-and-place bench cycles in the test cell.",
            "developer quickstart guides saw higher completion rates after we added copyable terminal snippets with explicit environment diagnostics and expected output.",
            "CI wheel caching trimmed average pull-request build times from nine minutes down to under three minutes across Linux desktop and edge targets.",
            "kinematics simulation fixtures caught a subtle joint-limit boundary warning during edge-case trajectory planning before firmware packaging began.",
            "field engineers appreciated having a single offline diagnostic bundle command that collects sensor health counters without requiring external internet access.",
            "versioned API changelog entries now link directly to migration examples so integrators upgrading across minor releases can verify breaking-change notes quickly.",
            "thermal throttling stress tests on the compact enclosure showed stable frame rates once the passive heatsink mounting torque was standardized.",
            "documentation search queries highlighted strong developer interest in error recovery callbacks and deterministic replay logs for vision pipelines.",
            "automated linting on code examples ensures every snippet published in the developer guide parses cleanly against the latest client package version.",
            "hardware lab scheduling for the upcoming trade-show demo crate is on track, with spare power supplies and Ethernet switches already inventoried.",
        ],
        "followups": [
            "Cutting CI turnaround to under three minutes makes iterating on simulation tests way smoother.",
            "Field teams love offline diagnostics—factory floors rarely allow outbound internet access.",
            "Great catch by the kinematics simulator; catching boundary warnings in software is far cheaper than on the bench.",
            "Let's make sure the snippet linter stays mandatory before every documentation deploy.",
            "Having spare demo cables and switches inventoried early avoids last-minute scramble before shipping.",
            "Appreciate the thorough lab report; let's fold the thermal notes into the hardware integration appendix.",
        ],
        "topics": [
            ("Hardware-in-the-Loop Bench Stability", [
                "Reviewed twelve-hour continuous pick-and-place repeatability logs from the test cell.",
                "Observed stable thermal profiles under standardized passive heatsink mounting.",
                "Verified kinematics simulation fixtures catch joint-limit boundary warnings early.",
                "Reviewed offline diagnostic bundle fields collected by field applications engineers.",
                "Checked spare cable, switch, and power supply inventory for demo crate packing.",
                "Logged bench calibration baseline metrics for the upcoming minor release notes.",
            ]),
            ("Developer Portal & Example Verification", [
                "Reviewed developer quickstart completion funnel after adding expected output blocks.",
                "Verified automated syntax and import linting across published code snippets.",
                "Reviewed developer search queries around error recovery callbacks and replay logs.",
                "Checked versioned changelog links for minor-release upgrade guides.",
                "Noted cleanup pass on outdated architecture diagrams in the reference appendix.",
                "Confirmed all example scripts run strictly against local loopback simulators.",
            ]),
            ("CI Build Pipeline & Packaging", [
                "Observed build time reduction from 9 minutes to under 3 minutes via wheel caching.",
                "Reviewed build matrix stability across desktop Linux and edge container targets.",
                "Checked artifact checksums and deterministic packaging steps in release dry runs.",
                "Verified container layer sizes stayed within field deployment bandwidth budgets.",
                "Reviewed issue triage labels separating firmware, simulator, and docs workstreams.",
                "Noted quarterly runner image refresh window scheduled after the demo milestone.",
            ]),
        ],
    },
    "internal": {
        "openers": [
            "Looking across our internal engineering hygiene board for this sprint,",
            "Reviewing the weekly workspace tooling metrics and local test runtimes,",
            "From our team retrospective on deterministic builds and reproducible evals,",
            "Walking through the shared fixture maintenance checklist with the core team,",
            "Checking our documentation review cadence across active client playbooks,",
            "Sharing a quick update on local developer environment setup times,",
        ],
        "bodies": [
            "zero-dependency Python standard library scripts kept onboarding friction near zero—new contributors cloned the repo and ran the full test suite in under twenty seconds.",
            "strictly local evaluation pipelines made it straightforward to iterate on ranking weights and card formatting without worrying about API rate limits or data leakage.",
            "automated privacy scanning caught accidental real-looking placeholder phone strings during a dry run, reinforcing why deterministic synthetic generators matter.",
            "splitting unit tests from end-to-end schema contract checks kept feedback loops snappy while still guarding every output artifact against regressions.",
            "reviewing compact CLI output formatting confirmed that short tabular summaries cut context window overhead dramatically compared to raw JSON dumps.",
            "fixture regeneration scripts produced byte-for-byte identical outputs across developer laptops after pinning random seeds and sorting all dictionary keys.",
            "team notes highlighted the value of keeping raw exports immutable so experiments can be compared cleanly against a frozen baseline over time.",
            "documentation reviews focused on keeping quickstart examples honest, copy-pasteable, and aligned with actual CLI flags and exit codes.",
            "benchmark tables now report median and average latency alongside token counts so regressions in either speed or verbosity stand out immediately.",
            "weekly backlog grooming trimmed two speculative helper scripts in favor of keeping the core CLI surface small, predictable, and easy to audit.",
        ],
        "followups": [
            "Keeping the core surface zero-dependency continues to pay off every time we test on a fresh machine.",
            "Byte-for-byte determinism makes code review diffs effortless to verify.",
            "Agreed—keeping raw archives untouched gives us a trustworthy baseline for every format iteration.",
            "Let's keep the privacy scanner in every pre-release checklist alongside the schema validator.",
            "Simple, predictable CLI defaults beat clever flags every single time.",
            "Good retrospective—let's keep next sprint focused on polish and realistic benchmark coverage.",
        ],
        "topics": [
            ("Developer Onboarding & Zero-Dependency Core", [
                "Observed sub-20-second clone-to-green-tests experience using Python stdlib only.",
                "Reviewed CLI flag ergonomics and compact default output formatting.",
                "Audited quickstart commands to verify exact alignment with current help text.",
                "Trimmed speculative helper utilities to keep the core codebase small and auditable.",
                "Reviewed exit code consistency across validation and lookup commands.",
                "Documented reproducible local build steps for contributor reviews.",
            ]),
            ("Determinism & Fixture Hygiene", [
                "Verified seeded synthetic generators reproduce byte-identical output trees across machines.",
                "Reviewed sorting invariants across index tables, manifests, and SQLite inserts.",
                "Checked privacy scanner coverage against synthetic fixtures and generated docs.",
                "Reviewed separation of unit tests and output-contract schema validation tests.",
                "Verified immutable raw corpus handling so baseline comparisons stay trustworthy.",
                "Noted routine review of fixture word counts and timestamp spans.",
            ]),
            ("Benchmarking & Output Ergonomics", [
                "Reviewed token-estimation methodology and latency reporting across call lengths.",
                "Checked default card truncation limits to preserve decisions and quotes cleanly.",
                "Reviewed next-step CLI hint lines for clarity and minimal token footprint.",
                "Compared BM25 and local hybrid retrieval behavior on phrasing-variant queries.",
                "Verified evaluation harness produces clean aggregate markdown and JSON tables.",
                "Summarized next-sprint polish items for benchmark documentation.",
            ]),
        ],
    },
}


def _hms(sec: int) -> str:
    h, rem = divmod(sec, 3600)
    m, s = divmod(rem, 60)
    return f"{h:02d}:{m:02d}:{s:02d}"


def _bullet(share_id: str, sec: int, text: str) -> str:
    return f"[{text}](https://fathom.video/share/{share_id}?tab=summary&timestamp={sec}.0)"


def _end_time_for_duration(duration_min: int) -> str:
    total_min = 17 * 60 + duration_min
    h, m = divmod(total_min, 60)
    return f"{h:02d}:{m:02d}:00Z"


def _generate_realistic_turns_and_extra_topics(
    spec: dict[str, Any],
    duration_min: int,
    theme: str,
    email_map: dict[str, str],
) -> tuple[list[dict[str, Any]], list[tuple[str, list[tuple[int, str]]]]]:
    """Deterministically populate full 30/60/90-min transcript at ~140 wpm + matching summary topics."""
    rid = spec["id"]
    rng = random.Random(GENERATOR_SEED + rid)
    pool = _THEME_PHRASES[theme]
    speakers = [inv["name"] for inv in spec["invitees"]]
    total_sec = duration_min * 60

    # Protected intervals around anchor transcript blocks so anchor timestamps & text stay exact
    anchor_turns: list[tuple[int, dict[str, Any]]] = []
    protected: list[tuple[int, int]] = [(0, 18), (total_sec - 15, total_sec + 30)]
    anchor_words = 0

    for sec, speaker, sentences in spec["transcript_blocks"]:
        cur = sec
        for sent in sentences:
            anchor_words += len(sent.split())
            anchor_turns.append(
                (
                    cur,
                    {
                        "speaker": {
                            "display_name": speaker,
                            "matched_calendar_invitee_email": email_map.get(speaker),
                        },
                        "text": sent,
                        "timestamp": _hms(cur),
                    },
                )
            )
            cur += 5
        protected.append((sec - 10, cur + 8))

    def _is_protected(ts: int) -> bool:
        return any(lo <= ts <= hi for lo, hi in protected)

    # Target ~140 wpm total spoken words (within 4-4.5k / 8-9k / 12-13.5k words)
    target_words = int(duration_min * TARGET_WPM)
    filler_words_needed = max(0, target_words - anchor_words - 35)

    # Collect available timeline slots evenly distributed across the full call
    usable_secs = [t for t in range(20, total_sec - 18) if not _is_protected(t)]
    filler_turns: list[tuple[int, dict[str, Any]]] = []
    words_added = 0
    speaker_idx = 0
    cycle = 0

    # Build rich multi-sentence turns first, then assign strictly monotonic timestamps across usable_secs
    pending_exchanges: list[tuple[str, list[str]]] = []
    while words_added < filler_words_needed:
        sp_main = speakers[speaker_idx % len(speakers)]
        sp_resp = speakers[(speaker_idx + 1) % len(speakers)]
        speaker_idx += 1

        opener = pool["openers"][(cycle + rng.randrange(len(pool["openers"]))) % len(pool["openers"])]
        body1 = pool["bodies"][(cycle * 3 + rng.randrange(len(pool["bodies"]))) % len(pool["bodies"])]
        body2 = pool["bodies"][(cycle * 3 + 1 + rng.randrange(len(pool["bodies"]))) % len(pool["bodies"])]
        followup = pool["followups"][(cycle + rng.randrange(len(pool["followups"]))) % len(pool["followups"])]
        cycle += 1

        u1 = f"{opener} {body1}"
        u2 = f"On top of that, {body2}"
        pending_exchanges.append((sp_main, [u1, u2]))
        words_added += len(u1.split()) + len(u2.split())

        if words_added < filler_words_needed:
            pending_exchanges.append((sp_resp, [followup]))
            words_added += len(followup.split())

    total_utterances = sum(len(utts) for _, utts in pending_exchanges)
    if total_utterances > 0 and usable_secs:
        step = max(1, len(usable_secs) / total_utterances)
        pos = 0.0
        for sp, utts in pending_exchanges:
            for utt in utts:
                idx = min(len(usable_secs) - 1, int(pos))
                ts = usable_secs[idx]
                filler_turns.append(
                    (
                        ts,
                        {
                            "speaker": {
                                "display_name": sp,
                                "matched_calendar_invitee_email": email_map.get(sp),
                            },
                            "text": utt,
                            "timestamp": _hms(ts),
                        },
                    )
                )
                pos += step

    # Opening & wrap-up turns
    s0 = speakers[0]
    s1 = speakers[-1]
    bookends: list[tuple[int, dict[str, Any]]] = [
        (2, {"speaker": {"display_name": s0, "matched_calendar_invitee_email": email_map[s0]}, "text": "Hey everyone, thanks for hopping on.", "timestamp": "00:00:02"}),
        (5, {"speaker": {"display_name": s0, "matched_calendar_invitee_email": email_map[s0]}, "text": "Can you hear me alright?", "timestamp": "00:00:05"}),
        (8, {"speaker": {"display_name": s1, "matched_calendar_invitee_email": email_map[s1]}, "text": "Loud and clear.", "timestamp": "00:00:08"}),
        (11, {"speaker": {"display_name": s1, "matched_calendar_invitee_email": email_map[s1]}, "text": "Let me pull up the agenda doc so we stay on track.", "timestamp": "00:00:11"}),
        (total_sec - 12, {"speaker": {"display_name": s0, "matched_calendar_invitee_email": email_map[s0]}, "text": "Awesome, I think we have everything captured cleanly.", "timestamp": _hms(total_sec - 12)}),
        (total_sec - 6, {"speaker": {"display_name": s1, "matched_calendar_invitee_email": email_map[s1]}, "text": "Great, talk next week.", "timestamp": _hms(total_sec - 6)}),
    ]

    all_turns = sorted(bookends + anchor_turns + filler_turns, key=lambda pair: pair[0])
    ordered_turns = [t for _, t in all_turns]

    # Build length-proportional extra summary topics (3 for 30m, 6 for 60m, 9 for 90m)
    extra_topic_count = duration_min // 10  # 3, 6, or 9
    bullets_per_topic = 4 if duration_min == 30 else (5 if duration_min == 60 else 6)
    base_topics = pool["topics"]
    extra_topics: list[tuple[str, list[tuple[int, str]]]] = []

    for i in range(extra_topic_count):
        base_name, base_bullets = base_topics[i % len(base_topics)]
        pass_num = (i // len(base_topics)) + 1
        t_name = base_name if pass_num == 1 else f"{base_name} (Part {pass_num})"
        items: list[tuple[int, str]] = []
        for b_idx in range(bullets_per_topic):
            frac = (i * bullets_per_topic + b_idx + 1) / (extra_topic_count * bullets_per_topic + 2)
            ts = max(30, min(total_sec - 30, int(frac * total_sec)))
            text = base_bullets[(b_idx + i) % len(base_bullets)]
            items.append((ts, text))
        extra_topics.append((t_name, items))

    return ordered_turns, extra_topics


def _build_meeting_payload(spec: dict[str, Any]) -> tuple[dict[str, Any], dict[str, Any], dict[str, Any]]:
    rid = spec["id"]
    duration_min, theme = MEETING_CONDITIONS[rid]
    share_id = f"SYNTH_{rid}_TOKEN"
    date = spec["date"]
    start_t = spec.get("start_time", "17:00:00Z")
    end_t = _end_time_for_duration(duration_min)
    has_ext = any(i["is_external"] for i in spec["invitees"])

    meeting = {
        "title": spec["title"],
        "meeting_title": spec["title"],
        "meeting_type": spec.get("meeting_type", "Client Calls" if has_ext else None),
        "url": f"https://fathom.video/calls/SYNTH_{rid}",
        "meeting_url": f"https://meet.example.test/synth-{rid}",
        "created_at": f"{date}T{end_t}",
        "scheduled_start_time": f"{date}T{start_t}",
        "scheduled_end_time": f"{date}T{end_t}",
        "recording_id": rid,
        "recording_start_time": f"{date}T{start_t}",
        "recording_end_time": f"{date}T{end_t}",
        "calendar_invitees_domains_type": "one_or_more_external" if has_ext else "only_internal",
        "shared_with": "no_teams",
        "transcript": None,
        "transcript_language": "en",
        "default_summary": None,
        "action_items": None,
        "highlights": None,
        "calendar_invitees": spec["invitees"],
        "recorded_by": {
            "name": "Devon Brooks",
            "email": "devon@studio-alpha.test",
            "email_domain": "studio-alpha.test",
            "team": "Strategy",
        },
        "share_url": f"https://fathom.video/share/{share_id}",
        "crm_matches": None,
    }

    email_map = {inv["name"]: inv["email"] for inv in spec["invitees"]}
    raw_turns, extra_topics = _generate_realistic_turns_and_extra_topics(
        spec, duration_min=duration_min, theme=theme, email_map=email_map
    )

    md_lines = [
        "## Meeting Purpose",
        "",
        _bullet(share_id, 95, spec["purpose"]),
        "",
        "## Key Takeaways",
        "",
    ]
    for sec, txt in spec["takeaways"]:
        md_lines.append(f"  - {_bullet(share_id, sec, txt)}")
    md_lines.extend(["", "## Topics", ""])
    for topic_name, items in list(spec["topics"]) + extra_topics:
        md_lines.append(f"### {topic_name}")
        md_lines.append("")
        for sec, txt in items:
            md_lines.append(f"  - {_bullet(share_id, sec, txt)}")
        md_lines.append("")
    md_lines.extend(["## Next Steps", ""])
    for owner, items in spec["next_steps"]:
        first_sec = items[0][0]
        md_lines.append(f"  - {_bullet(share_id, first_sec, f'**{owner}:**')}")
        for sec, txt in items:
            md_lines.append(f"      - {_bullet(share_id, sec, txt)}")

    summary = {
        "summary": {
            "template_name": "Enhanced",
            "markdown_formatted": "\n".join(md_lines) + "\n",
        }
    }

    transcript = {"transcript": raw_turns}
    return meeting, summary, transcript


def _inv(name: str, email: str, ext: bool) -> dict[str, Any]:
    return {
        "name": name,
        "email": email,
        "email_domain": email.split("@")[1],
        "is_external": ext,
        "matched_speaker_display_name": name,
    }


DEVON = _inv("Devon Brooks", "devon@studio-alpha.test", False)
PRIYA = _inv("Priya Nair", "priya@studio-alpha.test", False)
CALEB = _inv("Caleb Wu", "caleb@studio-alpha.test", False)

MAYA = _inv("Maya Lin", "maya@northwind-roasters.test", True)
OWEN = _inv("Owen Mercer", "owen@northwind-roasters.test", True)
HANNAH = _inv("Hannah Ortiz", "hannah@cedarline-health.test", True)
SAMIR = _inv("Samir Patel", "samir@harborlight-logistics.test", True)
TESSA = _inv("Tessa Reid", "tessa@kestrel-robotics.test", True)

SYNTHETIC_MEETINGS: list[dict[str, Any]] = [
    {
        "id": 900001,
        "date": "2026-01-08",
        "title": "Northwind Roasters | Q1 Checkout & Subscription Kickoff",
        "invitees": [MAYA, OWEN, DEVON, PRIYA],
        "purpose": "Align on Northwind Roasters' Q1 checkout architecture and subscription retention roadmap.",
        "takeaways": [
            (320, "**Checkout Decision:** Decided to migrate the storefront checkout from LegacyCart to Stripe Checkout by February 14."),
            (780, "**Subscription Churn:** Churn spiked to 9.4% after shipping delays in December; adding a pause-delivery button is top priority."),
            (1340, "**Budget Cap:** Maya confirmed a $18,000 Q1 implementation ceiling covering checkout and onboarding flows."),
        ],
        "topics": [
            ("Checkout Migration", [
                (320, "Agreed to retire LegacyCart and move all subscription checkouts onto Stripe Checkout."),
                (490, "Owen will export historical subscriber tokens from the legacy gateway for testing."),
            ]),
            ("Retention & Lifecycle Flows", [
                (780, "Priya proposed a 3-step pause-or-swap cadence before full cancellation."),
            ]),
        ],
        "next_steps": [
            ("Maya Lin", [
                (1340, "Deliver updated wholesale SKU price sheet and Stripe merchant credentials by January 15."),
            ]),
            ("Devon Brooks", [
                (1520, "Draft the Stripe Checkout migration runbook and rollback checklist."),
            ]),
        ],
        "transcript_blocks": [
            (315, "Maya Lin", [
                "We have been nursing LegacyCart for two years and the mobile drop-off is brutal.",
                "Let's officially decide to migrate to Stripe Checkout and lock February 14 as our launch target.",
            ]),
            (485, "Owen Mercer", [
                "I can pull the tokenized subscriber table from the old vault this week.",
                "Just make sure staging never charges live cards during replay.",
            ]),
            (775, "Priya Nair", [
                "December churn hit 9.4 percent mostly because folks could not skip a bag before holiday travel.",
                "Adding a one-click pause-delivery button should recover at least a third of those cancels.",
            ]),
            (1335, "Maya Lin", [
                "I will send over the updated SKU price sheet and Stripe merchant credentials by January 15.",
                "And to be crystal clear on budget, our Q1 cap is eighteen thousand dollars all-in.",
            ]),
            (1515, "Devon Brooks", [
                "Got it. I will write up the migration runbook and rollback checklist before our next sync.",
            ]),
        ],
    },
    {
        "id": 900002,
        "date": "2026-01-19",
        "title": "Cedarline Health | HIPAA Analytics & Attribution Audit",
        "invitees": [HANNAH, DEVON, CALEB],
        "purpose": "Audit Cedarline Health's paid search conversion tracking under strict HIPAA privacy rules.",
        "takeaways": [
            (410, "**Server-Side Tracking:** Decided to route all conversion telemetry through a BAA-covered server-side GTM container on Snowplow."),
            (920, "**Meta Pixel Removal:** Approved immediate removal of client-side Meta Pixel from all patient intake pages."),
            (1480, "**Timeline Commitment:** Hannah committed to legal sign-off on the Snowplow BAA by January 28."),
        ],
        "topics": [
            ("Privacy Compliance", [
                (410, "Client-side trackers risk leaking URL query parameters containing appointment specialty codes."),
                (920, "Caleb verified that stripping query strings and hashing click IDs server-side satisfies compliance."),
            ]),
        ],
        "next_steps": [
            ("Hannah Ortiz", [
                (1480, "Secure legal sign-off on the Snowplow BAA and share the signed PDF by January 28."),
            ]),
            ("Caleb Wu", [
                (1640, "Remove the client-side Meta Pixel from patient intake templates and verify zero third-party beacons."),
            ]),
        ],
        "transcript_blocks": [
            (405, "Caleb Wu", [
                "Right now the browser pixel sees the intake URL path which exposes clinic specialty.",
                "Moving to a BAA-covered server-side GTM container on Snowplow eliminates that exposure completely.",
            ]),
            (915, "Hannah Ortiz", [
                "Agreed. Please strip the client-side Meta Pixel from every patient intake page immediately.",
                "Compliance cannot afford another audit flag this quarter.",
            ]),
            (1475, "Hannah Ortiz", [
                "I commit to getting general counsel to sign the Snowplow BAA by January 28 and sending you the PDF.",
            ]),
            (1635, "Caleb Wu", [
                "Perfect, I will remove the intake pixel today and run a network trace to prove zero beacons fire.",
            ]),
        ],
    },
    {
        "id": 900003,
        "date": "2026-01-27",
        "title": "Harborlight Logistics | Freight Quote Portal Discovery",
        "invitees": [SAMIR, DEVON, PRIYA],
        "purpose": "Scope improvements to Harborlight Logistics' self-serve LTL freight quoting portal.",
        "takeaways": [
            (280, "**Rate Engine Bottleneck:** Quoting latency averages 14 seconds because carrier APIs are called sequentially."),
            (860, "**Caching Strategy:** Decided to introduce a 15-minute Redis rate cache for top 200 lane pairs."),
            (1310, "**Pilot Scope:** Samir agreed to supply 90 days of anonymized lane-quote logs by February 3."),
        ],
        "topics": [
            ("Carrier API Parallelism", [
                (280, "Parallelizing the 6 regional carrier lookups cuts p95 quote time from 14s to under 2.5s."),
                (860, "Redis 15-minute lane caching covers 68% of repeat broker requests."),
            ]),
        ],
        "next_steps": [
            ("Samir Patel", [
                (1310, "Export 90 days of anonymized lane-quote logs to the shared S3 bucket by February 3."),
            ]),
            ("Devon Brooks", [
                (1490, "Benchmark parallel carrier API fan-out on staging with synthetic rate payloads."),
            ]),
        ],
        "transcript_blocks": [
            (275, "Samir Patel", [
                "Brokers abandon our quote widget because waiting fourteen seconds for six LTL carriers feels broken.",
                "Every single carrier lookup currently runs sequentially one after another.",
            ]),
            (855, "Devon Brooks", [
                "If we parallelize the six calls and put a fifteen-minute Redis cache on your top two hundred lane pairs, we cut p95 under two and a half seconds.",
                "Are we aligned on starting with Redis lane caching in phase one?",
            ]),
            (880, "Samir Patel", [
                "Yes, let's lock in the fifteen-minute Redis cache for the top two hundred lanes.",
            ]),
            (1305, "Samir Patel", [
                "I will upload ninety days of anonymized lane-quote logs to the bucket by February 3.",
            ]),
        ],
    },
    {
        "id": 900004,
        "date": "2026-02-04",
        "title": "Northwind Roasters | Stripe Checkout Staging QA",
        "invitees": [MAYA, OWEN, DEVON],
        "purpose": "Review staging QA findings ahead of Northwind Roasters' Stripe Checkout cutover.",
        "takeaways": [
            (350, "**Tax Rounding Bug:** Discovered a 1-cent tax rounding mismatch on bundled espresso gift boxes in staging."),
            (740, "**Launch Slippage Decision:** Agreed to push the Stripe Checkout go-live from February 14 to February 20 to soak-test tax calculations."),
            (1190, "**Promo Code Parity:** Owen confirmed all 12 legacy ambassador coupon codes migrated cleanly."),
        ],
        "topics": [
            ("Staging QA & Cutover Date", [
                (350, "Bundle line-item rounding differed from Avalara tax engine by one cent on multi-item orders."),
                (740, "Decided to move cutover to February 20 so finance can reconcile 48 hours of shadow orders."),
            ]),
        ],
        "next_steps": [
            ("Owen Mercer", [
                (1190, "Sign off on Avalara shadow-order reconciliation report by February 16."),
            ]),
            ("Devon Brooks", [
                (1360, "Patch bundle line-item tax rounding and replay 500 historical cart fixtures."),
            ]),
        ],
        "transcript_blocks": [
            (345, "Devon Brooks", [
                "Staging QA caught a one-cent tax rounding drift on bundled espresso gift boxes compared to Avalara.",
            ]),
            (735, "Maya Lin", [
                "Finance hates penny discrepancies in monthly close. Let's push Stripe Checkout go-live from February 14 to February 20.",
                "That gives us a clean forty-eight hour shadow-order soak test.",
            ]),
            (1185, "Owen Mercer", [
                "All twelve ambassador coupon codes passed parity tests. I will sign off on the Avalara reconciliation report by February 16.",
            ]),
        ],
    },
    {
        "id": 900005,
        "date": "2026-02-11",
        "title": "Kestrel Robotics | Developer Docs & SDK Launch Prep",
        "invitees": [TESSA, PRIYA, CALEB],
        "purpose": "Finalize Kestrel Robotics' public Python SDK documentation structure and quickstart guide.",
        "takeaways": [
            (300, "**Docs Stack Decision:** Selected Mintlify over Docusaurus for interactive OpenAPI playgrounds and zero-config search."),
            (840, "**Telemetry Opt-In:** Decided SDK usage telemetry must be strictly opt-in (off by default) for industrial robotics customers."),
            (1260, "**Sample Repo Commitment:** Tessa committed to publishing 3 runnable warehouse-gripper examples by February 24."),
        ],
        "topics": [
            ("Documentation Platform", [
                (300, "Chose Mintlify to cut editorial friction and ship interactive endpoint explorers before RoboCon."),
            ]),
            ("SDK Privacy Posture", [
                (840, "Industrial buyers operate air-gapped factories; telemetry stays disabled unless explicitly enabled."),
            ]),
        ],
        "next_steps": [
            ("Tessa Reid", [
                (1260, "Publish three runnable warehouse-gripper Python examples to the staging repo by February 24."),
            ]),
            ("Priya Nair", [
                (1420, "Write the 5-minute quickstart tutorial and migration guide from SDK v1."),
            ]),
        ],
        "transcript_blocks": [
            (295, "Tessa Reid", [
                "We compared Docusaurus and Mintlify all week, and we are selecting Mintlify so engineers can test endpoints right inside the docs.",
            ]),
            (835, "Tessa Reid", [
                "On telemetry, our factory-floor customers run air-gapped networks. SDK telemetry must be strictly opt-in and off by default.",
            ]),
            (1255, "Tessa Reid", [
                "I will publish three runnable warehouse-gripper Python examples by February 24 so Priya can embed them in the quickstart.",
            ]),
        ],
    },
    {
        "id": 900006,
        "date": "2026-02-18",
        "title": "Internal Weekly | Studio Alpha Tooling & Eval Standards",
        "invitees": [DEVON, PRIYA, CALEB],
        "purpose": "Align internal engineering standards for local-only agent evaluation harnesses.",
        "takeaways": [
            (260, "**Local-Only Rule:** Decided that all benchmark embeddings and indexing over client corpora must run locally with zero hosted vector APIs."),
            (690, "**Eval Threshold:** Approved a minimum 90% strict accuracy bar before shipping any new retrieval format to production."),
        ],
        "topics": [
            ("Privacy & Retrieval Evals", [
                (260, "Zero third-party embedding APIs on private archives; SQLite FTS5 plus local vectors is the baseline."),
                (690, "Every retrieval change must report accuracy, tokens read, tool calls, and p95 latency."),
            ]),
        ],
        "next_steps": [
            ("Caleb Wu", [
                (940, "Automate nightly privacy leak scans across all open-source candidate repositories."),
            ]),
        ],
        "transcript_blocks": [
            (255, "Devon Brooks", [
                "Non-negotiable rule: no private transcript ever leaves local disk for hosted embeddings or cloud search.",
                "We stick to SQLite FTS5 and strictly local vectors.",
            ]),
            (685, "Priya Nair", [
                "Agreed, and let's set a ninety percent strict accuracy bar plus token-reduction reporting before calling any new format ready.",
            ]),
            (935, "Caleb Wu", [
                "I will build an automated leak scanner that cross-checks candidate OSS repos against real client names and emails.",
            ]),
        ],
    },
    {
        "id": 900007,
        "date": "2026-02-23",
        "title": "Cedarline Health | Post-BAA Snowplow Rollout Check-In",
        "invitees": [HANNAH, CALEB, DEVON],
        "purpose": "Confirm Snowplow server-side conversion tracking accuracy after BAA execution.",
        "takeaways": [
            (310, "**Conversion Recovery:** Server-side paid search offline conversions now match EHR booked-visit counts within 1.8%."),
            (790, "**Budget Increase Decision:** Approved raising branded search daily spend from $1,200 to $1,800 starting March 1."),
            (1150, "**Q2 Expansion:** Hannah committed to introducing the dental-clinic division director by March 6."),
        ],
        "topics": [
            ("Attribution Parity", [
                (310, "Zero PHI leaves the HIPAA enclave; only hashed click ID and conversion value transmit to the ad platform."),
            ]),
            ("Paid Search Scaling", [
                (790, "Decided to lift daily branded search budget to $1,800 on March 1."),
            ]),
        ],
        "next_steps": [
            ("Hannah Ortiz", [
                (1150, "Introduce the dental-clinic division director for Q2 tracking scope by March 6."),
            ]),
            ("Caleb Wu", [
                (1310, "Apply the $1,800/day search budget schedule for March 1 and enable anomaly alerts."),
            ]),
        ],
        "transcript_blocks": [
            (305, "Caleb Wu", [
                "The signed Snowplow BAA went live cleanly. Our server-side conversions now match EHR booked visits within one point eight percent.",
            ]),
            (785, "Hannah Ortiz", [
                "Those numbers give leadership confidence. Let's approve raising branded search spend from twelve hundred to eighteen hundred dollars per day on March 1.",
            ]),
            (1145, "Hannah Ortiz", [
                "I will introduce you to our dental-clinic division director by March 6 so we can replicate this setup in Q2.",
            ]),
        ],
    },
    {
        "id": 900008,
        "date": "2026-03-02",
        "title": "Northwind Roasters | Post-Launch Stripe Checkout Retrospective",
        "invitees": [MAYA, OWEN, DEVON, PRIYA],
        "purpose": "Review first 10 days of live Stripe Checkout metrics and plan spring retention tests.",
        "takeaways": [
            (290, "**Checkout Lift:** Mobile checkout conversion climbed from 2.8% to 3.7% (+32% relative lift) since the February 20 launch."),
            (760, "**Pause Button Impact:** Monthly subscription churn fell from 9.4% to 6.1% after shipping the one-click pause-delivery option."),
            (1220, "**Spring Cold-Brew Campaign:** Decided to test SMS early-access drops for active subscribers starting March 20."),
        ],
        "topics": [
            ("Stripe Checkout Results", [
                (290, "Zero Avalara rounding discrepancies across 4,100 live orders since February 20."),
                (760, "One-click pause saved 340 subscriptions in the first ten days."),
            ]),
            ("Spring Cold-Brew Launch", [
                (1220, "Agreed to run an SMS early-access drop on March 20 ahead of general retail launch."),
            ]),
        ],
        "next_steps": [
            ("Maya Lin", [
                (1410, "Approve SMS copy variants and confirm cold-brew concentrate inventory allocation by March 12."),
            ]),
            ("Priya Nair", [
                (1560, "Build the active-subscriber SMS segment and configure attribution UTMs."),
            ]),
        ],
        "transcript_blocks": [
            (285, "Owen Mercer", [
                "Ten days into live Stripe Checkout and mobile conversion jumped from two point eight percent to three point seven percent, with zero Avalara penny drift.",
            ]),
            (755, "Maya Lin", [
                "Even better, the pause-delivery button knocked subscription churn down from nine point four percent to six point one percent.",
            ]),
            (1215, "Maya Lin", [
                "For spring cold brew, let's do an SMS early-access drop for active subscribers on March 20.",
                "I will approve the SMS copy and confirm concentrate inventory by March 12.",
            ]),
        ],
    },
    {
        "id": 900009,
        "date": "2026-03-09",
        "title": "Harborlight Logistics | Redis Lane Cache Live Review",
        "invitees": [SAMIR, DEVON],
        "purpose": "Evaluate production latency after deploying parallel carrier lookups and Redis lane caching.",
        "takeaways": [
            (240, "**Latency Win:** Median LTL quote latency dropped from 14.0s to 1.9s; Redis cache hit rate reached 71%."),
            (710, "**Cache TTL Adjustment:** Decided to shorten Redis cache TTL from 15 minutes to 10 minutes on volatile refrigerated lanes due to fuel surcharge swings."),
            (1140, "**Enterprise SLA:** Samir committed to sharing the enterprise broker SLA draft by March 18."),
        ],
        "topics": [
            ("Production Performance", [
                (240, "Broker quote completion rate rose 24% in the first week after cutting latency below 2 seconds."),
            ]),
            ("Refrigerated Freight Pricing", [
                (710, "Agreed to tighten refrigerated-lane Redis TTL to 10 minutes to prevent stale fuel surcharges."),
            ]),
        ],
        "next_steps": [
            ("Samir Patel", [
                (1140, "Share the enterprise broker SLA draft and top-10 reefer carrier contract terms by March 18."),
            ]),
            ("Devon Brooks", [
                (1290, "Split Redis TTL config into 10-minute reefer tier and 15-minute dry-van tier."),
            ]),
        ],
        "transcript_blocks": [
            (235, "Samir Patel", [
                "Brokers noticed immediately—quote latency dropped from fourteen seconds down to one point nine seconds and our Redis cache hit rate is seventy-one percent.",
            ]),
            (705, "Samir Patel", [
                "One wrinkle: fuel surcharges on refrigerated lanes move fast. Let's cut the Redis TTL from fifteen minutes down to ten minutes for reefer lanes.",
            ]),
            (1135, "Samir Patel", [
                "I will send over our enterprise broker SLA draft and reefer carrier terms by March 18.",
            ]),
        ],
    },
    {
        "id": 900010,
        "date": "2026-03-16",
        "title": "Kestrel Robotics | Pre-RoboCon SDK Readiness Review",
        "invitees": [TESSA, PRIYA, CALEB],
        "purpose": "Verify Mintlify docs portal, Python SDK v2 wheels, and RoboCon demo readiness.",
        "takeaways": [
            (330, "**SDK v2 Freeze:** Decided to freeze Python SDK v2.0.0 API surface on March 19 and cut PyPI release candidate rc1."),
            (820, "**Arm64 Wheel Gap:** Discovered missing Linux ARM64 manylinux wheels for Jetson Orin robotics boards."),
            (1210, "**Hardware Loan:** Tessa committed to shipping a Jetson Orin test kit to Caleb by March 20."),
        ],
        "topics": [
            ("Release Freeze & Packaging", [
                (330, "Agreed to freeze SDK v2.0.0 public methods on March 19 ahead of RoboCon."),
                (820, "Caleb will add QEMU/ARM64 GitHub Actions wheel builds for Jetson Orin."),
            ]),
        ],
        "next_steps": [
            ("Tessa Reid", [
                (1210, "Overnight a Jetson Orin developer kit and gripper firmware image to Caleb by March 20."),
            ]),
            ("Caleb Wu", [
                (1380, "Add Linux ARM64 wheel builds to CI and verify installation on Jetson Orin."),
            ]),
        ],
        "transcript_blocks": [
            (325, "Tessa Reid", [
                "The Mintlify portal looks super sharp. Let's freeze the Python SDK 2.0 API on March 19 and tag rc1 on PyPI.",
            ]),
            (815, "Caleb Wu", [
                "One blocker: we are missing Linux ARM64 wheels, so anyone installing on a Jetson Orin board hits a source-compile error.",
            ]),
            (1205, "Tessa Reid", [
                "I will overnight a Jetson Orin test kit with our latest gripper firmware to you by March 20.",
            ]),
        ],
    },
    {
        "id": 900011,
        "date": "2026-03-23",
        "title": "Cedarline Health | Dental Division Q2 Kickoff",
        "invitees": [HANNAH, DEVON, CALEB],
        "purpose": "Kick off HIPAA-compliant Snowplow tracking expansion across 14 Cedarline dental clinics.",
        "takeaways": [
            (290, "**Multi-Clinic Rollout:** Decided to onboard 4 pilot dental clinics first in April before rolling out the remaining 10 in May."),
            (740, "**Call Tracking Decision:** Selected CallRail HIPAA tier with dynamic number insertion routed through server-side webhooks."),
            (1180, "**Access Commitment:** Hannah committed to provisioning staging EHR sandbox credentials for the 4 pilot clinics by March 30."),
        ],
        "topics": [
            ("Phased Clinic Rollout", [
                (290, "Agreed on a 4-clinic April pilot to validate appointment-type mapping before full 14-clinic launch."),
            ]),
            ("HIPAA Call Attribution", [
                (740, "Decided on CallRail HIPAA tier with server-side webhook ingestion into Snowplow."),
            ]),
        ],
        "next_steps": [
            ("Hannah Ortiz", [
                (1180, "Provision staging EHR sandbox credentials for the four pilot dental clinics by March 30."),
            ]),
            ("Devon Brooks", [
                (1320, "Publish the 4-clinic pilot QA checklist and CallRail webhook schema."),
            ]),
        ],
        "transcript_blocks": [
            (285, "Hannah Ortiz", [
                "Rather than flipping all fourteen dental clinics at once, let's onboard four pilot clinics in April and the remaining ten in May.",
            ]),
            (735, "Devon Brooks", [
                "For phone bookings, CallRail's HIPAA tier with server-side webhooks plugs straight into our existing Snowplow pipeline.",
            ]),
            (750, "Hannah Ortiz", [
                "Sounds great—let's go with CallRail HIPAA tier.",
            ]),
            (1175, "Hannah Ortiz", [
                "I will provision staging EHR sandbox credentials for the four pilot clinics by March 30.",
            ]),
        ],
    },
    {
        "id": 900012,
        "date": "2026-03-27",
        "title": "Harborlight Logistics | Q2 Carrier EDI & Rate Cache Roadmap",
        "invitees": [SAMIR, DEVON, PRIYA],
        "purpose": "Plan Q2 EDI 204 tender automation and review refrigerated Redis lane cache stability.",
        "takeaways": [
            (270, "**Reefer Cache Verified:** The 10-minute Redis TTL cut refrigerated surcharge discrepancies to zero across 1,900 quotes."),
            (790, "**EDI 204 Decision:** Decided to build native EDI 204 load-tender generation instead of paying $4,200/mo for a third-party VAN broker."),
            (1240, "**Carrier Pilot:** Samir committed to lining up two Midwest dry-van carriers for EDI 204 testing by April 7."),
        ],
        "topics": [
            ("Redis Rate Cache Follow-Up", [
                (270, "Refrigerated 10-minute TTL eliminated stale fuel surcharges while keeping overall cache hit rate at 67%."),
            ]),
            ("EDI 204 Load Tender Automation", [
                (790, "Building native EDI 204 saves $50,400 annually compared to the legacy VAN vendor."),
            ]),
        ],
        "next_steps": [
            ("Samir Patel", [
                (1240, "Line up two Midwest dry-van carriers with AS2 test endpoints by April 7."),
            ]),
            ("Devon Brooks", [
                (1390, "Draft the EDI 204 parser/serializer specification and AS2 signing test harness."),
            ]),
        ],
        "transcript_blocks": [
            (265, "Samir Patel", [
                "Quick update on the Redis lane cache: tightening reefer TTL to ten minutes brought surcharge mismatches down to literally zero across nineteen hundred quotes.",
            ]),
            (785, "Samir Patel", [
                "For Q2, we decided to build native EDI 204 load-tender generation in-house instead of paying forty-two hundred dollars a month to the VAN broker.",
            ]),
            (1235, "Samir Patel", [
                "I will line up two Midwest dry-van carriers with AS2 test endpoints by April 7 so we can run live end-to-end tests.",
            ]),
        ],
    },
]


def main() -> None:
    for spec in SYNTHETIC_MEETINGS:
        mdir = FIXTURES_ROOT / str(spec["id"])
        mdir.mkdir(parents=True, exist_ok=True)
        meeting, summary, transcript = _build_meeting_payload(spec)
        (mdir / "meeting.json").write_text(json.dumps(meeting, indent=2) + "\n", encoding="utf-8")
        (mdir / "summary.json").write_text(json.dumps(summary, indent=2) + "\n", encoding="utf-8")
        (mdir / "transcript.json").write_text(json.dumps(transcript, indent=2) + "\n", encoding="utf-8")
    print(f"Generated {len(SYNTHETIC_MEETINGS)} synthetic meetings under {FIXTURES_ROOT}")


if __name__ == "__main__":
    main()
