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
