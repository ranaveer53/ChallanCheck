# ChallanCheck Progress

Last updated: 2026-12-27

## Current Status
- **Active phase:** Phase 5 complete (FastAPI + Jinja2 web app, SQLAlchemy DB, login/CSRF, upload & side-by-side review screen, `/metrics`, 35 passing tests — waiting for user to say `next` to start Phase 6!)
- **Live `.env` model:** Switched locally to `gemini-3.8-flash` (pricing ref `$0.75 / $3.75` per 1M tokens through Dec 31, 2026; `$1.50 / $7.50` starting Jan 1, 2027). *Note: saved V1 baseline remains strictly measured on `gemini-3.5-flash-lite`.*
- **V1 Baseline (synthetic only — caveat in `v1_report.md`):** Qty 100.00%, Name 100.00%, Unit 100.00%, PO Match 100.00%, Discrepancy Recall 100.00%, FPR 0.00%, Avg latency 6,223.8 ms, Est. cost $0.001828/challan (Free Tier bill: $0), 0 JSON/API errors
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
- [x] **Phase 2:** Strict Pydantic v2 schemas (`app/schemas/models.py`), deterministic `Decimal` reconciler (`app/services/reconciler.py`), and 20 passing unit tests (`tests/test_reconciler.py`) — zero LLM calls
- [x] **Phase 3:** 50-case truth-first synthetic eval set (`34 dev / 16 holdout`), varied PNG challans, `evals/manifest.json`, `evals/README.md`, and `tests/test_eval_dataset.py`
- [x] **Phase 4:** Config, PII masking, `prompts/v1/`, Gemini client, extractor, matcher, `evals/run.py`, 29 passing tests, **and live 50-case V1 baseline (`evals/reports/v1_report.md`, `report.md`)**
- [x] **Phase 5:** Database (`app/db.py`), security (`app/security.py`), FastAPI + Jinja2 web app (`app/main.py`, templates, CSS), idempotent demo seeder (`app/seed_demo.py`), `/metrics`, and 6 offline `TestClient` tests (`35 passed`)
- [ ] **Phase 6:** Google Sheets + Gmail OAuth 2.0 integration (drafts only, zero send calls, retries, idempotency)
- [ ] **Phase 7:** PII masking tests, Dockerfile, GitHub Actions CI, public Render deploy
- [ ] **Phase 8:** User testing (3+ observed sessions) & `docs/USER_TESTING.md`
- [ ] **Phase 9:** Fixes from real failures, V2 prompts/matching, V1 vs V2 eval report
- [ ] **Phase 10:** Final `README.md`, `docs/ARCHITECTURE.md`, `docs/RUNBOOK.md`, `docs/CASE_STUDY.md`, `docs/DEMO_SCRIPT.md`, `docs/MOCK_INTERVIEW.md`

## Open Reminders Before Next Phases
- [x] Local Git author configured for this repo (`ranaveer53`).
- [x] Phase 1 discovery completed as **SIMULATED** (clearly disclosed).
- [ ] Print & photograph 6–10 eval challans with real ballpoint-pen notes (`evals/README.md`) and hand-check sample labels.
- [ ] Prepare **Google AI Studio Gemini API key** for Phase 4.
- Note on OneDrive: `.venv` is kept outside OneDrive (`C:\Users\Ranaveer Gangarapu\.venvs\challancheck`).
