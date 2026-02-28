"""System Status endpoint — PRD Section 4.3."""

from __future__ import annotations

from datetime import datetime, timedelta

from fastapi import APIRouter, Depends
from sqlalchemy.orm import Session

from models.database import get_db
from models.schemas import StatusResponse
from db.models import DecisionRecord, HumanReview, FeedbackLog
from services import decay_manager, budget_manager

router = APIRouter(prefix="/api/v1", tags=["status"])


@router.get("/status", response_model=StatusResponse)
def get_status(db: Session = Depends(get_db)):
    remaining = budget_manager.get_remaining(db)
    reset_at = budget_manager.get_reset_time()
    weights = decay_manager.get_decay_weights(db)

    # Queue depth
    queue_depth = (
        db.query(HumanReview)
        .filter(HumanReview.status == "pending")
        .count()
    )

    # Decisions last hour
    one_hour_ago = datetime.utcnow() - timedelta(hours=1)
    recent = (
        db.query(DecisionRecord)
        .filter(DecisionRecord.created_at >= one_hour_ago)
        .all()
    )
    decisions_last_hour = {
        "AUTO_ALLOW": 0,
        "AUTO_BLOCK": 0,
        "ESCALATE": 0,
        "DEFER": 0,
        "REQUEST_MORE_DATA": 0,
    }
    for d in recent:
        key = d.decision.upper()
        if key in decisions_last_hour:
            decisions_last_hour[key] += 1

    # Quarantine count
    quarantine_count = (
        db.query(FeedbackLog)
        .filter(FeedbackLog.is_quarantined == True)
        .count()
    )

    return StatusResponse(
        human_budget_remaining=remaining,
        human_budget_reset_at=reset_at,
        queue_depth=queue_depth,
        decay_weights=weights,
        decisions_last_hour=decisions_last_hour,
        feedback_quarantine_count=quarantine_count,
    )
