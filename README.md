# Nova — Multi-Agent Trade Document Pipeline

Extracts, validates, and routes trade documents (Bill of Lading, Commercial Invoice, etc.) using a three-agent LangGraph pipeline.

## Quick start

### Prerequisites

- Python 3.11+
- Tesseract OCR: `brew install tesseract` (macOS) or `apt-get install tesseract-ocr` (Linux)
- Poppler (for PDF→image): `brew install poppler` or `apt-get install poppler-utils`

### Install

```bash
cd nova-pipeline
python -m venv .venv && source .venv/bin/activate
pip install -r requirements.txt
cp .env.example .env          # add your OPENAI_API_KEY
```

### Run

```bash
streamlit run app.py
```

Open http://localhost:8501. Paste your OpenAI API key in the sidebar (or set it in `.env`), upload a document, and click **Run Pipeline**.

---

## Architecture

```
ingest → extract → validate → route ─┬─ auto_approve ─┐
                                      ├─ flag_review   ├─ persist
                                      └─ draft_amend  ─┘
```

| Component | File | Description |
|---|---|---|
| Pipeline orchestration | `nova/graph.py` | LangGraph state graph, SqliteSaver checkpointer |
| Extractor Agent | `nova/agents/extractor.py` | GPT-4.1 vision + Tesseract OCR grounding |
| Validator Agent | `nova/agents/validator.py` | LLM-driven field-by-field rule check |
| Router Agent | `nova/agents/router.py` | Deterministic decision + LLM-generated reasoning |
| Storage | `nova/storage.py` | SQLite — shipments + field_findings tables |
| NL Query | `nova/query/` | Predefined catalog + 5-attempt self-repairing SQL loop |
| UI | `app.py` | Streamlit — pipeline + query tabs |

### State & crash recovery

`SqliteSaver` checkpoints after every node. If the pipeline crashes mid-run, re-invoking with the same `trace_id` resumes from the last completed stage.

### Hallucination guard

Every extracted field includes a `source_quote`. After LLM extraction, `grounding.py` checks each quote against the Tesseract output. Fields whose quotes cannot be found are automatically downgraded to `UNCERTAIN`.

### Decision logic

The Router's decision is **deterministic** — no LLM call in the decision path:
- Any `MISMATCH` → `DRAFT_AMENDMENT`
- Any `UNCERTAIN` or `MISSING` → `FLAG_REVIEW`
- All `MATCH` → `AUTO_APPROVE`

LLM is used only to generate human-readable reasoning text and the amendment email draft.

---

## Customer rulesets

Rules live in `data/rules/<customer_id>.yaml`. See `data/rules/acme_corp.yaml` for an example. The `default.yaml` is used as a fallback.

## Eval harness

```bash
python evals/run_eval.py --api-key sk-...
```

Add labeled documents to `evals/golden_set.jsonl` and run to measure field-level extraction accuracy.

## Sample documents

Place test PDFs or images in `data/samples/`. The eval harness expects at minimum:
- `data/samples/clean_bol.pdf` — a clear, well-formatted document
- `data/samples/messy_invoice.jpg` — a scanned or low-quality document

## Environment variables

| Variable | Default | Description |
|---|---|---|
| `OPENAI_API_KEY` | — | Required |
| `VISION_MODEL` | `gpt-4.1` | Vision LLM for extraction |
| `REASONING_MODEL` | `gpt-4.1-mini` | LLM for reasoning, validation, queries |
| `AGENT_TIMEOUT` | `45` | Seconds per LLM call |
| `SQLITE_PATH` | `data/nova.db` | Storage + LangGraph checkpoint DB |
| `LOG_LEVEL` | `INFO` | `DEBUG` for verbose structured logs |
