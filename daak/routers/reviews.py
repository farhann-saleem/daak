"""Human Review endpoints — PRD Section 4.2."""

from __future__ import annotations

from datetime import datetime

from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy.orm import Session

from models.database import get_db
from models.schemas import ReviewResponse, ReviewDecisionRequest, ReviewDecisionResponse
from db.models import HumanReview, DecisionRecord, Message
from services import budget_manager, feedback_sanitizer, stage2_content

router = APIRouter(prefix="/api/v1/reviews", tags=["reviews"])


@router.get("/next", response_model=ReviewResponse)
def get_next_review(db: Session = Depends(get_db)):
    """Get highest-priority pending review."""
    review = (
        db.query(HumanReview)
        .filter(HumanReview.status == "pending")
        .order_by(HumanReview.priority_score.desc())
        .first()
    )
    if not review:
        raise HTTPException(status_code=404, detail="No pending reviews")

    dr = review.decision_record
    msg = dr.message if dr else None

    # Get similar scams for context
    similar: list[dict] = []
    if msg and msg.message_text:
        vs = stage2_content.vector_search(msg.message_text, n_results=3)
        similar = vs.get("similar_scams", [])

    stage_scores = {}
    if dr:
        stage_scores = {
            "stage_1_metadata": dr.stage1_score,
            "stage_2_keyword": dr.stage2_keyword_score,
            "stage_2_vector": dr.stage2_vector_score,
            "stage_2_framing": dr.stage2_framing_score,
        }
        if dr.stage3_llm_score is not None:
            stage_scores["stage_3_llm"] = dr.stage3_llm_score

    remaining = budget_manager.get_remaining(db)

    # Priority rank among pending
    rank = (
        db.query(HumanReview)
        .filter(
            HumanReview.status == "pending",
            HumanReview.priority_score >= review.priority_score,
        )
        .count()
    )

    return ReviewResponse(
        review_id=review.id,
        message_id=msg.id if msg else "",
        message_text=msg.message_text if msg else None,
        sender_id=msg.sender_id if msg else "",
        system_confidence=dr.final_confidence if dr else 0.0,
        confidence_band=[dr.confidence_low or 0, dr.confidence_high or 1] if dr else [0, 1],
        flags=dr.flags or [] if dr else [],
        stage_scores=stage_scores,
        similar_scams=similar,
        priority_rank=rank,
        budget_remaining=remaining,
    )


@router.post("/{review_id}/decide", response_model=ReviewDecisionResponse)
def submit_decision(
    review_id: str,
    req: ReviewDecisionRequest,
    db: Session = Depends(get_db),
):
    """Submit human decision for a review."""
    review = db.query(HumanReview).filter(HumanReview.id == review_id).first()
    if not review:
        raise HTTPException(status_code=404, detail="Review not found")
    if review.status != "pending":
        raise HTTPException(status_code=400, detail="Review already completed")

    # Update review
    review.human_decision = req.decision.lower()
    review.reviewer_confidence = req.reviewer_confidence
    review.notes = req.notes
    review.status = "completed"
    review.completed_at = datetime.utcnow()
    db.commit()

    # Create feedback with sanitizer
    # For now, empty reviewer history (single-reviewer hackathon demo)
    reviewer_history: list[HumanReview] = []
    feedback = feedback_sanitizer.create_feedback(
        db=db,
        review=review,
        label=req.decision.lower(),
        reviewer_history=reviewer_history,
    )

    # If feedback is applied (not quarantined) and verdict is SCAM,
    # add message text to ChromaDB as a new pattern
    if feedback.applied_to_system and req.decision == "SCAM":
        msg = review.decision_record.message if review.decision_record else None
        if msg and msg.message_text:
            import uuid
            stage2_content.add_pattern(
                pattern_id=f"confirmed_{uuid.uuid4().hex[:8]}",
                text=msg.message_text,
                category="human_confirmed_scam",
                severity="high",
                source="human_review",
            )

    remaining = budget_manager.get_remaining(db)

    status = "QUARANTINED" if feedback.is_quarantined else "APPLIED"

    return ReviewDecisionResponse(
        review_id=review_id,
        feedback_status=status,
        quarantine_reason=feedback.quarantine_reason,
        budget_remaining=remaining,
    )
