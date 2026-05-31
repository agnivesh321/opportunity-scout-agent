#!/usr/bin/env python3
"""
Opportunity Scout Agent

Hackathon submission harness around the existing opportunity_miner.py tool.
It turns the miner into an agent-like workflow:

1. Refresh public opportunity feeds and manual cooldowns.
2. Rank and risk-screen candidates.
3. Ask Gemini for a human-approved action plan when GOOGLE_API_KEY is present.
4. Export Elastic-ready memory data so Elastic Agent Builder can expose it via MCP.
5. Produce Markdown, JSON, HTML, and trace artifacts for a demo video.
"""
from __future__ import annotations

import argparse
import hashlib
import html
import json
import math
import os
import sys
import textwrap
import traceback
from dataclasses import asdict
from datetime import datetime, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any, Dict, Iterable, List, Optional, Tuple
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen


PROJECT_ROOT = Path(__file__).resolve().parents[1]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

try:
    import opportunity_miner as miner
except ImportError as exc:  # pragma: no cover - startup guard
    raise SystemExit(
        "Could not import opportunity_miner.py from the project root. "
        f"Expected it at {PROJECT_ROOT / 'opportunity_miner.py'}"
    ) from exc


SUBMISSION_ROOT = Path(__file__).resolve().parent
DEFAULT_CONFIG = SUBMISSION_ROOT / "demo_config.json"
DEFAULT_STATE_DIR = SUBMISSION_ROOT / "demo_output" / "state"
DEFAULT_OUTPUT_DIR = SUBMISSION_ROOT / "demo_output"
DEFAULT_GOAL = (
    "Find the best legitimate, zero-capital opportunity I can pursue this week. "
    "Prefer pre-funded hackathons, bounties, grants, and contests. Avoid scams, "
    "CAPTCHA automation, fake accounts, gambling, and referral-only schemes."
)
DEFAULT_MODEL = os.environ.get("GEMINI_MODEL", "gemini-2.5-flash")
SAFE_RISK_TERMS = (
    "captcha",
    "casino",
    "double your",
    "fake account",
    "guaranteed profit",
    "no risk",
    "referral only",
    "telegram",
    "withdrawal fee",
)


def now_utc() -> str:
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat().replace("+00:00", "Z")


def ensure_dir(path: Path) -> None:
    path.mkdir(parents=True, exist_ok=True)


def slug(value: str) -> str:
    cleaned = "".join(ch.lower() if ch.isalnum() else "-" for ch in value)
    parts = [part for part in cleaned.split("-") if part]
    return "-".join(parts[:10]) or "opportunity"


def stable_id(item: Dict[str, Any]) -> str:
    raw = json.dumps(
        {
            "name": item.get("name", ""),
            "url": item.get("url", ""),
            "source": item.get("source", ""),
            "kind": item.get("kind", ""),
        },
        sort_keys=True,
    )
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()[:16]


def compact_opportunity(item: Dict[str, Any]) -> Dict[str, Any]:
    return {
        "id": item.get("id") or stable_id(item),
        "name": item.get("name", ""),
        "source": item.get("source", ""),
        "url": item.get("url", ""),
        "kind": item.get("kind", ""),
        "score": float(item.get("score", 0.0) or 0.0),
        "reward_usd": float(item.get("reward_usd", 0.0) or 0.0),
        "effort_minutes": float(item.get("effort_minutes", 0.0) or 0.0),
        "trust_score": int(item.get("trust_score", 0) or 0),
        "status": item.get("status", ""),
        "deadline_hint": item.get("deadline_hint", ""),
        "why": item.get("why", ""),
        "risk": item.get("risk", ""),
    }


def opportunity_dicts(opportunities: Iterable[miner.Opportunity]) -> List[Dict[str, Any]]:
    items = []
    for opportunity in opportunities:
        payload = compact_opportunity(asdict(opportunity))
        payload["id"] = stable_id(payload)
        items.append(payload)
    return items


