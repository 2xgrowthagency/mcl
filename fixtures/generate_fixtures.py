#!/usr/bin/env python3
"""Generate 12 100% synthetic Fathom-format fixture meetings for testing and evals.

All people, companies, domains (*.test), URLs (SYNTH_*), and transcripts are
completely fictional.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

FIXTURES_ROOT = Path(__file__).resolve().parent / "corpus" / "2026"


def _hms(sec: int) -> str:
    h, rem = divmod(sec, 3600)
    m, s = divmod(rem, 60)
    return f"{h:02d}:{m:02d}:{s:02d}"


def _bullet(share_id: str, sec: int, text: str) -> str:
    return f"[{text}](https://fathom.video/share/{share_id}?tab=summary&timestamp={sec}.0)"


def _build_meeting_payload(spec: dict[str, Any]) -> tuple[dict[str, Any], dict[str, Any], dict[str, Any]]:
    rid = spec["id"]
    share_id = f"SYNTH_{rid}_TOKEN"
    date = spec["date"]
    start_t = spec.get("start_time", "17:00:00Z")
    end_t = spec.get("end_time", "17:45:00Z")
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
    for topic_name, items in spec["topics"]:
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

    # Build realistic multi-utterance transcript (including short backchannels and split utterances)
    email_map = {inv["name"]: inv["email"] for inv in spec["invitees"]}
    raw_turns: list[dict[str, Any]] = []
    # Opening greetings
    s0 = spec["invitees"][0]["name"]
    s1 = spec["invitees"][-1]["name"]
    raw_turns.extend([
        {"speaker": {"display_name": s0, "matched_calendar_invitee_email": email_map[s0]}, "text": "Hey everyone, thanks for hopping on.", "timestamp": "00:00:02"},
        {"speaker": {"display_name": s0, "matched_calendar_invitee_email": email_map[s0]}, "text": "Can you hear me alright?", "timestamp": "00:00:05"},
        {"speaker": {"display_name": s1, "matched_calendar_invitee_email": email_map[s1]}, "text": "Loud and clear.", "timestamp": "00:00:08"},
        {"speaker": {"display_name": s1, "matched_calendar_invitee_email": email_map[s1]}, "text": "Let me pull up the agenda doc so we stay on track.", "timestamp": "00:00:11"},
    ])
    for sec, speaker, sentences in spec["transcript_blocks"]:
        cur = sec
        for sent in sentences:
            raw_turns.append(
                {
                    "speaker": {
                        "display_name": speaker,
                        "matched_calendar_invitee_email": email_map.get(speaker),
                    },
                    "text": sent,
                    "timestamp": _hms(cur),
                }
            )
            cur += 5
    # Add realistic wrap-up banter
    end_sec = (spec["transcript_blocks"][-1][0] + 60) if spec["transcript_blocks"] else 1800
    raw_turns.extend([
        {"speaker": {"display_name": s0, "matched_calendar_invitee_email": email_map[s0]}, "text": "Awesome, I think we have everything captured cleanly.", "timestamp": _hms(end_sec)},
        {"speaker": {"display_name": s1, "matched_calendar_invitee_email": email_map[s1]}, "text": "Great, talk next week.", "timestamp": _hms(end_sec + 4)},
    ])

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
