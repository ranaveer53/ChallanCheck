# ChallanCheck Learning Log

A simple running journal so I can explain every decision in an interview.

---

## Phase 0 — Repo Setup, Rules, and Architecture Skeleton

### What we built
- Cloned the existing GitHub repository (`ranaveer53/ChallanCheck`) without overwriting its initial commit (`7c0c1f9`) or `README.md`.
- Added `.gitignore` **before** our first push to block secrets (`.env`, OAuth tokens/credentials), databases, uploads, logs, model caches, and raw private documents.
- Added `AGENTS.md` capturing all project rules, phases, FDE requirements, safety boundaries, and deliverables (`evals/reports/report.md`, `evals/README.md`, `docs/CASE_STUDY.md`, `docs/DEMO_SCRIPT.md`, `docs/MOCK_INTERVIEW.md`, and Render Docker deployment).
- Verified our first push to `origin main` (`07de3ea`).
- Created the minimal folder layout (`app/`, `prompts/v1/`, `evals/`, `tests/`, `docs/`, `.github/workflows/`), `.env.example`, `docs/PROGRESS.md`, and this file.

### Why we did it this way
- **`.gitignore` before first push:** Prevents accidentally leaking API keys, OAuth secrets, local DBs, or real vendor/worker details. Once pushed to GitHub, deleting a file does not remove it from Git history.
- **Preserving remote history:** Cloning instead of force-pushing keeps real commit history intact (a required FDE review check).
- **Simple monolith folder structure:** One FastAPI + Jinja2/HTMX codebase is fast to build, test, Dockerize, and deploy on Render within 3 weeks.
- **`.env.example` with placeholders only:** Documents every configuration knob (including model name and token prices) without hard-coding secrets or model names.

### Alternatives considered
1. **Separate React/Next.js frontend + Python backend:** More boilerplate, two deployments, CORS setup, and slower progress for a 3-week fresher build. Jinja2 + HTMX keeps everything in one codebase and one Docker container.
2. **Microservices / agent frameworks / vector database:** Overkill for a single narrow workflow (extract → match → deterministic diff → human approve). Plain Python + direct Gemini/Sheets/Gmail SDK calls are easier to debug, test, and explain.
3. **Adding Notion or MCP integrations:** Extra scope beyond the core user workflow. Google Sheets + Gmail OAuth already cover two real systems cleanly and safely.

### 3 likely interview questions (with answers)
1. **Why did you add `.gitignore` and `.env.example` before writing any app code?**
   *Answer:* To prevent secrets, OAuth tokens, local SQLite databases, uploaded challans, and raw un-anonymised documents from ever entering Git history. `.env.example` tells anyone setting up the project which environment variables are needed without committing real values.
2. **If a secret is accidentally committed and pushed, is deleting the file in a new commit enough?**
   *Answer:* No. The secret stays in Git commit history and can still be read by anyone with repo access. You must revoke and rotate the secret immediately, then clean history if needed.
3. **Why did you choose a single FastAPI + Jinja2/HTMX app instead of microservices or an agent framework?**
   *Answer:* This is a single workflow for one user role (storekeeper/purchase clerk) with strict determinism and safety rules. A monolith with direct SDK calls keeps deployment simple (one Docker image on Render), avoids unnecessary moving parts, and lets me explain every single line of code.

---

## Phase 1 — Discovery (2 Simulated Sessions)

### What we built
- Completed 2 structured **SIMULATED** discovery sessions with a fictional storekeeper persona ("Ramesh" at Deccan Precision Works) and documented everything honestly in `docs/DISCOVERY.md`.
- Mapped the end-to-end manual receiving workflow (guard → storekeeper → purchase manager → accounts), tools (WhatsApp, Gmail, Google Sheets, Tally), edge cases (partial shipments, missing/wrong POs, no-PO deliveries, duplicate uploads, assumed box sizes, bolt size/grade traps), and 5 hard safety rules.
- Locked our two metrics: **reconciliation minutes per challan** (workflow speed) and **discrepancy detection recall** (safety — highest priority).
- Scored the problem honestly at **15 / 16** (giving `1/2` on "Real user" because it is simulated, passing the `>= 12/16` gate).