def normalize_agent_scores(items: List[Dict[str, Any]]) -> None:
    for item in items:
        raw_score = float(item.get("score", 0.0) or 0.0)
        reward = max(0.0, float(item.get("reward_usd", 0.0) or 0.0))
        trust = max(0, min(100, int(item.get("trust_score", 0) or 0)))
        effort = max(0.0, float(item.get("effort_minutes", 0.0) or 0.0))
        status = str(item.get("status", "")).lower()
        reward_score = min(38.0, math.log10(max(1.0, reward + 1.0)) * 10.0)
        trust_score = trust * 0.42
        status_bonus = 10.0 if status in ("ready", "found") else 0.0
        effort_penalty = min(12.0, effort / 120.0)
        risk_penalty = 25.0 if risk_hits(item) else 0.0
        normalized = max(0.0, min(100.0, reward_score + trust_score + status_bonus - effort_penalty - risk_penalty))
        item["miner_score"] = round(raw_score, 2)
        item["score"] = round(normalized, 2)


def run_miner(
    config: Path,
    state_dir: Path,
    output_dir: Path,
    no_fetch: bool,
) -> List[Dict[str, Any]]:
    if not config.exists():
        raise FileNotFoundError(f"Config not found: {config}")

    ensure_dir(state_dir)
    ensure_dir(output_dir)

    claims, feeds = miner.load_config(config)
    state_path = state_dir / "claim_state.json"
    state = miner.load_claim_state(state_path, claims)
    opportunities = miner.build_opportunities(claims, feeds, state, no_fetch=no_fetch)

    json_out = output_dir / "opportunities.json"
    html_out = output_dir / "opportunities.html"
    miner.write_json(json_out, opportunities)
    miner.write_html_report(html_out, opportunities)
    miner.save_claim_state(state_path, state)
    items = opportunity_dicts(opportunities)
    normalize_agent_scores(items)
    json_out.write_text(json.dumps(items, indent=2), encoding="utf-8")
    return items


def risk_hits(item: Dict[str, Any]) -> List[str]:
    haystack = " ".join(
        str(item.get(key, "")).lower()
        for key in ("name", "kind", "status", "deadline_hint", "why", "risk")
    )
    return [term for term in SAFE_RISK_TERMS if term in haystack]


def split_candidates(opportunities: List[Dict[str, Any]], limit: int) -> Tuple[List[Dict[str, Any]], List[Dict[str, Any]]]:
    selected: List[Dict[str, Any]] = []
    rejected: List[Dict[str, Any]] = []
    for item in sorted(opportunities, key=lambda row: row["score"], reverse=True):
        reasons = []
        hits = risk_hits(item)
        if hits:
            reasons.append("risk terms: " + ", ".join(hits))
        if item["status"].lower() == "error":
            reasons.append("source fetch failed")
        if item["trust_score"] < 40:
            reasons.append("low trust score")
        if reasons:
            copy = dict(item)
            copy["rejection_reason"] = "; ".join(reasons)
            rejected.append(copy)
            continue
        selected.append(item)
        if len(selected) >= limit:
            break
    return selected, rejected


def estimate_first_action(item: Dict[str, Any]) -> str:
    name = item["name"]
    kind = item["kind"].replace("-", " ")
    if "partner" in kind or "mcp" in name.lower() or "elastic" in name.lower():
        return f"Follow the Elastic setup for {name}, then verify that Google Cloud Agent Builder can list the MCP tools."
    if "hackathon" in name.lower() or "hackathon" in kind:
        return f"Open the rules for {name}, confirm eligibility, and list the exact required deliverables."
    if "bounty" in kind or "bug" in kind:
        return f"Read the scope and safe-harbor policy for {name} before doing any testing."
    if "audit" in kind or "contest" in kind:
        return f"Check contest dates, prize pool, and required proof format for {name}."
    if item["status"] == "READY":
        return f"Open {name} and complete only the manual check allowed by the platform rules."
    return f"Verify {name} directly from the source page before spending time on it."


