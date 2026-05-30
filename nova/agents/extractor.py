from __future__ import annotations

from typing import List

from langchain_core.language_models import BaseChatModel
from langchain_core.messages import HumanMessage, SystemMessage
from langchain_core.prompts import ChatPromptTemplate

from nova.agents.base import BaseAgent
from nova.enums import AgentName, FieldStatus
from nova.prompts import EXTRACTOR_SYSTEM, EXTRACTOR_USER
from nova.schemas import ExtractionResult, ExtractedField
from nova.utils.grounding import enforce_grounding
from nova.logger import log


def _default_extraction() -> ExtractionResult:
    """Safe fallback when LLM call fails entirely."""
    uncertain = ExtractedField(status=FieldStatus.UNCERTAIN, confidence=0.0)
    return ExtractionResult(
        consignee_name=uncertain,
        hs_code=uncertain,
        port_of_loading=uncertain,
        port_of_discharge=uncertain,
        incoterms=uncertain,
        description_of_goods=uncertain,
        gross_weight=uncertain,
        invoice_number=uncertain,
    )


class ExtractorAgent(BaseAgent[ExtractionResult]):
    name = AgentName.EXTRACTOR
    output_schema = ExtractionResult

    def __init__(self, llm: BaseChatModel):
        prompt = ChatPromptTemplate.from_messages([
            ("system", EXTRACTOR_SYSTEM),
            ("human", EXTRACTOR_USER),
        ])
        super().__init__(llm=llm, prompt=prompt, default_output=_default_extraction())
        self._structured_llm = llm.with_structured_output(ExtractionResult, method="function_calling")

    def invoke(self, inputs: dict, trace_id: str) -> tuple[ExtractionResult, None]:
        """
        inputs: {"ocr_text": str, "page_images": List[str]}  (base64 images)
        OCR text is used as grounding context. If it's empty (OCR failed),
        we still proceed — GPT-4.1 extracts from the image alone, but all
        fields are marked uncertain (no source_quote to ground against).
        """
        from nova.enums import FailureReason

        ocr_text: str = inputs.get("ocr_text", "") or ""
        page_images: List[str] = inputs.get("page_images", [])

        ocr_note = (
            ocr_text if ocr_text.strip()
            else "(OCR text unavailable — extracting from image only; all fields will be marked uncertain)"
        )

        if not page_images:
            log.error("extractor_no_input", trace_id=trace_id)
            return _default_extraction(), FailureReason.DATA_UNAVAILABLE

        # Build multimodal message: text prompt + one image block per page (max 4)
        content = [{"type": "text", "text": EXTRACTOR_SYSTEM + "\n\n" + EXTRACTOR_USER.format(ocr_text=ocr_note)}]
        for b64 in page_images[:4]:
            content.append({
                "type": "image_url",
                "image_url": {"url": f"data:image/png;base64,{b64}", "detail": "high"},
            })

        from langchain_core.messages import HumanMessage
        messages = [HumanMessage(content=content)]

        try:
            result: ExtractionResult = self._structured_llm.invoke(messages)

            # Grounding guard: downgrade fields whose source_quote isn't in OCR text.
            # If OCR was empty, all fields get capped at uncertain (no text to verify against).
            if ocr_text.strip():
                enforce_grounding(result, ocr_text)
            else:
                _mark_all_uncertain(result)

            log.info("extractor_success", trace_id=trace_id, doc_type=result.document_type,
                     ocr_available=bool(ocr_text.strip()))
            return result, None
        except Exception as exc:
            log.error("extractor_failed", trace_id=trace_id, error=str(exc))
            return _default_extraction(), FailureReason.LLM_API_ERROR


def _mark_all_uncertain(extraction: ExtractionResult) -> None:
    """Cap all fields at UNCERTAIN when OCR text is unavailable for grounding."""
    for field in extraction.all_fields().values():
        if field.status.value not in ("missing",):
            field.status = FieldStatus.UNCERTAIN
            field.confidence = min(field.confidence, 0.5)
