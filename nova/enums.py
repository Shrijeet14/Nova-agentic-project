from enum import Enum


class FieldStatus(str, Enum):
    MATCH = "match"
    MISMATCH = "mismatch"
    UNCERTAIN = "uncertain"
    MISSING = "missing"


class Decision(str, Enum):
    AUTO_APPROVE = "auto_approve"
    FLAG_REVIEW = "flag_review"
    DRAFT_AMENDMENT = "draft_amendment"


class DocumentType(str, Enum):
    BILL_OF_LADING = "bill_of_lading"
    COMMERCIAL_INVOICE = "commercial_invoice"
    PACKING_LIST = "packing_list"
    CERTIFICATE_OF_ORIGIN = "certificate_of_origin"
    UNKNOWN = "unknown"


class AgentName(str, Enum):
    EXTRACTOR = "extractor"
    VALIDATOR = "validator"
    ROUTER = "router"


class QueryMode(str, Enum):
    PREDEFINED = "predefined"
    RAW = "raw"
    UNSUPPORTED = "unsupported"


class FailureReason(str, Enum):
    TIMEOUT = "timeout"
    PARSING_FAILED = "parsing_failed"
    OCR_FAILED = "ocr_failed"
    LLM_API_ERROR = "llm_api_error"
    DATA_UNAVAILABLE = "data_unavailable"
    GROUNDING_FAILED = "grounding_failed"


class PipelineStage(str, Enum):
    INGEST = "ingest"
    EXTRACT = "extract"
    VALIDATE = "validate"
    ROUTE = "route"
    PERSIST = "persist"


class EventLevel(str, Enum):
    INFO = "info"
    SUCCESS = "success"
    WARNING = "warning"
    ERROR = "error"


# Friendly display names for UI — no snake_case in user-facing text
FIELD_LABELS: dict[str, str] = {
    "consignee_name": "Consignee Name",
    "hs_code": "HS Code",
    "port_of_loading": "Port of Loading",
    "port_of_discharge": "Port of Discharge",
    "incoterms": "Incoterms",
    "description_of_goods": "Description of Goods",
    "gross_weight": "Gross Weight",
    "invoice_number": "Invoice Number",
}

STAGE_LABELS: dict[PipelineStage, str] = {
    PipelineStage.INGEST: "Ingesting Document",
    PipelineStage.EXTRACT: "Extracting Fields",
    PipelineStage.VALIDATE: "Validating Against Rules",
    PipelineStage.ROUTE: "Making Decision",
    PipelineStage.PERSIST: "Saving Result",
}
