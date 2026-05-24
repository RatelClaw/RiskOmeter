"""
AI Event Validator — multi-agent authenticity verification pipeline.

Architecture (3 agents, run per-event):
  1. ArticleFetchAgent  — httpx + selectolax: fetch article, extract body text
  2. SearchAgent        — DuckDuckGo HTML: find corroborating headlines
  3. DeepSeekAgent      — DeepSeek via OpenRouter: reason + score authenticity

Only RSS events (with URLs) are validated. GDELT/USGS/FIRMS carry structured
coordinates and are considered pre-verified — running them through text-based
verification adds no signal.

Configuration (all via .env):
  AI_VALIDATOR_ENABLED=true          # master on/off switch
  AI_VALIDATOR_MODEL=deepseek/...    # any OpenRouter model
  OPEN_ROUTER_KEY=sk-or-...          # OpenRouter API key
  AI_VALIDATOR_CONCURRENCY=3         # events validated in parallel
  AI_VALIDATOR_TIMEOUT=12            # seconds per HTTP call

Result:
  event.ai_score = 0.0–1.0 (None if not validated)
  event.credibility scaled down proportionally if score < 0.5
"""
from __future__ import annotations

import asyncio
import json
import logging
import re
from dataclasses import dataclass
from typing import Optional
from urllib.parse import quote

import httpx

from riskometer.config import settings
from riskometer.models.event import RawEvent

logger = logging.getLogger(__name__)

_HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) "
        "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124.0 Safari/537.36"
    ),
    "Accept-Language": "en-US,en;q=0.9",
}

# Sources skipped (structured data, coordinates pre-verified)
_SKIP_SOURCES = {"gdelt", "usgs", "nasa_firms"}


@dataclass
class _AgentResult:
    article_text: str = ""
    article_accessible: bool = False
    corroborating_headlines: list[str] = None  # type: ignore[assignment]
    ai_score: float = 1.0
    reasoning: str = ""

    def __post_init__(self) -> None:
        if self.corroborating_headlines is None:
            self.corroborating_headlines = []


# ── Agent 1: Article Fetcher ──────────────────────────────────────────────────

async def _fetch_article(url: str, timeout: int) -> tuple[str, bool]:
    """
    Fetch article URL, extract clean body text via selectolax.
    Returns (text, is_accessible).
    """
    try:
        async with httpx.AsyncClient(
            timeout=timeout,
            follow_redirects=True,
            headers=_HEADERS,
        ) as client:
            resp = await client.get(url)

        if resp.status_code != 200:
            logger.debug(f"ArticleFetch: HTTP {resp.status_code} for {url[:80]}")
            return "", False

        try:
            from selectolax.parser import HTMLParser
        except ImportError:
            logger.warning("selectolax not installed — skipping article text extraction")
            return "", True

        tree = HTMLParser(resp.text)

        # Remove noise elements
        for tag in tree.css("script, style, nav, header, footer, aside, iframe, noscript"):
            tag.decompose()

        # Try known article containers, fall back to body
        body = (
            tree.css_first("article")
            or tree.css_first("[role='main']")
            or tree.css_first("main")
            or tree.css_first(".article-body, .story-body, .post-content, .entry-content")
            or tree.body
        )
        text = body.text(separator=" ", strip=True) if body else ""
        return text[:3000], True

    except Exception as exc:
        logger.debug(f"ArticleFetch error for {url[:80]}: {exc}")
        return "", False


# ── Agent 2: Corroboration Search ────────────────────────────────────────────

async def _search_corroboration(title: str, timeout: int) -> list[str]:
    """
    Search DuckDuckGo HTML for corroborating headlines.
    Returns up to 5 result titles (empty list on any failure).
    """
    try:
        q = quote(title[:120])
        url = f"https://html.duckduckgo.com/html/?q={q}&df=d"  # df=d = past day

        async with httpx.AsyncClient(timeout=timeout, headers=_HEADERS) as client:
            resp = await client.get(url)

        if resp.status_code != 200:
            return []

        try:
            from selectolax.parser import HTMLParser
        except ImportError:
            return []

        tree = HTMLParser(resp.text)
        results: list[str] = []

        # DDG HTML structure: result links are in .result__a or .result-link
        for sel in (".result__a", ".result-link", "h2 a"):
            for node in tree.css(sel):
                text = node.text(strip=True)
                if text and len(text) > 10:
                    results.append(text)
            if results:
                break

        return results[:5]

    except Exception as exc:
        logger.debug(f"SearchAgent error: {exc}")
        return []


# ── Agent 3: AI Analyzer (OpenRouter) ────────────────────────────────────────

# Ordered fallback list — tried in sequence if the configured model is unavailable
_FALLBACK_MODELS = [
    "openai/gpt-oss-120b:free",
    "openai/gpt-oss-20b:free",
    "openrouter/free",
    "meta-llama/llama-3.3-70b-instruct:free",
    "nousresearch/hermes-3-llama-3.1-405b:free",
]


