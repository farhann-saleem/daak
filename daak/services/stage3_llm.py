"""Stage 3 — LLM Analysis via Ollama (<8 s target).

Uses local Ollama model for nuanced scam classification on ambiguous cases.
"""

from __future__ import annotations

import json
import logging
from typing import Optional

import httpx

from config import settings

logger = logging.getLogger(__name__)

SYSTEM_PROMPT = """You are a fraud analyst specializing in Pakistani mobile money scams \
(Easypaisa, JazzCash, UPaisa). You analyze messages in Roman Urdu, \
Urdu, and English. You must reason carefully about context before classifying.

RULES:
1. Roman Urdu is informal transliteration. "paisa bhejo" can be \
innocent between friends or a scam demand. CONTEXT MATTERS.
2. You must output a CONFIDENCE BAND, not a single number. If \
uncertain, make the band wide (e.g., 0.3-0.7).
3. Classify urgency manipulation separately from financial request. \
Both must be present for high scam confidence.
4. Never classify cultural norms as scams. Elders asking family for \
money ("beta paisa bhejo") is normal."""

USER_TEMPLATE = """Analyze this message for scam indicators:

MESSAGE: "{message_text}"

METADATA:
- Sender: {sender_id} (known contact: {is_known_contact})
- Platform: {platform}
- Transaction amount requested: {transaction_amount} PKR
- Time: {timestamp}
- Sender message frequency (last 24h): {sender_frequency}

KEYWORD FLAGS ALREADY DETECTED: {flags_list}
SIMILAR KNOWN SCAMS (top match similarity {similarity_score}): \
"{similar_scam_text}"

Respond in EXACTLY this JSON format:
{{
  "classification": "SCAM" or "LEGITIMATE" or "AMBIGUOUS",
  "confidence_low": <float 0.0-1.0>,
  "confidence_high": <float 0.0-1.0>,
  "urgency_manipulation": <bool>,
  "financial_request": <bool>,
  "impersonation_detected": <bool>,
  "reasoning": "<2-3 sentences explaining your analysis>"
}}"""

# Track consecutive failures for degradation
_consecutive_failures = 0
_degraded_until: float = 0


def _parse_llm_json(raw: str) -> Optional[dict]:
    """Try to extract valid JSON from LLM output."""
    # Try direct parse
    try:
        return json.loads(raw)
    except json.JSONDecodeError:
        pass
    # Try to find JSON block
    start = raw.find("{")
    end = raw.rfind("}") + 1
    if start >= 0 and end > start:
        try:
            return json.loads(raw[start:end])
        except json.JSONDecodeError:
            pass
    return None


def _validate_response(data: dict) -> bool:
    """Validate LLM response sanity."""
    required = ["classification", "confidence_low", "confidence_high"]
    if not all(k in data for k in required):
        return False
    if data["classification"] not in ("SCAM", "LEGITIMATE", "AMBIGUOUS"):
        return False
    cl = data["confidence_low"]
    ch = data["confidence_high"]
    if not (0.0 <= cl <= 1.0 and 0.0 <= ch <= 1.0):
        return False
    if cl > ch:
        return False
    # Cross-check: if says SCAM but confidence_high < 0.4 → inconsistent
    if data["classification"] == "SCAM" and ch < 0.4:
        return False
    return True


async def analyze(
    message_text: str,
    sender_id: str,
    platform: str,
    timestamp: str,
    transaction_amount: Optional[float],
    sender_frequency: int,
    is_known_contact: bool,
    flags: list[str],
    similar_scams: list[dict],
) -> dict:
    """Call Ollama for Stage 3 LLM analysis.

    Returns stage3 result dict or fallback on failure.
    """
    import time
    global _consecutive_failures, _degraded_until

    # Check degradation
    if time.time() < _degraded_until:
        return {
            "stage3_score": None,
            "stage3_reasoning": "Stage 3 degraded — too many consecutive LLM failures",
            "llm_classification": None,
            "confidence_low": None,
            "confidence_high": None,
            "degraded": True,
        }

    sim_text = ""
    sim_score = 0.0
    if similar_scams:
        sim_text = similar_scams[0].get("text", "")
        sim_score = similar_scams[0].get("similarity", 0.0)

    user_msg = USER_TEMPLATE.format(
        message_text=message_text,
        sender_id=sender_id,
        is_known_contact=is_known_contact,
        platform=platform,
        transaction_amount=transaction_amount or "N/A",
        timestamp=timestamp,
        sender_frequency=sender_frequency,
        flags_list=", ".join(flags) if flags else "none",
        similarity_score=sim_score,
        similar_scam_text=sim_text or "none",
    )

    try:
        async with httpx.AsyncClient(timeout=15.0) as client:
            resp = await client.post(
                f"{settings.OLLAMA_BASE_URL}/api/chat",
                json={
                    "model": settings.OLLAMA_MODEL,
                    "messages": [
                        {"role": "system", "content": SYSTEM_PROMPT},
                        {"role": "user", "content": user_msg},
                    ],
                    "stream": False,
                    "format": "json",
                },
            )
            resp.raise_for_status()
            body = resp.json()
            raw_content = body.get("message", {}).get("content", "")

        parsed = _parse_llm_json(raw_content)
        if parsed is None:
            raise ValueError("Could not parse JSON from LLM output")

        if not _validate_response(parsed):
            raise ValueError(f"LLM response failed validation: {parsed}")

        _consecutive_failures = 0

        cl = parsed["confidence_low"]
        ch = parsed["confidence_high"]
        score = (cl + ch) / 2.0

        return {
            "stage3_score": round(score, 3),
            "stage3_reasoning": parsed.get("reasoning", ""),
            "llm_classification": parsed["classification"],
            "confidence_low": cl,
            "confidence_high": ch,
            "urgency_manipulation": parsed.get("urgency_manipulation", False),
            "financial_request": parsed.get("financial_request", False),
            "impersonation_detected": parsed.get("impersonation_detected", False),
            "degraded": False,
        }

    except Exception as e:
        logger.error("Stage 3 LLM error: %s", e)
        _consecutive_failures += 1
        if _consecutive_failures >= 3:
            _degraded_until = time.time() + 600  # disable for 10 min
            logger.warning("Stage 3 degraded for 10 minutes after %d failures", _consecutive_failures)

        return {
            "stage3_score": None,
            "stage3_reasoning": f"LLM error: {e}",
            "llm_classification": None,
            "confidence_low": None,
            "confidence_high": None,
            "degraded": _consecutive_failures >= 3,
        }
