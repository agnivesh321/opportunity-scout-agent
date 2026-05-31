#!/usr/bin/env python3
"""
Opportunity Miner

Legal "money farming" assistant for tiny-capital builders.

It does not auto-claim faucets, bypass CAPTCHAs, create accounts, fake
activity, or touch private APIs. It tracks legitimate manual faucet/quest
cooldowns, scans public bounty/prize pages, scores opportunities, and writes
an HTML/JSON report so you can spend time only where payout is pre-funded.
"""
from __future__ import annotations

import argparse
import html
import json
import math
import re
import sys
import time
import webbrowser
from dataclasses import asdict, dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, Iterable, List, Optional, Tuple
from urllib.error import HTTPError, URLError
from urllib.parse import urlparse
from urllib.request import Request, urlopen


VERSION = "1.0"
DEFAULT_CONFIG = Path("opportunity_miner.example.json")
DEFAULT_STATE_DIR = Path("opportunity_miner_state")
DEFAULT_REPORT = DEFAULT_STATE_DIR / "report.html"
DEFAULT_JSON = DEFAULT_STATE_DIR / "opportunities.json"

MONEY_RE = re.compile(
    r"(?i)(?:USD\s*)?\$\s?([0-9][0-9,]*(?:\.[0-9]+)?)([kKmM]?)|"
    r"(?:₹|INR\s*)\s?([0-9][0-9,]*(?:\.[0-9]+)?)([lLkKmM]?)"
)
DEADLINE_RE = re.compile(
    r"(?i)\b(?:deadline|ends|end date|submissions? due|closing|closes?)"
    r"[^.\n]{0,80}"
)
TAG_RE = re.compile(r"<[^>]+>")
SPACE_RE = re.compile(r"\s+")

HIGH_VALUE_KEYWORDS = (
    "bounty",
    "bug bounty",
    "cash",
    "challenge",
    "competition",
    "grant",
    "hackathon",
    "paid",
    "prize",
    "reward",
    "rewards",
)

LOW_VALUE_OR_RISK_KEYWORDS = (
    "casino",
    "captcha",
    "double your",
    "guaranteed profit",
    "multiplier",
    "no risk",
    "referral only",
    "signal",
    "telegram",
    "withdrawal fee",
)


@dataclass
class ClaimConfig:
    name: str
    url: str
    enabled: bool = True
    kind: str = "manual"
    cooldown_hours: float = 24.0
    expected_usd: float = 0.0
    effort_minutes: float = 2.0
    trust_score: int = 50
    notes: str = ""


@dataclass
class FeedConfig:
    name: str
    url: str
    enabled: bool = True
    kind: str = "feed"
    trust_score: int = 60
    keywords: List[str] = field(default_factory=list)
    notes: str = ""


@dataclass
class ClaimState:
    last_claim_at: str = ""
    last_reward_usd: float = 0.0
    total_reward_usd: float = 0.0
    claim_count: int = 0
    notes: str = ""


@dataclass
class Opportunity:
    name: str
    source: str
    url: str
    kind: str
    score: float
    reward_usd: float = 0.0
    effort_minutes: float = 0.0
    trust_score: int = 0
    status: str = ""
    deadline_hint: str = ""
    why: str = ""
    risk: str = ""


def now_utc() -> str:
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat().replace("+00:00", "Z")


def parse_iso(value: str) -> Optional[datetime]:
    if not value:
        return None
    try:
        return datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        return None


def hours_since(value: str) -> Optional[float]:
    dt = parse_iso(value)
    if not dt:
        return None
    return (datetime.now(timezone.utc) - dt).total_seconds() / 3600


def ensure_state_dir(path: Path) -> None:
    path.mkdir(parents=True, exist_ok=True)


