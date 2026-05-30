import os
import tempfile
from pathlib import Path

from dotenv import load_dotenv
load_dotenv()

import pandas as pd
import streamlit as st


# ── Page config ───────────────────────────────────────────────────────────────
st.set_page_config(
    page_title="Nova · Trade Document Pipeline",
    page_icon="📦",
    layout="wide",
    initial_sidebar_state="expanded",
)

_env_key = os.environ.get("OPENAI_API_KEY", "").strip()


# ── Visual constants ──────────────────────────────────────────────────────────
STATUS_LABELS = {
    "match":     "✅ Match",
    "mismatch":  "❌ Mismatch",
    "uncertain": "🟡 Uncertain",
    "missing":   "⚫ Missing",
}
LABEL_TO_STATUS = {v: k for k, v in STATUS_LABELS.items()}

DECISION_BANNER = {
    "auto_approve":    ("🟢", "Auto-Approved", "All fields pass validation. Review and finalize."),
    "flag_review":     ("🟡", "Flagged for Review", "Some fields need a human's eyes — review and confirm below."),
    "draft_amendment": ("🔴", "Amendment Required", "Fields don't match the customer's rules. Edit the draft email and send."),
    "finalized":       ("✔️", "Reviewed & Finalized", "Operator-approved values saved to the shipments database."),
}
EVENT_ICON = {"info": "🔹", "success": "✅", "warning": "⚠️", "error": "❌"}


# ── Session state init ────────────────────────────────────────────────────────
for key, default in [
    ("pipeline_state", None),
    ("finalized", False),
    ("query_input", ""),
]:
    if key not in st.session_state:
        st.session_state[key] = default


def reset_run_state():
    st.session_state["pipeline_state"] = None
    st.session_state["finalized"] = False


# ── Sidebar ───────────────────────────────────────────────────────────────────
with st.sidebar:
    st.title("Nova ⚡")
    st.caption("Multi-Agent Trade Document Pipeline")
    st.divider()

    if _env_key:
        st.success("API key loaded from .env", icon="🔑")
        api_key_input = ""
    else:
        api_key_input = st.text_input(
            "OpenAI API Key", type="password", placeholder="sk-...",
            help="Paste your key here, or set OPENAI_API_KEY in a .env file.",
        )
    api_key = _env_key or api_key_input.strip()

    st.divider()
    customer_id = st.selectbox(
        "Customer ruleset",
        options=["default", "acme_corp"],
        help="Determines which rules.yaml file the Validator Agent uses",
    )

    st.divider()
    with st.expander("Pipeline architecture", expanded=False):
        st.markdown(
            "**Ingest** → OCR + page images  \n"
            "**Extract** → GPT-4.1 vision  \n"
            "**Validate** → Rule comparison  \n"
            "**Route** → Decision + draft  \n"
            "**Persist** → SQLite"
        )
    st.caption("Logs in your terminal show the full backend flow.")


# ── Tabs ──────────────────────────────────────────────────────────────────────
tab_pipeline, tab_query = st.tabs(["📄 Run Pipeline", "🔍 Ask Your Data"])


# ══════════════════════════════════════════════════════════════════════════════
# Helpers
# ══════════════════════════════════════════════════════════════════════════════
def render_decision_banner(decision_key: str):
    icon, title, subtitle = DECISION_BANNER.get(decision_key, ("⚪", decision_key, ""))
    st.markdown(f"## {icon} {title}")
    st.caption(subtitle)


# ── Vertical pipeline progress (LLM-style "thinking" view) ───────────────────
PIPELINE_STAGES = [
    ("ingest",   "📥", "Ingest Stage",   "OCR + page rendering"),
    ("extract",  "🤖", "Extractor Agent", "GPT-4.1 vision · structured extraction"),
    ("validate", "🛡️", "Validator Agent", "Rule comparison · per-field findings"),
    ("route",    "🧭", "Router Agent",    "Deterministic decision · LLM reasoning"),
]