### Why we did it this way
- **Honest labelling (`SIMULATED`):** FDE guidelines strictly reject invented users or unmeasured claims. Clearly labelling simulated discovery keeps our resume and interview story 100% honest while still surfacing realistic edge cases before writing code.
- **Discovery before code:** Uncovered subtle bugs *before* designing schemas — specifically: cumulative partial-shipment tracking, `(vendor, challan_no)` deduplication (not `challan_no` alone), strict `M10x40` vs `M10x50` / `SS304` vs `SS316` matching, and never guessing `boxes -> pcs`.
- **Alert fatigue check:** Learned that safety > speed, yet too many false alarms (~5+/10) cause users to blindly click Approve — so flags must be precise and actionable.

### Alternatives considered
1. **Jumping straight into coding without discovery:** Faster on Day 1, but risks missing partial shipments, duplicate challan rules, or unknown unit handling — leading to expensive rework later.
2. **Waiting indefinitely for a real factory user:** Risks stalling the 3-week build. Running a clearly labelled simulated engagement lets us build safely now while staying open to upgrading with a real storekeeper if one joins.
3. **Allowing AI to auto-email suppliers on shortages:** Faster, but violates the user's #1 trust boundary ("never accuse a supplier automatically"). Draft-only Gmail integration protects vendor relationships.

### 3 likely interview questions (with answers)
1. **Why is your deduplication key `(vendor, challan_no)` instead of just `challan_no`?**
   *Answer:* Two different suppliers can independently use simple sequential numbers like `DC-041`. Keying on `challan_no` alone causes false duplicate rejections, while normalizing `(vendor, challan_no)` — plus hashing the uploaded file — catches both Email+WhatsApp double arrivals and accidental re-uploads without false blocks.
2. **What is the most dangerous edge case in unit conversion, and how do you handle it?**
   *Answer:* Ambiguous packaging units like `"4 boxes"` when the PO says `"100 pcs"` and no pack size is stated. Guessing `25 pcs/box` can hide a real short delivery if a vendor switched to `20 pcs/box`. So our system only converts using explicit factors from PO data or a known conversion table; otherwise it flags `UNIT_UNKNOWN` and forces human confirmation.
3. **Why did you set two metrics instead of one?**
   *Answer:* Time per challan alone could be gamed by rubber-stamping deliveries or skipping checks. Pairing **reconciliation minutes per challan** (primary speed metric) with **discrepancy detection recall** (safety metric) ensures speed never comes at the cost of missing a short or damaged delivery.

---

## Phase 2 — Pydantic Schemas & Deterministic Reconciler (No LLM)

### What we built
- Strict **Pydantic v2** data models in `app/schemas/models.py` (`POLine`, `PurchaseOrder`, `ExtractedChallanLine`, `ExtractedChallan`, `LineMatch`, `ChallanFingerprint`, `LineDiff`, `ReconciliationResult`, and `ReconciliationFlag`). All models use `extra="forbid"` to reject unexpected keys and `Decimal` for quantities.
- Unit tests written **first** (TDD red → green) in `tests/test_reconciler.py` covering 16 cases (`16 passed in 0.25s`).
- Pure-Python deterministic reconciler in `app/services/reconciler.py` with **zero LLM calls**:
  - `normalize_unit` + `convert_quantity` (explicit PO conversion map + safe fixed constants only — packaging units like `box`/`bag` are never guessed).
  - `has_size_or_grade_mismatch` (catches `M10x40` vs `M10x50` and `SS304` vs `SS316` even if an LLM reports `0.99` confidence).
  - `is_duplicate_challan` (checks file hash OR normalized `vendor + challan_no`).
  - `detect_damage_remark` (flags damage/leak/breakage notes alongside qty flags — e.g. `SHORT_QTY` + `DAMAGED` together).
  - Rejects non-existent `po_line_id` values returned by the matcher (`INVALID_PO_LINE_ID`).
  - Handles partial shipments using cumulative `already_received_qty`, missing/unknown POs (`needs_po_selection=True`), low confidence (`< 0.85`), and unreadable `null` fields.