def load_config(path: Path) -> Tuple[List[ClaimConfig], List[FeedConfig]]:
    raw = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(raw, dict):
        raise ValueError("Config must be an object.")

    claims: List[ClaimConfig] = []
    for item in raw.get("claims", []):
        if not isinstance(item, dict):
            raise ValueError("Each claims entry must be an object.")
        claims.append(
            ClaimConfig(
                name=str(item.get("name", "")).strip(),
                url=str(item.get("url", "")).strip(),
                enabled=bool(item.get("enabled", True)),
                kind=str(item.get("kind", "manual")).strip() or "manual",
                cooldown_hours=float(item.get("cooldown_hours", 24.0)),
                expected_usd=float(item.get("expected_usd", 0.0)),
                effort_minutes=max(0.1, float(item.get("effort_minutes", 2.0))),
                trust_score=max(0, min(100, int(item.get("trust_score", 50)))),
                notes=str(item.get("notes", "")).strip(),
            )
        )
    for claim in claims:
        if not claim.name or not claim.url:
            raise ValueError("Every claim needs name and url.")

    feeds: List[FeedConfig] = []
    for item in raw.get("feeds", []):
        if not isinstance(item, dict):
            raise ValueError("Each feeds entry must be an object.")
        keywords = item.get("keywords") or []
        if not isinstance(keywords, list) or not all(isinstance(x, str) for x in keywords):
            raise ValueError("Feed keywords must be a string list.")
        feeds.append(
            FeedConfig(
                name=str(item.get("name", "")).strip(),
                url=str(item.get("url", "")).strip(),
                enabled=bool(item.get("enabled", True)),
                kind=str(item.get("kind", "feed")).strip() or "feed",
                trust_score=max(0, min(100, int(item.get("trust_score", 60)))),
                keywords=[x.strip().lower() for x in keywords if x.strip()],
                notes=str(item.get("notes", "")).strip(),
            )
        )
    for feed in feeds:
        if not feed.name or not feed.url:
            raise ValueError("Every feed needs name and url.")
    return claims, feeds


def load_claim_state(path: Path, claims: Iterable[ClaimConfig]) -> Dict[str, ClaimState]:
    if path.exists():
        raw = json.loads(path.read_text(encoding="utf-8"))
    else:
        raw = {}
    state: Dict[str, ClaimState] = {}
    for claim in claims:
        item = raw.get(claim.name, {}) if isinstance(raw, dict) else {}
        if not isinstance(item, dict):
            item = {}
        state[claim.name] = ClaimState(
            last_claim_at=str(item.get("last_claim_at", "")),
            last_reward_usd=float(item.get("last_reward_usd", 0.0)),
            total_reward_usd=float(item.get("total_reward_usd", 0.0)),
            claim_count=int(item.get("claim_count", 0)),
            notes=str(item.get("notes", "")),
        )
    return state


def save_claim_state(path: Path, state: Dict[str, ClaimState]) -> None:
    path.write_text(json.dumps({k: asdict(v) for k, v in state.items()}, indent=2, sort_keys=True), encoding="utf-8")


def fetch_text(url: str, timeout: int = 20) -> str:
    request = Request(
        url,
        headers={
            "User-Agent": (
                "OpportunityMiner/1.0 "
                "(public opportunity scanner; no automation, no claiming)"
            ),
            "Accept": "text/html,application/json,text/plain;q=0.9,*/*;q=0.7",
        },
    )
    with urlopen(request, timeout=timeout) as response:
        raw = response.read(1_000_000)
        charset = response.headers.get_content_charset() or "utf-8"
    return raw.decode(charset, errors="replace")


def clean_text(text: str) -> str:
    text = re.sub(r"(?is)<script.*?</script>|<style.*?</style>", " ", text)
    text = TAG_RE.sub(" ", text)
    text = html.unescape(text)
    return SPACE_RE.sub(" ", text).strip()


def host(url: str) -> str:
    parsed = urlparse(url)
    return parsed.netloc.lower() or url


