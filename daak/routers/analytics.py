"""Analytics endpoints — PRD Section 4.5."""

from __future__ import annotations

from fastapi import APIRouter, Depends
from sqlalchemy.orm import Session

from models.database import get_db
from models.schemas import AnalyticsDecayResponse, AnalyticsFeedbackResponse
from services import decay_manager, feedback_sanitizer

router = APIRouter(prefix="/api/v1/analytics", tags=["analytics"])


@router.get("/decay", response_model=AnalyticsDecayResponse)
def get_decay_analytics(db: Session = Depends(get_db)):
    history = decay_manager.get_decay_history(db, hours=24)
    return AnalyticsDecayResponse(weights=history)


@router.get("/feedback", response_model=AnalyticsFeedbackResponse)
def get_feedback_analytics(db: Session = Depends(get_db)):
    stats = feedback_sanitizer.get_feedback_stats(db)
    return AnalyticsFeedbackResponse(**stats)
