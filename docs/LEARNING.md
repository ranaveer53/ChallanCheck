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

