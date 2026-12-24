# Discovery Notes — ChallanCheck (GRN vs. PO Reconciler)

> **Status:** COMPLETE (Phase 1)
> **Engagement type:** **SIMULATED** role-play customer engagement *(not a real paying customer — clearly disclosed for resume and interview honesty).*
> **Fictional persona:** "Ramesh" (Storekeeper & Dispatch Clerk) at **Deccan Precision Works** (fictional small CNC & sheet-metal fabrication unit, ~35 workers, ~15 local suppliers).
> **Data honesty note:** All workflow details, rupee costs, volumes, and timings below come from the **simulated** role-play sessions conducted on 2026-12-24. They are **not** measured real-user production metrics. Real before/after timing will be measured during Phase 8 user testing (or explicitly labelled simulated if a mentor tests it).

---

## 1. Agreed Problem Statement & Metrics

### Problem Statement
At a small manufacturing/fabrication unit, the storekeeper receives **paper Delivery Challans (DCs)** with incoming material (photographed on WhatsApp or emailed as scanned PDFs) and manually checks each line against open Purchase Orders (POs) in Google Sheets before logging the GRN. Messy scans, handwritten damage remarks, mismatched item names/grades, unit differences (`boxes` vs `pcs`), partial shipments, and duplicate arrivals make this slow and error-prone. Missing a short delivery or wrong grade leads to paying for goods never received or halting production; emailing a vendor wrongly damages supplier trust.

### Single User Role
- Storekeeper / Purchase clerk

### Agreed Metrics
- **Primary workflow metric:** Reconciliation minutes per challan *(target set in simulated discovery: reduce normal messy checks from ~11 min simulated baseline to under 2–3 min)*.
- **Safety metric (highest priority per user):** Discrepancy detection recall — **never miss** a short delivery, damage remark, unordered item, unknown pack size, or size/grade mismatch.
- **False-alarm tolerance:** At most ~1–2 cautious flags per 10 challans; flagging half of clean challans would cause alert fatigue and blind approvals.

---

## 2. Current Workflow (Step-by-Step)

1. **Gate entry (Security guard):** Logs truck entry in a physical register, glances at the paper DC, calls the storekeeper.
2. **Unloading & quick check (Storekeeper + helper):** Counts outer boxes under time pressure. Scribbles handwritten damage remarks (e.g., `"2L leaked"`) and gets driver initials. *Common shortcut:* signs trusted vendors' copies first so the tempo can leave, planning to verify against the PO later.
3. **Digital capture:** Snaps a tilted phone photo (often poor shed lighting) and drops it in an internal WhatsApp group — or receives a scanned PDF in the store Gmail inbox.
4. **Manual PO lookup & check (Office PC):** Later after lunch, opens the shared **`PO Tracker`** Google Sheet alongside the DC photo/PDF. Visually compares item names, sizes, grades, and quantities.
5. **Logging & escalation:** Types accepted quantities into **`GRN Log`** and notes issues in **`Exceptions`**. Messages/emails the purchase manager to dispute shortages — *shortcut:* if delayed past evening, disputes slip until Friday or month-end invoicing.
6. **Payment clearance (Purchase Manager + Accounts):** Accounts matches supplier GST invoices in Tally against `GRN Log` only. Missed shortages or wrong grades result in full payment clearing unchallenged.

**People touching the workflow:** Security guard → Storekeeper → Purchase Manager → Accounts Clerk.

**Tools used today:** Physical gate register & monthly box file, WhatsApp (photos), Gmail (supplier PDFs), Google Sheets (`PO Tracker`, `GRN Log`, `Exceptions`), Tally (accounts only, end-of-week/month).

---

## 3. Session Notes

### Session 1 — 2026-12-24 | SIMULATED | Storekeeper ("Ramesh", fictional)
- **Daily volume (simulated scenario):** 8–12 challans on a normal day; 18–22 on busy days (Mon/Fri/month-end).
- **Simulated baseline time per challan (desk check + logging + note):**
  | Challan Type | Simulated Range | Notes |
  | :--- | :---: | :--- |
  | Clean, short (2–3 printed lines, clear PO ref) | 4–5 min | Straightforward lookup and typing |
  | Typical messy (5 lines, tilted photo, handwritten note, naming diff) | ~11 min | Squinting at photo, checking pack size, drafting note |
  | Hard messy (10–15 lines, smudged print, no PO ref, partial lot) | 15–20 min | Often deferred to "check later" pile |
  - *Daily total (simulated):* ~1–1.5 hrs (normal day), ~2.5–3 hrs (busy day).
- **Painful failure examples shared (simulated):**
  1. **Assumed pack size + short delivery:** Ordered `100 pcs`, DC listed `4 boxes`. Assumed `25 pcs/box`, but vendor had switched to `20 pcs/box` (only 80 received). Caught 14 days later when assembly ran short → vendor refused credit → ~₹4,800 simulated direct loss + half-day downtime.
  2. **Wrong bolt size/grade:** Ordered `SS304 Hex Bolt M10×40`; DC read `Hex Bolt M10×50 SS316` (or omitted grade). Visually glanced past `"M10"` and `"SS"` → caught only on the shop floor during machining → rework and client delay.
