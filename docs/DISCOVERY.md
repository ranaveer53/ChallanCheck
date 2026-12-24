# Discovery Notes — ChallanCheck (GRN vs. PO Reconciler)

> **Status:** IN PROGRESS — Template & question guide ready.
> **Engagement type:** `[TBD: REAL proxy user | SIMULATED role-play]`
> *(Never invent user answers, quotes, or timings. Keep all real names, phone numbers, and business identifiers anonymised.)*

---

## 1. Agreed Problem Statement & Metrics

### Problem Statement *(confirm with user before coding)*
When goods arrive at the warehouse/factory gate, the storekeeper or purchase clerk receives a paper/photo Delivery Challan (DC) and manually checks it line-by-line against the Purchase Order (PO) before payment is approved. Messy scans, handwritten remarks, mismatched item names, and unit differences make this slow and error-prone. Missing a short/damaged delivery leads to paying for goods never received; sending a wrong dispute email damages vendor trust.

### Single User Role
- Storekeeper / Purchase clerk

### Success Metrics *(to confirm and measure with user)*
- **Primary success metric:** Reconciliation minutes per challan (manual baseline vs. ChallanCheck).
- **Safety metric:** Discrepancy detection recall (target: never miss a short or damaged delivery).

---

## 2. 30-Minute Discovery Question Sheet (Session 1 — Ask to *show, not tell*)

Ask the user to walk you through **one real challan check** while you watch and time it, then ask:

1. **Step-by-step walkthrough:** Walk me through the last time a truck unloaded goods and you checked the Delivery Challan against the PO, step by step.
2. **Frequency & time:** How many challans arrive per day/week, and how long does checking one challan take from receipt to logging?
3. **Data sources & destination:** Where does the PO live, how does the challan arrive (paper, WhatsApp photo, email PDF), and where do you write the final GRN record?
4. **Common errors & cost:** What goes wrong most often (short qty, damage, wrong item name, `boxes` vs `pcs`, missing PO number, duplicate challan)? What does one mistake cost you?
5. **Current tools:** Which tools do you already use daily (Google Sheets, Excel, Tally, Gmail, WhatsApp)?
6. **Other stakeholders:** Who else touches this workflow (security guard, storekeeper, purchase manager, accounts)?
7. **One-month outcome:** If this were solved next month, what would be different in your day?
8. **Hard safety rule ("must never happen"):** What action must a tool *never* take without your approval (wrong GRN cleared, wrong vendor email sent, duplicate count, leaked price/vendor data)?
9. **Sample data:** Can you share 20–50 past POs and challans with names/phone numbers/bank details hidden (or let us inspect formats to create realistic synthetic copies)?
10. **Next check-in:** When can we meet again for Session 2 (confirming edge cases & metrics) and later to try a first version?

### Session 1 Baseline Timing Sheet *(record actual stopwatch times)*
| Sample # | Challan Type (clean / handwritten / multi-item) | Manual Start → End | Minutes | Issues Found |
| :---: | :--- | :--- | :---: | :--- |
| 1 | `[fill in]` | `[HH:MM -> HH:MM]` | `[TBD]` | `[fill in]` |
| 2 | `[fill in]` | `[HH:MM -> HH:MM]` | `[TBD]` | `[fill in]` |
| 3 | `[fill in]` | `[HH:MM -> HH:MM]` | `[TBD]` | `[fill in]` |
| **Average** | — | — | **`[TBD]`** | — |

---

## 3. Session Notes

### Session 1 — `[Date | Real or Simulated | Anonymised Role]`
- **Workflow steps observed:** `[TBD]`
- **Tools used:** `[TBD]`
- **Top pain points:** `[TBD]`
- **Most dangerous mistake ("must never happen"):** `[TBD]`
- **Baseline time measured:** `[TBD]`
- **Open questions for Session 2:** `[TBD]`

### Session 2 — `[Date | Real or Simulated | Anonymised Role]`
- **Edge cases clarified (partial shipments, unit conversions, duplicates, missing PO ref, handwritten damage notes):** `[TBD]`
- **Agreed primary metric & target:** `[TBD]`
- **Agreed Google Sheets tabs & Gmail draft wording:** `[TBD]`
- **Sample data / hand-written photo plan agreed:** `[TBD]`
- **User confirmation to try V1 later:** `[TBD]`

---

## 4. 16-Point Problem Scorecard *(must be >= 12/16 before building)*
*(Fill scores honestly after Session 2 — leave blank until confirmed.)*

| Criterion | Score (0 / 1 / 2) | Evidence from Discovery |
| :--- | :---: | :--- |
| Real user | `[TBD]` | `[Named anonymised role or mentor-simulated]` |
| Frequency | `[TBD]` | `[Daily/weekly?]` |
| Messy data | `[TBD]` | `[Scans, handwriting, mixed units, typos]` |
| Existing system | `[TBD]` | `[Google Sheets, Gmail]` |
| Clear metric | `[TBD]` | `[Minutes/challan + discrepancy recall]` |
| AI is necessary | `[TBD]` | `[Vision OCR + semantic SKU matching + handwritten notes]` |
| Risk to manage | `[TBD]` | `[Wrong GRN = paying for missing goods; wrong dispute email]` |
| Fits 3 weeks | `[TBD]` | `[Single workflow, single user role]` |
| **Total** | **`[TBD] / 16`** | — |
