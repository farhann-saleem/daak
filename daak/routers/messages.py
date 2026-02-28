"""Message ingestion endpoints — POST /api/v1/messages."""

from __future__ import annotations

import time
import uuid
from datetime import datetime
from typing import Optional

from fastapi import APIRouter, Depends, UploadFile, File, Form
from sqlalchemy.orm import Session

from config import settings
from models.database import get_db
from models.schemas import MessageRequest, MessageResponse
from db.models import Message, DecisionRecord, HumanReview
from services import (
    stage1_metadata,
    stage2_content,
    stage3_llm,
    decision_engine,
    decay_manager,
    budget_manager,
)

router = APIRouter(prefix="/api/v1/messages", tags=["messages"])


async def _process_message(
    sender_id: str,
    recipient_id: Optional[str],
    message_text: str,
    platform: str,
    timestamp: Optional[datetime],
    transaction_amount: Optional[float],
    transaction_recipient: Optional[str],
    db: Session,
    ocr_text: Optional[str] = None,
    ocr_confidence: Optional[float] = None,
) -> MessageResponse:
    t0 = time.time()
    msg_id = f"msg_{uuid.uuid4().hex[:12]}"
    ts = timestamp or datetime.utcnow()

    # Save message
    has_link = stage1_metadata.has_link(message_text)
    lang_dist = stage1_metadata.detect_language_distribution(message_text)

    msg = Message(
        id=msg_id,
        sender_id=sender_id,
        recipient_id=recipient_id,
        message_text=message_text,
        ocr_text=ocr_text,
        ocr_confidence=ocr_confidence,
        platform=platform,
        timestamp=ts,
        transaction_amount=transaction_amount,
        transaction_recipient=transaction_recipient,
        has_link=has_link,
        language_distribution=lang_dist,
        created_at=datetime.utcnow(),
    )
    db.add(msg)
    db.commit()

    # Get decay weights
    decay_factors = decay_manager.get_decay_weights(db)

    # ── Stage 1 ──
    s1 = stage1_metadata.analyze(
        sender_id=sender_id,
        message_text=message_text,
        platform=platform,
        timestamp=ts,
        transaction_amount=transaction_amount,
        db=db,
    )
    all_flags = list(s1["flags"])
    stage_reached = 1

    # Should we run Stage 2?
    s2_result = None
    s2_keyword = None
    s2_vector = None
    s2_framing = None
    s2_blended = None
    similar_scams: list[dict] = []
    top_match_id = None

    if 0.2 <= s1["stage1_score"] <= 0.8:
        s2_result = stage2_content.analyze(message_text)
        s2_keyword = s2_result["stage2_keyword_score"]
        s2_vector = s2_result["stage2_vector_score"]
        s2_framing = s2_result["stage2_framing_score"]
        s2_blended = s2_result["stage2_blended"]
        similar_scams = s2_result["similar_scams"]
        top_match_id = s2_result["top_match_id"]
        all_flags.extend(s2_result["flags"])
        stage_reached = 2

    # Compute intermediate confidence
    fc, cl, ch = decision_engine.compute_final_confidence(
        stage1_score=s1["stage1_score"],
        stage2_score=s2_blended,
        stage3_score=None,
        decay_factors=decay_factors,
        framing_score=s2_framing,
    )

    # Should we run Stage 3?
    s3_result = None
    s3_score = None
    s3_reasoning = ""
    budget_remaining = budget_manager.get_remaining(db)

    if 0.4 <= fc <= 0.8 and budget_remaining > 0 and s2_result is not None:
        is_known = db.query(Message).filter(Message.sender_id == sender_id).count() > 1
        s3_result = await stage3_llm.analyze(
            message_text=message_text,
            sender_id=sender_id,
            platform=platform,
            timestamp=ts.isoformat(),
            transaction_amount=transaction_amount,
            sender_frequency=s1["sender_frequency"],
            is_known_contact=is_known,
            flags=all_flags,
            similar_scams=similar_scams,
        )
        if s3_result and s3_result.get("stage3_score") is not None:
            s3_score = s3_result["stage3_score"]
            s3_reasoning = s3_result.get("stage3_reasoning", "")
            stage_reached = 3
            # Update confidence band from LLM
            if s3_result.get("confidence_low") is not None:
                cl = min(cl, s3_result["confidence_low"])
                ch = max(ch, s3_result["confidence_high"])

    # Final confidence with all available stages
    fc, cl_final, ch_final = decision_engine.compute_final_confidence(
        stage1_score=s1["stage1_score"],
        stage2_score=s2_blended,
        stage3_score=s3_score,
        decay_factors=decay_factors,
        framing_score=s2_framing,
    )
    # Merge LLM band if available
    if s3_result and s3_result.get("confidence_low") is not None:
        cl_final = min(cl_final, s3_result["confidence_low"])
        ch_final = max(ch_final, s3_result["confidence_high"])

    # Decide
    threshold_shift = budget_manager.get_dynamic_threshold_shift(db)
    budget_remaining = budget_manager.get_remaining(db)
    action = decision_engine.decide(fc, budget_remaining, threshold_shift)

    # Track dominant method for decay
    dominant = decision_engine.determine_dominant_method(
        stage1_score=s1["stage1_score"],
        stage2_keyword_score=s2_keyword,
        stage2_vector_score=s2_vector,
        stage3_score=s3_score,
        decay_factors=decay_factors,
        framing_score=s2_framing,
    )
    if dominant:
        decay_manager.record_method_usage(db, dominant, msg_id, was_decisive=True)
    # Record all used methods (non-decisive)
    decay_manager.record_method_usage(db, "metadata_rules", msg_id, was_decisive=(dominant == "metadata_rules"))
    if s2_keyword is not None:
        decay_manager.record_method_usage(db, "keyword_scanner", msg_id, was_decisive=(dominant == "keyword_scanner"))
    if s2_vector is not None:
        decay_manager.record_method_usage(db, "vector_similarity", msg_id, was_decisive=(dominant == "vector_similarity"))
    if s2_framing is not None:
        decay_manager.record_method_usage(db, "framing_analyzer", msg_id, was_decisive=(dominant == "framing_analyzer"))
    if s3_score is not None:
        decay_manager.record_method_usage(db, "llm_analysis", msg_id, was_decisive=(dominant == "llm_analysis"))

    # Recompute decay weights
    decay_factors = decay_manager.recompute_weights(db)

    latency_ms = int((time.time() - t0) * 1000)

    # Build reasoning
    reasoning_parts: list[str] = []
    if s1["flags"]:
        reasoning_parts.append(f"Metadata flags: {', '.join(s1['flags'])}.")
    if s2_result:
        kw_matches = [m["phrase"] for m in s2_result.get("matched_keywords", [])]
        if kw_matches:
            reasoning_parts.append(f"Keyword matches: {', '.join(kw_matches[:3])}.")
        if similar_scams:
            reasoning_parts.append(f"Top scam similarity: {similar_scams[0].get('similarity', 0):.2f}.")
        framings = s2_result.get("framings_detected", [])
        if framings:
            ftypes = [f["type"] for f in framings]
            reasoning_parts.append(f"Framing tactics: {', '.join(ftypes)}.")
    if s3_reasoning:
        reasoning_parts.append(s3_reasoning)
    reasoning = " ".join(reasoning_parts) or f"Confidence {fc:.2f} — {action}."

    # Create decision record
    dec_id = f"dec_{uuid.uuid4().hex[:12]}"
    decision_rec = DecisionRecord(
        id=dec_id,
        message_id=msg_id,
        decision=action.lower(),
        final_confidence=fc,
        confidence_low=cl_final,
        confidence_high=ch_final,
        stage_reached=stage_reached,
        stage1_score=s1["stage1_score"],
        stage2_keyword_score=s2_keyword,
        stage2_vector_score=s2_vector,
        stage2_framing_score=s2_framing,
        stage2_vector_top_match_id=top_match_id,
        stage3_llm_score=s3_score,
        stage3_llm_reasoning=s3_reasoning or None,
        flags=list(set(all_flags)),
        latency_ms=latency_ms,
        decay_weights_snapshot=decay_factors,
        created_at=datetime.utcnow(),
    )
    db.add(decision_rec)
    db.commit()

    # Queue for human review if ESCALATE
    human_queued = False
    if action == "ESCALATE":
        if budget_manager.consume(db):
            priority = _compute_priority(cl_final, ch_final, transaction_amount, stage_reached)
            review = HumanReview(
                id=f"rev_{uuid.uuid4().hex[:12]}",
                decision_id=dec_id,
                priority_score=priority,
                status="pending",
                assigned_at=datetime.utcnow(),
            )
            db.add(review)
            db.commit()
            human_queued = True

    return MessageResponse(
        message_id=msg_id,
        decision=action,
        confidence=fc,
        confidence_band=[cl_final, ch_final],
        stage_reached=stage_reached,
        flags=list(set(all_flags)),
        reasoning=reasoning,
        human_review_queued=human_queued,
        latency_ms=latency_ms,
    )


