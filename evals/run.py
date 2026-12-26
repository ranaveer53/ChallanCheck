"""Evaluation runner for ChallanCheck: ``python -m evals.run``.

Measures all required metrics honestly across ``dev`` and ``holdout`` splits:
1. Quantity and item extraction accuracy (%)
2. PO line-item match accuracy (%)
3. Discrepancy recall and false-positive rate
4. End-to-end latency and estimated cost per challan
5. Honest failure cases

Saves:
- ``evals/reports/{prompt_version}_metrics.json``
- ``evals/reports/{prompt_version}_report.md``
- ``evals/reports/report.md``

Caches model responses under gitignored ``evals/cache/`` to respect free-tier limits.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import re
from dataclasses import asdict, dataclass
from datetime import datetime, timezone
from decimal import Decimal
from pathlib import Path
from typing import Any, Optional

from app.config import ROOT_DIR, load_settings
from app.schemas.models import (
    ExtractedChallan,
    LineMatch,
    LLMCallRecord,
    PurchaseOrder,
    ReconciliationResult,
)
from app.services.extractor import extract_challan, guess_mime_type
from app.services.gemini_client import GeminiClient, LLMGenerator
from app.services.matcher import match_challan_lines
from app.services.reconciler import normalize_unit, reconcile_challan

EVALS_DIR = ROOT_DIR / "evals"
MANIFEST_PATH = EVALS_DIR / "manifest.json"
CACHE_DIR = EVALS_DIR / "cache"
REPORTS_DIR = EVALS_DIR / "reports"


def _norm_text(value: Optional[str]) -> str:
    if not value:
        return ""
    return re.sub(r"[^a-z0-9]+", "", value.lower())


def _qty_equal(a: Optional[Decimal], b: Optional[Decimal]) -> bool:
    if a is None and b is None:
        return True
    if a is None or b is None:
        return False
    return a == b


@dataclass
class CaseEvalResult:
    case_id: str
    category: str
    split: str
    expected_discrepancy: bool
    predicted_discrepancy: bool
    gt_lines: int
    qty_correct: int
    name_correct: int
    unit_correct: int
    match_correct: int
    latency_ms: float
    input_tokens: int
    output_tokens: int
    estimated_cost_usd: float
    json_validation_errors: int
    api_errors: int
    used_fallback: bool
    failure_notes: list[str]


def _sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _cache_file(prompt_version: str, model: str, case_id: str, image_hash: str) -> Path:
    safe_model = re.sub(r"[^a-zA-Z0-9._-]+", "_", model)
    return CACHE_DIR / prompt_version / safe_model / f"{case_id}_{image_hash[:12]}.json"


def _score_case(
    entry: dict[str, Any],
    po: Optional[PurchaseOrder],
    gt_extraction: ExtractedChallan,
    gt_matches: list[LineMatch],
    gt_rec: ReconciliationResult,
    pred_extraction: ExtractedChallan,
    pred_matches: list[LineMatch],
    pred_rec: ReconciliationResult,
    calls: list[LLMCallRecord],
    used_fallback: bool,
) -> CaseEvalResult:
    pred_lines_by_idx = {l.line_index: l for l in pred_extraction.line_items}
    pred_matches_by_idx = {m.challan_line_index: m for m in pred_matches}
    gt_matches_by_idx = {m.challan_line_index: m for m in gt_matches}

    qty_correct = 0
    name_correct = 0
    unit_correct = 0
    match_correct = 0
    failure_notes: list[str] = []

    if used_fallback:
        failure_notes.append("Model output failed validation; manual fallback triggered")

    for gt_line in gt_extraction.line_items:
        p_line = pred_lines_by_idx.get(gt_line.line_index)
        if p_line is None:
            failure_notes.append(f"Missing extracted line {gt_line.line_index} ('{gt_line.name}')")
            continue

        if _qty_equal(gt_line.qty, p_line.qty):
            qty_correct += 1
        else:
            failure_notes.append(
                f"Line {gt_line.line_index} qty mismatch: gt={gt_line.qty} vs pred={p_line.qty}"
            )

        if _norm_text(gt_line.name) == _norm_text(p_line.name):
            name_correct += 1
        else:
            failure_notes.append(
                f"Line {gt_line.line_index} name mismatch: gt='{gt_line.name}' vs pred='{p_line.name}'"
            )

        if normalize_unit(gt_line.unit) == normalize_unit(p_line.unit):
            unit_correct += 1
        else:
            failure_notes.append(
                f"Line {gt_line.line_index} unit mismatch: gt='{gt_line.unit}' vs pred='{p_line.unit}'"
            )

        if po is not None:
            gt_m = gt_matches_by_idx.get(gt_line.line_index)
            pred_m = pred_matches_by_idx.get(gt_line.line_index)
            gt_po_id = gt_m.po_line_id if gt_m else None
            pred_po_id = pred_m.po_line_id if pred_m else None
            if gt_po_id == pred_po_id:
                match_correct += 1
            else:
                failure_notes.append(
                    f"Line {gt_line.line_index} match mismatch: gt={gt_po_id} vs pred={pred_po_id}"
                )

    expected_disc = gt_rec.overall_needs_review
    predicted_disc = pred_rec.overall_needs_review
    if expected_disc and not predicted_disc:
        failure_notes.append("FALSE NEGATIVE: missed discrepancy!")
    elif not expected_disc and predicted_disc:
        doc_f = [f.value for f in pred_rec.document_flags]
        line_f = sorted({f.value for d in pred_rec.line_diffs for f in d.flags if f.value != "MATCH"})
        failure_notes.append(f"FALSE POSITIVE: clean case flagged (doc={doc_f}, lines={line_f})")

    total_latency = sum(c.latency_ms for c in calls)
    total_in = sum(c.input_tokens for c in calls)
    total_out = sum(c.output_tokens for c in calls)
    total_cost = sum(c.estimated_cost_usd for c in calls)
    json_errs = sum(c.json_validation_errors for c in calls)
    api_errs = sum(1 for c in calls if c.error_message and c.json_validation_errors == 0)

    return CaseEvalResult(
        case_id=entry["case_id"],
        category=entry["category"],
        split=entry["split"],
        expected_discrepancy=expected_disc,
        predicted_discrepancy=predicted_disc,
        gt_lines=len(gt_extraction.line_items),
        qty_correct=qty_correct,
        name_correct=name_correct,
        unit_correct=unit_correct,
        match_correct=match_correct,
        latency_ms=round(total_latency, 2),
        input_tokens=total_in,
        output_tokens=total_out,
        estimated_cost_usd=round(total_cost, 8),
        json_validation_errors=json_errs,
        api_errors=api_errs,
        used_fallback=used_fallback,
        failure_notes=failure_notes,
    )


def summarize_results(results: list[CaseEvalResult], *, po_line_denominator: int) -> dict[str, Any]:
    """Aggregate exact accuracy, recall, FPR, latency, and cost metrics."""
    n = len(results)
    total_lines = sum(r.gt_lines for r in results)
    qty_acc = (sum(r.qty_correct for r in results) / total_lines * 100.0) if total_lines else 0.0
    name_acc = (sum(r.name_correct for r in results) / total_lines * 100.0) if total_lines else 0.0
    unit_acc = (sum(r.unit_correct for r in results) / total_lines * 100.0) if total_lines else 0.0
    match_acc = (
        sum(r.match_correct for r in results) / po_line_denominator * 100.0
        if po_line_denominator
        else 0.0
    )

    tp = sum(1 for r in results if r.expected_discrepancy and r.predicted_discrepancy)
    fn = sum(1 for r in results if r.expected_discrepancy and not r.predicted_discrepancy)
    fp = sum(1 for r in results if not r.expected_discrepancy and r.predicted_discrepancy)
    tn = sum(1 for r in results if not r.expected_discrepancy and not r.predicted_discrepancy)

    recall = (tp / (tp + fn) * 100.0) if (tp + fn) else None
    fpr = (fp / (fp + tn) * 100.0) if (fp + tn) else None

    avg_latency = (sum(r.latency_ms for r in results) / n) if n else 0.0
    avg_cost = (sum(r.estimated_cost_usd for r in results) / n) if n else 0.0
    total_cost = sum(r.estimated_cost_usd for r in results)

    return {
        "cases": n,
        "gt_lines": total_lines,
        "po_match_lines": po_line_denominator,
        "qty_extraction_accuracy_pct": round(qty_acc, 2),
        "name_extraction_accuracy_pct": round(name_acc, 2),
        "unit_extraction_accuracy_pct": round(unit_acc, 2),
        "po_line_match_accuracy_pct": round(match_acc, 2),
        "tp": tp,
        "fn": fn,
        "fp": fp,
        "tn": tn,
        "discrepancy_recall_pct": round(recall, 2) if recall is not None else None,
        "false_positive_rate_pct": round(fpr, 2) if fpr is not None else None,
        "avg_latency_ms": round(avg_latency, 2),
        "avg_cost_usd": round(avg_cost, 6),
        "total_cost_usd": round(total_cost, 6),
        "total_input_tokens": sum(r.input_tokens for r in results),
        "total_output_tokens": sum(r.output_tokens for r in results),
        "json_validation_errors": sum(r.json_validation_errors for r in results),
        "api_errors": sum(r.api_errors for r in results),
        "fallbacks": sum(1 for r in results if r.used_fallback),
    }


def _fmt_pct(value: Optional[float]) -> str:
    return f"{value:.2f}%" if value is not None else "N/A"


def render_markdown_report(
    prompt_version: str,
    model_name: str,
    split_requested: str,
    summary_all: dict[str, Any],
    summary_dev: dict[str, Any],
    summary_holdout: dict[str, Any],
    results: list[CaseEvalResult],
    baseline_metrics: Optional[dict[str, Any]] = None,
) -> str:
    now = datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M UTC")
    lines = [
        f"# ChallanCheck Evaluation Report — `{prompt_version}`",
        "",
        f"- **Generated:** {now}",
        f"- **Model:** `{model_name}`",
        f"- **Prompt version:** `{prompt_version}`",
        f"- **Split evaluated:** `{split_requested}` ({summary_all['cases']} cases)",
        "- **Dataset source:** `evals/manifest.json` (100% synthetic until real/printed photos are added)",
        "",
        "## Summary Metrics",
        "",
        "| Metric | Overall | Dev | Holdout |",
        "| :--- | :---: | :---: | :---: |",
        f"| Cases | {summary_all['cases']} | {summary_dev['cases']} | {summary_holdout['cases']} |",
        f"| Quantity extraction accuracy | {_fmt_pct(summary_all['qty_extraction_accuracy_pct'])} | {_fmt_pct(summary_dev['qty_extraction_accuracy_pct'])} | {_fmt_pct(summary_holdout['qty_extraction_accuracy_pct'])} |",
        f"| Item name extraction accuracy | {_fmt_pct(summary_all['name_extraction_accuracy_pct'])} | {_fmt_pct(summary_dev['name_extraction_accuracy_pct'])} | {_fmt_pct(summary_holdout['name_extraction_accuracy_pct'])} |",
        f"| Unit extraction accuracy | {_fmt_pct(summary_all['unit_extraction_accuracy_pct'])} | {_fmt_pct(summary_dev['unit_extraction_accuracy_pct'])} | {_fmt_pct(summary_holdout['unit_extraction_accuracy_pct'])} |",
        f"| PO line-item match accuracy | {_fmt_pct(summary_all['po_line_match_accuracy_pct'])} | {_fmt_pct(summary_dev['po_line_match_accuracy_pct'])} | {_fmt_pct(summary_holdout['po_line_match_accuracy_pct'])} |",
        f"| **Discrepancy recall (safety)** | **{_fmt_pct(summary_all['discrepancy_recall_pct'])}** | {_fmt_pct(summary_dev['discrepancy_recall_pct'])} | {_fmt_pct(summary_holdout['discrepancy_recall_pct'])} |",
        f"| **False-positive rate** | **{_fmt_pct(summary_all['false_positive_rate_pct'])}** | {_fmt_pct(summary_dev['false_positive_rate_pct'])} | {_fmt_pct(summary_holdout['false_positive_rate_pct'])} |",
        f"| Confusion matrix (TP / FN / FP / TN) | {summary_all['tp']} / {summary_all['fn']} / {summary_all['fp']} / {summary_all['tn']} | {summary_dev['tp']} / {summary_dev['fn']} / {summary_dev['fp']} / {summary_dev['tn']} | {summary_holdout['tp']} / {summary_holdout['fn']} / {summary_holdout['fp']} / {summary_holdout['tn']} |",
        f"| Avg latency per challan | {summary_all['avg_latency_ms']:.1f} ms | {summary_dev['avg_latency_ms']:.1f} ms | {summary_holdout['avg_latency_ms']:.1f} ms |",
        f"| Avg estimated cost per challan | ${summary_all['avg_cost_usd']:.6f} | ${summary_dev['avg_cost_usd']:.6f} | ${summary_holdout['avg_cost_usd']:.6f} |",
        f"| Total tokens (in / out) | {summary_all['total_input_tokens']} / {summary_all['total_output_tokens']} | {summary_dev['total_input_tokens']} / {summary_dev['total_output_tokens']} | {summary_holdout['total_input_tokens']} / {summary_holdout['total_output_tokens']} |",
        f"| JSON validation errors / API errors / Fallbacks | {summary_all['json_validation_errors']} / {summary_all['api_errors']} / {summary_all['fallbacks']} | {summary_dev['json_validation_errors']} / {summary_dev['api_errors']} / {summary_dev['fallbacks']} | {summary_holdout['json_validation_errors']} / {summary_holdout['api_errors']} / {summary_holdout['fallbacks']} |",
        "",
    ]

    if baseline_metrics is not None:
        base_all = baseline_metrics.get("overall", {})
        base_ver = baseline_metrics.get("prompt_version", "baseline")
        lines.extend(
            [
                f"## Comparison vs. `{base_ver}` (Overall)",
                "",
                f"| Metric | `{base_ver}` | `{prompt_version}` | Delta |",
                "| :--- | :---: | :---: | :---: |",
            ]
        )
        for label, key in (
            ("Quantity extraction accuracy", "qty_extraction_accuracy_pct"),
            ("Item name extraction accuracy", "name_extraction_accuracy_pct"),
            ("PO line-item match accuracy", "po_line_match_accuracy_pct"),
            ("Discrepancy recall", "discrepancy_recall_pct"),
            ("False-positive rate", "false_positive_rate_pct"),
        ):
            bv = base_all.get(key)
            cv = summary_all.get(key)
            delta = f"{cv - bv:+.2f} pp" if (bv is not None and cv is not None) else "N/A"
            lines.append(f"| {label} | {_fmt_pct(bv)} | {_fmt_pct(cv)} | {delta} |")
        lines.append("")

    # Honest failure cases section
    failures = [r for r in results if r.failure_notes]
    lines.extend(["## Honest Failure Cases", ""])
    if not failures:
        lines.append("No failures recorded in this run.")
    else:
        lines.append(
            f"{len(failures)} of {len(results)} cases had at least one extraction, match, or flag issue."
        )
        lines.append(
            "*(Note: only inspect `dev` failure details when tuning prompts; keep `holdout` untouched for unbiased evaluation.)*"
        )
        lines.append("")
        lines.append("| Case | Split | Category | Issues |")
        lines.append("| :--- | :---: | :--- | :--- |")
        for r in failures:
            joined = "; ".join(r.failure_notes).replace("|", "\\|")
            lines.append(f"| `{r.case_id}` | `{r.split}` | `{r.category}` | {joined} |")

    lines.append("")
    return "\n".join(lines)


def run_eval(
    prompt_version: str = "v1",
    split: str = "all",
    limit: Optional[int] = None,
    use_cache: bool = True,
    compare_version: Optional[str] = None,
    client: Optional[LLMGenerator] = None,
    write_reports: bool = True,
) -> dict[str, Any]:
    """Execute evaluation over the selected split and optionally write reports."""
    manifest = json.loads(MANIFEST_PATH.read_text(encoding="utf-8"))
    entries: list[dict[str, Any]] = manifest["cases"]
    if split != "all":
        entries = [e for e in entries if e["split"] == split]
    if limit is not None:
        entries = entries[:limit]

    if client is None:
        settings = load_settings()
        client = GeminiClient(settings)

    results: list[CaseEvalResult] = []
    po_denom_all = 0
    po_denom_dev = 0
    po_denom_holdout = 0

    for idx, entry in enumerate(entries, start=1):
        po_raw = json.loads((ROOT_DIR / entry["po_path"]).read_text(encoding="utf-8"))
        po = PurchaseOrder.model_validate(po_raw) if po_raw is not None else None
        gt = json.loads((ROOT_DIR / entry["ground_truth_path"]).read_text(encoding="utf-8"))
        gt_ext = ExtractedChallan.model_validate(gt["expected_extraction"])
        gt_matches = [LineMatch.model_validate(m) for m in gt["expected_matches"]]
        gt_rec = ReconciliationResult.model_validate(gt["expected_reconciliation"])

        img_path = ROOT_DIR / entry["challan_image_path"]
        img_bytes = img_path.read_bytes()
        img_hash = _sha256_bytes(img_bytes)
        mime = guess_mime_type(img_path)

        cpath = _cache_file(prompt_version, client.model_name, entry["case_id"], img_hash)
        calls: list[LLMCallRecord] = []
        used_fallback = False

        if use_cache and cpath.exists():
            cached = json.loads(cpath.read_text(encoding="utf-8"))
            pred_ext = ExtractedChallan.model_validate(cached["extraction"])
            pred_matches = [LineMatch.model_validate(m) for m in cached["matches"]]
            calls = [LLMCallRecord.model_validate({**c, "cached": True}) for c in cached["calls"]]
            used_fallback = bool(cached["used_fallback"])
        else:
            ext_out = extract_challan(img_bytes, mime, client, prompt_version=prompt_version)
            pred_ext = ext_out.challan
            calls.extend(ext_out.calls)
            used_fallback = ext_out.used_manual_fallback

            pred_matches: list[LineMatch] = []
            if po is not None and not ext_out.used_manual_fallback:
                m_out = match_challan_lines(pred_ext, po, client, prompt_version=prompt_version)
                pred_matches = m_out.matches
                calls.extend(m_out.calls)
                used_fallback = used_fallback or m_out.used_manual_fallback

            has_api_error = any(c.error_message and c.json_validation_errors == 0 for c in calls)
            if use_cache and not has_api_error:
                cpath.parent.mkdir(parents=True, exist_ok=True)
                cpath.write_text(
                    json.dumps(
                        {
                            "extraction": pred_ext.model_dump(mode="json"),
                            "matches": [m.model_dump(mode="json") for m in pred_matches],
                            "calls": [c.model_dump(mode="json") for c in calls],
                            "used_fallback": used_fallback,
                        },
                        indent=2,
                    ),
                    encoding="utf-8",
                )

        pred_rec = reconcile_challan(pred_ext, po, pred_matches, file_hash=img_hash)
        if po is not None:
            line_count = len(gt_ext.line_items)
            po_denom_all += line_count
            if entry["split"] == "dev":
                po_denom_dev += line_count
            else:
                po_denom_holdout += line_count

        results.append(
            _score_case(
                entry,
                po,
                gt_ext,
                gt_matches,
                gt_rec,
                pred_ext,
                pred_matches,
                pred_rec,
                calls,
                used_fallback,
            )
        )
        last = results[-1]
        print(
            f"[{idx:02d}/{len(entries):02d}] {entry['case_id']} ({entry['category']}, {entry['split']}) "
            f"| qty={last.qty_correct}/{last.gt_lines} name={last.name_correct}/{last.gt_lines} "
            f"match={last.match_correct}/{last.gt_lines if po else 0} "
            f"| {last.latency_ms:.0f}ms | err={last.api_errors + last.json_validation_errors}",
            flush=True,
        )

    dev_results = [r for r in results if r.split == "dev"]
    holdout_results = [r for r in results if r.split == "holdout"]

    summary_all = summarize_results(results, po_line_denominator=po_denom_all)
    summary_dev = summarize_results(dev_results, po_line_denominator=po_denom_dev)
    summary_holdout = summarize_results(holdout_results, po_line_denominator=po_denom_holdout)

    baseline_metrics: Optional[dict[str, Any]] = None
    if compare_version:
        bp = REPORTS_DIR / f"{compare_version}_metrics.json"
        if bp.exists():
            baseline_metrics = json.loads(bp.read_text(encoding="utf-8"))

    payload = {
        "prompt_version": prompt_version,
        "model": client.model_name,
        "split": split,
        "overall": summary_all,
        "dev": summary_dev,
        "holdout": summary_holdout,
        "cases": [asdict(r) for r in results],
    }

    if write_reports:
        REPORTS_DIR.mkdir(parents=True, exist_ok=True)
        (REPORTS_DIR / f"{prompt_version}_metrics.json").write_text(
            json.dumps(payload, indent=2), encoding="utf-8"
        )
        md = render_markdown_report(
            prompt_version,
            client.model_name,
            split,
            summary_all,
            summary_dev,
            summary_holdout,
            results,
            baseline_metrics=baseline_metrics,
        )
        (REPORTS_DIR / f"{prompt_version}_report.md").write_text(md, encoding="utf-8")
        (REPORTS_DIR / "report.md").write_text(md, encoding="utf-8")

    return payload


def main() -> None:
    parser = argparse.ArgumentParser(description="Run ChallanCheck evaluation suite.")
    parser.add_argument("--prompt-version", default="v1", help="Prompt folder under prompts/")
    parser.add_argument(
        "--split", choices=("all", "dev", "holdout"), default="all", help="Dataset split"
    )
    parser.add_argument("--limit", type=int, default=None, help="Optional cap on cases (smoke test)")
    parser.add_argument("--no-cache", action="store_true", help="Ignore cached LLM responses")
    parser.add_argument("--compare", default=None, help="Optional baseline version (e.g. v1)")
    args = parser.parse_args()

    payload = run_eval(
        prompt_version=args.prompt_version,
        split=args.split,
        limit=args.limit,
        use_cache=not args.no_cache,
        compare_version=args.compare,
    )
    ov = payload["overall"]
    print(f"Eval complete ({args.prompt_version}, model={payload['model']}, cases={ov['cases']})")
    print(f"  Qty accuracy      : {ov['qty_extraction_accuracy_pct']:.2f}%")
    print(f"  Name accuracy     : {ov['name_extraction_accuracy_pct']:.2f}%")
    print(f"  PO match accuracy : {ov['po_line_match_accuracy_pct']:.2f}%")
    print(f"  Discrepancy recall: {_fmt_pct(ov['discrepancy_recall_pct'])}")
    print(f"  False-positive rt : {_fmt_pct(ov['false_positive_rate_pct'])}")
    print(f"  Avg latency       : {ov['avg_latency_ms']:.1f} ms | Avg cost: ${ov['avg_cost_usd']:.6f}")
    print(f"  Report written    : {REPORTS_DIR / 'report.md'}")


if __name__ == "__main__":
    main()
