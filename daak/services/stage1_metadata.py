"""Stage 1 — Metadata Analysis (<100ms target).

Extracts signals from sender_id, timestamp, amount, message length,
character set distribution, link presence, and frequency.
"""

from __future__ import annotations

import re
from datetime import datetime, timedelta
from typing import Optional

from sqlalchemy.orm import Session

from db.models import Message


# ── Known blocklist (seed) ───────────────────────────────────────
BLOCKED_SENDERS: set[str] = {
    "03001111111",
    "03009999999",
    "PRIZE-WIN",
    "EASYPAISA-VERIFY",
}

URL_PATTERN = re.compile(
    r"https?://[^\s]+|www\.[^\s]+|[a-zA-Z0-9-]+\.(pk|com|net|org|info)/[^\s]*",
    re.IGNORECASE,
)

URDU_RANGE = re.compile(r"[\u0600-\u06FF]")
ROMAN_URDU_MARKERS = re.compile(
    r"\b(hai|hain|ka|ke|ki|ko|mein|se|ap|yeh|karo|bhejo|karain|wala|nahi)\b",
    re.IGNORECASE,
)


def detect_language_distribution(text: str) -> dict:
    total = max(len(text), 1)
    urdu_chars = len(URDU_RANGE.findall(text))
    roman_hits = len(ROMAN_URDU_MARKERS.findall(text))
    roman_ratio = min(roman_hits * 5 / total, 1.0)
    urdu_ratio = urdu_chars / total
    english_ratio = max(0.0, 1.0 - urdu_ratio - roman_ratio)
    return {
        "roman_urdu": round(roman_ratio, 2),
        "urdu": round(urdu_ratio, 2),
        "english": round(english_ratio, 2),
    }


def has_link(text: str) -> bool:
    return bool(URL_PATTERN.search(text))


def _is_peak_scam_hour(ts: datetime) -> bool:
    """Scams peak 9 PM – 2 AM PKT (UTC+5)."""
    hour_pkt = (ts.hour + 5) % 24
    return hour_pkt >= 21 or hour_pkt <= 2


def _sender_frequency(sender_id: str, db: Session, window_minutes: int = 10) -> int:
    cutoff = datetime.utcnow() - timedelta(minutes=window_minutes)
    return (
        db.query(Message)
        .filter(Message.sender_id == sender_id, Message.created_at >= cutoff)
        .count()
    )


def analyze(
    sender_id: str,
    message_text: str,
    platform: str,
    timestamp: Optional[datetime],
    transaction_amount: Optional[float],
    db: Session,
) -> dict:
    """Return stage-1 result dict with score and flags."""
    ts = timestamp or datetime.utcnow()
    flags: list[str] = []
    score = 0.0

    # 1. Blocklist check
    if sender_id in BLOCKED_SENDERS:
        flags.append("blocked_sender")
        score += 0.35

    # 2. Link presence
    link_present = has_link(message_text)
    if link_present:
        flags.append("link_present")
        score += 0.15

    # 3. Peak scam hours
    if _is_peak_scam_hour(ts):
        flags.append("peak_scam_hour")
        score += 0.10

    # 4. High-value transaction to unknown
    if transaction_amount and transaction_amount >= 50000:
        flags.append("high_value_transaction")
        score += 0.20
    elif transaction_amount and transaction_amount >= 10000:
        flags.append("moderate_value_transaction")
        score += 0.10

    # 5. Sender frequency burst (3+ in 10 min)
    freq = _sender_frequency(sender_id, db)
    if freq >= 3:
        flags.append("sender_frequency_burst")
        score += 0.15

    # 6. Unknown sender heuristic (not in our messages table history)
    known_count = (
        db.query(Message)
        .filter(Message.sender_id == sender_id)
        .count()
    )
    if known_count <= 1:
        flags.append("unknown_sender")
        score += 0.10

    # 7. Language distribution
    lang_dist = detect_language_distribution(message_text)

    score = min(score, 1.0)

    return {
        "stage1_score": round(score, 3),
        "flags": flags,
        "has_link": link_present,
        "language_distribution": lang_dist,
        "sender_frequency": freq,
    }