def deterministic_plan(goal: str, opportunities: List[Dict[str, Any]], limit: int) -> Dict[str, Any]:
    selected, rejected = split_candidates(opportunities, limit)
    primary = selected[0] if selected else None
    next_actions = [estimate_first_action(item) for item in selected[:3]]
    if primary:
        next_actions.append(
            "Stop before any account creation, submission, or claim step that requires a CAPTCHA, referral loop, or prohibited automation."
        )
    else:
        next_actions.append("No safe high-confidence candidate found. Add more trusted feeds or rerun with network access.")

    return {
        "mode": "deterministic",
        "generated_at": now_utc(),
        "goal": goal,
        "summary": (
            f"Selected {len(selected)} safe candidate(s) from {len(opportunities)} scanned opportunities. "
            "The strongest angle is a human-approved scout that turns public prize and bounty data into a ranked action queue."
        ),
        "primary_recommendation": primary,
        "selected": selected,
        "rejected": rejected[:8],
        "next_actions": next_actions,
        "guardrails": [
            "No auto-claiming, CAPTCHA solving, fake accounts, scraping private APIs, or referral abuse.",
            "The agent may open and rank sources, but a human approves submissions and claims.",
            "Testnet faucets are treated as developer utility, not cash income.",
            "Risk language lowers confidence even when the reward looks attractive.",
        ],
    }


def gemini_prompt(goal: str, opportunities: List[Dict[str, Any]], limit: int) -> str:
    payload = []
    for item in sorted(opportunities, key=lambda row: row["score"], reverse=True)[:18]:
        payload.append(
            {
                "id": item["id"],
                "name": item["name"][:180],
                "url": item["url"],
                "kind": item["kind"],
                "score": item["score"],
                "reward_usd": item["reward_usd"],
                "trust_score": item["trust_score"],
                "status": item["status"],
                "deadline_hint": item["deadline_hint"][:180],
                "risk": item["risk"][:180],
                "why": item["why"][:500],
            }
        )
    schema = {
        "mode": "gemini",
        "generated_at": "ISO-8601 timestamp",
        "goal": goal,
        "summary": "one paragraph",
        "primary_recommendation": "one selected opportunity object or null",
        "selected": "up to N opportunity objects from the input",
        "rejected": "objects with rejection_reason",
        "next_actions": "ordered list of concrete human-approved steps",
        "guardrails": "ordered list of safety constraints",
    }
    return textwrap.dedent(
        f"""
        You are planning for an agent hackathon demo. Choose legitimate zero-capital opportunities only.
        The agent can search, rank, write notes, and open source pages, but a human must approve claims,
        account creation, bounty submissions, and spending decisions.

        Goal:
        {goal}

        Return valid JSON matching this shape:
        {json.dumps(schema, indent=2)}

        Selection rules:
        - Pick at most {limit} candidates.
        - Prefer pre-funded hackathons, grants, audit contests, and responsible bounties.
        - Reject anything with gambling, CAPTCHA automation, fake accounts, guaranteed profit, or referral-only language.
        - Keep every selected or rejected item traceable to an input id.
        - Include one primary recommendation.

        Opportunities:
        {json.dumps(payload, indent=2)}
        """
    ).strip()


def call_gemini(prompt: str, model: str, api_key: str, timeout: int = 45) -> Dict[str, Any]:
    endpoint = f"https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent?key={api_key}"
    request = Request(
        endpoint,
        data=json.dumps(
            {
                "contents": [{"role": "user", "parts": [{"text": prompt}]}],
                "generationConfig": {
                    "temperature": 0.2,
                    "responseMimeType": "application/json",
                },
            }
        ).encode("utf-8"),
        headers={"Content-Type": "application/json"},
        method="POST",
    )
    with urlopen(request, timeout=timeout) as response:
        raw = response.read().decode("utf-8")
    payload = json.loads(raw)
    parts = payload["candidates"][0]["content"]["parts"]
    text = "".join(part.get("text", "") for part in parts)
    return json.loads(text)


