"""Feedback Sanitizer — Poisoned Feedback Loop Defense (PRD Section 10).

Label trust scoring, coordinated cluster detection, and quarantine.
"""

from __future__ import annotations

import uuid
from datetime import datetime, timedelta
from typing import Optional

from sqlalchemy.orm import Session

from db.models import FeedbackLog, HumanReview, DecisionRecord, Message


def compute_label_trust(
    review: HumanReview,
    reviewer_history: list[HumanReview],
) -> float:
    """Compute trust score for a human label (PRD Section 10)."""
    trust = 0.5  # base

    # Factor 1: reviewer historical accuracy
    if reviewer_history:
        agreements = 0
        for past in reviewer_history:
            dr = past.decision_record
            if dr is None:
                continue
            sys_conf = dr.final_confidence
            if past.human_decision == "scam" and sys_conf > 0.5:
                agreements += 1
            elif past.human_decision == "legitimate" and sys_conf < 0.5:
                agreements += 1
            elif past.human_decision == "ambiguous" and 0.3 <= sys_conf <= 0.7:
                agreements += 1
        agreement_rate = agreements / len(reviewer_history) if reviewer_history else 0.5
        trust += (agreement_rate - 0.5) * 0.3

    # Factor 2: reviewer confidence alignment
    if review.reviewer_confidence is not None and review.reviewer_confidence < 0.6:
        trust -= 0.1

    # Factor 3: contrarian penalty
    dr = review.decision_record
    if dr:
        system_leaning = dr.final_confidence
        if review.human_decision == "scam" and system_leaning < 0.3:
            trust -= 0.15
        elif review.human_decision == "legitimate" and system_leaning > 0.7:
            trust -= 0.15

    return max(0.1, min(1.0, trust))


def check_for_coordination(
    db: Session,
    new_label: str,
    window_minutes: int = 5,
) -> tuple[bool, Optional[str]]:
    """Detect coordinated label attacks (PRD Section 10).

    If 10+ similar labels arrive within window, flag as coordinated.
    Returns (is_coordinated, cluster_id).
    """
    cutoff = datetime.utcnow() - timedelta(minutes=window_minutes)
    recent = (
        db.query(FeedbackLog)
        .filter(
            FeedbackLog.created_at >= cutoff,
            FeedbackLog.label == new_label,
        )
        .all()
    )

    if len(recent) < 10:
        return False, None

    # Check if they target similar message patterns via simple token overlap
    target_texts: list[str] = []
    for fl in recent:
        rev = fl.review
        if rev and rev.decision_record and rev.decision_record.message:
            txt = rev.decision_record.message.message_text or ""
            target_texts.append(txt.lower())

    if not target_texts:
        return False, None

    # Jaccard-like: find tokens appearing in >60% of messages
    from collections import Counter
    all_tokens: Counter = Counter()
    for txt in target_texts:
        tokens = set(txt.split())
        for t in tokens:
            all_tokens[t] += 1

    threshold = len(target_texts) * 0.6
    common_tokens = [t for t, c in all_tokens.items() if c >= threshold and len(t) > 2]

    if len(common_tokens) >= 3:
        cluster_id = f"cluster_{uuid.uuid4().hex[:8]}"
        # Quarantine all recent
        for fl in recent:
            fl.is_quarantined = True
            fl.quarantine_reason = "cluster_detected"
            fl.cluster_id = cluster_id
        db.commit()
        return True, cluster_id

    return False, None


def create_feedback(
    db: Session,
    review: HumanReview,
    label: str,
    reviewer_history: list[HumanReview],
) -> FeedbackLog:
    """Create a feedback log entry with trust scoring and coordination check."""
    trust = compute_label_trust(review, reviewer_history)
    is_coord, cluster_id = check_for_coordination(db, label)

    is_quarantined = is_coord or trust < 0.3
    quarantine_reason = None
    if is_coord:
        quarantine_reason = "cluster_detected"
    elif trust < 0.3:
        quarantine_reason = "low_trust"

    # Quarantine duration: 5 min for hackathon demo
    quarantine_expires = None
    if is_quarantined:
        quarantine_expires = datetime.utcnow() + timedelta(minutes=5)

    feedback = FeedbackLog(
        id=f"fb_{uuid.uuid4().hex[:12]}",
        review_id=review.id,
        label=label,
        label_confidence=round(trust, 3),
        is_quarantined=is_quarantined,
        quarantine_reason=quarantine_reason,
        cluster_id=cluster_id,
        applied_to_system=not is_quarantined,
        quarantine_expires_at=quarantine_expires,
        created_at=datetime.utcnow(),
    )
    db.add(feedback)
    db.commit()
    db.refresh(feedback)
    return feedback


def get_feedback_stats(db: Session) -> dict:
    """Stats for analytics endpoint."""
    total = db.query(FeedbackLog).count()
    quarantined = db.query(FeedbackLog).filter(FeedbackLog.is_quarantined == True).count()
    applied = db.query(FeedbackLog).filter(FeedbackLog.applied_to_system == True).count()
    cluster_ids = [
        r[0]
        for r in db.query(FeedbackLog.cluster_id)
        .filter(FeedbackLog.cluster_id.isnot(None))
        .distinct()
        .all()
    ]
    return {
        "total_feedback": total,
        "quarantined": quarantined,
        "applied": applied,
        "cluster_ids": cluster_ids,
    }
