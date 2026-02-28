from __future__ import annotations

from datetime import datetime
from typing import Optional

from pydantic import BaseModel, Field


# ── Request schemas ──────────────────────────────────────────────

class MessageRequest(BaseModel):
    sender_id: str
    recipient_id: Optional[str] = None
    message_text: str = Field(..., min_length=1, max_length=2000)
    platform: str = Field(default="whatsapp", pattern="^(whatsapp|sms|other)$")
    timestamp: Optional[datetime] = None
    transaction_amount: Optional[float] = None
    transaction_recipient: Optional[str] = None


class ReviewDecisionRequest(BaseModel):
    decision: str = Field(..., pattern="^(SCAM|LEGITIMATE|AMBIGUOUS)$")
    reviewer_confidence: float = Field(..., ge=0.0, le=1.0)
    notes: Optional[str] = None


class PatternRequest(BaseModel):
    text: str
    category: str
    severity: str = "high"
    source: str = "manual_entry"


# ── Response schemas ─────────────────────────────────────────────

class MessageResponse(BaseModel):
    message_id: str
    decision: str
    confidence: float
    confidence_band: list[float]
    stage_reached: int
    flags: list[str]
    reasoning: str
    human_review_queued: bool
    latency_ms: int


class ReviewResponse(BaseModel):
    review_id: str
    message_id: str
    message_text: Optional[str] = None
    sender_id: str
    system_confidence: float
    confidence_band: list[float]
    flags: list[str]
    stage_scores: dict
    similar_scams: list[dict]
    priority_rank: int
    budget_remaining: int


class ReviewDecisionResponse(BaseModel):
    review_id: str
    feedback_status: str
    quarantine_reason: Optional[str] = None
    budget_remaining: int


class StatusResponse(BaseModel):
    human_budget_remaining: int
    human_budget_reset_at: Optional[str] = None
    queue_depth: int
    decay_weights: dict
    decisions_last_hour: dict
    feedback_quarantine_count: int


class PatternResponse(BaseModel):
    id: str
    text: str
    category: str
    similarity: Optional[float] = None


class AnalyticsDecayResponse(BaseModel):
    weights: list[dict]


class AnalyticsFeedbackResponse(BaseModel):
    total_feedback: int
    quarantined: int
    applied: int
    cluster_ids: list[str]


class HealthResponse(BaseModel):
    status: str = "ok"