_LEVEL_ICON = {"success": "✓", "warning": "⚠", "error": "✗", "info": "•"}


def render_pipeline_progress(state):
    """
    Vertical, top-down view of the pipeline. Each stage is a collapsible
    expander. The currently-running stage is auto-expanded; completed stages
    collapse to a one-line summary so the page stays tidy.
    """
    completed_keys = {s.value for s in state.completed_stages}

    for stage_key, icon, label, sublabel in PIPELINE_STAGES:
        stage_events = [e for e in state.events if e.stage.value == stage_key]
        is_done = stage_key in completed_keys
        is_active = bool(stage_events) and not is_done

        if is_done:
            badge, expanded = "✅", False
        elif is_active:
            badge, expanded = "🔄", True
        else:
            badge, expanded = "⏳", False

        # Compact one-line summary visible when collapsed (uses latest event message)
        summary = stage_events[-1].message if stage_events else "Not started"

        title = f"{badge}   {icon}   {label}    —    {summary}"

        with st.expander(title, expanded=expanded):
            st.caption(sublabel)
            if not stage_events:
                st.markdown("_Awaiting upstream stage…_")
            else:
                for ev in stage_events:
                    ev_icon = _LEVEL_ICON.get(ev.level.value, "•")
                    st.markdown(f"&nbsp;&nbsp;**{ev_icon}**&nbsp;&nbsp;{ev.message}")
                    if ev.detail:
                        st.caption(f"&nbsp;&nbsp;&nbsp;&nbsp;&nbsp;↳ {ev.detail}")


def build_review_df(state) -> pd.DataFrame:
    """Build the editable table from current pipeline state."""
    from nova.enums import FIELD_LABELS

    extraction_fields = state.extraction.all_fields() if state.extraction else {}
    findings_by_name = {f.field_name: f for f in state.validation.findings} if state.validation else {}

    rows = []
    for field_key, ef in extraction_fields.items():
        finding = findings_by_name.get(field_key)
        status = finding.status.value if finding else ef.status.value
        rows.append({
            "Field": FIELD_LABELS.get(field_key, field_key),
            "_field_key": field_key,
            "Extracted Value": ef.value or "",
            "Confidence": f"{int(ef.confidence * 100)}%",
            "Status": STATUS_LABELS.get(status, status),
            "Expected": (finding.expected if finding else None) or "—",
            "Operator Notes": "",
        })
    return pd.DataFrame(rows)


def derive_decision_from_statuses(status_values: list[str]) -> str:
    """Same logic as RouterAgent._derive_decision but on plain status strings."""
    statuses = set(status_values)
    if "mismatch" in statuses:
        return "draft_amendment"
    if "uncertain" in statuses or "missing" in statuses:
        return "flag_review"
    return "auto_approve"


def finalize_review(state, edited_df: pd.DataFrame):
    """Apply operator edits → update state → re-save to storage."""
    from nova.config import settings
    from nova.enums import Decision, FieldStatus
    from nova.schemas import ValidationFinding
    from nova.storage import SqliteStorage

    field_map = {row["_field_key"]: row for _, row in edited_df.iterrows()}

    # 1. Apply edits to extraction (values) and validation (statuses + notes)
    for field_key, ef in state.extraction.all_fields().items():
        if field_key not in field_map:
            continue
        row = field_map[field_key]
        ef.value = row["Extracted Value"] or None
        ef.status = FieldStatus(LABEL_TO_STATUS.get(row["Status"], "uncertain"))

    new_findings: list[ValidationFinding] = []
    for field_key, row in field_map.items():
        status_str = LABEL_TO_STATUS.get(row["Status"], "uncertain")
        new_findings.append(ValidationFinding(
            field_name=field_key,
            status=FieldStatus(status_str),
            found=row["Extracted Value"] or None,
            expected=row["Expected"] if row["Expected"] != "—" else None,
            reason=row["Operator Notes"] or "Reviewed by operator",
        ))
    state.validation.findings = new_findings
    state.validation = state.validation.__class__(findings=new_findings)  # re-derive overall

    # 2. Re-derive decision deterministically
    new_decision_key = derive_decision_from_statuses(
        [f.status.value for f in new_findings]
    )
    state.decision.decision = Decision(new_decision_key)

    # 3. Re-persist (clear old findings first)
    storage = SqliteStorage(settings.sqlite_path)
    storage.clear_findings(state.trace_id)
    storage.save_pipeline_result(state)

    st.session_state["pipeline_state"] = state
    st.session_state["finalized"] = True


