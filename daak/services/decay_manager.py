"""Decay Manager — Signal Collapse Rule from PRD Section 8.

Tracks method usage and computes decay weights to prevent over-reliance
on any single detection method.
"""

from __future__ import annotations

from datetime import datetime, timedelta

from sqlalchemy.orm import Session

from config import settings
from db.models import DecayWeight, MethodUsage

METHOD_NAMES = ["keyword_scanner", "vector_similarity", "metadata_rules", "llm_analysis", "framing_analyzer"]


def compute_decay(usage_count: int, total_decisions: int) -> float:
    """Compute decay factor between DECAY_FLOOR (0.3) and 1.0.

    Exact formula from PRD Section 8.
    """
    if total_decisions == 0:
        return 1.0

    usage_ratio = usage_count / total_decisions

    if usage_ratio <= settings.DECAY_START_THRESHOLD:
        return 1.0

    # Linear decay from 1.0 to DECAY_FLOOR as usage goes 40%→100%
    decay = 1.0 - (
        (usage_ratio - settings.DECAY_START_THRESHOLD)
        / (1.0 - settings.DECAY_START_THRESHOLD)
    ) * (1.0 - settings.DECAY_FLOOR)

    return max(decay, settings.DECAY_FLOOR)


def get_current_window_start() -> datetime:
    """Align to clock-hour boundary."""
    now = datetime.utcnow()
    return now.replace(minute=0, second=0, microsecond=0)


def get_decay_weights(db: Session) -> dict[str, float]:
    """Get current decay weights for all methods."""
    weights: dict[str, float] = {}
    for method in METHOD_NAMES:
        row = (
            db.query(DecayWeight)
            .filter(DecayWeight.method_name == method)
            .order_by(DecayWeight.last_updated.desc())
            .first()
        )
        weights[method] = row.weight if row else 1.0
    return weights


def record_method_usage(
    db: Session,
    method_name: str,
    message_id: str,
    was_decisive: bool,
) -> None:
    """Record that a method was used (and whether it was dominant)."""
    usage = MethodUsage(
        method_name=method_name,
        triggered_at=datetime.utcnow(),
        was_decisive=was_decisive,
        message_id=message_id,
    )
    db.add(usage)
    db.commit()


def recompute_weights(db: Session) -> dict[str, float]:
    """Recompute decay weights based on decisive usage in current window.

    Called after each decision to keep weights fresh.
    """
    window_start = get_current_window_start()

    # Total decisive triggers in this window
    total_decisive = (
        db.query(MethodUsage)
        .filter(
            MethodUsage.triggered_at >= window_start,
            MethodUsage.was_decisive == True,
        )
        .count()
    )

    new_weights: dict[str, float] = {}

    for method in METHOD_NAMES:
        decisive_count = (
            db.query(MethodUsage)
            .filter(
                MethodUsage.method_name == method,
                MethodUsage.triggered_at >= window_start,
                MethodUsage.was_decisive == True,
            )
            .count()
        )

        weight = compute_decay(decisive_count, max(total_decisive, 1))
        new_weights[method] = round(weight, 3)

        # Upsert decay weight record
        existing = (
            db.query(DecayWeight)
            .filter(
                DecayWeight.method_name == method,
                DecayWeight.window_start >= window_start,
            )
            .first()
        )
        if existing:
            existing.weight = weight
            existing.usage_count_window = decisive_count
            existing.last_updated = datetime.utcnow()
        else:
            db.add(DecayWeight(
                method_name=method,
                weight=weight,
                usage_count_window=decisive_count,
                window_start=window_start,
                last_updated=datetime.utcnow(),
            ))

    db.commit()
    return new_weights


def get_decay_history(db: Session, hours: int = 24) -> list[dict]:
    """Return decay weight history for analytics."""
    cutoff = datetime.utcnow() - timedelta(hours=hours)
    rows = (
        db.query(DecayWeight)
        .filter(DecayWeight.last_updated >= cutoff)
        .order_by(DecayWeight.last_updated.asc())
        .all()
    )
    return [
        {
            "method_name": r.method_name,
            "weight": r.weight,
            "usage_count": r.usage_count_window,
            "timestamp": r.last_updated.isoformat() if r.last_updated else None,
        }
        for r in rows
    ]
