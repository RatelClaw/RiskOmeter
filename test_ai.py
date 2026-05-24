#!/usr/bin/env python3
"""
Quick smoke-test for the OpenRouter AI connection.
Run: python3 test_ai.py
"""
import asyncio
import json
import os
import re
import sys
import httpx
from dotenv import load_dotenv

load_dotenv()

API_KEY   = os.getenv("OPEN_ROUTER_KEY", "")
MODEL     = os.getenv("AI_VALIDATOR_MODEL", "openai/gpt-oss-120b:free")
ENABLED   = os.getenv("AI_VALIDATOR_ENABLED", "false").lower() == "true"

# Fallback models if primary is unavailable (ordered by quality)
FALLBACK_MODELS = [
    "openai/gpt-oss-120b:free",
    "openai/gpt-oss-20b:free",
    "openrouter/free",
    "meta-llama/llama-3.3-70b-instruct:free",
    "nousresearch/hermes-3-llama-3.1-405b:free",
]

TEST_EVENT = "Israeli airstrikes hit Rafah after ceasefire collapse, killing 12"

PROMPT = f"""You are a cloud infrastructure risk analyst.

EVENT: {TEST_EVENT}

Rate this event on TWO dimensions:
1. authenticity (0-1): Is this a real current event?
2. cloud_relevance (0-1): Does this threaten cloud infrastructure?

Respond in JSON only:
{{"authenticity": <0.0-1.0>, "cloud_relevance": <0.0-1.0>, "reasoning": "<one sentence>"}}"""


async def call_model(client: httpx.AsyncClient, model: str) -> dict:
    resp = await client.post(
        "https://openrouter.ai/api/v1/chat/completions",
        headers={
            "Authorization": f"Bearer {API_KEY}",
            "Content-Type": "application/json",
            "HTTP-Referer": "https://geoshield.in",
            "X-Title": "RiskOmeter-Test",
        },
        json={
            "model": model,
            "messages": [{"role": "user", "content": PROMPT}],
            "max_tokens": 200,
            "temperature": 0.0,
        },
        timeout=30.0,
    )
    return resp


async def main() -> None:
    print("=" * 60)
    print("RiskOmeter — AI Validator smoke test")
    print("=" * 60)
    print(f"  AI_VALIDATOR_ENABLED : {ENABLED}")
    print(f"  AI_VALIDATOR_MODEL   : {MODEL}")
    print(f"  OPEN_ROUTER_KEY      : {'SET (' + API_KEY[:12] + '...)' if API_KEY else 'NOT SET'}")
    print()

    if not API_KEY:
        print("FAIL  OPEN_ROUTER_KEY is not set in .env")
        sys.exit(1)

    if not ENABLED:
        print("WARN  AI_VALIDATOR_ENABLED=false in .env — validator is disabled in production")
        print()

    print(f'Test event: "{TEST_EVENT}"')
    print()

    # Build model try-list: configured model first, then fallbacks (deduped)
    try_models = [MODEL] + [m for m in FALLBACK_MODELS if m != MODEL]

    async with httpx.AsyncClient() as client:
        resp = None
        used_model = None

        for attempt_model in try_models:
            print(f"Trying model: {attempt_model} ...", end=" ", flush=True)
            try:
                r = await call_model(client, attempt_model)
                if r.status_code == 200:
                    resp = r
                    used_model = attempt_model
                    print("OK")
                    break
                elif r.status_code in (429, 503):
                    print(f"rate-limited/unavailable — trying next")
                elif r.status_code == 404:
                    print(f"not found — trying next")
                else:
                    print(f"HTTP {r.status_code} — trying next")
            except httpx.TimeoutException:
                print("timed out — trying next")
            except Exception as exc:
                print(f"error: {exc} — trying next")

        if resp is None:
            print()
            print("FAIL  All models failed. Check your OpenRouter key or try again later.")
            sys.exit(1)

    print()

    raw_json = resp.json()
    content  = raw_json["choices"][0]["message"]["content"]

    # Strip DeepSeek <think> blocks
    content_clean = re.sub(r"<think>.*?</think>", "", content, flags=re.DOTALL).strip()

    match = re.search(r"\{.*?\}", content_clean, re.DOTALL)
    if not match:
        print(f"FAIL  Model responded but returned no JSON")
        print(f"      Raw output: {content[:400]}")
        sys.exit(1)

    data      = json.loads(match.group())
    auth      = float(data.get("authenticity", -1))
    cloud_rel = float(data.get("cloud_relevance", -1))
    reasoning = data.get("reasoning", "")
    combined  = round(0.4 * auth + 0.6 * cloud_rel, 3)

    usage = raw_json.get("usage", {})

    print(f"  Model used         : {used_model}")
    if used_model != MODEL:
        print(f"  (configured model  : {MODEL} — was unavailable)")
    print(f"  Authenticity       : {auth:.2f}")
    print(f"  Cloud relevance    : {cloud_rel:.2f}")
    print(f"  Combined score     : {combined:.3f}  (0.4×auth + 0.6×cloud_rel)")
    print(f"  Reasoning          : {reasoning}")
    print(f"  Tokens used        : prompt={usage.get('prompt_tokens','?')} completion={usage.get('completion_tokens','?')}")
    print()

    if combined > 0.5:
        print("RESULT  High cloud relevance — event would be flagged in production")
    elif combined > 0.3:
        print("RESULT  Moderate cloud relevance — credibility would be partially discounted")
    else:
        print("RESULT  Low cloud relevance — credibility would be heavily discounted")


if __name__ == "__main__":
    asyncio.run(main())