def _strip_thinking(content: str) -> str:
    """Remove chain-of-thought <think>…</think> blocks (DeepSeek R1 style)."""
    return re.sub(r"<think>.*?</think>", "", content, flags=re.DOTALL).strip()


async def _analyze_with_ai(
    title: str,
    article_text: str,
    corroborating: list[str],
    api_key: str,
    model: str,
) -> tuple[float, str]:
    """
    Call DeepSeek (or any OpenRouter model) to score authenticity.
    Returns (score 0.0–1.0, one-sentence reasoning).
    Falls back to (1.0, "API unavailable") on any error.
    """
    corr_block = (
        "\n".join(f"  - {h}" for h in corroborating)
        if corroborating
        else "  (no corroborating results found)"
    )

    article_block = article_text[:2000] if article_text else "(article not accessible)"

    prompt = f"""You are a senior infrastructure risk analyst at GeoShield, which monitors threats to global cloud data centers (AWS, Azure, GCP).

Your task: assess whether this news event genuinely threatens cloud infrastructure or internet operations — thinking across ALL threat vectors, not just military ones.

EVENT TITLE:
{title}

ARTICLE CONTENT:
{article_block}

CORROBORATING HEADLINES FOUND ONLINE TODAY:
{corr_block}

Think carefully across these threat dimensions before scoring:
  PHYSICAL: Active warfare, bombings, or military operations that could destroy data centers, power plants, or cable stations
  CONNECTIVITY: Submarine cable damage or cuts, internet shutdowns by governments, BGP route hijacks, fiber infrastructure attacks
  ENERGY: Oil/gas pipeline attacks, power grid strikes (like Russian attacks on Ukrainian grid), energy embargo effects on DC power
  SUPPLY CHAIN: Semiconductor blockades (Taiwan), shipping route closure (Suez, Hormuz, Malacca), hardware logistics disruption
  POLITICAL/REGULATORY: Sanctions forcing cloud provider exits (Russia 2022 precedent), coup or civil war making operations unsafe, government data seizure risk
  NATURAL/SEISMIC: Major earthquakes/tsunamis near data center clusters, volcanic eruptions near cable landing stations
  CYBER: Ransomware on national infrastructure, state-sponsored DDoS on cloud providers, critical backbone attacks

LOW cloud relevance (score < 0.3):
  - Agricultural or forest fires far from cities and data centers
  - Minor protests or street crime with no infrastructure impact
  - Diplomatic disagreements that don't result in sanctions or service disruption
  - Weather events in rural or undeveloped areas
  - Sports, entertainment, or social news

Rate on TWO dimensions:
1. authenticity (0–1): Is this a REAL, CURRENT event? (not satire, historical recap, or fabricated)
2. cloud_relevance (0–1): Across all the threat dimensions above, how much does this actually endanger cloud infrastructure?

Respond in JSON only:
{{"authenticity": <0.0-1.0>, "cloud_relevance": <0.0-1.0>, "reasoning": "<one sentence explaining the key threat or why it is low relevance>"}}"""

    # Build try-list: configured model first, then fallbacks (deduped)
    try_models = [model] + [m for m in _FALLBACK_MODELS if m != model]

    async with httpx.AsyncClient(timeout=30.0) as client:
        raw_content: Optional[str] = None
        used_model: str = model

        for attempt_model in try_models:
            try:
                resp = await client.post(
                    "https://openrouter.ai/api/v1/chat/completions",
                    headers={
                        "Authorization": f"Bearer {api_key}",
                        "Content-Type": "application/json",
                        "HTTP-Referer": "https://geoshield.in",
                        "X-Title": "RiskOmeter-AIValidator",
                    },
                    json={
                        "model": attempt_model,
                        "messages": [{"role": "user", "content": prompt}],
                        "max_tokens": 200,
                        "temperature": 0.0,
                    },
                    timeout=30.0,
                )
                if resp.status_code == 200:
                    raw_content = resp.json()["choices"][0]["message"]["content"]
                    used_model = attempt_model
                    break
                elif resp.status_code in (429, 503, 402):
                    logger.debug(f"AIValidator: {attempt_model} → HTTP {resp.status_code}, trying next")
                else:
                    logger.debug(f"AIValidator: {attempt_model} → HTTP {resp.status_code}, trying next")
            except httpx.TimeoutException:
                logger.debug(f"AIValidator: {attempt_model} timed out, trying next")
            except Exception as exc:
                logger.debug(f"AIValidator: {attempt_model} error: {exc}, trying next")

    if raw_content is None:
        logger.warning(f"AIValidator: all models failed for '{title[:60]}' — pass-through")
        return 1.0, "All AI models unavailable — defaulting to pass-through"

    if used_model != model:
        logger.info(f"AIValidator: used fallback model {used_model} (configured: {model})")

    content = _strip_thinking(raw_content)
    match = re.search(r"\{.*?\}", content, re.DOTALL)
    if not match:
        logger.warning(f"AIValidator: no JSON in response for '{title[:60]}' — pass-through")
        return 1.0, "Could not parse AI response"

    try:
        data = json.loads(match.group())
    except json.JSONDecodeError:
        logger.warning(f"AIValidator: JSON parse error for '{title[:60]}' — pass-through")
        return 1.0, "Could not parse AI response"

    if "authenticity" in data or "cloud_relevance" in data:
        auth = max(0.0, min(1.0, float(data.get("authenticity", 1.0))))
        cloud_rel = max(0.0, min(1.0, float(data.get("cloud_relevance", 0.5))))
        # Combined: cloud relevance weighted 60%, authenticity 40%
        score = round(0.4 * auth + 0.6 * cloud_rel, 3)
    else:
        score = max(0.0, min(1.0, float(data.get("score", 1.0))))

    reasoning = str(data.get("reasoning", ""))[:200]
    return score, reasoning


