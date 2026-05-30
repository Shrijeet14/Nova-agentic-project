from __future__ import annotations

from langchain_openai import ChatOpenAI

from nova.config import settings
from nova.enums import QueryMode
from nova.exceptions import QueryError
from nova.logger import log
from nova.query.catalog import CATALOG
from nova.query.raw_engine import RawSQLEngine
from nova.query.router import QueryRouter
from nova.schemas import QueryResult
from nova.storage import SqliteStorage


class QueryService:
    """
    Public entry point for all NL queries.
    Flow: route → predefined lookup OR raw-SQL loop OR unsupported response.
    """

    def __init__(self, storage: SqliteStorage, api_key: str | None = None):
        import os
        if api_key:
            os.environ["OPENAI_API_KEY"] = api_key

        llm = ChatOpenAI(
            model=settings.reasoning_model,
            timeout=settings.agent_timeout,
            max_retries=0,
            temperature=0,
        )
        self._router = QueryRouter(llm)
        self._raw_engine = RawSQLEngine(llm, storage)
        self._storage = storage

    def ask(self, question: str) -> QueryResult:
        routing = self._router.route(question)

        if routing.mode == QueryMode.PREDEFINED:
            return self._run_predefined(routing.query_name, routing.params, original_question=question)

        if routing.mode == QueryMode.RAW:
            return self._raw_engine.answer(question)

        # UNSUPPORTED
        log.info("query_unsupported", question=question)
        return QueryResult(
            rows=[],
            error="This question can't be answered from the shipments database.",
            suggestions=list(CATALOG.keys())[:3],
        )

    def _run_predefined(self, name: str | None, params: dict, original_question: str = "") -> QueryResult:
        if not name or name not in CATALOG:
            log.warning("predefined_not_found", name=name)
            return QueryResult(
                rows=[],
                error=f"Catalog entry '{name}' not found.",
                suggestions=list(CATALOG.keys()),
            )
        entry = CATALOG[name]

        # Check all required params are present; fall back to raw if any are missing
        missing = [p for p in entry.params if not params.get(p)]
        if missing:
            log.warning("predefined_params_missing", name=name, missing=missing)
            if original_question:
                log.info("predefined_fallback_raw", name=name)
                return self._raw_engine.answer(original_question)
            return QueryResult(
                rows=[],
                error=(
                    f"This query needs more detail — please specify: {', '.join(missing)}.\n"
                    f"Example: \"Show flagged shipments for customer acme_corp\""
                ),
            )

        try:
            rows = self._storage.execute_query(entry.sql, params)
            return QueryResult(rows=rows, sql=entry.sql, attempts=1)
        except Exception as exc:
            # SQL failed — try raw as last resort
            log.warning("predefined_sql_failed", name=name, error=str(exc))
            if original_question:
                return self._raw_engine.answer(original_question)
            raise QueryError(f"Predefined query '{name}' failed: {exc}") from exc