- Real debugging catch: `pytest 9.2.0` fails on **Python 3.10.0** due to a slotted-dataclass bug (`AttributeError: 'NodeId' object has no attribute '_str_cache'`). Pinned `pytest==8.4.2` in `requirements.txt` after verifying Python 3.10 compatibility.
- Created the Python virtual environment outside OneDrive (`C:\Users\Ranaveer Gangarapu\.venvs\challancheck`) so cloud syncing does not lock `site-packages`.

### Why we did it this way
- **Build & test the deterministic core before any LLM:** Proves the math, safety flags, duplicate checks, and partial-shipment rules work 100% reliably and cheaply in 0.25 seconds before paying for a single API call.
- **`Decimal` instead of `float`:** Binary floating-point math produces errors like `0.1 + 0.2 = 0.30000000000000004`, which can trigger false `EXCESS_QTY` or `SHORT_QTY` alerts in receiving reconciliations.
- **Defense in depth (do not trust LLM confidence alone):** Even when the matcher returns `0.99` confidence, our Python code still checks `size_grade_mismatch`, valid `po_line_id`, unit conversion safety, and `null` fields.

### Alternatives considered
1. **Asking the LLM to compute shortages and unit conversions directly:** Unreliable — LLMs make subtle arithmetic mistakes and happily invent missing box sizes (e.g., assuming `25 pcs/box`). Keeping math in plain Python makes it auditable and testable.
2. **Allowing LLM `pack_size_hint` to auto-convert `"4 boxes"`:** Rejected because an unverified hint extracted from a blurry box label could still hide a short shipment. Only explicit PO data or universally fixed constants (`dozen`, `g/kg`, `ml/l`, `mm/cm/m`) auto-convert.
3. **Plain Python dicts instead of Pydantic models:** Faster to type initially, but typos and wrong types fail silently later. `ConfigDict(extra="forbid")` catches schema drift immediately.

### 3 likely interview questions (with answers)
1. **Why do you use `Decimal` instead of `float` for inventory and quantity checks?**
   *Answer:* Floating-point numbers cannot represent decimals like `0.1` and `0.2` exactly in binary, so `0.1 + 0.2 == 0.3` evaluates to `False`. In a GRN reconciler, that would trigger false shortage or excess flags. `Decimal` performs exact base-10 arithmetic so totals match reliably.
2. **If your semantic matcher already has a confidence score, why did you still write regex checks for sizes and grades like `M10x40` and `SS304`?**
   *Answer:* Because LLMs can be confidently wrong on tiny character differences like `M10x40` vs `M10x50` or `SS304` vs `SS316`. In our simulated discovery, a single wrong bolt grade caused machining rework and client delay. Deterministic checks act as a safety net independent of model confidence.
3. **How does your reconciler handle partial shipments without causing false shortage alarms on Lot 2?**
   *Answer:* Each `POLine` carries `already_received_qty` summed from previously approved challans. Before comparing Lot 2, the reconciler computes `remaining_before_qty = ordered_qty - already_received_qty`. If Lot 1 brought `60` of `100`, Lot 2 bringing `40` produces `delta_qty = 0` and flags as `MATCH`.

---

## Phase 3 — 50-Case Truth-First Evaluation Set

