import enum
from datetime import datetime

from sqlalchemy import (
    Column, Integer, String, Float, DateTime, Boolean, JSON,
    ForeignKey, Text,
)
from sqlalchemy.orm import relationship

from models.database import Base


class Platform(str, enum.Enum):
    WHATSAPP = "whatsapp"
    SMS = "sms"
    OTHER = "other"


class Decision(str, enum.Enum):
    AUTO_ALLOW = "auto_allow"
    AUTO_BLOCK = "auto_block"
    DEFER = "defer"
    ESCALATE = "escalate"
    REQUEST_MORE_DATA = "request_more_data"


class HumanDecisionEnum(str, enum.Enum):
    SCAM = "scam"
    LEGITIMATE = "legitimate"
    AMBIGUOUS = "ambiguous"


class Message(Base):
    __tablename__ = "messages"

    id = Column(String, primary_key=True)
    sender_id = Column(String, nullable=False, index=True)
    recipient_id = Column(String, nullable=True)
    message_text = Column(Text, nullable=True)
    ocr_text = Column(Text, nullable=True)
    ocr_confidence = Column(Float, nullable=True)
    platform = Column(String, nullable=False)
    timestamp = Column(DateTime, default=datetime.utcnow)
    transaction_amount = Column(Float, nullable=True)
    transaction_recipient = Column(String, nullable=True)
    has_link = Column(Boolean, default=False)
    language_distribution = Column(JSON, nullable=True)
    created_at = Column(DateTime, default=datetime.utcnow)

    decision_record = relationship(
        "DecisionRecord", back_populates="message", uselist=False
    )


class DecisionRecord(Base):
    __tablename__ = "decisions"

    id = Column(String, primary_key=True)
    message_id = Column(String, ForeignKey("messages.id"), nullable=False, index=True)
    decision = Column(String, nullable=False)
    final_confidence = Column(Float, nullable=False)
    confidence_low = Column(Float, nullable=True)
    confidence_high = Column(Float, nullable=True)
    stage_reached = Column(Integer, nullable=False)

    stage1_score = Column(Float, nullable=True)
    stage2_keyword_score = Column(Float, nullable=True)
    stage2_vector_score = Column(Float, nullable=True)
    stage2_framing_score = Column(Float, nullable=True)
    stage2_vector_top_match_id = Column(String, nullable=True)
    stage3_llm_score = Column(Float, nullable=True)
    stage3_llm_reasoning = Column(Text, nullable=True)

    flags = Column(JSON, nullable=True)
    latency_ms = Column(Integer, nullable=False)
    decay_weights_snapshot = Column(JSON, nullable=True)
    created_at = Column(DateTime, default=datetime.utcnow)

    message = relationship("Message", back_populates="decision_record")
    review = relationship(
        "HumanReview", back_populates="decision_record", uselist=False
    )


class HumanReview(Base):
    __tablename__ = "human_reviews"

    id = Column(String, primary_key=True)
    decision_id = Column(String, ForeignKey("decisions.id"), nullable=False)
    priority_score = Column(Float, nullable=False)
    status = Column(String, default="pending")
    human_decision = Column(String, nullable=True)
    reviewer_confidence = Column(Float, nullable=True)
    notes = Column(Text, nullable=True)
    assigned_at = Column(DateTime, default=datetime.utcnow)
    completed_at = Column(DateTime, nullable=True)

    decision_record = relationship("DecisionRecord", back_populates="review")
    feedback = relationship(
        "FeedbackLog", back_populates="review", uselist=False
    )


class FeedbackLog(Base):
    __tablename__ = "feedback_logs"

    id = Column(String, primary_key=True)
    review_id = Column(String, ForeignKey("human_reviews.id"), nullable=False)
    label = Column(String, nullable=False)
    label_confidence = Column(Float, nullable=False)
    is_quarantined = Column(Boolean, default=False)
    quarantine_reason = Column(String, nullable=True)
    cluster_id = Column(String, nullable=True)
    applied_to_system = Column(Boolean, default=False)
    quarantine_expires_at = Column(DateTime, nullable=True)
    created_at = Column(DateTime, default=datetime.utcnow)

    review = relationship("HumanReview", back_populates="feedback")


class MethodUsage(Base):
    __tablename__ = "method_usage"

    id = Column(Integer, primary_key=True, autoincrement=True)
    method_name = Column(String, nullable=False, index=True)
    triggered_at = Column(DateTime, default=datetime.utcnow)
    was_decisive = Column(Boolean, default=False)
    message_id = Column(String, ForeignKey("messages.id"), nullable=True)


class DecayWeight(Base):
    __tablename__ = "decay_weights"

    id = Column(Integer, primary_key=True, autoincrement=True)
    method_name = Column(String, nullable=False, index=True)
    weight = Column(Float, nullable=False, default=1.0)
    usage_count_window = Column(Integer, default=0)
    window_start = Column(DateTime, default=datetime.utcnow)
    last_updated = Column(DateTime, default=datetime.utcnow)


class HumanBudget(Base):
    __tablename__ = "human_budget"

    id = Column(Integer, primary_key=True, autoincrement=True)
    window_start = Column(DateTime, nullable=False)
    window_end = Column(DateTime, nullable=False)
    total_budget = Column(Integer, default=20)
    used = Column(Integer, default=0)
    dynamic_threshold_adjustment = Column(Float, default=0.0)
