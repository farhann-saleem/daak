"""Decision Engine — aggregates stage scores with decay weights.

Implements the exact thresholds and formulas from PRD Section 3.
"""

from __future__ import annotations

from typing import Optional

from config import settings


# PRD base weights
STAGE_WEIGHTS = {
    "stage1": 0.25,
    "stage2": 0.45,
    "stage3": 0.30,
}

# Framing analyzer weight (additive signal alongside stage2)
FRAMING_WEIGHT = 0.20


def compute_final_confidence(
    stage1_score: float,
    stage2_score: Optional[float],
    stage3_score: Optional[float],
    decay_factors: dict,
    framing_score: Optional[float] = None,
) -> tuple[float, float, float]:
    """Compute weighted final confidence using decay factors.

    Returns (final_confidence, confidence_low, confidence_high).
    framing_score is an additive signal weighted at 0.20.
    """
    numerator = 0.0
    denominator = 0.0

    # Stage 1 — always available
    w1 = STAGE_WEIGHTS["stage1"] * decay_factors.get("metadata_rules", 1.0)
    numerator += stage1_score * w1
    denominator += w1

    # Stage 2 — available if not None
    if stage2_score is not None:
        # Use average of keyword and vector decay
        kw_decay = decay_factors.get("keyword_scanner", 1.0)
        vec_decay = decay_factors.get("vector_similarity", 1.0)
        avg_s2_decay = (kw_decay + vec_decay) / 2.0
        w2 = STAGE_WEIGHTS["stage2"] * avg_s2_decay
        numerator += stage2_score * w2
        denominator += w2

    # Framing signal — separate from keyword/vector blend
    if framing_score is not None:
        framing_decay = decay_factors.get("framing_analyzer", 1.0)
        wf = FRAMING_WEIGHT * framing_decay
        numerator += framing_score * wf
        denominator += wf

    # Stage 3 — available if not None
    if stage3_score is not None:
        w3 = STAGE_WEIGHTS["stage3"] * decay_factors.get("llm_analysis", 1.0)
        numerator += stage3_score * w3
        denominator += w3

    if denominator == 0:
        fc = 0.5
    else:
        fc = numerator / denominator

    fc = max(0.0, min(1.0, fc))

    # Confidence band: widen based on how few stages contributed
    stages_used = 1 + (1 if stage2_score is not None else 0) + (1 if stage3_score is not None else 0)
    band_width = 0.30 / stages_used  # more stages → narrower band
    cl = max(0.0, fc - band_width)
    ch = min(1.0, fc + band_width)

    return round(fc, 3), round(cl, 3), round(ch, 3)


def decide(
    final_confidence: float,
    human_budget_remaining: int,
    threshold_shift: float = 0.0,
) -> str:
    """5-action decision logic from PRD Section 3.

    threshold_shift: dynamic shift from budget manager (widens auto-resolve bands).
    """
    allow_threshold = settings.AUTO_ALLOW_THRESHOLD + threshold_shift
    block_threshold = settings.AUTO_BLOCK_THRESHOLD - threshold_shift

    if final_confidence < allow_threshold:
        return "AUTO_ALLOW"
    elif final_confidence > block_threshold:
        return "AUTO_BLOCK"
    elif human_budget_remaining <= 0:
        # Budget exhausted — shift thresholds aggressively
        if final_confidence < 0.35:
            return "AUTO_ALLOW"
        elif final_confidence > 0.70:
            return "AUTO_BLOCK"
        else:
            return "DEFER"
    elif 0.40 <= final_confidence <= 0.80:
        return "ESCALATE"
    else:
        return "DEFER"


def determine_dominant_method(
    stage1_score: float,
    stage2_keyword_score: Optional[float],
    stage2_vector_score: Optional[float],
    stage3_score: Optional[float],
    decay_factors: dict,
    framing_score: Optional[float] = None,
) -> Optional[str]:
    """Find which method's weighted score is >50% of total — used for decay tracking."""
    contributions: dict[str, float] = {}

    w1 = STAGE_WEIGHTS["stage1"] * decay_factors.get("metadata_rules", 1.0)
    contributions["metadata_rules"] = stage1_score * w1

    total = contributions["metadata_rules"]

    if stage2_keyword_score is not None:
        kw_decay = decay_factors.get("keyword_scanner", 1.0)
        kw_w = STAGE_WEIGHTS["stage2"] * kw_decay * 0.6  # 60% of stage2 weight
        contributions["keyword_scanner"] = stage2_keyword_score * kw_w
        total += contributions["keyword_scanner"]

    if stage2_vector_score is not None:
        vec_decay = decay_factors.get("vector_similarity", 1.0)
        vec_w = STAGE_WEIGHTS["stage2"] * vec_decay * 0.4  # 40% of stage2 weight
        contributions["vector_similarity"] = stage2_vector_score * vec_w
        total += contributions["vector_similarity"]

    if framing_score is not None:
        framing_decay = decay_factors.get("framing_analyzer", 1.0)
        framing_w = FRAMING_WEIGHT * framing_decay
        contributions["framing_analyzer"] = framing_score * framing_w
        total += contributions["framing_analyzer"]

    if stage3_score is not None:
        w3 = STAGE_WEIGHTS["stage3"] * decay_factors.get("llm_analysis", 1.0)
        contributions["llm_analysis"] = stage3_score * w3
        total += contributions["llm_analysis"]

    if total == 0:
        return None

    for method, contrib in contributions.items():
        if contrib / total > 0.50:
            return method

    return None
