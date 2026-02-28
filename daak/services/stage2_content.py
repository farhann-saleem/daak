"""Stage 2 — Content Analysis (<2 s target).

Keyword scanner (weighted dictionary) + ChromaDB vector similarity.
"""

from __future__ import annotations

import chromadb
from config import settings

# ── Keyword dictionary (from PRD Appendix A) ────────────────────

HIGH_WEIGHT_KEYWORDS: list[tuple[str, float, str]] = [
    ("account block", 0.80, "urgency"),
    ("PIN share karain", 0.90, "credential_theft"),
    ("PIN share karo", 0.90, "credential_theft"),
    ("verify karne ke liye", 0.70, "verification_scam"),
    ("prize mila hai", 0.85, "prize_scam"),
    ("OTP bhejo", 0.90, "credential_theft"),
    ("abhi turant", 0.50, "urgency_modifier"),
    ("last chance", 0.60, "urgency_modifier"),
    ("link pe click", 0.75, "phishing"),
    ("link par click", 0.75, "phishing"),
    ("Easypaisa se bol raha", 0.80, "impersonation"),
    ("JazzCash helpline", 0.75, "impersonation"),
    ("guaranteed return", 0.70, "investment_scam"),
    ("double scheme", 0.80, "investment_scam"),
    ("warna block ho jayega", 0.85, "threat"),
    ("block hone wala hai", 0.80, "threat"),
    ("block ho raha hai", 0.80, "threat"),
    ("account verify nahi hua", 0.75, "verification_scam"),
    ("code bhejo", 0.80, "credential_theft"),
    ("instant loan approved", 0.70, "loan_scam"),
    ("invest karo", 0.60, "investment_scam"),
    ("10x return", 0.75, "investment_scam"),
    ("government scheme", 0.65, "impersonation"),
    ("hum ap ki madad", 0.40, "impersonation_soft"),
    ("claim karne ke liye", 0.70, "prize_scam"),
]

LOW_WEIGHT_KEYWORDS: list[tuple[str, float, str]] = [
    ("paisa bhejo", 0.20, "generic_financial"),
    ("zaroorat hai", 0.15, "generic_request"),
    ("account mein", 0.10, "generic"),
    ("madad karo", 0.10, "generic"),
]

ALL_KEYWORDS = HIGH_WEIGHT_KEYWORDS + LOW_WEIGHT_KEYWORDS

# ── ChromaDB client (lazy singleton) ────────────────────────────

_chroma_client: chromadb.PersistentClient | None = None
_collection = None


def _get_collection():
    global _chroma_client, _collection
    if _collection is None:
        _chroma_client = chromadb.PersistentClient(path=settings.CHROMA_PATH)
        _collection = _chroma_client.get_or_create_collection(
            name="scam_patterns",
            metadata={"hnsw:space": "cosine"},
        )
    return _collection


def keyword_scan(text: str) -> dict:
    """Scan text against weighted keyword dictionary.

    Returns keyword_score and list of matched categories.
    """
    text_lower = text.lower()
    total_weight = 0.0
    matched: list[dict] = []

    for phrase, weight, category in ALL_KEYWORDS:
        if phrase.lower() in text_lower:
            total_weight += weight
            matched.append({"phrase": phrase, "weight": weight, "category": category})

    # PRD formula: keyword_score = min(1.0, sum(matched_weights) / 2.0)
    keyword_score = min(1.0, total_weight / 2.0)

    categories = list({m["category"] for m in matched})
    return {
        "keyword_score": round(keyword_score, 3),
        "matched_keywords": matched,
        "categories": categories,
    }


def vector_search(text: str, n_results: int = 5) -> dict:
    """Query ChromaDB for similar scam patterns.

    Returns vector_score (best cosine similarity) and matches.
    """
    collection = _get_collection()
    if collection.count() == 0:
        return {"vector_score": 0.0, "similar_scams": [], "top_match_id": None}

    results = collection.query(
        query_texts=[text],
        n_results=min(n_results, collection.count()),
        include=["documents", "metadatas", "distances"],
    )

    similar: list[dict] = []
    best_sim = 0.0
    top_id = None

    if results["documents"] and results["documents"][0]:
        for i, doc in enumerate(results["documents"][0]):
            dist = results["distances"][0][i]
            sim = 1.0 - dist  # cosine distance → similarity
            meta = results["metadatas"][0][i] if results["metadatas"] else {}
            similar.append({"text": doc, "similarity": round(sim, 3), "metadata": meta})
            if sim > best_sim:
                best_sim = sim
                top_id = results["ids"][0][i] if results["ids"] else None

    # PRD scoring bands
    if best_sim > 0.85:
        vector_score = 0.35 + (best_sim - 0.85) * 2  # strong signal
    elif best_sim > 0.65:
        vector_score = 0.15 + (best_sim - 0.65) * 0.5  # moderate
    else:
        vector_score = 0.0

    vector_score = min(1.0, vector_score)

    return {
        "vector_score": round(vector_score, 3),
        "similar_scams": similar[:5],
        "top_match_id": top_id,
    }