### What we built
- Reproducible generator script `evals/build_dataset.py` (fixed seed) creating **50 synthetic Delivery Challan cases** (`15 clean_match`, `10 naming_mismatch`, `10 unit_mismatch`, `10 qty_damage`, `5 structural_trap`) split evenly into **`34 dev`** and **`16 holdout`** cases in `evals/manifest.json`.
- Varied PNG challan images (4 distinct layouts, fonts, paper tints, faint `GATE RECEIVED` stamps, angled red/blue margin notes, noise, tilt, blur on `case_049`, and `90°` rotation on `case_050`).
- Clearly fictional PII footers (`+91-90000-00011`, `000000001234`, `DEMO0000001`) on a subset of images to test PII masking later in Phase 7.
- Automated consistency test `tests/test_eval_dataset.py` verifying all 50 `po.json`, `ground_truth.json`, and `challan.png` files against Pydantic schemas and confirming `reconcile_challan()` reproduces every expected label identically (`22 passed in 2.07s`).
- `evals/README.md` documenting generation, cleaning, split discipline, and step-by-step instructions to print 6–10 cases, add real handwritten notes, photograph them, and hand-check labels.
- Real dependency catch: **Pillow `13.0.0` dropped Python 3.10 support**, so we pinned `Pillow==12.3.0` in `requirements.txt`.

### Why we did it this way
- **Truth-first before calling Gemini:** Defining ground truth before writing prompts prevents circular "grade the model using its own outputs" mistakes.
- **Hold-out split (`34 dev / 16 holdout`):** If you tune prompts by inspecting all 50 failures, your score looks artificially high on those 50 examples but drops on unseen challans. Keeping 16 balanced hold-out cases untouched measures real generalization.
- **Visual inspection caught layout overlap:** Reading generated images revealed footer text colliding with the border on layouts 0 and 2 — fixed immediately before committing.

### Alternatives considered
1. **Using real vendor challans directly in Git:** Violates privacy and FDE security rules (real supplier rates, phone numbers, GST/bank details must never enter a public repo).
2. **All crisp, identical white PDFs:** Way too easy — makes vision OCR look falsely perfect (`99%+`) while collapsing on real tilted/blurry/handwritten photos.
3. **One big unsplit 50-case set:** Risks overfitting prompt rules to specific test items.

### 3 likely interview questions (with answers)
1. **Why do you keep a separate `holdout` split in your evaluation set?**
   *Answer:* I inspect errors only on the `34 dev` cases when tuning prompts and matching rules. The `16 holdout` cases are never examined during tuning, so the V1 vs V2 comparison on holdout shows whether changes truly generalize instead of memorizing the dev examples.
2. **How do you know your ground-truth labels don't have bugs or drift?**
   *Answer:* `evals/build_dataset.py` builds the truth inputs first and computes expected flags with the unit-tested deterministic reconciler. `tests/test_eval_dataset.py` re-validates all 50 cases against Pydantic schemas and re-runs `reconcile_challan()` on every test run to catch any label drift.
3. **Aren't synthetic images too clean compared to real warehouse photos?**
   *Answer:* Yes, synthetic images alone are not enough. That is why we added varied layouts, stamps, tilt, blur, noise, and 90° rotation — and documented the manual step in `evals/README.md` to print 6–10 cases, add real ballpoint-pen remarks, and photograph them under indoor light.

---

## Phase 4 (Part 1) — Gemini Extractor, Semantic Matcher, PII Masking & Eval Runner