def build_plan(
    goal: str,
    opportunities: List[Dict[str, Any]],
    limit: int,
    llm_mode: str,
    model: str,
) -> Tuple[Dict[str, Any], Optional[str]]:
    api_key = os.environ.get("GOOGLE_API_KEY", "").strip()
    if llm_mode == "off":
        return deterministic_plan(goal, opportunities, limit), None
    if not api_key:
        note = "GOOGLE_API_KEY not set; used deterministic planner for local demo."
        if llm_mode == "always":
            note += " Set GOOGLE_API_KEY to force Gemini planning."
        return deterministic_plan(goal, opportunities, limit), note
    try:
        plan = call_gemini(gemini_prompt(goal, opportunities, limit), model, api_key)
        plan.setdefault("mode", "gemini")
        plan.setdefault("generated_at", now_utc())
        plan.setdefault("goal", goal)
        return plan, None
    except (HTTPError, URLError, TimeoutError, OSError, KeyError, ValueError, json.JSONDecodeError) as exc:
        note = f"Gemini planning failed ({exc}); used deterministic planner."
        if llm_mode == "always":
            note += " Check GOOGLE_API_KEY, GEMINI_MODEL, and network access."
        return deterministic_plan(goal, opportunities, limit), note


def normalize_plan(plan: Dict[str, Any], opportunities: List[Dict[str, Any]], limit: int) -> Dict[str, Any]:
    by_id = {item["id"]: item for item in opportunities}

    def resolve(item: Any) -> Optional[Dict[str, Any]]:
        if isinstance(item, dict):
            item_id = str(item.get("id", ""))
            base = dict(by_id.get(item_id, item))
            if "rejection_reason" in item:
                base["rejection_reason"] = item["rejection_reason"]
            return compact_opportunity(base) | {
                key: base[key]
                for key in ("id", "rejection_reason")
                if key in base
            }
        if isinstance(item, str) and item in by_id:
            return by_id[item]
        return None

    selected = []
    for item in plan.get("selected", []) or []:
        resolved = resolve(item)
        if resolved:
            selected.append(resolved)
        if len(selected) >= limit:
            break
    if not selected:
        selected, rejected = split_candidates(opportunities, limit)
    else:
        _, rejected = split_candidates(opportunities, limit)

    primary = resolve(plan.get("primary_recommendation"))
    if not primary and selected:
        primary = selected[0]

    plan["selected"] = selected
    plan["primary_recommendation"] = primary
    plan["rejected"] = [resolve(item) or item for item in (plan.get("rejected") or rejected[:8])]
    plan["next_actions"] = [str(item) for item in (plan.get("next_actions") or []) if str(item).strip()]
    if not plan["next_actions"]:
        plan["next_actions"] = [estimate_first_action(item) for item in selected[:3]]
    plan["guardrails"] = [str(item) for item in (plan.get("guardrails") or []) if str(item).strip()]
    if not plan["guardrails"]:
        plan["guardrails"] = deterministic_plan(plan.get("goal", DEFAULT_GOAL), opportunities, limit)["guardrails"]
    plan["summary"] = str(plan.get("summary") or "Ranked safe opportunities and produced a human-approved action plan.")
    plan["generated_at"] = str(plan.get("generated_at") or now_utc())
    return plan


def write_markdown_brief(path: Path, plan: Dict[str, Any], warning: Optional[str]) -> None:
    primary = plan.get("primary_recommendation") or {}
    lines = [
        "# Opportunity Scout Agent Brief",
        "",
        f"Generated: {plan.get('generated_at', now_utc())}",
        f"Planner: {plan.get('mode', 'unknown')}",
    ]
    if warning:
        lines.extend(["", f"Note: {warning}"])
    lines.extend(
        [
            "",
            "## Mission",
            "",
            str(plan.get("goal", "")),
            "",
            "## Summary",
            "",
            str(plan.get("summary", "")),
            "",
            "## Primary Recommendation",
            "",
        ]
    )
    if primary:
        lines.extend(
            [
                f"- Name: {primary.get('name', '-')}",
                f"- URL: {primary.get('url', '-')}",
                f"- Score: {primary.get('score', 0)}",
                f"- Reward estimate: ${float(primary.get('reward_usd', 0.0)):,.2f}",
                f"- Trust score: {primary.get('trust_score', 0)}",
                f"- Deadline hint: {primary.get('deadline_hint') or '-'}",
                f"- Risk: {primary.get('risk') or '-'}",
            ]
        )
    else:
        lines.append("No primary recommendation.")
    lines.extend(["", "## Selected Queue", ""])
    for index, item in enumerate(plan.get("selected", []), start=1):
        lines.extend(
            [
                f"{index}. {item.get('name', '-')}",
                f"   - Score: {item.get('score', 0)}",
                f"   - Source: {item.get('source', '-')}",
                f"   - URL: {item.get('url', '-')}",
                f"   - Why: {str(item.get('why', '-'))[:260]}",
            ]
        )
    lines.extend(["", "## Next Actions", ""])
    for index, action in enumerate(plan.get("next_actions", []), start=1):
        lines.append(f"{index}. {action}")
    lines.extend(["", "## Guardrails", ""])
    for item in plan.get("guardrails", []):
        lines.append(f"- {item}")
    lines.extend(["", "## Rejected Or Deferred", ""])
    for item in plan.get("rejected", [])[:8]:
        if isinstance(item, dict):
            reason = item.get("rejection_reason") or item.get("risk") or item.get("status") or "deferred"
            lines.append(f"- {item.get('name', '-')}: {reason}")
        else:
            lines.append(f"- {item}")
    path.write_text("\n".join(lines).rstrip() + "\n", encoding="utf-8")