def parse_money(value: str, suffix: str, rupee: bool = False) -> float:
    amount = float(value.replace(",", ""))
    suffix = suffix.lower()
    if suffix == "k":
        amount *= 1_000
    elif suffix == "m":
        amount *= 1_000_000
    elif suffix == "l":
        amount *= 100_000
    if rupee:
        amount /= 83.0
    return amount


def extract_largest_money(text: str) -> float:
    best = 0.0
    for match in MONEY_RE.finditer(text):
        if match.group(1):
            amount = parse_money(match.group(1), match.group(2) or "", rupee=False)
        else:
            amount = parse_money(match.group(3), match.group(4) or "", rupee=True)
        best = max(best, amount)
    return best


def extract_deadline_hint(text: str) -> str:
    match = DEADLINE_RE.search(text)
    return SPACE_RE.sub(" ", match.group(0)).strip()[:180] if match else ""


def chunk_text(text: str, max_chunks: int = 12) -> List[str]:
    sentences = re.split(r"(?<=[.!?])\s+", text)
    scored: List[Tuple[int, str]] = []
    for sentence in sentences:
        low = sentence.lower()
        score = sum(1 for kw in HIGH_VALUE_KEYWORDS if kw in low)
        if score:
            scored.append((score, sentence.strip()))
    scored.sort(key=lambda item: (item[0], len(item[1])), reverse=True)
    chunks: List[str] = []
    seen = set()
    for _, sentence in scored:
        key = sentence[:80].lower()
        if key in seen:
            continue
        seen.add(key)
        chunks.append(sentence[:500])
        if len(chunks) >= max_chunks:
            break
    return chunks or [text[:500]]


def risk_text(text: str) -> str:
    low = text.lower()
    hits = [kw for kw in LOW_VALUE_OR_RISK_KEYWORDS if kw in low]
    if hits:
        return "Risk words found: " + ", ".join(hits[:5])
    return ""


def score_feed_opportunity(reward: float, trust_score: int, text: str) -> float:
    keyword_bonus = sum(8 for kw in HIGH_VALUE_KEYWORDS if kw in text.lower())
    risk_penalty = sum(15 for kw in LOW_VALUE_OR_RISK_KEYWORDS if kw in text.lower())
    reward_score = min(70.0, math.log10(max(1.0, reward)) * 14.0)
    return max(0.0, reward_score + keyword_bonus + trust_score * 0.35 - risk_penalty)


def scan_feed(feed: FeedConfig) -> List[Opportunity]:
    try:
        raw = fetch_text(feed.url)
    except (HTTPError, URLError, TimeoutError, OSError) as exc:
        return [
            Opportunity(
                name=f"{feed.name} fetch failed",
                source=feed.name,
                url=feed.url,
                kind=feed.kind,
                score=0.0,
                trust_score=feed.trust_score,
                status="error",
                why=str(exc),
                risk="Network/source unavailable",
            )
        ]
    text = clean_text(raw)
    required = feed.keywords
    chunks = []
    for chunk in chunk_text(text):
        low = chunk.lower()
        if required and not any(keyword in low for keyword in required):
            continue
        chunks.append(chunk)
    if not chunks:
        chunks = [text[:500]]

    opportunities: List[Opportunity] = []
    for index, chunk in enumerate(chunks, start=1):
        reward = extract_largest_money(chunk) or extract_largest_money(text)
        score = score_feed_opportunity(reward, feed.trust_score, chunk)
        title = chunk[:95].strip()
        if len(chunk) > 95:
            title += "..."
        opportunities.append(
            Opportunity(
                name=f"{feed.name}: {title}",
                source=feed.name,
                url=feed.url,
                kind=feed.kind,
                score=round(score, 2),
                reward_usd=round(reward, 2),
                trust_score=feed.trust_score,
                status="found",
                deadline_hint=extract_deadline_hint(chunk) or extract_deadline_hint(text),
                why=chunk,
                risk=risk_text(chunk),
            )
        )
    return opportunities


