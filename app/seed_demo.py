"""Idempotent demo seed script loading fictional POs from ``evals/cases/``.

Usage:
    python -m app.seed_demo
"""

from __future__ import annotations

from pathlib import Path

from app.config import ROOT_DIR, load_settings
from app.db import create_db_engine, init_db, make_session_factory, upsert_po
from app.schemas.models import PurchaseOrder

DEFAULT_CASES_DIR = ROOT_DIR / "evals" / "cases"


def seed_demo_pos(database_url: str, cases_dir: Path = DEFAULT_CASES_DIR, limit: int = 10) -> int:
    """Upsert up to ``limit`` fictional POs from ``evals/cases/*/po.json``."""
    engine = create_db_engine(database_url)
    init_db(engine)
    session_factory = make_session_factory(engine)

    po_files = sorted(cases_dir.glob("case_*/po.json"))[:limit]
    inserted = 0
    with session_factory() as session:
        for po_file in po_files:
            po = PurchaseOrder.model_validate_json(po_file.read_text(encoding="utf-8"))
            upsert_po(session, po)
            inserted += 1
        session.commit()
    return inserted


def main() -> int:
    settings = load_settings()
    count = seed_demo_pos(settings.database_url)
    print(f"Seeded/updated {count} fictional demo Purchase Orders in {settings.database_url}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
