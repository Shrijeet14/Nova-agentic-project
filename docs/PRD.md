# PRD — Nova Trade Document Pipeline
**Shrijeet Kumar · May 2026**

---

## Context

Global trade runs on paperwork. A single shipment generates four or five documents — Bill of Lading, Commercial Invoice, Packing List, Certificate of Origin — and every one of them gets emailed to someone who reads it field by field, compares it to what the customer requires, and types out a correction if something's wrong. At most freight forwarders, this is still a manual job.

The specific problem isn't that the work is hard. It's that it's repetitive and unforgiving. An HS code wrong by one digit, a consignee name missing a period, an incoterm that doesn't match what the customer contracted — any of these can hold cargo at customs. And the person catching these mistakes is usually doing it from memory, checking 30 documents a day, against rules that were never written down anywhere.

This is the workflow Nova is built to address. The hypothesis is straightforward: a multi-agent system can handle the routine 80% of document validation — extract fields, check rules, decide what to do — and leave humans to handle only the exceptions. That's what I built here.

---

## What Nova Actually Is

Nova is not another dashboard. Most trade SaaS products are systems of record — they store what happened, they show you the data, they generate reports. Nova is designed to take action. The difference matters because the problem isn't visibility — CG operators can see exactly what's wrong with a document. The problem is that fixing it still requires a human to type the same correction email for the fourth time this month.

GoComet deploys engineers directly into customer accounts to encode their specific rules and workflows into Nova agents. This isn't a standard SaaS rollout where every customer gets the same configuration UI. It's more like a consultancy that ships software — the engineer understands how ACME Corp validates documents, translates that into agent logic, and owns the outcome. This model exists because trade operations don't generalize well. The rules for what constitutes a valid document vary by customer, by commodity, and sometimes by corridor. You can't productize that into dropdowns.

The way I think about the distinction: a System of Engagement shows CG operators what needs to be reviewed. A System of Outcomes closes the loop — it drafts the amendment email, flags what's uncertain, and waits for the operator to confirm before anything goes out. That's what I'm building toward here.

---

## The Problem

The current workflow between a Cargo Group (CG) team and their suppliers breaks in a few specific ways.

Rules exist only in senior operators' heads. When a new hire joins CG, they learn by making mistakes and getting corrected. There's no machine-readable version of "here's what ACME Corp requires on a BoL." The first time this system breaks is when the experienced person is on leave.

The amendment cycle takes 4–24 hours per round and averages 2–4 rounds per shipment. CG reviews the document, writes a correction request, sends it back, waits. The supplier fixes what they understood, resubmits. CG reviews again, often finds a second issue that the first email didn't mention because it only flagged the most obvious problem. The cargo sits through all of this.

There's no audit trail. If a disputed shipment surfaces six months later — "why was this approved with the wrong HS code?" — there's no structured record of what the document said, who reviewed it, and what they decided.

No one knows the queue size. A CG manager can't answer "how many documents are pending review right now" without asking around. There's no operational visibility into the pipeline.

---

## Users

**CG Operator (validator)**

Processes 20–40 documents per day. Knows the customer-specific rules well but spends most of their time doing mechanical field checks that could be automated. The real skill is in the edge cases and exceptions — documents where the issue is ambiguous, where the supplier needs a nuanced explanation, where judgment is required. Right now that skill gets diluted by the routine checks.

What they need: to only touch documents that actually require a human. Everything that's clean should never reach them. Everything that has a clear rule violation should arrive with a draft correction already written.

**Supplier / Shipper (submitter)**

Generates shipment documents from their own systems and submits them by email. Their main frustration is vague correction requests — "please fix the consignee" without specifying exactly what it should say, or amendment emails that only mention one problem when there are two, which means they fix one, resubmit, and get another correction request. Every round costs them a day.

What they need: specific, complete correction requests the first time. If three fields are wrong, they should hear about all three at once, with exactly what the correct values should be.

---

## Jobs to Be Done

*When* I receive a new document package, *I want to* know within a minute whether it passes the customer's rules, *so that* I can focus on the exceptions instead of reading every field on every document.

*When* a document has mismatched fields, *I want to* get a draft amendment email that already lists exactly what's wrong and what it should say, *so that* I can send the correction in one edit rather than composing it from scratch.

*When* I'm onboarding a new CG team member, *I want to* have the customer rules written down somewhere a system can enforce them, *so that* the new hire validates against the same standard I do, not against their best guess.

*When* my manager asks how many documents are pending review, *I want to* get the answer in seconds, *so that* I don't have to manually count tabs or ask my team.

*When* the agent isn't sure about a field, *I want to* be told explicitly "I couldn't confirm this — please verify," *so that* I'm never put in a position of approving something the system silently assumed was fine.

*When* a supplier resubmits with corrections, *I want to* have a record of what was wrong on the original submission and who approved the corrected version, *so that* there's an audit trail if a dispute comes up later.

---

## What I Built

Three agents connected by a LangGraph state graph.

**Extractor** takes the document (PDF or image), runs it through OCR, then sends the OCR text and page images together to GPT-4.1 vision. The model returns eight fields — consignee name, HS code, port of loading, port of discharge, incoterms, description of goods, gross weight, invoice number — each with a value, a confidence score, and a source quote (the exact text it found in the document). After the call, Python checks whether each source quote actually appears in the OCR text. If it doesn't, the field gets marked `UNCERTAIN` regardless of what the model said about its confidence. This is the hallucination guard. It's structural — the model can't produce a correct source quote for something that isn't in the document.

