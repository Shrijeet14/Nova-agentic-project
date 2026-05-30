# Technical Write-up
## Nova — Multi-Agent Trade Document Pipeline
**Author:** Shrijeet Kumar | **Date:** May 2026

---

## Architecture

See the attached architecture diagram (`architecture-diagram.png`). Summary of data flow:

```
[PDF / Image]
      │
      ├── pdftotext (vector PDFs) ──┐
      └── Tesseract OCR (scans)     ├──► OCR Text
                                    │
                          [Page Images (base64)]
                                    │
                    ┌───────────────▼──────────────┐
                    │       Extractor Agent         │
                    │   GPT-4.1 vision + function   │
                    │   calling → ExtractionResult  │
                    │   (8 fields, confidence,      │
                    │    source_quote per field)     │
                    └───────────────┬───────────────┘
                                    │
                    ┌───────────────▼──────────────┐
                    │       Validator Agent         │
                    │   GPT-4.1-mini + YAML rules   │
                    │   → ValidationResult          │
                    │   (match/mismatch/uncertain   │
                    │    per field, found/expected) │
                    └───────────────┬───────────────┘
                                    │
                    ┌───────────────▼──────────────┐
                    │       Router Agent            │
                    │   Deterministic decision      │
                    │   + GPT-4.1-mini reasoning    │
                    │   + amendment email draft     │
                    └─────┬──────┬──────┬───────────┘
                          │      │      │
                    AUTO  │  FLAG│  DRAFT
                    APPROVE│ REVIEW│ AMENDMENT
                          │      │      │
                          └──────┴──────┘
                                 │
                    ┌────────────▼─────────────┐
                    │       SQLite Storage      │
                    │  shipments + field_       │
                    │  findings tables          │
                    │  (also LangGraph          │
                    │   checkpoint store)       │
                    └────────────┬─────────────┘
                                 │
                    ┌────────────▼─────────────┐
                    │    NL Query Layer         │
                    │  Predefined catalog (6)   │
                    │  + 5-attempt raw SQL loop │
                    └────────────┬─────────────┘
                                 │
                    ┌────────────▼─────────────┐
                    │     Streamlit UI          │
                    │  Pipeline progress view   │
                    │  Editable field table     │
                    │  Operator finalize flow   │
                    │  Query tab                │
                    └──────────────────────────┘
```

**State management:** All pipeline state is a single `PipelineState` Pydantic object. LangGraph's `SqliteSaver` checkpoints it after every node. Crash mid-pipeline = resume from last completed node on retry.

**Where LLMs are used:**
- Extractor: GPT-4.1 (vision, expensive, high quality)
- Validator: GPT-4.1-mini (text, cheap, temperature=0)
- Router reasoning + email: GPT-4.1-mini (text generation only)
- Query routing + raw SQL: GPT-4.1-mini

**Where LLMs are explicitly not used:**
- The routing decision itself (deterministic Python on ValidationResult)
- The grounding check (substring match in Python)
- Field value normalization (regex in Python)
- The 5-attempt SQL repair loop decision logic (just re-prompt on error)

---

## Three Real Failure Modes (From Testing)

### Failure 1: Vector PDFs Returning Empty OCR

**What happened:** Tesseract returned 0 characters on every PDF I generated with ReportLab. The pipeline ran but the grounding guard downgraded all fields to `UNCERTAIN` because there was no OCR text to match against, so every field's `source_quote` check failed.

**Why it happened:** ReportLab generates PDFs with embedded vector text — the characters are stored as paths, not as a rasterized image. Tesseract OCR operates on raster images. When `pdf2image` converts the PDF to an image at low DPI, the resulting raster is technically correct but the text rendering is inconsistent — Tesseract couldn't recognize it.

**Fix:** Check for `pdftotext` (poppler) first. For PDFs with embedded text, `pdftotext` extracts it directly without any image conversion. Only fall back to Tesseract for actual scans. This is now the default in `nova/ocr.py`. On clean PDFs: 1508 chars from `pdftotext` vs 0 from Tesseract.

**Lesson for production:** Always confirm OCR is actually working before evaluating extraction accuracy. 0 chars is not "no text in the doc" — it's usually an OCR configuration issue.

---

### Failure 2: OpenAI Strict Structured Output Rejecting Optional Fields

**What happened:** After switching to `with_structured_output()`, several agent calls started throwing `400 Invalid schema` errors. The error message: *"required is required to be supplied and to be an array including every key in properties. Extra required key 'params' supplied."*

**Why it happened:** OpenAI's strict structured output mode (introduced in late 2024) requires all schema properties to be listed in `required`. Pydantic models with `Optional[str] = None` fields don't satisfy this — the field appears in `properties` but not in `required`. This is a known incompatibility between Pydantic's optional field semantics and OpenAI's strict schema enforcement.

**Fix:** Pass `method="function_calling"` to `with_structured_output()` everywhere. Function calling mode is more permissive — it handles Optional fields and Dict types that strict mode rejects. Applied to all 4 LLM calls that use structured output.

**Lesson for production:** Test structured output schemas against the actual API before building on them. The difference between strict mode and function calling mode is not documented prominently.

---

### Failure 3: Validator Marking FOB as "Match" Against a CIF/CFR Rule

**What happened:** The Validator returned `status=match` for `incoterms=FOB` even though the acme_corp rule specifies `allowed_values: [CIF, CFR]`. The `expected` column in the UI showed the raw rule description rather than the expected value.