- **Hard safety rules ("must never happen"):**
  1. **Never auto-send emails to suppliers** — always save a **Gmail Draft** only.
  2. **Never write to `GRN Log` without explicit human Approve click.**
  3. **Never guess quantities, box sizes, or unreadable handwriting** — leave `null` / flag for review.
  4. **Never count the same DC twice** — warn/block duplicates.
  5. **Never expose vendor phone numbers, bank details, or GST/payment info** in logs or public screens.

### Session 2 — 2026-12-24 | SIMULATED | Storekeeper ("Ramesh", fictional)
- **Partial shipments (2–3 times/week):**
  - Tracked by summing approved quantities in `GRN Log` against `Ordered Qty` in `PO Tracker`.
  - Lot 1 (`60` of `100`) is billed and cleared only for `60` approved pcs; PO stays `OPEN / PARTIAL` until Lot 2 (`40`) arrives.
  - Comparing Lot 2 (`40`) directly against original PO (`100`) without cumulative approved qty creates a false shortage alarm.
- **Missing or wrong PO numbers (2–3 times/week):**
  - Filter `PO Tracker` for open/partial POs under that vendor name (usually 1–3 open POs), match items/dates.
  - Typos or closed old PO numbers must **pause and ask the human to pick the PO** — never guess silently.
- **Deliveries without any PO (1–2 times/month):**
  - Urgent verbal/phone orders, free replacements for earlier damaged goods, or trial/sample items. Must hold for purchase manager confirmation / `Exceptions` logging, never auto-clear for payment.
- **Duplicate challans (happened twice last quarter in simulated scenario):**
  - Caused by Email + WhatsApp double-arrival or accidental re-submit during slow internet.
  - Must deduplicate using **`vendor + challan_no` normalized** (different vendors can both use `DC-041`), plus **file hash** for identical re-uploads.
- **Priority & false-alarm tolerance:**
  - Safety (never missing a shortage/damage/wrong item) beats speed.
  - Acceptable caution: 1–2 extra flags per 10 challans; >5 false flags per 10 causes alert fatigue.
- **Sample data agreement:**
  - Real supplier challans **cannot** be shared due to vendor confidentiality (rates, GST, bank/phone info).
  - Agreed plan: build **50+ realistic synthetic PO–Challan pairs** matching the exact layout mix (clean, naming/grade traps, unit mismatches, short/damaged notes, structural traps). **Print 6–10**, add handwritten ballpoint remarks, tilt/crumple slightly, and photograph them with a phone for realistic messiness.
  - User agreed to participate in **3 short V1 testing sessions** later (Phase 8).

---

## 4. 16-Point Problem Scorecard *(pass bar: >= 12/16)*

| Criterion | Score | Honest Evidence |
| :--- | :---: | :--- |
| Real user | **1 / 2** | Simulated customer persona ("Ramesh", fictional storekeeper). Marked `1` (not `2`) for honesty because no real paying/external user is engaged yet; upgrade to `2` if a real storekeeper joins. |
| Frequency | **2 / 2** | Daily (8–12 normal, 18–22 busy in simulated workflow). |
| Messy data | **2 / 2** | Tilted phone photos, handwritten damage notes, naming/grade mismatches, mixed units (`boxes` vs `pcs`), partial shipments, missing PO refs. |
| Existing system | **2 / 2** | Reads `PO Tracker` and writes `GRN Log` / `Exceptions` in Google Sheets; creates Gmail Drafts (OAuth 2.0). |
| Clear metric | **2 / 2** | Reconciliation minutes per challan + discrepancy detection recall. |
| AI is necessary | **2 / 2** | Vision OCR + handwritten remarks + semantic SKU/grade matching where rules fail, paired with deterministic Python maths. |
| Risk to manage | **2 / 2** | Wrong GRN clears payment for missing goods; wrong dispute email damages vendor trust; mandatory human approval required. |
| Fits 3 weeks | **2 / 2** | Single workflow, single user role, zero IoT/hardware dependencies. |
| **Total** | **15 / 16** | **Passes (>= 12/16).** Ready to proceed to Phase 2. |

---

## 5. Key Design Decisions Locked from Discovery
1. **Separate AI perception from deterministic maths:** Vision LLM extracts and matches; plain Python (`Decimal`) computes all quantities, conversions, and flags.
2. **Never assume pack sizes:** Unknown unit conversions (e.g., `4 boxes` without `pcs/box` in PO or conversion table) must flag for manual review (`UNIT_UNKNOWN`).
3. **Check size and grade strictly:** `M10x40` must not match `M10x50`; `SS304` must not match `SS316`.
4. **Track cumulative approved quantity** across challans for partial shipments.
5. **Deduplicate on `(normalized vendor, normalized challan_no)` AND file hash.**
6. **Zero auto-actions:** No automatic Google Sheets writes and **zero `gmail.send` calls** in code — Gmail Drafts only.
7. **Mask sensitive fields** (phone numbers, bank details) before logging.
