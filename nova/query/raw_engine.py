from __future__ import annotations

from langchain_core.language_models import BaseChatModel
from langchain_core.messages import HumanMessage, SystemMessage
from langchain_core.prompts import ChatPromptTemplate

from nova.config import settings
from nova.logger import log
from nova.prompts import RAW_SQL_REPAIR_USER, RAW_SQL_SYSTEM
from nova.schemas import QueryResult, SQLAttempt
from nova.storage import SqliteStorage


class RawSQLEngine:
    """
    Chat-style self-repairing SQL loop.
    Max attempts: settings.raw_sql_max_attempts (default 5).
    Each failure feeds the error back as a repair message.
    """

    def __init__(self, llm: BaseChatModel, storage: SqliteStorage):
        self._llm = llm
        self._storage = storage
        self._schema_hint = storage.get_schema_hint()

    def answer(self, question: str) -> QueryResult:
        history: list = [
            SystemMessage(content=RAW_SQL_SYSTEM.format(schema_hint=self._schema_hint)),
            HumanMessage(content=f"Question: {question}\n\nGenerate a SQLite SELECT statement."),
        ]

        structured_llm = self._llm.with_structured_output(SQLAttempt, method="function_calling")
        last_error: str | None = None

        for attempt in range(1, settings.raw_sql_max_attempts + 1):
            try:
                sql_attempt: SQLAttempt = structured_llm.invoke(history)
                rows = self._storage.execute_query(sql_attempt.sql)
                log.info("raw_sql_success", attempt=attempt, sql=sql_attempt.sql)
                return QueryResult(rows=rows, sql=sql_attempt.sql, attempts=attempt)

            except Exception as exc:
                last_error = str(exc)
                log.warning("raw_sql_attempt_failed", attempt=attempt, error=last_error)
                # Feed the error back for self-repair
                history.append(HumanMessage(
                    content=RAW_SQL_REPAIR_USER.format(
                        previous_sql=getattr(sql_attempt, "sql", ""),
                        error=last_error,
                    )
                ))

        log.error("raw_sql_exhausted", question=question, attempts=settings.raw_sql_max_attempts)
        return QueryResult(
            rows=[],
            attempts=settings.raw_sql_max_attempts,
            error=f"Could not produce a valid query after {settings.raw_sql_max_attempts} attempts. Last error: {last_error}",
            suggestions=self._suggest_catalog(question),
        )

    def _suggest_catalog(self, question: str) -> list[str]:
        """Return names of the 3 most relevant catalog entries as fallback hints."""
        from nova.query.catalog import CATALOG
        # simple keyword overlap — no LLM cost
        q_lower = question.lower()
        scored = [
            (name, sum(1 for word in entry.description.lower().split() if word in q_lower))
            for name, entry in CATALOG.items()
        ]
        scored.sort(key=lambda x: x[1], reverse=True)
        return [name for name, _ in scored[:3]]