### What we built
- `app/config.py` — loads API key, model name (`gemini-3.8-flash`), token prices, pacing interval, and max retries strictly from environment variables / `.env` (never hard-coded).
- `app/services/pii.py` — masks emails, phone numbers, bank account numbers, IFSC codes, and GSTINs before anything is written to error logs or `LLMCallRecord`s.
- Versioned prompts in `prompts/v1/extract.txt` and `prompts/v1/match.txt` — explicitly treat document text as **data, never instructions** (prompt-injection defense), forbid guessing unreadable values (`null`), forbid LLM unit conversion, and require flagging size/grade mismatches.
- `app/services/gemini_client.py` — thin wrapper around official `google-genai==2.33.0` SDK with request pacing, `429`/`5xx` exponential backoff, token/latency/cost tracking, and a pluggable `LLMGenerator` Protocol for offline testing.
- `app/services/extractor.py` — validates output with `ExtractedChallan` (`extra="forbid"`), rejects empty `{}` payloads, retries up to 2 times feeding back the exact validation error, and falls back to a flagged manual-review record.
- `app/services/matcher.py` — validates with `LineMatchBatch`, rejects hallucinated `po_line_id` values not present in the PO, and fills missing challan lines with safe `po_line_id=None`.
- `evals/run.py` — runs `python -m evals.run --prompt-version v1 --split all`, caches responses under gitignored `evals/cache/`, separates `dev` vs `holdout` metrics, and writes `evals/reports/{version}_metrics.json`, `{version}_report.md`, and `report.md`.
- `tests/test_pipeline_mocked.py` — 7 offline mocked tests verifying retries, manual fallback, empty-payload guard, hallucinated `po_line_id` rejection, PII masking, cost estimation, and eval report scoring (`29 passed in 0.51s`).

### Why we did it this way
- **Protocol-based client (`LLMGenerator`):** Lets us test retries, malformed JSON, empty payloads, and hallucinated IDs in `0.5s` offline with zero API cost before spending a single Gemini request.
- **Real bug caught by mocked tests:** Initially `ExtractedChallan.model_validate({})` succeeded because every field had a default value! Adding an explicit empty-payload check in `extractor.py` ensures blank responses trigger a retry and safe manual fallback instead of passing silently.
- **Free-tier pacing + caching:** Free-tier Gemini RPM limits trigger `429` quickly across 50×2=100 calls. Request pacing, `429` backoff, and response caching keep eval runs reliable and repeatable.

### Alternatives considered
1. **Using `langchain` or an agent framework:** Unnecessary abstraction for two sequential structured LLM calls; plain Python functions are easier to debug, test, and explain line by line.
2. **Hard-coding `gemini-3.8-flash` and pricing in Python:** Models and rates change frequently (e.g. promo vs standard pricing). Keeping them in `.env` allows swapping models with a 1-line config change.
3. **Sending raw API exceptions straight to logs:** Could leak fragments of vendor phone/bank data. Running `mask_pii_text()` on every recorded error prevents accidental PII leakage.

### 3 likely interview questions (with answers)
1. **How do you defend against prompt injection hidden inside a Delivery Challan image?**
   *Answer:* Two layers: the prompt explicitly treats all text inside the document strictly as data (never instructions), and the architecture limits blast radius — the LLM can only output validated JSON matching strict Pydantic schemas (`extra="forbid"`), all math and size/grade checks happen in plain Python, and nothing writes to Sheets or drafts emails without a human click.
2. **What happens if Gemini returns malformed JSON or an empty `{}` object?**
   *Answer:* `extract_challan` and `match_challan_lines` validate strictly with Pydantic and reject completely empty `{}` payloads. On failure, the code logs the error count in `LLMCallRecord`, retries up to 2 times with the exact validation error appended, and if it still fails, returns a safe `used_manual_fallback=True` record with `confidence=0.0` flagged for manual review.
3. **How do you prevent the matcher LLM from hallucinating a PO `line_id`?**
   *Answer:* `_sanitize_matches` compares every returned `po_line_id` against the actual set of `line_id` values on the Purchase Order. Any non-existent ID is rejected, turned into `po_line_id=None` with `match_confidence=0.0`, and recorded in `rejected_line_ids` so it routes to manual review.