def claim_ready_opportunity(claim: ClaimConfig, state: ClaimState) -> Opportunity:
    elapsed = hours_since(state.last_claim_at)
    ready = elapsed is None or elapsed >= claim.cooldown_hours
    remaining = 0.0 if ready else max(0.0, claim.cooldown_hours - (elapsed or 0.0))
    hourly = claim.expected_usd / max(0.1, claim.effort_minutes / 60.0)
    score = hourly * (claim.trust_score / 100.0)
    if not ready:
        score *= 0.1
    if claim.expected_usd <= 0:
        score = min(score, 2.0)
    status = "READY" if ready else f"cooldown {remaining:.1f}h"
    risk = ""
    low_notes = claim.notes.lower()
    if "testnet" in low_notes or claim.expected_usd <= 0:
        risk = "No direct cash expected; use only if it creates eligibility/dev utility."
    return Opportunity(
        name=claim.name,
        source="manual-claim",
        url=claim.url,
        kind=claim.kind,
        score=round(score, 2),
        reward_usd=round(claim.expected_usd, 4),
        effort_minutes=claim.effort_minutes,
        trust_score=claim.trust_score,
        status=status,
        why=claim.notes,
        risk=risk,
    )


def build_opportunities(
    claims: List[ClaimConfig],
    feeds: List[FeedConfig],
    state: Dict[str, ClaimState],
    no_fetch: bool,
) -> List[Opportunity]:
    opportunities: List[Opportunity] = []
    for claim in claims:
        if claim.enabled:
            opportunities.append(claim_ready_opportunity(claim, state[claim.name]))
    if not no_fetch:
        for feed in feeds:
            if feed.enabled:
                opportunities.extend(scan_feed(feed))
    opportunities.sort(key=lambda item: item.score, reverse=True)
    return opportunities


def write_json(path: Path, opportunities: List[Opportunity]) -> None:
    path.write_text(json.dumps([asdict(item) for item in opportunities], indent=2), encoding="utf-8")


def write_html_report(path: Path, opportunities: List[Opportunity]) -> None:
    rows = []
    for item in opportunities:
        rows.append(
            "<tr>"
            f"<td class='score'>{item.score:.2f}</td>"
            f"<td><a href='{html.escape(item.url)}'>{html.escape(item.name)}</a>"
            f"<div class='why'>{html.escape(item.why[:420])}</div></td>"
            f"<td>{html.escape(item.kind)}</td>"
            f"<td>{html.escape(item.status)}</td>"
            f"<td>${item.reward_usd:,.2f}</td>"
            f"<td>{item.trust_score}</td>"
            f"<td>{html.escape(item.deadline_hint or '-')}</td>"
            f"<td>{html.escape(item.risk or '-')}</td>"
            "</tr>"
        )
    body = "\n".join(rows)
    path.write_text(
        f"""<!doctype html>
<html lang="en">
<head>
  <meta charset="utf-8">
  <meta name="viewport" content="width=device-width, initial-scale=1">
  <title>Opportunity Miner Report</title>
  <style>
    body {{ font-family: Arial, sans-serif; margin: 24px; background: #101418; color: #edf2f7; }}
    a {{ color: #72d0ff; }}
    table {{ width: 100%; border-collapse: collapse; background: #171d23; }}
    th, td {{ border-bottom: 1px solid #2a333d; padding: 10px; vertical-align: top; text-align: left; }}
    th {{ background: #202832; position: sticky; top: 0; }}
    .score {{ font-weight: 700; color: #8cffb0; }}
    .why {{ color: #aeb9c5; margin-top: 6px; font-size: 13px; line-height: 1.35; }}
    .meta {{ color: #9aa7b5; }}
  </style>
</head>
<body>
  <h1>Opportunity Miner Report</h1>
  <p class="meta">Generated {html.escape(now_utc())}. No auto-claims, no CAPTCHA bypass, no fake accounts.</p>
  <table>
    <thead>
      <tr>
        <th>Score</th><th>Opportunity</th><th>Kind</th><th>Status</th>
        <th>Reward</th><th>Trust</th><th>Deadline</th><th>Risk</th>
      </tr>
    </thead>
    <tbody>{body}</tbody>
  </table>
</body>
</html>
""",
        encoding="utf-8",
    )