def write_dashboard(path: Path, plan: Dict[str, Any], opportunities: List[Dict[str, Any]], warning: Optional[str]) -> None:
    primary = plan.get("primary_recommendation") or {}

    def esc(value: Any) -> str:
        return html.escape(str(value if value is not None else ""))

    selected_rows = []
    for item in plan.get("selected", []):
        selected_rows.append(
            "<tr>"
            f"<td>{esc(item.get('score', 0))}</td>"
            f"<td><a href='{esc(item.get('url', ''))}'>{esc(item.get('name', '-'))}</a></td>"
            f"<td>{esc(item.get('kind', '-'))}</td>"
            f"<td>${float(item.get('reward_usd', 0.0)):,.2f}</td>"
            f"<td>{esc(item.get('deadline_hint') or '-')}</td>"
            f"<td>{esc(item.get('risk') or '-')}</td>"
            "</tr>"
        )
    action_items = "".join(f"<li>{esc(action)}</li>" for action in plan.get("next_actions", []))
    guardrails = "".join(f"<li>{esc(item)}</li>" for item in plan.get("guardrails", []))
    path.write_text(
        f"""<!doctype html>
<html lang="en">
<head>
  <meta charset="utf-8">
  <meta name="viewport" content="width=device-width, initial-scale=1">
  <title>Opportunity Scout Agent</title>
  <style>
    :root {{
      color-scheme: light;
      --ink: #172026;
      --muted: #5f6b76;
      --line: #d8e0e7;
      --panel: #f7f9fb;
      --accent: #116d6e;
      --accent-2: #9b3d12;
      --good: #0f7a39;
    }}
    * {{ box-sizing: border-box; }}
    body {{ margin: 0; font-family: Arial, Helvetica, sans-serif; color: var(--ink); background: #ffffff; }}
    header {{ padding: 32px 40px 20px; border-bottom: 1px solid var(--line); }}
    main {{ padding: 28px 40px 40px; max-width: 1240px; }}
    h1 {{ margin: 0 0 8px; font-size: 32px; line-height: 1.1; letter-spacing: 0; }}
    h2 {{ margin: 28px 0 12px; font-size: 18px; letter-spacing: 0; }}
    p {{ max-width: 920px; line-height: 1.55; }}
    .meta {{ color: var(--muted); }}
    .warning {{ color: var(--accent-2); font-weight: 700; }}
    .primary {{ display: grid; grid-template-columns: repeat(4, minmax(140px, 1fr)); gap: 12px; margin-top: 18px; }}
    .metric {{ border: 1px solid var(--line); border-radius: 8px; padding: 14px; background: var(--panel); min-height: 84px; }}
    .metric strong {{ display: block; font-size: 22px; color: var(--accent); margin-top: 6px; overflow-wrap: anywhere; }}
    table {{ width: 100%; border-collapse: collapse; border: 1px solid var(--line); }}
    th, td {{ padding: 10px; border-bottom: 1px solid var(--line); text-align: left; vertical-align: top; }}
    th {{ background: #eef3f7; }}
    a {{ color: var(--accent); font-weight: 700; }}
    ol, ul {{ line-height: 1.55; padding-left: 22px; }}
    .split {{ display: grid; grid-template-columns: minmax(0, 1.2fr) minmax(280px, .8fr); gap: 28px; align-items: start; }}
    @media (max-width: 820px) {{
      header, main {{ padding-left: 18px; padding-right: 18px; }}
      .primary, .split {{ grid-template-columns: 1fr; }}
      table {{ display: block; overflow-x: auto; white-space: nowrap; }}
    }}
  </style>
</head>
<body>
  <header>
    <h1>Opportunity Scout Agent</h1>
    <div class="meta">Elastic-track hackathon demo. Generated {esc(plan.get('generated_at', now_utc()))}.</div>
  </header>
  <main>
    {f"<p class='warning'>{esc(warning)}</p>" if warning else ""}
    <p>{esc(plan.get('summary', ''))}</p>
    <h2>Primary Recommendation</h2>
    <p><a href="{esc(primary.get('url', '#'))}">{esc(primary.get('name', 'No recommendation'))}</a></p>
    <section class="primary">
      <div class="metric">Score<strong>{esc(primary.get('score', 0))}</strong></div>
      <div class="metric">Reward<strong>${float(primary.get('reward_usd', 0.0)):,.2f}</strong></div>
      <div class="metric">Trust<strong>{esc(primary.get('trust_score', 0))}</strong></div>
      <div class="metric">Scanned<strong>{len(opportunities)}</strong></div>
    </section>
    <section class="split">
      <div>
        <h2>Selected Queue</h2>
        <table>
          <thead><tr><th>Score</th><th>Opportunity</th><th>Kind</th><th>Reward</th><th>Deadline</th><th>Risk</th></tr></thead>
          <tbody>{''.join(selected_rows)}</tbody>
        </table>
      </div>
      <div>
        <h2>Next Actions</h2>
        <ol>{action_items}</ol>
        <h2>Guardrails</h2>
        <ul>{guardrails}</ul>
      </div>
    </section>
  </main>
</body>
</html>
""",
        encoding="utf-8",
    )