def _compute_priority(
    confidence_low: float,
    confidence_high: float,
    transaction_amount: Optional[float],
    stage_reached: int,
) -> float:
    """PRD Section 9 priority ranking."""
    gap = confidence_high - confidence_low
    priority = gap * 100

    if transaction_amount and transaction_amount >= 50000:
        priority *= 2.0
    elif transaction_amount and transaction_amount >= 10000:
        priority *= 1.5

    if stage_reached >= 2:
        priority *= 1.2

    return round(priority, 2)


@router.post("", response_model=MessageResponse)
async def submit_message(
    req: MessageRequest,
    db: Session = Depends(get_db),
):
    return await _process_message(
        sender_id=req.sender_id,
        recipient_id=req.recipient_id,
        message_text=req.message_text,
        platform=req.platform,
        timestamp=req.timestamp,
        transaction_amount=req.transaction_amount,
        transaction_recipient=req.transaction_recipient,
        db=db,
    )


@router.post("/screenshot", response_model=MessageResponse)
async def submit_screenshot(
    image: UploadFile = File(...),
    sender_id: str = Form(...),
    platform: str = Form(default="whatsapp"),
    transaction_amount: Optional[float] = Form(default=None),
    db: Session = Depends(get_db),
):
    from services.ocr_service import extract_text
    image_bytes = await image.read()
    text, confidence = extract_text(image_bytes)
    if not text:
        return MessageResponse(
            message_id="",
            decision="REQUEST_MORE_DATA",
            confidence=0.0,
            confidence_band=[0.0, 0.0],
            stage_reached=0,
            flags=["ocr_failed"],
            reasoning="OCR could not extract text from the screenshot.",
            human_review_queued=False,
            latency_ms=0,
        )
    return await _process_message(
        sender_id=sender_id,
        recipient_id=None,
        message_text=text,
        platform=platform,
        timestamp=None,
        transaction_amount=transaction_amount,
        transaction_recipient=None,
        db=db,
        ocr_text=text,
        ocr_confidence=confidence,
    )
