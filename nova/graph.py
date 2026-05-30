"""
LangGraph pipeline: ingest → extract → validate → route → {approve|flag|amend} → persist
Every node emits user-facing events for the UI's live observability panel.
"""
from __future__ import annotations

import uuid
from pathlib import Path

from langgraph.graph import END, StateGraph
from langgraph.checkpoint.sqlite import SqliteSaver

from nova.config import settings
from nova.enums import (
    Decision, EventLevel, FailureReason, FieldStatus, PipelineStage,
)
from nova.logger import log
from nova.schemas import PipelineState


# ── Node implementations ───────────────────────────────────────────────────────

def node_ingest(state: dict) -> dict:
    """OCR + page-image conversion."""
    from nova.ocr import TesseractOCR
    from nova.utils.pdf import load_document_pages

    s = PipelineState(**state)
    s.add_event(PipelineStage.INGEST, "Reading document and running OCR…")
    log.info("stage_start", stage="ingest", trace_id=s.trace_id)

    try:
        ocr = TesseractOCR()
        s.ocr_text = ocr.run_on_document(s.document_path)
        s.page_images = load_document_pages(s.document_path)

        if s.ocr_text.strip():
            s.add_event(
                PipelineStage.INGEST,
                f"OCR extracted {len(s.ocr_text)} characters across {len(s.page_images)} page(s)",
                level=EventLevel.SUCCESS,
            )
        else:
            s.add_event(
                PipelineStage.INGEST,
                "OCR returned no text — document is likely a scan or low quality",
                level=EventLevel.WARNING,
                detail="Falling back to vision-only extraction. Fields will be marked uncertain.",
            )
        s.completed_stages.append(PipelineStage.INGEST)
    except Exception as exc:
        s.add_error(PipelineStage.INGEST, FailureReason.OCR_FAILED, str(exc))
        s.add_event(PipelineStage.INGEST, "OCR failed", level=EventLevel.ERROR, detail=str(exc))
        log.error("stage_failed", stage="ingest", trace_id=s.trace_id, error=str(exc))

    return s.model_dump()


def node_extract(state: dict) -> dict:
    from nova.agents.extractor import ExtractorAgent
    from langchain_openai import ChatOpenAI

    s = PipelineState(**state)
    s.add_event(PipelineStage.EXTRACT, "Extractor Agent reading document with GPT-4.1 vision…")
    log.info("stage_start", stage="extract", trace_id=s.trace_id)

    llm = ChatOpenAI(model=settings.vision_model, timeout=settings.agent_timeout, max_retries=0)
    agent = ExtractorAgent(llm=llm)
    result, failure = agent.invoke(
        {"ocr_text": s.ocr_text or "", "page_images": s.page_images},
        trace_id=s.trace_id,
    )
    s.extraction = result

    if failure:
        s.add_error(PipelineStage.EXTRACT, failure, "Extractor returned default output")
        s.add_event(PipelineStage.EXTRACT, "Extraction failed — using safe defaults",
                    level=EventLevel.ERROR, detail=failure.value)
    else:
        fields = result.all_fields()
        confirmed = sum(1 for f in fields.values() if f.status == FieldStatus.MATCH)
        uncertain = sum(1 for f in fields.values() if f.status == FieldStatus.UNCERTAIN)
        missing = sum(1 for f in fields.values() if f.status == FieldStatus.MISSING)
        s.add_event(
            PipelineStage.EXTRACT,
            f"Identified document as {result.document_type.value.replace('_', ' ').title()}",
            level=EventLevel.SUCCESS,
            detail=f"{confirmed} confident · {uncertain} uncertain · {missing} missing",
        )
        s.completed_stages.append(PipelineStage.EXTRACT)

    return s.model_dump()


def node_validate(state: dict) -> dict:
    from nova.agents.validator import ValidatorAgent
    from langchain_openai import ChatOpenAI

    s = PipelineState(**state)
    s.add_event(
        PipelineStage.VALIDATE,
        f"Validator Agent comparing fields against {s.customer_id} ruleset…",
    )
    log.info("stage_start", stage="validate", trace_id=s.trace_id)

    rules_path = settings.rules_dir / f"{s.customer_id}.yaml"
    if not rules_path.exists():
        rules_path = settings.rules_dir / "default.yaml"

    try:
        rules_yaml = rules_path.read_text()
    except FileNotFoundError:
        rules_yaml = "{}"

    llm = ChatOpenAI(
        model=settings.reasoning_model, timeout=settings.agent_timeout,
        max_retries=0, temperature=0,
    )
    agent = ValidatorAgent(llm=llm)
    result, failure = agent.invoke(
        {
            "extraction_json": s.extraction.model_dump_json(indent=2) if s.extraction else "{}",
            "rules_yaml": rules_yaml,
        },
        trace_id=s.trace_id,
    )

    # post-check: drop findings for unknown fields
    if s.extraction:
        valid_fields = set(s.extraction.all_fields().keys())
        result.findings = [f for f in result.findings if f.field_name in valid_fields]

    s.validation = result

    if failure:
        s.add_error(PipelineStage.VALIDATE, failure, "Validator returned default output")
        s.add_event(PipelineStage.VALIDATE, "Validation failed", level=EventLevel.ERROR)
    else:
        match = sum(1 for f in result.findings if f.status == FieldStatus.MATCH)
        mismatch = sum(1 for f in result.findings if f.status == FieldStatus.MISMATCH)
        review = sum(1 for f in result.findings if f.status in (FieldStatus.UNCERTAIN, FieldStatus.MISSING))
        s.add_event(
            PipelineStage.VALIDATE,
            f"{match} fields passed · {mismatch} mismatched · {review} need review",
            level=EventLevel.SUCCESS,
        )
        s.completed_stages.append(PipelineStage.VALIDATE)

    return s.model_dump()