def write_elastic_bulk(path: Path, opportunities: List[Dict[str, Any]], index: str) -> None:
    lines: List[str] = []
    for item in opportunities:
        item_id = item["id"]
        document = {
            "@timestamp": now_utc(),
            "opportunity_id": item_id,
            "name": item["name"],
            "source": item["source"],
            "url": item["url"],
            "kind": item["kind"],
            "score": item["score"],
            "reward_usd": item["reward_usd"],
            "effort_minutes": item["effort_minutes"],
            "trust_score": item["trust_score"],
            "status": item["status"],
            "deadline_hint": item["deadline_hint"],
            "why": item["why"],
            "risk": item["risk"],
            "search_text": " ".join(
                str(item.get(key, ""))
                for key in ("name", "source", "kind", "status", "deadline_hint", "why", "risk")
            ),
        }
        lines.append(json.dumps({"index": {"_index": index, "_id": item_id}}, sort_keys=True))
        lines.append(json.dumps(document, sort_keys=True))
    path.write_text("\n".join(lines) + ("\n" if lines else ""), encoding="utf-8")


def write_trace(
    path: Path,
    plan: Dict[str, Any],
    opportunities: List[Dict[str, Any]],
    warning: Optional[str],
    elastic_index: str,
) -> None:
    trace = {
        "run_id": hashlib.sha256((now_utc() + plan.get("goal", "")).encode("utf-8")).hexdigest()[:16],
        "generated_at": now_utc(),
        "planner": plan.get("mode", "unknown"),
        "warning": warning,
        "steps": [
            {
                "name": "scan_public_sources",
                "tool": "opportunity_miner.build_opportunities",
                "output_count": len(opportunities),
            },
            {
                "name": "rank_and_screen",
                "tool": "risk_hits + score sort",
                "selected_count": len(plan.get("selected", [])),
                "rejected_count": len(plan.get("rejected", [])),
            },
            {
                "name": "plan_next_actions",
                "tool": "Gemini" if plan.get("mode") == "gemini" else "deterministic_planner",
                "action_count": len(plan.get("next_actions", [])),
            },
            {
                "name": "export_partner_memory",
                "partner_track": "Elastic",
                "mcp_path": "Google Cloud Agent Builder -> Elastic Agent Builder MCP server",
                "elastic_index": elastic_index,
            },
        ],
        "primary_recommendation": plan.get("primary_recommendation"),
    }
    path.write_text(json.dumps(trace, indent=2), encoding="utf-8")


