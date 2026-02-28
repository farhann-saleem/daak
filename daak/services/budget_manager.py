"""Human Review Budget Manager — PRD Section 9.

Hard limit of 20 reviews/hour with dynamic threshold shifting.
"""

from __future__ import annotations

from datetime import datetime, timedelta

from sqlalchemy.orm import Session

from config import settings
from db.models import HumanBudget


def _get_current_window() -> tuple[datetime, datetime]:
    now = datetime.utcnow()
    start = now.replace(minute=0, second=0, microsecond=0)
    end = start + timedelta(hours=1)
    return start, end


def _get_or_create_budget(db: Session) -> HumanBudget:
    start, end = _get_current_window()
    budget = (
        db.query(HumanBudget)
        .filter(HumanBudget.window_start == start)
        .first()
    )
    if not budget:
        budget = HumanBudget(
            window_start=start,
            window_end=end,
            total_budget=settings.HUMAN_BUDGET_PER_HOUR,
            used=0,
        )
        db.add(budget)
        db.commit()
        db.refresh(budget)
    return budget


def get_remaining(db: Session) -> int:
    budget = _get_or_create_budget(db)
    return max(0, budget.total_budget - budget.used)


def consume(db: Session) -> bool:
    """Use one review from the budget. Returns False if exhausted."""
    budget = _get_or_create_budget(db)
    remaining = budget.total_budget - budget.used
    if remaining <= 0:
        return False
    budget.used += 1
    db.commit()
    return True


def get_dynamic_threshold_shift(db: Session) -> float:
    """When budget is running low, shift auto-resolve thresholds.

    PRD Section 9:
    - At 5 remaining: shift by 0.05
    - At 0 remaining: shift by 0.15
    """
    remaining = get_remaining(db)
    if remaining > 10:
        return 0.0
    elif remaining > 5:
        return 0.05
    elif remaining > 0:
        return 0.10
    else:
        return 0.15


def get_reset_time() -> str:
    _, end = _get_current_window()
    return end.isoformat() + "Z"