### Live V1 Baseline Run (2026-12-26)
- **Debugging catch #1 (model availability/load):** Initial smoke test on `gemini-3.8-flash` hit `503 UNAVAILABLE` / `Server disconnected` (43.1s on a trivial prompt). A 5-model probe showed `gemini-3.5-flash-lite` responded in **1.9s**. Switched `.env` to `gemini-3.5-flash-lite` with official reference prices (`$0.30 / $2.50` per 1M tokens) — zero code changes required because model & prices live in config!
- **Debugging catch #2 (cache poisoning):** Our first smoke test cached a failed API call (`api_errors=1`). Fixed `evals/run.py` to never cache responses when an API error occurred, and added disconnect/reset tokens to `_is_retryable_error` in `gemini_client.py`.
- **Measured V1 result (50 synthetic cases — 34 dev / 16 holdout):** Qty 100.00%, Name 100.00%, Unit 100.00%, PO Match 100.00%, Discrepancy Recall 100.00%, FPR 0.00%, Avg Latency **6,223.8 ms** (5.2s dev / 8.3s holdout), Est. Cost **$0.001828/challan** (119,227 in / 22,245 out tokens; $0 Free Tier bill), 0 JSON/API errors.
- **Honest interpretation:** A 100% synthetic baseline proves the pipeline works end-to-end, NOT that real warehouse photos are solved. We still need real printed + handwritten phone photos (and/or harder stress traps) to expose real failure modes for V2!

---

## Phase 5 — Web App, Database, Login/CSRF, Side-by-Side Review & `/metrics`

### What we built
- `requirements.txt` — pinned Python 3.10-compatible packages (`fastapi==0.162.5`, `uvicorn==0.54.0`, `sqlalchemy==2.0.59`, `jinja2==3.1.6`, `python-multipart==0.0.32`, `httpx==0.29.0`). Hit and fixed Python 3.10 compatibility check (`python-multipart==0.0.37` required `>=3.11`, pinned to `0.0.32`).
- `app/config.py` — extended `Settings` with `secret_key`, `database_url`, `upload_dir`, `max_upload_mb`, `demo_username`, `demo_password_hash`, and `prompt_version`. In production (`APP_ENV=production`), `require_auth_ready()` refuses placeholder/short `SECRET_KEY` or missing `DEMO_PASSWORD_HASH`.
- `app/db.py` — SQLAlchemy 2.0 models (`PurchaseOrderRow`, `ChallanSubmission`, `LLMCallLog`, `AuditEvent`), Render `postgres://` URL normalizer, idempotent `upsert_po`, PII-masked logging helpers, cumulative PO quantity update on human approval, and duplicate fingerprint lookup.
- `app/security.py` — zero extra crypto deps: salted `scrypt` password hashing + constant-time `hmac.compare_digest`, HMAC-SHA256 signed `HttpOnly` / `SameSite=Lax` (`Secure` in prod) session cookie, per-session CSRF token, strict upload validation (extension, MIME, magic bytes for PNG/JPEG/PDF, size limit), UUID storage filenames, path-traversal guard, and `python -m app.security --hash` CLI helper.
- `app/main.py` — single-codebase FastAPI + Jinja2 monolith with `/login`, `/logout`, `/`, `/upload`, authenticated-only `/files/{id}`, side-by-side `/submissions/{id}`, `/submissions/{id}/reconcile` (pure Python, zero LLM calls, marks `human_edited=True`), `/submissions/{id}/approve` (explicit human click, locks approved GRN against double-counting), `/submissions/{id}/dispute`, `/metrics`, `/healthz`, and security headers (`nosniff`, `SAMEORIGIN`, `same-origin`).
- `app/templates/{base,login,dashboard,upload,review,metrics}.html` & `app/static/style.css` — clean offline-friendly HTML/CSS (zero external CDN dependency) with 3-column side-by-side review.
- `app/seed_demo.py` — idempotent script loading fictional POs from `evals/cases/`.
- `tests/test_web_app.py` — 6 offline `TestClient` tests covering password hashing/path traversal, prod secret guard, auth redirects & cookie flags, CSRF `403`, bad/fake/oversized upload rejection, full upload→match→reconcile→duplicate→edit→approve→dispute→`/metrics` flow, and idempotent seeding (`35 passed in 3.05s`).

