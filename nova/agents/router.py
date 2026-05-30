from __future__ import annotations

import json
from langchain_core.language_models import BaseChatModel
from langchain_core.prompts import ChatPromptTemplate
from langchain_core.messages import SystemMessage, HumanMessage

from nova.enums import AgentName, Decision, FailureReason, FieldStatus
from nova.logger import log
from nova.prompts import (
    AMENDMENT_EMAIL_SYSTEM,
    AMENDMENT_EMAIL_USER,
    ROUTER_REASONING_SYSTEM,
    ROUTER_REASONING_USER,
)
from nova.schemas import (
    ExtractionResult,
    RouterOutput,
    ValidationResult,
)


def _derive_decision(validation: ValidationResult) -> Decision:
    """Deterministic: enum-driven, no LLM in the decision path."""
    statuses = {f.status for f in validation.findings}
    if FieldStatus.MISMATCH in statuses:
        return Decision.DRAFT_AMENDMENT
    if FieldStatus.UNCERTAIN in statuses or FieldStatus.MISSING in statuses:
        return Decision.FLAG_REVIEW
    return Decision.AUTO_APPROVE


def _default_router_output() -> RouterOutput:
    return RouterOutput(
        decision=Decision.FLAG_REVIEW,
        reasoning="Router failed to run — defaulting to human review.",
    )


class RouterAgent:
    name = AgentName.ROUTER

    def __init__(self, llm: BaseChatModel):
        self._llm = llm

    def invoke(
        self, inputs: dict, trace_id: str
    ) -> tuple[RouterOutput, None]:
        validation: ValidationResult = inputs["validation"]
        extraction: ExtractionResult | None = inputs.get("extraction")

        if validation is None:
            return _default_router_output(), FailureReason.DATA_UNAVAILABLE

        decision = _derive_decision(validation)
        findings_json = json.dumps(
            [f.model_dump() for f in validation.findings], indent=2
        )

        # LLM generates reasoning text only
        reasoning = self._generate_reasoning(decision, findings_json, trace_id)

        # LLM drafts amendment email only when needed
        amendment_email: str | None = None
        if decision == Decision.DRAFT_AMENDMENT:
            mismatches = [f for f in validation.findings if f.status == FieldStatus.MISMATCH]
            invoice_num = (
                extraction.invoice_number.value if extraction else "N/A"
            )
            amendment_email = self._generate_amendment(mismatches, invoice_num, trace_id)

        log.info("router_decision", decision=decision.value, trace_id=trace_id)
        return RouterOutput(
            decision=decision,
            reasoning=reasoning,
            amendment_email=amendment_email,
        ), None

    def _generate_reasoning(self, decision: Decision, findings_json: str, trace_id: str) -> str:
        try:
            chain = ChatPromptTemplate.from_messages([
                ("system", ROUTER_REASONING_SYSTEM.format(decision=decision.value)),
                ("human", ROUTER_REASONING_USER),
            ]) | self._llm
            result = chain.invoke({"decision": decision.value, "findings_json": findings_json})
            return result.content
        except Exception as exc:
            log.warning("router_reasoning_failed", trace_id=trace_id, error=str(exc))
            return f"Decision: {decision.value}. Manual reasoning generation failed."

    def _generate_amendment(self, mismatches, invoice_number: str, trace_id: str) -> str:
        try:
            mismatches_json = json.dumps(
                [m.model_dump() for m in mismatches], indent=2
            )
            chain = ChatPromptTemplate.from_messages([
                ("system", AMENDMENT_EMAIL_SYSTEM),
                ("human", AMENDMENT_EMAIL_USER),
            ]) | self._llm
            result = chain.invoke({
                "invoice_number": invoice_number,
                "mismatches_json": mismatches_json,
            })
            return result.content
        except Exception as exc:
            log.warning("amendment_draft_failed", trace_id=trace_id, error=str(exc))
            return "Amendment email generation failed. Please draft manually based on the findings above."
