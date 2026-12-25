# ChallanCheck Evaluation Dataset

> **Safety & honesty notice:** All 50 generated cases in `evals/cases/` are **100% synthetic** (fictional vendor names, PO numbers, challan numbers, phone numbers, and bank placeholders). No real supplier, customer, financial, or personal data is committed here.

---

## 1. Dataset Composition (`evals/manifest.json`)

| Category | Total | `dev` (tuning) | `holdout` (never tune on!) | What It Tests |
| :--- | :---: | :---: | :---: | :--- |
| `clean_match` | **15** | 10 | 5 | Exact matches, 2–4 lines, unit synonyms (`nos`/`pcs`/`litres`/`mtr`) |
| `naming_mismatch` | **10** | 7 | 3 | Abbreviations, word order, typos, SKU-led wording, **+ 3 size/grade traps** (`M10x50` vs `M10x40`, `SS316` vs `SS304`, `M8x30`+`SS202`) |
| `unit_mismatch` | **10** | 7 | 3 | Safe conversions (`dozen`, `g`, `ml`, `cm`), PO factors (`bag_25kg`, `pack_10`), **+ 3 unknown packaging traps** (`boxes`/`bags`/`packs` without factor) |
| `qty_damage` | **10** | 7 | 3 | Short qty, excess qty, `0` qty, leak/break/bent remarks, **+ `damaged > received` trap** (`case_043`) |
| `structural_trap` | **5** | 3 | 2 | Partial shipment Lot 2 (`case_046`), unordered extra item (`case_047`), missing PO (`case_048`), skewed/blurry scan (`case_049`), rotated 90° phone photo (`case_050`) |
| **Total** | **50** | **34** | **16** | Balanced across all 5 categories |

## 2. Truth-First Generation & Cleaning Steps
1. **Truth defined first:** Every case starts as a validated `PurchaseOrder`, `ExtractedChallan`, and `list[LineMatch]` in `evals/build_dataset.py`.
2. **Deterministic ground-truth labels:** `expected_reconciliation` is computed by our unit-tested Phase 2 reconciler (`app/services/reconciler.py`) so every label matches the exact reconciliation rules.
3. **Varied image rendering:** Images (`challan.png`) are rendered from the truth data using 4 distinct layouts, varied fonts/paper tints, faint stamps, angled margin notes for handwritten remarks, synthetic noise, slight tilt (`-3.8°` to `+3.8°`), Gaussian blur (`case_049`), and `90°` rotation (`case_050`).
4. **Fictional PII lines:** A subset of challans includes clearly fake phone/bank/IFSC footers (`+91-90000-00011`, `000000001234`, `DEMO0000001`) strictly to verify PII masking in logs (Phase 7).
5. **Reproducible rebuild:**
   ```powershell
   python -m evals.build_dataset
   ```
6. **Automated consistency check:** `tests/test_eval_dataset.py` validates all 50 `po.json`, `ground_truth.json`, and `challan.png` files against Pydantic schemas and re-runs `reconcile_challan()` on truth inputs to prevent label drift.

## 3. Split Rules (Preventing Overfitting)
- **`dev` (34 cases):** Used to inspect errors and tune prompts/matching between Version 1 and Version 2.
- **`holdout` (16 cases):** **Never** inspect individual holdout images while editing prompts. Only report final V1 vs V2 scores on both `dev` and `holdout` so improvements are honest.

## 4. Required Manual Step Before/During Phase 4 (Synthetic Is Not Enough!)
Per `AGENTS.md` §6, synthetic images alone do not capture real lighting, shadows, crumpled paper, and human handwriting. To make the eval realistic:

1. **Hand-check 5–10 labels:** Open a few folders under `evals/cases/` (`case_001`, `case_023`, `case_033`, `case_036`, `case_043`, `case_049`) and confirm `challan.png` matches `po.json` and `ground_truth.json`.
2. **Print & photograph 6–10 challans:**
   - Print e.g. `case_004`, `case_018`, `case_033`, `case_036`, `case_037`, `case_041`, `case_047`, `case_049`.
   - Write real ballpoint-pen notes matching `ground_truth.json` (e.g. `"2L leaked"`, `"3 broken"`), tilt/crumple slightly, and take phone photos under normal indoor light.
   - Save private/un-anonymised real photos under `evals/raw_private/` *(gitignored)*. Only commit photos containing purely fictional test data!
3. Update `source` in `evals/manifest.json` from `"synthetic"` to `"printed_photo"` for any case whose image you replace, and re-check `ground_truth.json` so it stays accurate.