def write_submission_payload(path: Path, output_dir: Path, elastic_index: str) -> None:
    payload = {
        "project_name": "Opportunity Scout Agent",
        "partner_track": "Elastic",
        "agent_builder": {
            "runtime": "Google Cloud Agent Builder with Gemini",
            "custom_backend": "Cloud Run service exposing /mission and /healthz",
            "instructions_file": "rapid_agent_submission/agent_builder/system_instructions.md",
        },
        "partner_mcp": {
            "provider": "Elastic Agent Builder MCP server",
            "index": elastic_index,
            "tool_notes": "See rapid_agent_submission/elastic/agent_builder_tools.md for suggested ES|QL-backed tools.",
        },
        "demo_artifacts": {
            "brief": str(output_dir / "opportunity_brief.md"),
            "dashboard": str(output_dir / "dashboard.html"),
            "opportunities": str(output_dir / "opportunities.json"),
            "elastic_bulk": str(output_dir / "elastic_bulk.ndjson"),
            "trace": str(output_dir / "agent_trace.json"),
        },
    }
    path.write_text(json.dumps(payload, indent=2), encoding="utf-8")


def run_agent(args: argparse.Namespace) -> Dict[str, Any]:
    output_dir = Path(args.output_dir)
    state_dir = Path(args.state_dir)
    elastic_index = args.elastic_index
    ensure_dir(output_dir)

    opportunities = run_miner(
        config=Path(args.config),
        state_dir=state_dir,
        output_dir=output_dir,
        no_fetch=bool(args.no_fetch),
    )
    plan, warning = build_plan(
        goal=args.goal,
        opportunities=opportunities,
        limit=max(1, int(args.top)),
        llm_mode=args.llm,
        model=args.model,
    )
    plan = normalize_plan(plan, opportunities, max(1, int(args.top)))

    (output_dir / "agent_plan.json").write_text(json.dumps(plan, indent=2), encoding="utf-8")
    write_markdown_brief(output_dir / "opportunity_brief.md", plan, warning)
    write_dashboard(output_dir / "dashboard.html", plan, opportunities, warning)
    write_elastic_bulk(output_dir / "elastic_bulk.ndjson", opportunities, elastic_index)
    write_trace(output_dir / "agent_trace.json", plan, opportunities, warning, elastic_index)
    write_submission_payload(output_dir / "agent_builder_payload.json", output_dir, elastic_index)

    return {
        "plan": plan,
        "warning": warning,
        "opportunities": opportunities,
        "output_dir": str(output_dir),
        "artifacts": {
            "brief": str(output_dir / "opportunity_brief.md"),
            "dashboard": str(output_dir / "dashboard.html"),
            "opportunities": str(output_dir / "opportunities.json"),
            "elastic_bulk": str(output_dir / "elastic_bulk.ndjson"),
            "trace": str(output_dir / "agent_trace.json"),
            "agent_builder_payload": str(output_dir / "agent_builder_payload.json"),
        },
    }