# ══════════════════════════════════════════════════════════════════════════════
# Tab 1 — Run Pipeline (split into upload + review functions for clarity)
# ══════════════════════════════════════════════════════════════════════════════

def render_upload_and_run():
    """Upload widget + Run button. Mutates session_state on completion."""
    st.header("Upload Trade Document")

    uploaded = st.file_uploader(
        "Drop a PDF or image (JPG/PNG)",
        type=["pdf", "jpg", "jpeg", "png"],
        on_change=reset_run_state,
    )
    run_btn = st.button("▶ Run Pipeline", type="primary",
                        disabled=not (uploaded and api_key))

    if not api_key:
        st.warning(
            "⚠️ No API key found. Add it in the sidebar or create a `.env` file "
            "with `OPENAI_API_KEY=sk-...`"
        )

    if run_btn and uploaded and api_key:
        suffix = Path(uploaded.name).suffix
        with tempfile.NamedTemporaryFile(delete=False, suffix=suffix) as tmp:
            tmp.write(uploaded.read())
            tmp_path = tmp.name

        st.markdown("#### Pipeline Progress")
        progress_holder = st.empty()

        try:
            from nova.graph import stream_pipeline

            final_state = None
            for completed_node, partial_state in stream_pipeline(
                tmp_path, customer_id=customer_id, api_key=api_key
            ):
                with progress_holder.container():
                    render_pipeline_progress(partial_state)
                final_state = partial_state

            st.session_state["pipeline_state"] = final_state
            st.session_state["finalized"] = False
        except Exception as exc:
            st.error(f"Pipeline failed: {exc}")
        finally:
            try:
                os.unlink(tmp_path)
            except OSError:
                pass


