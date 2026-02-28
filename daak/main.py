"""DAAK — Pakistani Mobile Money Scam Detection Platform.

FastAPI application entry point.
"""

from __future__ import annotations

import json
import logging
import os
from pathlib import Path

from fastapi import FastAPI
from fastapi.responses import HTMLResponse
from fastapi.middleware.cors import CORSMiddleware

from config import settings
from models.database import init_db
from routers import messages, reviews, patterns, status, analytics

# Logging
logging.basicConfig(
    level=getattr(logging, settings.LOG_LEVEL),
    format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
)
logger = logging.getLogger("daak")

app = FastAPI(
    title="DAAK",
    description="Pakistani Mobile Money Scam Detection — Human-in-the-Loop Anomaly Detection",
    version="1.0.0",
)

app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

# ── Routers ──────────────────────────────────────────────────────
app.include_router(messages.router)
app.include_router(reviews.router)
app.include_router(patterns.router)
app.include_router(status.router)
app.include_router(analytics.router)


# ── Health ───────────────────────────────────────────────────────
@app.get("/api/v1/health")
def health():
    return {"status": "ok"}


# ── Dashboard ────────────────────────────────────────────────────
TEMPLATE_PATH = Path(__file__).parent / "templates" / "dashboard.html"


@app.get("/dashboard", response_class=HTMLResponse)
def dashboard():
    return TEMPLATE_PATH.read_text()


@app.get("/", response_class=HTMLResponse)
def root():
    """Redirect root to dashboard."""
    return '<meta http-equiv="refresh" content="0;url=/dashboard">'


# ── Startup ──────────────────────────────────────────────────────
@app.on_event("startup")
def on_startup():
    logger.info("Initializing database...")
    init_db()

    logger.info("Seeding ChromaDB with scam patterns...")
    seed_chromadb()

    logger.info("DAAK is ready. Dashboard at http://localhost:8000/dashboard")


def seed_chromadb():
    """Load seed patterns into ChromaDB if empty."""
    from services.stage2_content import _get_collection, add_pattern

    collection = _get_collection()
    if collection.count() > 0:
        logger.info("ChromaDB already has %d patterns, skipping seed.", collection.count())
        return

    seed_file = Path(__file__).parent / "data" / "seed_patterns.json"
    if not seed_file.exists():
        logger.warning("Seed file not found: %s", seed_file)
        return

    with open(seed_file) as f:
        patterns = json.load(f)

    for p in patterns:
        add_pattern(
            pattern_id=p["id"],
            text=p["text"],
            category=p["category"],
            severity=p.get("severity", "high"),
            source="manual_seed",
        )

    logger.info("Seeded %d scam patterns into ChromaDB.", len(patterns))


if __name__ == "__main__":
    import uvicorn
    uvicorn.run("main:app", host="0.0.0.0", port=8000, reload=True)
