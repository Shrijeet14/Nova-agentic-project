"""
Predefined query catalog. Each entry maps a plain-English description to a
tested SQL statement. The routing LLM picks from this list first; raw mode
only fires when no catalog entry matches.
"""
from __future__ import annotations

from typing import Dict, List
from pydantic import BaseModel


class PredefinedQuery(BaseModel):
    name: str
    description: str         # shown to the routing LLM — be specific
    sql: str
    params: List[str] = []   # named placeholders expected in the SQL


CATALOG: Dict[str, PredefinedQuery] = {
    "flagged_this_week": PredefinedQuery(
        name="flagged_this_week",
        description="Count of shipments flagged for human review in the last 7 days",
        sql="SELECT COUNT(*) AS count FROM shipments WHERE decision='flag_review' AND created_at > datetime('now','-7 days')",
    ),
    "pending_review_by_customer": PredefinedQuery(
        name="pending_review_by_customer",
        description="All shipments currently flagged for review for a specific customer",
        sql="SELECT * FROM shipments WHERE decision='flag_review' AND customer_id = :customer",
        params=["customer"],
    ),
    "amendment_requests_today": PredefinedQuery(
        name="amendment_requests_today",
        description="Shipments that triggered amendment requests today",
        sql="SELECT * FROM shipments WHERE decision='draft_amendment' AND date(created_at)=date('now')",
    ),
    "auto_approved_this_week": PredefinedQuery(
        name="auto_approved_this_week",
        description="Count of auto-approved shipments in the last 7 days",
        sql="SELECT COUNT(*) AS count FROM shipments WHERE decision='auto_approve' AND created_at > datetime('now','-7 days')",
    ),
    "top_mismatch_fields": PredefinedQuery(
        name="top_mismatch_fields",
        description="Which fields have the most mismatches across all shipments",
        sql="SELECT field_name, COUNT(*) AS mismatch_count FROM field_findings WHERE status='mismatch' GROUP BY field_name ORDER BY mismatch_count DESC LIMIT 10",
    ),
    "low_confidence_fields": PredefinedQuery(
        name="low_confidence_fields",
        description="Fields extracted with low confidence (below 0.6) across all shipments",
        sql="SELECT trace_id, field_name, confidence FROM field_findings WHERE confidence < 0.6 ORDER BY confidence ASC LIMIT 20",
    ),
}


def catalog_summary() -> str:
    """Compact summary for the routing LLM prompt."""
    lines = []
    for entry in CATALOG.values():
        params = f" [params: {', '.join(entry.params)}]" if entry.params else ""
        lines.append(f"- {entry.name}: {entry.description}{params}")
    return "\n".join(lines)