def node_route(state: dict) -> dict:
    from nova.agents.router import RouterAgent
    from langchain_openai import ChatOpenAI

    s = PipelineState(**state)
    s.add_event(PipelineStage.ROUTE, "Router Agent deciding next action…")
    log.info("stage_start", stage="route", trace_id=s.trace_id)

    llm = ChatOpenAI(
        model=settings.reasoning_model, timeout=settings.agent_timeout,
        max_retries=0, temperature=0,
    )
    agent = RouterAgent(llm=llm)
    result, failure = agent.invoke(
        {"validation": s.validation, "extraction": s.extraction},
        trace_id=s.trace_id,
    )
    s.decision = result

    if failure:
        s.add_error(PipelineStage.ROUTE, failure, "Router returned default output")
        s.add_event(PipelineStage.ROUTE, "Router defaulted to flag for review",
                    level=EventLevel.WARNING)
    else:
        outcome = result.decision.value.replace("_", " ").title()
        s.add_event(
            PipelineStage.ROUTE,
            f"Decision: {outcome}",
            level=EventLevel.SUCCESS,
        )
        s.completed_stages.append(PipelineStage.ROUTE)

    return s.model_dump()


def node_persist(state: dict) -> dict:
    from nova.storage import SqliteStorage

    s = PipelineState(**state)
    s.add_event(PipelineStage.PERSIST, "Saving result to database…")
    log.info("stage_start", stage="persist", trace_id=s.trace_id)

    try:
        db = SqliteStorage(settings.sqlite_path)
        db.save_pipeline_result(s)
        s.add_event(PipelineStage.PERSIST, "Saved to shipments database",
                    level=EventLevel.SUCCESS)
        s.completed_stages.append(PipelineStage.PERSIST)
    except Exception as exc:
        s.add_error(PipelineStage.PERSIST, FailureReason.DATA_UNAVAILABLE, str(exc))
        s.add_event(PipelineStage.PERSIST, "Failed to save result",
                    level=EventLevel.ERROR, detail=str(exc))
        log.error("persist_failed", trace_id=s.trace_id, error=str(exc))

    return s.model_dump()


# ── Conditional edge based on Decision enum ───────────────────────────────────

def edge_after_route(state: dict) -> str:
    s = PipelineState(**state)
    if s.decision is None:
        return "flag_review"
    return s.decision.decision.value


def _terminal(label: str):
    def node(state: dict) -> dict:
        s = PipelineState(**state)
        log.info("terminal", outcome=label, trace_id=s.trace_id)
        return state
    node.__name__ = f"node_{label}"
    return node


# ── Graph assembly ─────────────────────────────────────────────────────────────

def build_graph():
    builder = StateGraph(dict)

    builder.add_node("ingest", node_ingest)
    builder.add_node("extract", node_extract)
    builder.add_node("validate", node_validate)
    builder.add_node("route", node_route)
    builder.add_node("auto_approve", _terminal("auto_approve"))
    builder.add_node("flag_review", _terminal("flag_review"))
    builder.add_node("draft_amendment", _terminal("draft_amendment"))
    builder.add_node("persist", node_persist)

    builder.set_entry_point("ingest")
    builder.add_edge("ingest", "extract")
    builder.add_edge("extract", "validate")
    builder.add_edge("validate", "route")
    builder.add_conditional_edges(
        "route",
        edge_after_route,
        {
            "auto_approve": "auto_approve",
            "flag_review": "flag_review",
            "draft_amendment": "draft_amendment",
        },
    )
    builder.add_edge("auto_approve", "persist")
    builder.add_edge("flag_review", "persist")
    builder.add_edge("draft_amendment", "persist")
    builder.add_edge("persist", END)

    return builder


def _setup(document_path: str, customer_id: str, api_key: str | None):
    """Shared setup for both invoke and stream entry points."""
    import os, sqlite3
    if api_key:
        os.environ["OPENAI_API_KEY"] = api_key

    trace_id = uuid.uuid4().hex[:12]
    initial_state = PipelineState(
        trace_id=trace_id, document_path=document_path, customer_id=customer_id,
    ).model_dump()

    db_path = str(settings.sqlite_path)
    Path(db_path).parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(db_path, check_same_thread=False)
    checkpointer = SqliteSaver(conn)
    graph = build_graph().compile(checkpointer=checkpointer)
    config = {"configurable": {"thread_id": trace_id}}
    return graph, initial_state, config, trace_id


def run_pipeline(document_path: str, customer_id: str = "default", api_key: str | None = None) -> PipelineState:
    graph, initial_state, config, _ = _setup(document_path, customer_id, api_key)
    final = graph.invoke(initial_state, config=config)
    return PipelineState(**final)


def stream_pipeline(document_path: str, customer_id: str = "default", api_key: str | None = None):
    """
    Yields (completed_node_name, PipelineState) tuples as each node finishes.
    UI callers can update the screen incrementally between yields.
    """
    graph, initial_state, config, trace_id = _setup(document_path, customer_id, api_key)
    latest_state: dict = initial_state
    for chunk in graph.stream(initial_state, config=config):
        for node_name, partial in chunk.items():
            # merge partial state into running state (LangGraph returns deltas per node)
            latest_state = {**latest_state, **partial}
            yield node_name, PipelineState(**latest_state)