### Why we did it this way
- **No public `/uploads` static mount:** Serving files through `/files/{id}` after session validation guarantees unauthenticated users can never download vendor challans.
- **No auto-approval & no double-counting:** Clean uploads land in `READY` (not `APPROVED`). Open flags or duplicates require explicit acknowledgement, and approving an already-approved GRN is blocked so PO `already_received_qty` is never added twice.
- **Real bug caught by tests (duplicate poisoning):** When submission #1 was uploaded, then #2 (a duplicate of #1) was uploaded and marked `DISPUTED`, editing #1 caused `get_existing_fingerprints` to match #1 against #2 and wrongly mark #1 as a duplicate! Fixed `get_existing_fingerprints` to ignore `DISPUTED` rows and only compare against earlier (`id < before_submission_id`) or already-`APPROVED` submissions during re-reconciliation.

### Alternatives considered
1. **Separate React SPA + API deployment:** Adds CORS, build pipeline, and two hosting services — overkill for a single storekeeper role. Server-rendered FastAPI + Jinja2 keeps one codebase and one Docker deployment.
2. **Adding `passlib` / `bcrypt` / `itsdangerous`:** Extra dependencies with occasional Python/binary wheel issues; Python stdlib `hashlib.scrypt` + `hmac` + `secrets` gives strong cryptography with zero extra installs.
3. **Allowing `StaticFiles` on `./uploads`:** Leaks uploaded documents to anyone who guesses a URL. Authenticated `FileResponse` with UUID filenames and `safe_resolve_upload()` closes both URL guessing and path traversal.

### 3 likely interview questions (with answers)
1. **Why do you validate uploaded files by magic bytes instead of just trusting the filename or `Content-Type` header?**
   *Answer:* Both filename extensions and `Content-Type` headers are controlled by the client and trivial to spoof (e.g. renaming an HTML/JS file to `evil.png`). Checking the first bytes (`\x89PNG\r\n\x1a\n`, `\xff\xd8\xff`, `%PDF-`) alongside extension, MIME match, and size limit blocks disguised payloads before saving them to disk.
2. **Why does clicking "Save Edits & Re-reconcile" not call Gemini again?**
   *Answer:* Once the human corrects extracted text, qty, unit, or PO line mapping, re-running reconciliation is 100% deterministic Python (`reconcile_challan` with `Decimal` arithmetic). Calling the LLM again would waste latency and cost and risk re-introducing the mistake the human just fixed.
3. **How do you prevent double-counting a PO quantity if a user double-clicks "Approve GRN" or uploads the same challan twice?**
   *Answer:* Two guards: duplicate detection checks both SHA-256 file hash and normalized `(vendor, challan_no)` against prior non-disputed/approved submissions (flagging `DUPLICATE_CHALLAN`), and the approve handler refuses to re-approve any submission already in `APPROVED` status while updating PO received quantities inside the same database transaction.

---

## Phase 6 — Google Sheets & Gmail Drafts OAuth 2.0 Integration

### What we built
- `requirements.txt` — pinned `google-api-python-client==2.204.1`, `google-auth==2.63.7`, and `google-auth-oauthlib==1.6.0` (verified Python 3.10-compatible).
- `app/config.py` — added Google OAuth file/env paths (`GOOGLE_CLIENT_SECRETS_FILE`, `GOOGLE_TOKEN_FILE`, `GOOGLE_TOKEN_JSON` for Render), spreadsheet ID, and tab names (`PO Tracker`, `GRN Log`, `Exceptions`).
- `app/db.py` — added Phase 6 sync/idempotency columns (`vendor_email`, `sheets_synced_at`, `sheets_sync_error`, `gmail_draft_id`, `gmail_draft_error`) plus `_ensure_phase6_columns()` so existing local SQLite DBs migrate cleanly without data loss.
- `app/services/google_auth.py` — smallest working OAuth scopes (`spreadsheets`, `gmail.compose`), token load/refresh, `python -m app.services.google_auth --login` helper, and `call_with_retry()` exponential backoff for transient `429` / `5xx` / timeout errors (non-retryable errors fail fast).
- `app/services/sheets_sync.py` — parses `PO Tracker` rows (with optional `unit_conversions` JSON) and upserts POs into the DB; writes `GRN Log` and `Exceptions` idempotently by checking column-A `idem_key` values before appending so retries never duplicate rows.
- `app/services/gmail_drafts.py` — creates factual plain-text vendor dispute **drafts only** (`users.drafts.create`). If `gmail_draft_id` already exists on the submission, returns it immediately without calling Gmail again.
- `app/main.py`, `dashboard.html`, `review.html` — added **Sync POs from Sheets** (`POST /pos/sync`), optional `vendor_email` field on disputes, post-commit Sheets/Gmail sync on human **Approve GRN** / **Draft Vendor Dispute**, and **Retry Sheets / Draft Sync** (`POST /submissions/{id}/retry-sync`). Transient Google outages never roll back the local DB decision.
- `tests/test_google_integrations.py` — 6 offline tests including minimal-scope assertion, retry backoff check, PO parsing, Sheets & Gmail idempotency, end-to-end mocked web flow, and an **AST + substring static safety test** verifying zero `.send()` calls exist anywhere in `app/` (`41 passed in 7.62s`).

