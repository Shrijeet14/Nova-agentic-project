from __future__ import annotations

import datetime
from typing import Any, Dict, List, Optional
from pydantic import BaseModel, Field, model_validator

from nova.enums import (
    Decision, DocumentType, EventLevel, FailureReason, FieldStatus, PipelineStage,
)


# ── Extraction ────────────────────────────────────────────────────────────────

class ExtractedField(BaseModel):
    value: Optional[str] = None
    source_quote: Optional[str] = None  # verbatim substring from OCR text
    confidence: float = Field(default=0.0, ge=0.0, le=1.0)
    status: FieldStatus = FieldStatus.MISSING


class ExtractionResult(BaseModel):
    document_type: DocumentType = DocumentType.UNKNOWN
    consignee_name: ExtractedField = Field(default_factory=ExtractedField)
    hs_code: ExtractedField = Field(default_factory=ExtractedField)
    port_of_loading: ExtractedField = Field(default_factory=ExtractedField)
    port_of_discharge: ExtractedField = Field(default_factory=ExtractedField)
    incoterms: ExtractedField = Field(default_factory=ExtractedField)
    description_of_goods: ExtractedField = Field(default_factory=ExtractedField)
    gross_weight: ExtractedField = Field(default_factory=ExtractedField)
    invoice_number: ExtractedField = Field(default_factory=ExtractedField)

    def all_fields(self) -> Dict[str, ExtractedField]:
        return {
            "consignee_name": self.consignee_name,
            "hs_code": self.hs_code,
            "port_of_loading": self.port_of_loading,
            "port_of_discharge": self.port_of_discharge,
            "incoterms": self.incoterms,
            "description_of_goods": self.description_of_goods,
            "gross_weight": self.gross_weight,
            "invoice_number": self.invoice_number,
        }


# ── Validation ────────────────────────────────────────────────────────────────

class ValidationFinding(BaseModel):
    field_name: str
    status: FieldStatus
    found: Optional[str] = None
    expected: Optional[str] = None
    reason: Optional[str] = None  # LLM's brief explanation


class ValidationResult(BaseModel):
    findings: List[ValidationFinding] = Field(default_factory=list)
    overall: FieldStatus = FieldStatus.UNCERTAIN

    @model_validator(mode="after")
    def derive_overall(self) -> ValidationResult:
        statuses = {f.status for f in self.findings}
        if FieldStatus.MISMATCH in statuses:
            self.overall = FieldStatus.MISMATCH
        elif FieldStatus.UNCERTAIN in statuses or FieldStatus.MISSING in statuses:
            self.overall = FieldStatus.UNCERTAIN
        elif all(f.status == FieldStatus.MATCH for f in self.findings):
            self.overall = FieldStatus.MATCH
        return self


# ── Router ────────────────────────────────────────────────────────────────────

class RouterOutput(BaseModel):
    decision: Decision
    reasoning: str          # human-readable explanation for CG operator
    amendment_email: Optional[str] = None  # only when DRAFT_AMENDMENT


# ── Errors / Events ───────────────────────────────────────────────────────────

class ErrorEvent(BaseModel):
    stage: PipelineStage
    reason: FailureReason
    detail: str


class PipelineEvent(BaseModel):
    """User-facing pipeline event — surfaces what each agent is doing."""
    stage: PipelineStage
    level: EventLevel = EventLevel.INFO
    message: str                           # plain-English status line
    detail: Optional[str] = None           # optional secondary line
    ts: str = Field(default_factory=lambda: datetime.datetime.now().strftime("%H:%M:%S"))


# ── Pipeline state (flows through every LangGraph node) ──────────────────────

class PipelineState(BaseModel):
    trace_id: str
    document_path: str
    customer_id: str = "default"

    # populated stage by stage
    ocr_text: Optional[str] = None
    page_images: List[str] = Field(default_factory=list)  # base64 encoded page images
    extraction: Optional[ExtractionResult] = None
    validation: Optional[ValidationResult] = None
    decision: Optional[RouterOutput] = None

    errors: List[ErrorEvent] = Field(default_factory=list)
    events: List[PipelineEvent] = Field(default_factory=list)
    completed_stages: List[PipelineStage] = Field(default_factory=list)

    def add_error(self, stage: PipelineStage, reason: FailureReason, detail: str) -> None:
        self.errors.append(ErrorEvent(stage=stage, reason=reason, detail=detail))

    def add_event(
        self,
        stage: PipelineStage,
        message: str,
        level: EventLevel = EventLevel.INFO,
        detail: Optional[str] = None,
    ) -> None:
        self.events.append(PipelineEvent(stage=stage, level=level, message=message, detail=detail))


# ── Query layer ───────────────────────────────────────────────────────────────

class QueryRoutingDecision(BaseModel):
    mode: QueryMode
    query_name: Optional[str] = None   # set when mode=PREDEFINED
    params: Dict[str, str] = Field(default_factory=dict)
    rationale: str


class SQLAttempt(BaseModel):
    sql: str
    explanation: str   # LLM's reasoning — useful in the repair loop


class QueryResult(BaseModel):
    rows: List[Dict[str, Any]] = Field(default_factory=list)
    sql: Optional[str] = None
    attempts: int = 1
    error: Optional[str] = None
    suggestions: List[str] = Field(default_factory=list)

    @property
    def success(self) -> bool:
        return self.error is None


from nova.enums import QueryMode  # noqa: E402 — avoid circular at top
