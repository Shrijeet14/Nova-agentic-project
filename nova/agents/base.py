from __future__ import annotations

from typing import Generic, Optional, Type, TypeVar

from langchain_core.language_models import BaseChatModel
from langchain_core.prompts import ChatPromptTemplate
from openai import APIConnectionError, APITimeoutError
from langchain_core.exceptions import OutputParserException
from pydantic import BaseModel

from nova.enums import AgentName, FailureReason
from nova.logger import log
from nova.utils.retry import with_retry
from nova.utils.timing import timed

OutputT = TypeVar("OutputT", bound=BaseModel)


class BaseAgent(Generic[OutputT]):
    """
    All agents inherit from here. Provides:
    - LCEL chain (prompt | llm.with_structured_output)
    - Timeout + retry on transient errors
    - Try/catch returning a typed default — never raises into LangGraph
    """

    name: AgentName
    output_schema: Type[OutputT]

    def __init__(self, llm: BaseChatModel, prompt: ChatPromptTemplate, default_output: OutputT):
        self._default = default_output
        self._chain = prompt | llm.with_structured_output(self.output_schema, method="function_calling")

    @with_retry(max_attempts=2, retry_on=(APIConnectionError, APITimeoutError))
    @timed
    def _invoke_chain(self, inputs: dict, trace_id: str) -> OutputT:
        return self._chain.invoke(
            inputs,
            config={"run_name": self.name.value, "metadata": {"trace_id": trace_id}},
        )

    def invoke(self, inputs: dict, trace_id: str) -> tuple[OutputT, Optional[FailureReason]]:
        """Returns (result, failure_reason). failure_reason is None on success."""
        try:
            result = self._invoke_chain(inputs, trace_id)
            log.info("agent_success", agent=self.name.value, trace_id=trace_id)
            return result, None
        except OutputParserException as exc:
            log.warning("agent_parse_failed", agent=self.name.value, trace_id=trace_id, error=str(exc))
            return self._default, FailureReason.PARSING_FAILED
        except (APIConnectionError, APITimeoutError) as exc:
            log.error("agent_llm_unreachable", agent=self.name.value, trace_id=trace_id, error=str(exc))
            return self._default, FailureReason.LLM_API_ERROR
        except Exception as exc:
            log.exception("agent_unexpected", agent=self.name.value, trace_id=trace_id, error=str(exc))
            return self._default, FailureReason.LLM_API_ERROR
