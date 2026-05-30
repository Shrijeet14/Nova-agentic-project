"""
Source-quote grounding check: every extracted field must cite a verbatim
substring from the OCR text. Fields that fail this check are downgraded to
UNCERTAIN — this is the primary hallucination guard.
"""
from nova.enums import FieldStatus
from nova.logger import log


def is_grounded(source_quote: str | None, ocr_text: str) -> bool:
    """Return True if source_quote is a non-trivial substring of ocr_text."""
    if not source_quote or len(source_quote.strip()) < 3:
        return False
    return source_quote.strip().lower() in ocr_text.lower()


def enforce_grounding(extraction, ocr_text: str) -> None:
    """
    Mutate extraction in-place: any field whose source_quote is not found
    in the OCR text is downgraded to UNCERTAIN with confidence capped at 0.4.
    """
    for field_name, field in extraction.all_fields().items():
        if field.status == FieldStatus.MISSING:
            continue  # already flagged; nothing to ground
        if not is_grounded(field.source_quote, ocr_text):
            log.warning(
                "grounding_failed",
                field=field_name,
                quote=field.source_quote,
            )
            field.status = FieldStatus.UNCERTAIN
            field.confidence = min(field.confidence, 0.4)