**Validator** takes the extraction result and the customer's rules (stored in a YAML file) and produces a field-by-field verdict: match, mismatch, or uncertain. The rules are explicit: `exact_value` means the extracted value must match exactly, `allowed_values` means it must be one of a whitelist, `must_contain` means the value must include a substring. The prompt defines these semantics explicitly — I learned the hard way that GPT-4.1-mini will read `allowed_values: [CIF, CFR]` and conclude FOB is acceptable unless you specifically tell it that allowed_values is an exhaustive list.

**Router** reads the validation output and makes a decision. The decision logic is deterministic Python: any mismatch → draft amendment, any uncertain or missing → flag for review, all match → auto-approve. There's no LLM in the decision path. The LLM generates two things: a plain-English explanation for the CG operator, and (if needed) a draft amendment email listing each discrepancy with what was found and what was expected. The operator always reviews before anything goes out — the agent doesn't send.

All state flows through a single Pydantic object. LangGraph's `SqliteSaver` checkpoints it after every node into the same SQLite file that stores shipment data. If the pipeline crashes between validate and route, retrying with the same trace ID resumes from the validate output rather than re-running extraction.

---

## Why This Architecture

The three-agent split isn't about complexity — it's about testability and cost. One prompt that extracts, validates, and decides can't be evaluated at the component level. When the output is wrong, you don't know which step failed. Separating them means I can test extraction accuracy independently of validation accuracy, and I can improve the validator prompt without touching the extractor.

The cost argument is also real: extraction needs a vision-capable model (GPT-4.1, more expensive), validation is a comparison operation that a smaller model handles fine (GPT-4.1-mini, much cheaper). Forcing the expensive model to do cheap work isn't a decision I'd make in production.

The routing decision being deterministic is intentional. A non-deterministic router — one where the LLM decides whether to auto-approve — is harder to test, harder to explain to operators, and introduces a failure mode where the model makes an unexpected call on a document that seems fine to a human. The decision logic is six lines of Python. The model's job is to explain the decision in plain English, not to make it.

---

## Tooling Choices

**LangGraph** — primarily for `SqliteSaver`. Crash recovery without having to build a checkpointing system from scratch was worth the dependency. It also forces explicit state typing, which makes the pipeline debuggable.

**GPT-4.1 for extraction, GPT-4.1-mini for everything else** — vision quality matters for extraction from scanned or low-quality images. For validation and routing (both text-in, text-out), the mini model is fast enough and costs about 1/5 as much.

**pdftotext + Tesseract for OCR** — pdftotext (from poppler) for PDFs with embedded text, Tesseract as fallback for genuine scans. The reason: Tesseract on a vector PDF returns garbage. The text is rendered to a raster image and OCR on it fails unpredictably. Using pdftotext first gets clean text on the majority of documents (machine-generated BoLs and invoices), and Tesseract handles the actual scans.

**SQLite** — zero setup, laptop-runnable, and the same file serves as both the application database and the LangGraph checkpoint store. For production with multiple concurrent users, this would move to Postgres. For a POC that needs to run on any laptop, SQLite is the right call.

**Structured output with `method="function_calling"`** — not strict mode. OpenAI's strict structured output rejects Pydantic models with Optional fields, which is basically every schema I have. Function calling mode handles them without issues. I spent more time than I'd like figuring out why my schemas were getting rejected before finding this.

---

## Trust Model

The two things I care most about:

**No silent approvals.** `UNCERTAIN` has no path to `AUTO_APPROVE` in the graph. The conditional edge after validation maps uncertain and missing fields to `FLAG_REVIEW`. This is structural — there's no prompt instruction that says "don't approve uncertain fields." There's no code path where it can happen.

**Agent never sends.** The amendment email is generated and shown to the operator as an editable text area. The operator reviews it, edits it, and sends it from their own email client. The system doesn't have email access. This is a deliberate product decision, not a technical limitation — a system that drafts and sends its own correction emails to suppliers on day one of a pilot is a system that will be turned off after the first mistake.

**Low-confidence fields surface.** The UI shows confidence percentage per field and marks uncertain fields explicitly. The operator can see that the agent wasn't sure about the consignee name and verify it manually before finalizing.

---

## Success Metrics

**North star: Average amendment cycles per shipment, measured weekly.**

Today this is 2–4. If the pipeline is working, it should be under 1.5 after a two-week pilot. If it's not below 2, something is structurally wrong — either the extraction accuracy is too low, or the amendment emails aren't specific enough for suppliers to fix on the first try.

Supporting metrics:

| What | Target | What it tells me |
|---|---|---|
| Field extraction accuracy (offline eval) | > 90% | Is the extractor reliable? |
| % docs auto-approved without operator edit | > 60% | Is the pipeline reducing manual work? |
| False approval rate | 0% | Has the pipeline ever approved something wrong? |
| % flag-reviews triggered by uncertainty vs real violations | Track only | Is the extractor over-hedging or is the data actually messy? |
| Average pipeline latency | < 30s | Will operators actually use it? |
| Cost per document | < $0.025 | Is it sustainable at volume? |
| Operator override rate | Track only | Where is the validator getting it wrong? |

For a two-week pilot to continue: zero false approvals, extraction accuracy above 85% on the customer's actual documents (not my test set), and at least one CG operator using it without help after the first day of onboarding.

---

## What's Next

Cross-document validation is the most important missing piece. When a shipment has a BoL, Invoice, and Packing List, the pipeline currently validates each document independently. It doesn't check that the consignee name on the invoice matches the consignee name on the BoL, or that the HS code is consistent across all three. That's where a lot of real-world errors come from — not a single wrong field, but two documents that contradict each other. The data model already supports it; it's the next thing to build.

After that, an email trigger. Right now the pipeline runs when someone uploads a document in the UI. The real workflow is that documents arrive as email attachments. Watching an inbox, triggering the pipeline when a new email arrives from a known supplier, and surfacing the result in the UI without the operator having to manually upload anything — that's what closes the loop between what this does and what CG's day actually looks like.