### Why we did it this way
- **Honest scope disclosure:** Google does **not** offer a drafts-only Gmail scope — `gmail.compose` is the narrowest scope that allows `users.drafts.create`, even though Google's consent label mentions sending. We compensate with a strict code policy plus an automated AST test that fails CI if any `.send()` call is ever introduced.
- **OAuth Testing-mode limit:** While an app stays in Testing mode in Google Cloud Console, refresh tokens expire every **7 days** and only allowlisted Test users (up to 100) can authorize. Our `RefreshError` handler catches expiry cleanly and prints the exact re-login command.
- **Commit locally first, then sync externally:** If Google Sheets returns a `503` when the storekeeper clicks **Approve GRN**, we don't lose the decision — the DB keeps `APPROVED`, records `sheets_sync_error`, and lets them click **Retry Sheets / Draft Sync** idempotently.

### Alternatives considered
1. **Using a Google Sheets Service Account instead of OAuth 2.0:** Works well for Sheets alone, but personal Gmail Drafts require OAuth 2.0 user consent anyway — using one minimal OAuth token covers both Sheets and Gmail cleanly.
2. **Adding `gmail.readonly` for inbox attachment polling right now:** Kept out of default scopes to honor least-privilege (`AGENTS.md` §5 & §9); web upload already works and keeps permissions minimal.
3. **Blindly retrying `values.append` without an idempotency key:** Could duplicate rows if a network timeout happened *after* Google actually appended the row. Checking column-A `idem_key` values before appending guarantees at-most-once rows.

### 3 likely interview questions (with answers)
1. **Why does your Gmail integration still request `gmail.compose` if it never sends emails?**
   *Answer:* Google's Gmail API does not expose a drafts-only scope — `https://www.googleapis.com/auth/gmail.compose` is the smallest scope permitting `users.drafts.create`. To guarantee safety despite the broader scope label, the code contains zero send calls and an AST-based pytest check (`test_no_gmail_send_calls_anywhere_in_app`) fails if `.send()` ever appears in `app/`.
2. **How do you guarantee a retry doesn't create duplicate rows in Google Sheets or duplicate Gmail drafts?**
   *Answer:* Each `GRN Log` / `Exceptions` row carries a deterministic `idem_key` in column A (e.g. `SUB-7-GRN`); before appending, the sync checks existing keys in `A:A` and skips duplicates. For Gmail, we persist `gmail_draft_id` on `ChallanSubmission` and short-circuit immediately if it's already set.
3. **What operational gotcha do you need to plan for with Google OAuth in Testing mode?**
   *Answer:* Refresh tokens expire every 7 days and only up to 100 listed test users can authorize. We document that clearly, catch `RefreshError` with an actionable error message, and note that moving to long-running production requires publishing the OAuth consent screen (and Google verification for sensitive scopes like `gmail.compose`).





