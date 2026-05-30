"""
SQLite storage. Schema is intentionally narrow — only what's needed for
the query layer's predefined catalog and NL-query use cases.
"""
from __future__ import annotations

import json
import sqlite3
from pathlib import Path

from nova.exceptions import StorageError
from nova.logger import log
from nova.schemas import PipelineState

DDL = """
CREATE TABLE IF NOT EXISTS shipments (
    trace_id        TEXT PRIMARY KEY,
    document_path   TEXT NOT NULL,
    customer_id     TEXT NOT NULL,
    document_type   TEXT,
    decision        TEXT,
    overall_status  TEXT,
    invoice_number  TEXT,
    consignee_name  TEXT,
    hs_code         TEXT,
    port_of_loading TEXT,
    port_of_discharge TEXT,
    incoterms       TEXT,
    gross_weight    TEXT,
    has_errors      INTEGER DEFAULT 0,
    created_at      TEXT DEFAULT (datetime('now'))
);

CREATE TABLE IF NOT EXISTS field_findings (
    id              INTEGER PRIMARY KEY AUTOINCREMENT,
    trace_id        TEXT NOT NULL REFERENCES shipments(trace_id),
    field_name      TEXT NOT NULL,
    status          TEXT NOT NULL,
    found           TEXT,
    expected        TEXT,
    confidence      REAL,
    reason          TEXT
);
"""


class SqliteStorage:
    def __init__(self, path: str | Path):
        self._path = str(path)
        Path(self._path).parent.mkdir(parents=True, exist_ok=True)
        self._conn = sqlite3.connect(self._path, check_same_thread=False)
        self._conn.row_factory = sqlite3.Row
        self._conn.executescript(DDL)
        self._conn.commit()

    def save_pipeline_result(self, state: PipelineState) -> None:
        try:
            from nova.utils.normalize import normalize_extraction
            normalize_extraction(state.extraction)   # mutate in-place before writes
            ext = state.extraction
            val = state.validation
            dec = state.decision

            self._conn.execute(
                """
                INSERT OR REPLACE INTO shipments
                (trace_id, document_path, customer_id, document_type, decision,
                 overall_status, invoice_number, consignee_name, hs_code,
                 port_of_loading, port_of_discharge, incoterms, gross_weight, has_errors)
                VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?)
                """,
                (
                    state.trace_id,
                    state.document_path,
                    state.customer_id,
                    ext.document_type.value if ext else None,
                    dec.decision.value if dec else None,
                    val.overall.value if val else None,
                    ext.invoice_number.value if ext else None,
                    ext.consignee_name.value if ext else None,
                    ext.hs_code.value if ext else None,
                    ext.port_of_loading.value if ext else None,
                    ext.port_of_discharge.value if ext else None,
                    ext.incoterms.value if ext else None,
                    ext.gross_weight.value if ext else None,
                    1 if state.errors else 0,
                ),
            )

            if val:
                extraction_fields = ext.all_fields() if ext else {}
                for finding in val.findings:
                    conf = None
                    ef = extraction_fields.get(finding.field_name)
                    if ef:
                        conf = ef.confidence
                    self._conn.execute(
                        """
                        INSERT INTO field_findings
                        (trace_id, field_name, status, found, expected, confidence, reason)
                        VALUES (?,?,?,?,?,?,?)
                        """,
                        (
                            state.trace_id,
                            finding.field_name,
                            finding.status.value,
                            finding.found,
                            finding.expected,
                            conf,
                            finding.reason,
                        ),
                    )

            self._conn.commit()
            log.info("storage_saved", trace_id=state.trace_id)
        except Exception as exc:
            self._conn.rollback()
            raise StorageError(f"Failed to save result: {exc}") from exc

    def get_schema_hint(self) -> str:
        """Schema summary passed to the raw SQL LLM."""
        return (
            "Tables:\n"
            "  shipments(trace_id, document_path, customer_id, document_type, decision, "
            "overall_status, invoice_number, consignee_name, hs_code, port_of_loading, "
            "port_of_discharge, incoterms, gross_weight, has_errors, created_at)\n"
            "  field_findings(id, trace_id, field_name, status, found, expected, confidence, reason)\n"
            "  decision values: auto_approve, flag_review, draft_amendment\n"
            "  status values: match, mismatch, uncertain, missing\n"
            "  Dates: ISO strings in UTC."
        )

    def execute_query(self, sql: str, params: dict | None = None) -> list[dict]:
        try:
            cur = self._conn.execute(sql, params or {})
            return [dict(row) for row in cur.fetchall()]
        except sqlite3.Error as exc:
            raise StorageError(str(exc)) from exc

    def clear_findings(self, trace_id: str) -> None:
        """Remove all field_findings rows for a trace_id (used before re-saving)."""
        self._conn.execute("DELETE FROM field_findings WHERE trace_id = ?", (trace_id,))
        self._conn.commit()