**Why it happened:** The original validator prompt just said "compare the extraction against the rules." The LLM read `allowed_values: [CIF, CFR]` and `value: FOB` and reasoned "FOB is a valid Incoterm, and the rule doesn't say it's invalid" — because it didn't understand that `allowed_values` is an exhaustive whitelist, not a non-exhaustive hint.

**Fix:** Added an explicit rule-type table to the validator system prompt:

```
| allowed_values | extracted value MUST be one of the listed items (case-insensitive).
|                | If not in the list → MISMATCH. Set expected="one of: [list]".
```

After this fix, FOB correctly returns MISMATCH with `expected="one of: CIF, CFR"`. The key insight: the LLM needs to be told the *semantics* of the rule keys, not just shown the YAML.

**Lesson for production:** Any time a domain-specific concept (like "allowed_values is a whitelist") is in a data file the LLM reads, the system prompt needs to define what it means. Don't assume the LLM will infer it from the field name.

---

## Observability

**Current state:** Every log line carries a `trace_id` (12-char hex, generated at pipeline start). Structured JSON logging via structlog. The Streamlit UI shows a live `PipelineEvent` stream during runs — each agent's start and completion is visible in plain English.

**Production story for 50 customers:** 

To trace a single shipment from upload to verified output, I'd need:

1. `trace_id` → all log lines for this run (already exists)
2. A span for each LangGraph node with start time, end time, and input/output size in tokens
3. An alert when any document takes > 60 seconds (LLM timeout or retry)
4. A dashboard showing: docs processed today / auto-approved % / flag-review % / amendment % / average latency / errors

The observability gap in the current build is token counts per call. I log that a call succeeded but not how many tokens it used. In production, I'd add a `on_llm_end` LangChain callback that logs prompt tokens + completion tokens per agent call, and aggregate that to a cost-per-document metric updated daily.

---

## Cost per Document

Back-of-envelope based on actual usage:

| Step | Model | Approx tokens in | Approx tokens out | Cost |
|---|---|---|---|---|
| Extractor | GPT-4.1 vision | ~800 image + ~400 text | ~300 | ~$0.012 |
| Validator | GPT-4.1-mini | ~600 | ~300 | ~$0.0004 |
| Router reasoning | GPT-4.1-mini | ~400 | ~150 | ~$0.0002 |
| Amendment email | GPT-4.1-mini | ~350 | ~200 | ~$0.0002 |
| Query routing + SQL | GPT-4.1-mini | ~500 | ~150 | ~$0.0002 |

**Total: ~$0.013–0.018 per document** on a clean PDF run. Amendment email only runs on `draft_amendment` outcomes (~30% of runs), so average across all docs is closer to **$0.014**.

**Where it blows up:** Multi-page documents. A 4-page BoL sends 4 image blocks to GPT-4.1 vision instead of 1. Image tokens are expensive — that run costs ~$0.04. The fix is to send only the first 2 pages (cover sheet usually has all the fields) and fall back to full-page if any field is MISSING. Not implemented yet — would cut image token cost by 50% on multi-page docs.

At 1000 documents/day: ~$14/day = **~$420/month**. At 10,000 docs/day: ~$4,200/month. Still significantly cheaper than one FTE's time on manual validation.

---

## Latency

From actual pipeline runs (measured via `@timed` decorator):

| Stage | Typical duration | Notes |
|---|---|---|
| Ingest (OCR) | 0.1–0.3s | pdftotext is near-instant; Tesseract ~0.3s |
| Extract (GPT-4.1 vision) | 3–8s | Dominant cost; single API call |
| Validate (GPT-4.1-mini) | 2–5s | Faster model; ~600 token prompt |
| Route (GPT-4.1-mini) | 1–3s | Two calls: reasoning + amendment email |
| Persist (SQLite) | < 0.1s | Negligible |
| **Total** | **~8–18s** | p50 around 12s |

**Slowest hop:** Extraction. GPT-4.1 vision with a high-detail image takes 3–8s depending on server load. Nothing I can do about model latency on the API side.

**What I'd do to fix it:** Two options.
1. Stream the extraction result token-by-token and parse fields as they arrive. LangGraph supports streaming. This doesn't reduce total time but the user sees fields appearing in the table progressively, which feels faster.
2. For repeat customers with standard document formats (same BoL template every time), cache the field locations and only run the LLM on fields that vary. Likely 60–70% token reduction for high-volume customers.

---

## What I'd Do Differently With a Week

**Add cross-document validation.** When a shipment has a BoL, Invoice, and Packing List, the pipeline should confirm that consignee, HS code, and gross weight are consistent across all three. Right now it validates each document independently. This is the most important missing piece for production use — it's what catches the most common real-world errors (invoice says 12,500 KG, packing list says 12,750 KG).

**Cache the rules.** Right now the YAML file is read from disk on every pipeline run. In production with 50 customers, the rules should be loaded at startup and hot-reloaded when changed. Small thing, but it eliminates a source of latency and file permission errors.

**Write an extraction regression test** using the existing `golden_set.jsonl`. Right now the eval script runs the full pipeline (which costs money). I'd add a unit test that mocks the LLM response and tests the grounding guard, normalization, and schema validation in isolation — so the fast test suite doesn't require API credits.