def framing_analyze(text: str) -> dict:
    """FramingAnalyzer — detects psychological manipulation tactics.

    Checks for 4 framing types:
    1. Urgency framing: true fact + deadline pressure
    2. False scarcity: true offer + artificial limit
    3. Authority framing: real brand name + fake instruction
    4. Selective omission: technically true but missing critical context

    Returns framing_score (0.0-1.0) and detected framings.
    """
    import re

    text_lower = text.lower()
    detected: list[dict] = []
    total = 0.0

    # ── 1. Urgency framing: real fact + deadline pressure ────────
    urgency_deadlines = [
        r"abhi\b", r"turant\b", r"foran\b", r"jaldi\b",
        r"\d+\s*ghant[ea]", r"\d+\s*minute", r"\d+\s*din\b",
        r"last\s*chance", r"aakhri\s*moqa", r"waqt\s*kam",
        r"deadline", r"expire\b", r"expir[ey]",
        r"ab\s*nahi\s*toh", r"warna\b",
    ]
    urgency_facts = [
        r"fees?\s*badh", r"rate\s*badh", r"price\s*(increase|badh)",
        r"policy\s*change", r"naya\s*rule", r"update\b",
        r"scheme\s*(band|khatam)", r"registration\s*(band|close)",
        r"admission", r"last\s*date",
    ]
    has_deadline = any(re.search(p, text_lower) for p in urgency_deadlines)
    has_fact = any(re.search(p, text_lower) for p in urgency_facts)
    if has_deadline and has_fact:
        detected.append({"type": "urgency_framing", "weight": 0.35,
                         "detail": "True fact combined with deadline pressure"})
        total += 0.35
    elif has_deadline:
        # Deadline alone is still a signal
        detected.append({"type": "urgency_framing", "weight": 0.15,
                         "detail": "Deadline pressure detected"})
        total += 0.15

    # ── 2. False scarcity: true offer + artificial limit ─────────
    scarcity_limits = [
        r"sirf\s*\d+\s*(log|seat|jagah|slot)",
        r"limited\s*(time|offer|seat|slot)",
        r"pehle\s*\d+", r"sirf\s*aaj",
        r"last\s*\d+\s*(seat|slot|jagah)",
        r"jaldi\s*karain\s*khatam",
        r"stock\s*(khatam|limited|kam)",
    ]
    scarcity_offers = [
        r"offer\b", r"discount\b", r"cashback\b",
        r"prize\b", r"reward\b", r"bonus\b",
        r"free\b", r"muft\b", r"scheme\b",
        r"return\b", r"profit\b", r"kamai\b",
    ]
    has_limit = any(re.search(p, text_lower) for p in scarcity_limits)
    has_offer = any(re.search(p, text_lower) for p in scarcity_offers)
    if has_limit and has_offer:
        detected.append({"type": "false_scarcity", "weight": 0.30,
                         "detail": "Offer paired with artificial scarcity"})
        total += 0.30
    elif has_limit:
        detected.append({"type": "false_scarcity", "weight": 0.10,
                         "detail": "Artificial limit language detected"})
        total += 0.10

    # ── 3. Authority framing: real brand + fake instruction ──────
    real_brands = [
        r"easypaisa", r"jazzcash", r"upaisa",
        r"\bsbp\b", r"state\s*bank", r"nadra\b",
        r"\bpta\b", r"\bfbr\b", r"\bbisp\b",
        r"ehsaas", r"benazir\s*income",
        r"pakistan\s*post", r"ptcl\b",
        r"hbl\b", r"ubl\b", r"meezan\b", r"allied\s*bank",
    ]
    fake_instructions = [
        r"pin\s*(share|bhejo|dein|batao|confirm)",
        r"otp\s*(bhejo|dein|share|batao)",
        r"code\s*(bhejo|dein|share|batao)",
        r"cnic\s*(bhejo|dein|number|share)",
        r"link\s*(pe|par|pr)\s*click",
        r"verify\s*kar", r"account\s*(verify|confirm)",
        r"call\s*kar", r"is\s*number\s*pe",
    ]
    has_brand = any(re.search(p, text_lower) for p in real_brands)
    has_fake_instr = any(re.search(p, text_lower) for p in fake_instructions)
    if has_brand and has_fake_instr:
        detected.append({"type": "authority_framing", "weight": 0.40,
                         "detail": "Real brand name used with suspicious instruction"})
        total += 0.40
    elif has_brand:
        # Brand mention alone is a weaker signal
        detected.append({"type": "authority_framing", "weight": 0.10,
                         "detail": "Authority/brand name invoked"})
        total += 0.10

    # ── 4. Selective omission: technically true but missing context
    omission_signals = [
        # Promises with no terms/conditions mentioned
        (r"(guaranteed|pakka|yaqeeni)\s*(return|profit|kamai|munafa)", 0.25),
        # Loan/prize without mentioning risks or conditions
        (r"(loan|prize|inaam)\s*(approved|mila|mil\s*gaya)", 0.20),
        # "No risk" claims
        (r"(no|koi|zero)\s*risk", 0.25),
        # Investment without disclaimer
        (r"(invest|lagao|deposit)\s*.*\d+x", 0.25),
        # Job offer without company details
        (r"(ghar\s*baith[ey]|online\s*job|daily\s*\d+\s*(kamai|earn))", 0.20),
        # Free money with no catch mentioned
        (r"(free\s*balance|free\s*paisa|muft\s*mein)", 0.20),
    ]
    for pattern, weight in omission_signals:
        if re.search(pattern, text_lower):
            detected.append({"type": "selective_omission", "weight": weight,
                             "detail": f"Matched: {pattern}"})
            total += weight

    framing_score = round(min(1.0, total), 3)

    return {
        "framing_score": framing_score,
        "framings_detected": detected,
        "framing_types": list({d["type"] for d in detected}),
    }