def render_review(state):
    """The editable review UI shown after a pipeline run completes."""
    st.divider()

    # Persistent pipeline progress at the top — collapsed by default after run
    with st.expander("📊 Pipeline Progress  ·  All stages complete", expanded=False):
        render_pipeline_progress(state)

    st.divider()

    if st.session_state["finalized"]:
        render_decision_banner("finalized")
    elif state.decision:
        render_decision_banner(state.decision.decision.value)

    # Router's reasoning — prominent + italic, framed as agent speech
    if state.decision and not st.session_state["finalized"]:
        st.markdown("#### 🧭 Router Agent says")
        st.markdown(f"> *{state.decision.reasoning}*")

    st.markdown("#### Field-by-Field Review")
    st.caption(
        "Change a **Status** dropdown to override the agent. Click any **Extracted Value** to "
        "correct it. Add **Operator Notes** if needed. Then click *Apply & Finalize* below."
    )

    review_df = build_review_df(state)
    edited_df = st.data_editor(
        review_df,
        hide_index=True,
        width="stretch",
        disabled=st.session_state["finalized"],
        column_config={
            "Field": st.column_config.TextColumn(disabled=True, width="medium"),
            "_field_key": None,
            "Extracted Value": st.column_config.TextColumn(width="large"),
            "Confidence": st.column_config.TextColumn(disabled=True, width="small"),
            "Status": st.column_config.SelectboxColumn(
                options=list(STATUS_LABELS.values()), required=True, width="small",
            ),
            "Expected": st.column_config.TextColumn(disabled=True, width="medium"),
            "Operator Notes": st.column_config.TextColumn(
                help="Optional note explaining your override", width="medium",
            ),
        },
        key="field_editor",
    )

    # Live preview of resulting decision
    status_keys = [LABEL_TO_STATUS.get(s, "uncertain") for s in edited_df["Status"].tolist()]
    preview_decision = derive_decision_from_statuses(status_keys)
    counts = {k: status_keys.count(k) for k in ["match", "mismatch", "uncertain", "missing"]}

    c1, c2, c3, c4, c5 = st.columns([1, 1, 1, 1, 2])
    c1.metric("✅ Approved",  counts["match"])
    c2.metric("❌ Mismatch",  counts["mismatch"])
    c3.metric("🟡 Uncertain", counts["uncertain"])
    c4.metric("⚫ Missing",   counts["missing"])
    c5.metric("→ Will result in", preview_decision.replace("_", " ").title())

    st.divider()

    if not st.session_state["finalized"]:
        col_a, col_b = st.columns([1, 4])
        if col_a.button("✔️ Apply & Finalize", type="primary"):
            finalize_review(state, edited_df)
            st.rerun()
        col_b.caption(
            "Saves your reviewed values to the shipments database. "
            "If the result is still *amendment required*, edit and send the draft email below."
        )
    else:
        st.success(
            f"✅ Finalized · Decision: **{state.decision.decision.value.replace('_', ' ').title()}**"
            f" · Trace ID: `{state.trace_id}`"
        )
        if st.button("Start a new document"):
            reset_run_state()
            st.rerun()

    needs_amendment = state.decision and state.decision.decision.value == "draft_amendment"
    if needs_amendment and state.decision.amendment_email:
        st.markdown("#### 📧 Draft Email to Supplier")
        st.caption("Agent never sends. Review, edit, and send from your email client.")
        st.text_area(
            "Editable draft",
            value=state.decision.amendment_email,
            height=280,
            label_visibility="collapsed",
        )

    with st.expander("Advanced — source quotes, trace info, errors", expanded=False):
        if state.extraction:
            from nova.enums import FIELD_LABELS
            st.markdown("**Source quotes (used for grounding):**")
            any_quote = False
            for k, ef in state.extraction.all_fields().items():
                if ef.source_quote:
                    any_quote = True
                    st.caption(f"• **{FIELD_LABELS.get(k, k)}** — *\"{ef.source_quote}\"*")
            if not any_quote:
                st.caption("_No source quotes were captured (vision-only run)._")
        st.markdown("**Trace ID:**")
        st.code(state.trace_id)
        if state.errors:
            st.markdown("**Errors:**")
            for err in state.errors:
                st.error(f"{err.stage.value} — {err.reason.value}: {err.detail}")


with tab_pipeline:
    render_upload_and_run()
    current_state = st.session_state["pipeline_state"]
    if current_state is None:
        st.info("Upload a document and click **Run Pipeline** to start.")
    else:
        render_review(current_state)


# ══════════════════════════════════════════════════════════════════════════════
# Tab 2 — Ask Your Data
# ══════════════════════════════════════════════════════════════════════════════

# Quick-question card metadata: icon + short title + hint
CATALOG_META = {
    "flagged_this_week":          ("🚩", "Flagged this week",        "How many shipments were flagged for review in the last 7 days?"),
    "pending_review_by_customer": ("🔍", "Pending by customer",      "Show all flagged shipments for customer acme_corp"),
    "amendment_requests_today":   ("📝", "Amendments today",         "Which shipments triggered amendment requests today?"),
    "auto_approved_this_week":    ("✅", "Auto-approved this week",  "How many shipments were auto-approved in the last 7 days?"),
    "top_mismatch_fields":        ("❌", "Top mismatch fields",       "Which fields have the most mismatches across all shipments?"),
    "low_confidence_fields":      ("🟡", "Low confidence fields",    "Show fields extracted with low confidence across all shipments"),
}