def print_top(opportunities: List[Opportunity], limit: int) -> None:
    for index, item in enumerate(opportunities[:limit], start=1):
        print(f"{index}. [{item.score:.2f}] {item.name}")
        print(f"   {item.status} | {item.kind} | reward=${item.reward_usd:,.2f} | trust={item.trust_score}")
        print(f"   {item.url}")
        if item.deadline_hint:
            print(f"   deadline: {item.deadline_hint}")
        if item.risk:
            print(f"   risk: {item.risk}")
        if item.why:
            print(f"   why: {item.why[:220]}")


def record_claim(name: str, reward: float, note: str, state: Dict[str, ClaimState]) -> None:
    if name not in state:
        raise ValueError(f"Unknown claim target: {name}")
    item = state[name]
    item.last_claim_at = now_utc()
    item.last_reward_usd = reward
    item.total_reward_usd += reward
    item.claim_count += 1
    if note:
        item.notes = note


def open_ready(claims: List[ClaimConfig], state: Dict[str, ClaimState], limit: int) -> int:
    opened = 0
    for claim in claims:
        if not claim.enabled:
            continue
        item = claim_ready_opportunity(claim, state[claim.name])
        if item.status == "READY":
            webbrowser.open(claim.url)
            opened += 1
            time.sleep(1)
            if opened >= limit:
                break
    print(f"Opened {opened} ready claim page(s).")
    return opened


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="Track legitimate manual claims and scan public bounty/prize feeds.",
        formatter_class=argparse.ArgumentDefaultsHelpFormatter,
    )
    parser.add_argument("command", choices=["scan", "ready", "claim", "open-ready"], help="Action to run.")
    parser.add_argument("--config", type=Path, default=DEFAULT_CONFIG)
    parser.add_argument("--state-dir", type=Path, default=DEFAULT_STATE_DIR)
    parser.add_argument("--report", type=Path, default=DEFAULT_REPORT)
    parser.add_argument("--json-out", type=Path, default=DEFAULT_JSON)
    parser.add_argument("--top", type=int, default=12)
    parser.add_argument("--no-fetch", action="store_true", help="Skip public web feeds and only evaluate manual claim timers.")
    parser.add_argument("--name", help="Claim target name for the claim command.")
    parser.add_argument("--reward", type=float, default=0.0, help="Reward USD estimate for the claim command.")
    parser.add_argument("--note", default="", help="Optional note for the claim command.")
    return parser


def main() -> int:
    parser = build_parser()
    args = parser.parse_args()
    if not args.config.exists():
        parser.error(f"Config not found: {args.config}")

    claims, feeds = load_config(args.config)
    ensure_state_dir(args.state_dir)
    state_path = args.state_dir / "claim_state.json"
    state = load_claim_state(state_path, claims)

    if args.command == "claim":
        if not args.name:
            parser.error("--name is required for claim")
        record_claim(args.name, args.reward, args.note, state)
        save_claim_state(state_path, state)
        print(f"Recorded claim for {args.name}: ${args.reward:.4f}")
        return 0

    if args.command == "open-ready":
        opened = open_ready(claims, state, args.top)
        save_claim_state(state_path, state)
        return 0 if opened else 1

    no_fetch = args.no_fetch or args.command == "ready"
    opportunities = build_opportunities(claims, feeds, state, no_fetch=no_fetch)
    write_json(args.json_out, opportunities)
    write_html_report(args.report, opportunities)
    save_claim_state(state_path, state)
    print_top(opportunities, args.top)
    print(f"\nJSON report: {args.json_out}")
    print(f"HTML report: {args.report}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
