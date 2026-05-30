from __future__ import annotations

from langchain_core.language_models import BaseChatModel
from langchain_core.prompts import ChatPromptTemplate

from nova.enums import QueryMode
from nova.logger import log
from nova.prompts import QUERY_ROUTER_SYSTEM, QUERY_ROUTER_USER
from nova.query.catalog import catalog_summary
from nova.schemas import QueryRoutingDecision


class QueryRouter:
    """
    LLM decides: predefined catalog match → raw SQL → unsupported.
    Returns a structured QueryRoutingDecision.
    """

    def __init__(self, llm: BaseChatModel):
        prompt = ChatPromptTemplate.from_messages([
            ("system", QUERY_ROUTER_SYSTEM),
            ("human", QUERY_ROUTER_USER),
        ])
        self._chain = prompt | llm.with_structured_output(QueryRoutingDecision, method="function_calling")

    def route(self, question: str) -> QueryRoutingDecision:
        try:
            result: QueryRoutingDecision = self._chain.invoke({
                "catalog_summary": catalog_summary(),
                "question": question,
            })
            log.info("query_routed", mode=result.mode, query_name=result.query_name)
            return result
        except Exception as exc:
            log.warning("query_router_failed", error=str(exc))
            # default to raw — let the raw engine attempt it
            return QueryRoutingDecision(
                mode=QueryMode.RAW,
                rationale=f"Router failed ({exc}); attempting raw SQL.",
            )
