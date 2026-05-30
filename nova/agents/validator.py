from __future__ import annotations

import json
from langchain_core.language_models import BaseChatModel
from langchain_core.prompts import ChatPromptTemplate

from nova.agents.base import BaseAgent
from nova.enums import AgentName, FieldStatus
from nova.prompts import VALIDATOR_SYSTEM, VALIDATOR_USER
from nova.schemas import ValidationFinding, ValidationResult


def _default_validation() -> ValidationResult:
    """Safe fallback: single uncertain finding signals pipeline didn't validate."""
    return ValidationResult(
        findings=[
            ValidationFinding(
                field_name="pipeline",
                status=FieldStatus.UNCERTAIN,
                reason="Validator failed to run — manual review required",
            )
        ]
    )


class ValidatorAgent(BaseAgent[ValidationResult]):
    name = AgentName.VALIDATOR
    output_schema = ValidationResult

    def __init__(self, llm: BaseChatModel):
        prompt = ChatPromptTemplate.from_messages([
            ("system", VALIDATOR_SYSTEM),
            ("human", VALIDATOR_USER),
        ])
        super().__init__(llm=llm, prompt=prompt, default_output=_default_validation())

    def invoke(self, inputs: dict, trace_id: str) -> tuple[ValidationResult, None]:
        """
        inputs: {"extraction_json": str, "rules_yaml": str}
        Post-check guard is applied in graph.py after this returns.
        """
        result, failure = super().invoke(inputs, trace_id)
        return result, failure
