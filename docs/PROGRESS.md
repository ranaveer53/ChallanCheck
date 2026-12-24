# ChallanCheck Progress

Last updated: 2026-12-24

## Current Status
- **Active phase:** Phase 2 complete (waiting for user to say `next` to start Phase 3)
- **Discovery engagement type:** `SIMULATED` (fictional persona "Ramesh" at Deccan Precision Works — clearly labelled in `docs/DISCOVERY.md`; resume must say `"simulated customer engagement"`)
- **Repository:** `https://github.com/ranaveer53/ChallanCheck.git`
- **Local path:** `C:\Users\Ranaveer Gangarapu\OneDrive\Documents\ChallanCheck`
- **Virtual env:** `C:\Users\Ranaveer Gangarapu\.venvs\challancheck` (outside OneDrive to avoid sync locks)
- **Branch:** `main`
- **Existing history preserved:** `7c0c1f9 Initial commit` (kept original `README.md`)
- **First push verified:** `07de3ea` (`chore: add AGENTS.md and .gitignore`)

## Phase Checklist
- [x] **Phase 0:** Repo setup, `.gitignore`, `AGENTS.md`, first push confirmed, folder structure, `.env.example`, accounts/keys list, `docs/PROGRESS.md`, `docs/LEARNING.md`
- [x] **Phase 1:** Discovery questions / 2 **SIMULATED** sessions, agreed metrics, 15/16 scorecard & `docs/DISCOVERY.md`
- [x] **Phase 2:** Strict Pydantic v2 schemas (`app/schemas/models.py`), deterministic `Decimal` reconciler (`app/services/reconciler.py`), and 16 passing unit tests (`tests/test_reconciler.py`) — zero LLM calls
- [ ] **Phase 3:** 50+ case labelled eval set (with hold-out split) & `evals/README.md`
- [ ] **Phase 4:** Extractor, semantic matcher, eval runner & V1 baseline (`evals/reports/v1_report.md`, `report.md`)
- [ ] **Phase 5:** Database, LLM observability logs, login, upload UI, side-by-side review screen, `/metrics`
- [ ] **Phase 6:** Google Sheets + Gmail OAuth 2.0 integration (drafts only, zero send calls, retries, idempotency)
- [ ] **Phase 7:** PII masking tests, Dockerfile, GitHub Actions CI, public Render deploy
- [ ] **Phase 8:** User testing (3+ observed sessions) & `docs/USER_TESTING.md`
- [ ] **Phase 9:** Fixes from real failures, V2 prompts/matching, V1 vs V2 eval report
- [ ] **Phase 10:** Final `README.md`, `docs/ARCHITECTURE.md`, `docs/RUNBOOK.md`, `docs/CASE_STUDY.md`, `docs/DEMO_SCRIPT.md`, `docs/MOCK_INTERVIEW.md`

## Open Reminders Before Next Phases
- [x] Local Git author configured for this repo (`ranaveer53`).
- Decide whether Phase 1 discovery is with a **real storekeeper/warehouse clerk** or a **mentor-simulated customer** (labelled `"simulated"`).
- Note on OneDrive: if `.venv` or SQLite DB hits file-sync lock errors later, keep `.venv`/DB outside OneDrive or pause syncing for those folders.