# ── Orchestrator ──────────────────────────────────────────────────────────────

async def _validate_one(event: RawEvent, api_key: str, model: str, timeout: int) -> RawEvent:
    """
    Run the full 3-agent pipeline for a single event.
    Mutates event.ai_score and event.credibility in-place.
    Never raises — all errors are caught and logged.
    """
    try:
        url = (event.url or "").strip()

        # Agent 1 + Agent 2 run concurrently
        (article_text, _accessible), corroborating = await asyncio.gather(
            _fetch_article(url, timeout) if url else asyncio.sleep(0, result=("", False)),
            _search_corroboration(event.title, timeout),
        )

        # Agent 3: AI scoring
        score, reasoning = await _analyze_with_ai(
            event.title, article_text, corroborating, api_key, model
        )

        event.ai_score = round(score, 3)

        # Scale credibility based on combined authenticity + cloud_relevance score.
        # Low cloud relevance (e.g. rural fire, unrelated news) → discount credibility
        # so the risk calculator naturally de-weights such events.
        if score < 0.35:
            event.credibility = round(event.credibility * score * 2.0, 3)
            logger.info(
                f"AIValidator: LOW score {score:.2f} (low cloud relevance or fake) "
                f"→ '{event.title[:70]}' | {reasoning}"
            )
        elif score < 0.55:
            event.credibility = round(event.credibility * (0.3 + score * 0.8), 3)
            logger.info(
                f"AIValidator: MODERATE score {score:.2f} → '{event.title[:70]}'"
            )

    except Exception as exc:
        logger.error(f"AIValidator: unexpected error for '{event.title[:60]}': {exc}", exc_info=True)
        event.ai_score = None  # Leave as unvalidated rather than wrong score

    return event


async def validate_events(events: list[RawEvent]) -> list[RawEvent]:
    """
    Main entry point. Validates RSS events through the 3-agent pipeline.

    Controlled by config:
      AI_VALIDATOR_ENABLED — master switch
      OPEN_ROUTER_KEY      — required
      AI_VALIDATOR_MODEL   — DeepSeek or any OpenRouter model
      AI_VALIDATOR_CONCURRENCY — parallel validation slots

    Non-RSS events and low-severity events are passed through unchanged.
    Returns the same list with ai_score and credibility updated in-place.
    """
    if not settings.ai_validator_enabled:
        return events

    if not settings.open_router_key:
        logger.warning("AIValidator: OPEN_ROUTER_KEY not set — validation skipped")
        return events

    # Select candidates: RSS events above min severity with a URL
    candidates = [
        ev for ev in events
        if ev.source not in _SKIP_SOURCES
        and ev.source.startswith("rss_")
        and ev.severity >= settings.ai_validator_min_severity
        and (ev.url or "").strip()
    ]

    if not candidates:
        return events

    logger.info(
        f"AIValidator: validating {len(candidates)} RSS events "
        f"(model={settings.ai_validator_model}, concurrency={settings.ai_validator_concurrency})"
    )

    # Process in concurrent batches
    sem = asyncio.Semaphore(settings.ai_validator_concurrency)

    async def _bounded(ev: RawEvent) -> RawEvent:
        async with sem:
            return await _validate_one(
                ev,
                settings.open_router_key,
                settings.ai_validator_model,
                settings.ai_validator_timeout,
            )

    validated = await asyncio.gather(*[_bounded(ev) for ev in candidates], return_exceptions=True)

    # Merge results back (handle any unexpected exceptions from gather)
    id_to_result: dict[int, RawEvent] = {}
    for item in validated:
        if isinstance(item, RawEvent) and item.id is not None:
            id_to_result[item.id] = item
        elif isinstance(item, Exception):
            logger.error(f"AIValidator: gather exception: {item}")

    # For in-memory events (id=None), match by object identity via list position
    ev_map = {id(ev): ev for ev in candidates}
    for item in validated:
        if isinstance(item, RawEvent) and id(item) in ev_map:
            ev_map[id(item)].ai_score = item.ai_score
            ev_map[id(item)].credibility = item.credibility

    passed = sum(1 for ev in candidates if (ev.ai_score or 1.0) >= 0.5)
    logger.info(f"AIValidator: done — {passed}/{len(candidates)} events passed (score ≥ 0.5)")
    return events
