"""OCR Service — Screenshot text extraction via Pytesseract."""

from __future__ import annotations

import io
import logging

from PIL import Image, ImageFilter
import pytesseract

logger = logging.getLogger(__name__)


def extract_text(image_bytes: bytes) -> tuple[str, float]:
    """Extract text from image bytes.

    Returns (text, confidence).
    Preprocesses for Urdu script: grayscale, threshold, sharpen.
    """
    try:
        img = Image.open(io.BytesIO(image_bytes))

        # Preprocess
        img = img.convert("L")  # grayscale
        img = img.point(lambda x: 0 if x < 140 else 255)  # threshold
        img = img.filter(ImageFilter.SHARPEN)

        # OCR with Urdu + English
        text = pytesseract.image_to_string(img, lang="eng+urd")
        # Confidence from pytesseract data
        data = pytesseract.image_to_data(img, output_type=pytesseract.Output.DICT)
        confidences = [int(c) for c in data["conf"] if int(c) > 0]
        avg_conf = sum(confidences) / len(confidences) if confidences else 0.0

        return text.strip(), round(avg_conf / 100.0, 3)
    except Exception as e:
        logger.error("OCR failed: %s", e)
        return "", 0.0