def analyze(message_text: str) -> dict:
    """Run full Stage 2 analysis: keywords + vector similarity + framing."""
    kw = keyword_scan(message_text)
    vs = vector_search(message_text)
    fr = framing_analyze(message_text)

    # Blend: keyword 60%, vector 40% within stage 2
    blended = kw["keyword_score"] * 0.6 + vs["vector_score"] * 0.4
    blended = round(min(1.0, blended), 3)

    flags: list[str] = []
    if kw["keyword_score"] > 0.3:
        flags.append("urgency_language")
    for cat in kw["categories"]:
        flags.append(cat)
    for ftype in fr["framing_types"]:
        flags.append(f"framing_{ftype}")

    return {
        "stage2_keyword_score": kw["keyword_score"],
        "stage2_vector_score": vs["vector_score"],
        "stage2_framing_score": fr["framing_score"],
        "stage2_blended": blended,
        "matched_keywords": kw["matched_keywords"],
        "similar_scams": vs["similar_scams"],
        "top_match_id": vs["top_match_id"],
        "framings_detected": fr["framings_detected"],
        "flags": flags,
    }


def add_pattern(
    pattern_id: str,
    text: str,
    category: str,
    severity: str = "high",
    source: str = "manual_entry",
) -> None:
    """Add a scam pattern to ChromaDB."""
    collection = _get_collection()
    collection.upsert(
        ids=[pattern_id],
        documents=[text],
        metadatas=[{
            "category": category,
            "severity": severity,
            "source": source,
            "times_matched": 0,
            "language": "roman_urdu",
        }],
    )


def search_patterns(query: str, limit: int = 5) -> list[dict]:
    """Search patterns by similarity."""
    collection = _get_collection()
    if collection.count() == 0:
        return []
    results = collection.query(
        query_texts=[query],
        n_results=min(limit, collection.count()),
        include=["documents", "metadatas", "distances"],
    )
    out = []
    for i, doc in enumerate(results["documents"][0]):
        dist = results["distances"][0][i]
        out.append({
            "id": results["ids"][0][i],
            "text": doc,
            "category": results["metadatas"][0][i].get("category", ""),
            "similarity": round(1.0 - dist, 3),
        })
    return out
