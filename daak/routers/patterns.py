"""Scam Pattern Management — PRD Section 4.4."""

from __future__ import annotations

import uuid

from fastapi import APIRouter, Query

from models.schemas import PatternRequest, PatternResponse
from services import stage2_content

router = APIRouter(prefix="/api/v1/patterns", tags=["patterns"])


@router.post("", response_model=PatternResponse)
def add_pattern(req: PatternRequest):
    pattern_id = f"pattern_{uuid.uuid4().hex[:8]}"
    stage2_content.add_pattern(
        pattern_id=pattern_id,
        text=req.text,
        category=req.category,
        severity=req.severity,
        source=req.source,
    )
    return PatternResponse(
        id=pattern_id,
        text=req.text,
        category=req.category,
    )


@router.get("/search", response_model=list[PatternResponse])
def search_patterns(
    q: str = Query(..., min_length=1),
    limit: int = Query(default=5, le=20),
):
    results = stage2_content.search_patterns(q, limit=limit)
    return [
        PatternResponse(
            id=r["id"],
            text=r["text"],
            category=r["category"],
            similarity=r["similarity"],
        )
        for r in results
    ]
