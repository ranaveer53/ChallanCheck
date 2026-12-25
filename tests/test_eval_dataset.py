"""Sanity tests verifying the 50-case evaluation set is valid and internally consistent."""

import json
from pathlib import Path

from PIL import Image

from app.schemas.models import (
    ExtractedChallan,
    LineMatch,
    PurchaseOrder,
    ReconciliationResult,
)
from app.services.reconciler import reconcile_challan

ROOT_DIR = Path(__file__).resolve().parent.parent
EVALS_DIR = ROOT_DIR / "evals"
MANIFEST_PATH = EVALS_DIR / "manifest.json"


def _load_manifest() -> dict:
    return json.loads(MANIFEST_PATH.read_text(encoding="utf-8"))


def test_manifest_counts_and_balanced_splits() -> None:
    manifest = _load_manifest()
    assert manifest["total_cases"] == 50
    assert manifest["dev_count"] == 34
    assert manifest["holdout_count"] == 16

    cases = manifest["cases"]
    assert len(cases) == 50

    by_category: dict[str, int] = {}
    holdout_by_category: dict[str, int] = {}
    for entry in cases:
        cat = entry["category"]
        by_category[cat] = by_category.get(cat, 0) + 1
        if entry["split"] == "holdout":
            holdout_by_category[cat] = holdout_by_category.get(cat, 0) + 1

    assert by_category == {
        "clean_match": 15,
        "naming_mismatch": 10,
        "unit_mismatch": 10,
        "qty_damage": 10,
        "structural_trap": 5,
    }
    assert holdout_by_category == {
        "clean_match": 5,
        "naming_mismatch": 3,
        "unit_mismatch": 3,
        "qty_damage": 3,
        "structural_trap": 2,
    }


def test_every_case_files_schemas_and_reconciler_labels_match() -> None:
    manifest = _load_manifest()
    for entry in manifest["cases"]:
        po_path = ROOT_DIR / entry["po_path"]
        gt_path = ROOT_DIR / entry["ground_truth_path"]
        img_path = ROOT_DIR / entry["challan_image_path"]

        assert po_path.exists(), f"Missing {po_path}"
        assert gt_path.exists(), f"Missing {gt_path}"
        assert img_path.exists(), f"Missing {img_path}"

        # Confirm PNG image opens cleanly.
        with Image.open(img_path) as img:
            assert img.format == "PNG"
            assert img.width >= 600 and img.height >= 600

        po_raw = json.loads(po_path.read_text(encoding="utf-8"))
        po = PurchaseOrder.model_validate(po_raw) if po_raw is not None else None

        gt = json.loads(gt_path.read_text(encoding="utf-8"))
        extraction = ExtractedChallan.model_validate(gt["expected_extraction"])
        matches = [LineMatch.model_validate(m) for m in gt["expected_matches"]]
        expected_rec = ReconciliationResult.model_validate(gt["expected_reconciliation"])

        # Re-running the deterministic reconciler on truth inputs must reproduce labels 100%.
        actual_rec = reconcile_challan(extraction, po, matches)
        assert actual_rec.model_dump(mode="json") == expected_rec.model_dump(mode="json"), (
            f"Label drift detected in {entry['case_id']}"
        )
        assert entry["has_discrepancy"] == expected_rec.overall_needs_review