with tab_query:
    from nova.query.catalog import CATALOG

    # ── Hero section ──────────────────────────────────────────────────────────
    st.markdown("## 🔍 Ask About Your Shipments")
    st.markdown(
        "<p style='color:#6b7280;font-size:15px;margin-top:-8px;'>"
        "Ask anything in plain English. Nova picks a tested query first, "
        "then writes custom SQL if needed — always grounded, never guessing."
        "</p>",
        unsafe_allow_html=True,
    )

    # ── Search bar ────────────────────────────────────────────────────────────
    col_input, col_btn = st.columns([5, 1])
    question = col_input.text_input(
        "question",
        value=st.session_state["query_input"],
        placeholder="e.g. How many shipments were flagged this week?",
        label_visibility="collapsed",
    )
    ask_btn = col_btn.button("Ask →", type="primary", disabled=not (question and api_key),
                              use_container_width=True)

    if not api_key:
        st.caption("⚠️ Add your API key in the sidebar to query.")

    st.divider()

    # ── Quick-question cards ──────────────────────────────────────────────────
    st.markdown("#### Suggested questions")
    card_cols = st.columns(3)
    for i, (name, entry) in enumerate(CATALOG.items()):
        meta = CATALOG_META.get(name, ("📊", name, entry.description))
        icon, short_title, example_q = meta
        card = card_cols[i % 3]

        # Styled card via HTML
        card.markdown(
            f"""
            <div style="
                border:1px solid #e5e7eb;
                border-radius:10px;
                padding:14px 16px;
                margin-bottom:8px;
                background:#fafafa;
                min-height:90px;
            ">
                <div style="font-size:20px;margin-bottom:4px;">{icon}</div>
                <div style="font-weight:600;font-size:14px;color:#111827;">{short_title}</div>
                <div style="font-size:12px;color:#6b7280;margin-top:2px;">{entry.description}</div>
            </div>
            """,
            unsafe_allow_html=True,
        )
        if card.button("Use this →", key=f"q_{name}", use_container_width=True):
            st.session_state["query_input"] = example_q
            st.rerun()

    st.divider()

    # ── Run query ─────────────────────────────────────────────────────────────
    if ask_btn and question and api_key:
        with st.spinner("Thinking…"):
            try:
                from nova.config import settings
                from nova.storage import SqliteStorage
                from nova.query.service import QueryService
                storage = SqliteStorage(settings.sqlite_path)
                svc = QueryService(storage=storage, api_key=api_key)
                result = svc.ask(question)
            except Exception as exc:
                st.error(f"Couldn't run that question: {exc}")
                st.stop()

        # ── Result display ────────────────────────────────────────────────────
        if result.success:
            n = len(result.rows)

            if n == 0:
                st.markdown(
                    "<div style='background:#f0fdf4;border-left:4px solid #22c55e;"
                    "padding:14px 18px;border-radius:6px;color:#166534;'>"
                    "✓ &nbsp; No shipments matched — your data looks clean for this filter."
                    "</div>",
                    unsafe_allow_html=True,
                )

            elif n == 1:
                row = result.rows[0]
                cols_in_row = list(row.keys())

                # ── Detect "count + list" pattern  (e.g. unique_ports_count + port_list)
                scalar_cols = [k for k, v in row.items() if isinstance(v, (int, float))]
                list_cols   = [k for k, v in row.items()
                               if isinstance(v, str) and "," in v and len(v) > 30]

                if scalar_cols and list_cols:
                    # Split into left (metric) + right (bullet list)
                    left, right = st.columns([1, 2])
                    count_val = row[scalar_cols[0]]
                    list_val  = row[list_cols[0]]
                    items = [i.strip() for i in list_val.split(",") if i.strip()]

                    left.markdown(
                        f"<div style='background:#f8fafc;border:1px solid #e2e8f0;"
                        f"border-radius:10px;padding:20px 24px;text-align:center;'>"
                        f"<div style='font-size:12px;color:#6b7280;'>"
                        f"{scalar_cols[0].replace('_',' ').title()}</div>"
                        f"<div style='font-size:52px;font-weight:700;color:#111827;line-height:1.1;'>"
                        f"{count_val}</div>"
                        f"</div>",
                        unsafe_allow_html=True,
                    )
                    right.markdown(
                        f"**{list_cols[0].replace('_',' ').title()}**"
                    )
                    for item in items:
                        right.markdown(f"- {item}")

                elif len(cols_in_row) == 1:
                    # Pure single scalar
                    value = list(row.values())[0]
                    st.markdown(
                        f"<div style='background:#f8fafc;border:1px solid #e2e8f0;"
                        f"border-radius:10px;padding:24px 32px;display:inline-block;margin-top:8px;'>"
                        f"<div style='font-size:13px;color:#6b7280;margin-bottom:4px;'>{question}</div>"
                        f"<div style='font-size:52px;font-weight:700;color:#111827;line-height:1;'>{value}</div>"
                        f"</div>",
                        unsafe_allow_html=True,
                    )
                else:
                    # Single row, multiple columns — render as key-value cards
                    kv_cols = st.columns(min(4, len(cols_in_row)))
                    for i, (k, v) in enumerate(row.items()):
                        kv_cols[i % 4].metric(k.replace("_", " ").title(), v)

            else:
                st.markdown(
                    f"<div style='color:#6b7280;font-size:13px;margin-bottom:8px;'>"
                    f"Found <b>{n}</b> result{'s' if n != 1 else ''}</div>",
                    unsafe_allow_html=True,
                )
                df = pd.DataFrame(result.rows)
                # Expand any comma-list columns into readable text
                for col in df.columns:
                    if df[col].dtype == object:
                        df[col] = df[col].apply(
                            lambda v: "\n".join(f"• {i.strip()}" for i in v.split(","))
                            if isinstance(v, str) and "," in v and len(v) > 40 else v
                        )
                drop_cols = [c for c in ["document_path", "page_images"] if c in df.columns]
                st.dataframe(
                    df.drop(columns=drop_cols, errors="ignore"),
                    width="stretch",
                    hide_index=True,
                )

            # Technical details — hidden by default
            with st.expander("🔧 How this was answered", expanded=False):
                mode = "Pre-tested query" if result.attempts == 1 and result.sql and "SELECT COUNT" in (result.sql or "") else \
                       "Pre-tested query" if result.attempts == 1 else f"AI-generated SQL ({result.attempts} attempt{'s' if result.attempts > 1 else ''})"
                st.caption(f"Method: {mode}")
                if result.sql:
                    st.code(result.sql, language="sql")

        else:
            st.markdown(
                f"<div style='background:#fef2f2;border-left:4px solid #ef4444;"
                f"padding:14px 18px;border-radius:6px;color:#991b1b;'>"
                f"⚠️ &nbsp; {result.error}</div>",
                unsafe_allow_html=True,
            )
            if result.suggestions:
                st.markdown("<br>**Try one of these instead:**", unsafe_allow_html=True)
                sugg_cols = st.columns(min(3, len(result.suggestions)))
                for i, s in enumerate(result.suggestions):
                    entry = CATALOG.get(s)
                    meta = CATALOG_META.get(s, ("📊", s, ""))
                    if entry:
                        sugg_cols[i % 3].markdown(
                            f"<div style='border:1px solid #fca5a5;border-radius:8px;"
                            f"padding:10px 14px;background:#fff;'>"
                            f"<b>{meta[0]} {meta[1]}</b><br>"
                            f"<span style='font-size:12px;color:#6b7280;'>{entry.description}</span>"
                            f"</div>",
                            unsafe_allow_html=True,
                        )
