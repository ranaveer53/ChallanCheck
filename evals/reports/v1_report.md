# ChallanCheck Evaluation Report — `v1`

- **Generated:** 2026-12-26 04:38 UTC
- **Model:** `gemini-3.5-flash-lite`
- **Prompt version:** `v1`
- **Split evaluated:** `all` (50 cases)
- **Dataset source:** `evals/manifest.json` (100% synthetic until real/printed photos are added)

## Summary Metrics

| Metric | Overall | Dev | Holdout |
| :--- | :---: | :---: | :---: |
| Cases | 50 | 34 | 16 |
| Quantity extraction accuracy | 100.00% | 100.00% | 100.00% |
| Item name extraction accuracy | 100.00% | 100.00% | 100.00% |
| Unit extraction accuracy | 100.00% | 100.00% | 100.00% |
| PO line-item match accuracy | 100.00% | 100.00% | 100.00% |
| **Discrepancy recall (safety)** | **100.00%** | 100.00% | 100.00% |
| **False-positive rate** | **0.00%** | 0.00% | 0.00% |
| Confusion matrix (TP / FN / FP / TN) | 19 / 0 / 0 / 31 | 9 / 0 / 0 / 25 | 10 / 0 / 0 / 6 |
| Avg latency per challan | 6223.8 ms | 5234.5 ms | 8326.1 ms |
| Avg estimated cost per challan | $0.001828 | $0.001810 | $0.001864 |
| Total tokens (in / out) | 119227 / 22245 | 80710 / 14937 | 38517 / 7308 |
| JSON validation errors / API errors / Fallbacks | 0 / 0 / 0 | 0 / 0 / 0 | 0 / 0 / 0 |

## Honest Failure Cases

No failures recorded in this run.

## Important Caveat (Read Before Quoting These Numbers!)
- All 50 cases in this V1 baseline are **computer-generated synthetic PNGs** rendered with clean digital fonts (even simulated margin notes use a script font). **100% on synthetic images does NOT mean 100% on real warehouse phone photos.**
- To stress-test real-world performance honestly before V2, print 6–10 challans, add genuine ballpoint-pen remarks/cross-outs, crumple/tilt them under ordinary indoor light, photograph them with a phone, and re-run `python -m evals.run`.
- Latency note: `gemini-3.8-flash` took **43.1s** on a tiny probe (`503 UNAVAILABLE` high load) on 2026-12-26, so V1 baseline used **`gemini-3.5-flash-lite`** (**1.9s** probe, **6.22s** avg end-to-end extract + match across 50 cases).
- Cost note: Estimated cost (**$0.001828/challan**, **$0.0914** total across 50 cases) uses official paid-tier reference rates (`$0.30 / 1M` input, `$2.50 / 1M` output). Actual Free Tier bill was **$0.00**.