class AgentHandler(BaseHTTPRequestHandler):
    server_version = "OpportunityScoutAgent/1.0"

    def _send_json(self, payload: Dict[str, Any], status: int = 200) -> None:
        raw = json.dumps(payload, indent=2).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(raw)))
        self.end_headers()
        self.wfile.write(raw)

    def _send_html(self, payload: str, status: int = 200) -> None:
        raw = payload.encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.send_header("Content-Length", str(len(raw)))
        self.end_headers()
        self.wfile.write(raw)

    def do_GET(self) -> None:  # noqa: N802 - BaseHTTPRequestHandler API
        if self.path == "/healthz":
            self._send_json({"ok": True, "time": now_utc()})
            return
        dashboard = DEFAULT_OUTPUT_DIR / "dashboard.html"
        if self.path in ("/", "/dashboard") and dashboard.exists():
            self._send_html(dashboard.read_text(encoding="utf-8"))
            return
        if self.path in ("/", "/dashboard"):
            self._send_html(
                "<!doctype html><title>Opportunity Scout Agent</title>"
                "<body><h1>Opportunity Scout Agent</h1>"
                "<p>Run POST /mission or the local demo command to generate a dashboard.</p></body>"
            )
            return
        self._send_json({"error": "not found"}, status=404)

    def do_POST(self) -> None:  # noqa: N802 - BaseHTTPRequestHandler API
        if self.path != "/mission":
            self._send_json({"error": "not found"}, status=404)
            return
        try:
            length = int(self.headers.get("Content-Length", "0"))
            body = self.rfile.read(length).decode("utf-8") if length else "{}"
            payload = json.loads(body or "{}")
            parser = build_parser()
            args = parser.parse_args(
                [
                    "demo",
                    "--config",
                    str(payload.get("config", DEFAULT_CONFIG)),
                    "--state-dir",
                    str(payload.get("state_dir", DEFAULT_STATE_DIR)),
                    "--output-dir",
                    str(payload.get("output_dir", DEFAULT_OUTPUT_DIR)),
                    "--goal",
                    str(payload.get("goal", DEFAULT_GOAL)),
                    "--top",
                    str(payload.get("top", 5)),
                    "--llm",
                    str(payload.get("llm", "auto")),
                    "--model",
                    str(payload.get("model", DEFAULT_MODEL)),
                    "--elastic-index",
                    str(payload.get("elastic_index", "opportunity-scout")),
                ]
            )
            if payload.get("no_fetch", False):
                args.no_fetch = True
            result = run_agent(args)
            self._send_json(result)
        except Exception as exc:  # pragma: no cover - HTTP guard
            self._send_json(
                {
                    "error": str(exc),
                    "traceback": traceback.format_exc(),
                },
                status=500,
            )


def serve(host: str, port: int) -> None:
    httpd = ThreadingHTTPServer((host, port), AgentHandler)
    print(f"Serving Opportunity Scout Agent at http://{host}:{port}")
    print("POST a mission to /mission or open /dashboard after running the demo.")
    httpd.serve_forever()


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="Run the Opportunity Scout Agent hackathon demo.",
        formatter_class=argparse.ArgumentDefaultsHelpFormatter,
    )
    subparsers = parser.add_subparsers(dest="command", required=True)

    demo = subparsers.add_parser("demo", help="Run the full local demo workflow.")
    demo.add_argument("--config", type=Path, default=DEFAULT_CONFIG)
    demo.add_argument("--state-dir", type=Path, default=DEFAULT_STATE_DIR)
    demo.add_argument("--output-dir", type=Path, default=DEFAULT_OUTPUT_DIR)
    demo.add_argument("--goal", default=DEFAULT_GOAL)
    demo.add_argument("--top", type=int, default=5)
    demo.add_argument("--no-fetch", action="store_true", help="Use only manual/demo entries and skip network feeds.")
    demo.add_argument("--llm", choices=["auto", "always", "off"], default="auto")
    demo.add_argument("--model", default=DEFAULT_MODEL)
    demo.add_argument("--elastic-index", default="opportunity-scout")

    server = subparsers.add_parser("serve", help="Run a small HTTP API for Cloud Run/local testing.")
    server.add_argument("--host", default="127.0.0.1")
    server.add_argument("--port", type=int, default=int(os.environ.get("PORT", "8080")))
    return parser


def main(argv: Optional[List[str]] = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    if args.command == "serve":
        serve(args.host, args.port)
        return 0

    result = run_agent(args)
    plan = result["plan"]
    primary = plan.get("primary_recommendation") or {}
    print("Opportunity Scout Agent demo complete.")
    if result.get("warning"):
        print(f"Note: {result['warning']}")
    print(f"Primary: {primary.get('name', 'none')}")
    print(f"Dashboard: {result['artifacts']['dashboard']}")
    print(f"Brief: {result['artifacts']['brief']}")
    print(f"Elastic bulk export: {result['artifacts']['elastic_bulk']}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
