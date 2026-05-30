"""
Offline eval harness.
Reads golden_set.jsonl, runs each doc through the pipeline, compares
extracted fields to ground-truth labels, prints field-level accuracy.

Usage:
    python evals/run_eval.py --api-key sk-...
"""
from __future__ import annotations

import argparse
import json
import os
from pathlib import Path

from dotenv import load_dotenv
load_dotenv()

from nova.enums import FieldStatus


GOLDEN_SET_PATH = Path(__file__).parent / "golden_set.jsonl"


def run_eval(api_key: str):
    from nova.graph import run_pipeline

    if not GOLDEN_SET_PATH.exists():
        print("golden_set.jsonl not found — create it first.")
        return

    records = [json.loads(l) for l in GOLDEN_SET_PATH.read_text().splitlines() if l.strip()]
    field_names = [
        "consignee_name", "hs_code", "port_of_loading", "port_of_discharge",
        "incoterms", "description_of_goods", "gross_weight", "invoice_number",
    ]

    totals = {f: {"correct": 0, "total": 0} for f in field_names}
    pipeline_errors = 0

    for rec in records:
        doc_path = rec["document_path"]
        ground_truth: dict = rec["ground_truth"]

        print(f"\n→ {doc_path}")
        try:
            state = run_pipeline(doc_path, customer_id=rec.get("customer_id", "default"), api_key=api_key)
        except Exception as exc:
            print(f"  PIPELINE ERROR: {exc}")
            pipeline_errors += 1
            continue

        if not state.extraction:
            print("  No extraction result.")
            continue

        for fn in field_names:
            ef = state.extraction.all_fields().get(fn)
            gt_val = ground_truth.get(fn)
            if gt_val is None:
                continue  # no ground truth for this field
            totals[fn]["total"] += 1
            extracted_val = (ef.value or "").strip().lower() if ef else ""
            if extracted_val and extracted_val == gt_val.strip().lower():
                totals[fn]["correct"] += 1
                marker = "✓"
            else:
                marker = "✗"
            print(f"  {marker} {fn}: extracted='{ef.value if ef else None}' gt='{gt_val}'")

    print("\n── Field-level accuracy ──────────────────────────")
    overall_correct = overall_total = 0
    for fn, counts in totals.items():
        t, c = counts["total"], counts["correct"]
        if t:
            acc = c / t * 100
            print(f"  {fn:25s}  {c}/{t}  ({acc:.0f}%)")
            overall_correct += c
            overall_total += t

    if overall_total:
        print(f"\n  Overall accuracy: {overall_correct}/{overall_total} ({overall_correct/overall_total*100:.0f}%)")
    if pipeline_errors:
        print(f"\n  Pipeline errors: {pipeline_errors}/{len(records)}")


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--api-key", default=os.environ.get("OPENAI_API_KEY", ""))
    args = parser.parse_args()
    run_eval(args.api_key)
