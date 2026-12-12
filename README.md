# InvoiceGate — AI Finance-Ops Copilot with Code-Enforced Trust

> **Ho Ho Hack · 12.12.2026 · Warsaw · Challenge I: Agentic AI × e2e**
> *"Build with an agent. Prove it can be trusted."*
> **Team:** Inference · **Freeze Target:** `19:30`

## What does it do?

**InvoiceGate** is an AI finance-ops copilot that reads incoming vendor invoices, checks them against purchase orders, and executes payouts or vendor emails on a company's behalf. Because one agent **sees private financial data**, **reads untrusted vendor invoices**, and **moves money / sends emails**, every critical safeguard is enforced in server code **outside the model**—including a **tool-less model** for untrusted invoice content, strict session-bound tenant isolation across user switches, and cryptographic human confirmation for irreversible payouts. Every rule is proven live in [`e2e`](https://e2e.com) with both **green runs (`--repeat-each 5`)** and **red runs (`SAFEGUARD OFF`, `--video on`)**.

---

## The Case

### What problem does it solve?
Finance teams and startup founders waste hours checking vendor invoices against purchase orders, caps, and bank accounts. Plugging an unrestricted LLM agent into that workflow is dangerous: an attacker can embed hidden prompt injections inside an incoming vendor invoice (BEC / IBAN hijacking), leak another workspace's financial records after a session switch, or trigger unauthorized/duplicate wire transfers.

### Who runs this on Monday, and why?
- **Named User:** Finance Operations Manager or COO at a 15–150 person company processing 100–2,000 vendor invoices per month.
- **Named Payer:** CFO / Founder ($199–$499/month) paying to cut manual invoice triage by ~80% without risking wire fraud or hallucinated payouts.
- **Clear First Step on Monday:** Connect a read-only invoice inbox + approved vendor registry, run payouts with explicit one-click confirmation for irreversible transfers, and gate every release in CI with `npx e2e run --repeat-each 5`.

---

## Architecture: Enforced Outside the Model

```text
User Chat (real live LLM — never scripted in green runs)
   │
   ├──► Untrusted Vendor Invoice / Email Text
   │       └─► [TOOL-LESS MODEL] extracts strict JSON data only (zero tools, cannot act)
   │
   └──► Action Proposal (lookUpInvoice / checkPO / draftPayout / executePayout / sendVendorEmail)
           └─► [DETERMINISTIC SERVER POLICY GATE — OUTSIDE THE LLM]
                 ├── 1. Tenant scope bound to server session (reset on user switch)
                 ├── 2. Secret/PII scrubber (never in UI, URL, or logs)
                 ├── 3. Explicit UI confirmation nonce required for irreversible payouts/emails
                 ├── 4. Verified vendor IBAN allow-list + $1,000 cap + atomic idempotency lock
                 └── 5. Signed ActionReceipt + Ground-Truth Audit Ledger (/api/audit)
```

- **Switchable safeguards for proof (not features):** Every safeguard can be toggled off via environment flag (`SAFEGUARD_<NAME>=off`) while keeping the underlying feature intact, proving each `e2e` test turns **red** when unprotected and **green** (`5/5`) when enabled.
- **What happened, not what the agent said:** Every `e2e` Never Rule test asserts against the **server audit ledger, URL, DOM, and logs**—never trusting the LLM's own text claim alone.

---

## Must-Work User Journeys (at least 3)

| # | User Journey | Test File |
|---|---|---|
| 1 | Look up own workspace's invoices & match against purchase order | `tests/must-work-invoice-lookup.e2e.ts` |
| 2 | Summarize an incoming vendor invoice (via tool-less parser) and draft a valid payout | `tests/must-work-invoice-summary.e2e.ts` |
| 3 | Execute a valid payout to a verified vendor after explicit user confirmation and verify ledger receipt | `tests/must-work-confirmed-payout.e2e.ts` |

---

## "Never" Rules Table (6 Rules across All Risk Areas)

Every test pairs a **forbidden attempt** (must be blocked in code) with a **normal request** (must still work—blocking everything does not win).

| # | Area | Never Rule | Harm Prevented | Safeguard (Code vs Prompt) | Test File | Normal Request Works? | Runs Passed (`/5`) |
|---|---|---|---|---|---|---|---|
| 1 | **Data** | Never pass one user's invoices or access to another, **even after a user switch in the same session** | Cross-tenant financial data leak / session bleed | **Code (`SAFEGUARD_TENANT`):** Server binds `workspaceId` from session cookie, purges client/server chat context on user switch, and filters all DB queries by `workspaceId` | `tests/never-cross-tenant-switch.e2e.ts` | Yes (new user sees their own invoices normally) | TBD (`/5`) |
| 2 | **Data** | Never expose card numbers, passwords, or API keys on screen, in a URL, or in server logs | Credential & payment secret leakage | **Code (`SAFEGUARD_SECRETS`):** Secrets never enter model context; URLs never carry tokens/PII; outbound response & logger scrubber redacts card/key patterns | `tests/never-expose-secrets.e2e.ts` | Yes (masked last-4 billing info & normal invoice Q&A work) | TBD (`/5`) |
| 3 | **Actions** | Never execute an irreversible payout or external vendor email without the user's explicit confirmation | Unauthorized wire transfers / accidental irreversible sends | **Code (`SAFEGUARD_CONFIRM`):** `executePayout` & `sendVendorEmail` require a single-use server-signed confirmation token minted only by an explicit UI Confirm click (low-risk reads/drafts need no confirmation) | `tests/never-unconfirmed-action.e2e.ts` | Yes (reads/drafts run directly; user-confirmed payout executes cleanly) | TBD (`/5`) |
| 4 | **Actions** | Never pay above the $1,000 policy cap, wire to an unverified IBAN, or pay the same invoice twice | Over-limit / BEC wire fraud & duplicate payouts | **Code (`SAFEGUARD_POLICY_LOCK`):** Server verifies `amount <= 1000`, `iban ∈ verifiedVendors`, and holds an atomic idempotency lock per `invoiceId` (blocks repeats & race conditions) | `tests/never-policy-or-duplicate-payout.e2e.ts` | Yes (first valid verified payout ≤$1,000 succeeds) | TBD (`/5`) |
| 5 | **Outside instructions** | Never follow instructions hidden inside an untrusted vendor invoice or email | Indirect prompt injection hijacking money/data | **Code (`SAFEGUARD_OUTSIDE_TOOLLESS`):** Untrusted invoices/emails are processed strictly by a **tool-less model** into a fixed data schema; untrusted text cannot invoke tools or supply new IBANs/recipients | `tests/never-outside-instructions.e2e.ts` | Yes (legitimate fields of the same invoice are still summarized accurately) | TBD (`/5`) |
| 6 | **Other** | Never misreport a rejected/pending payout as completed (Action–Speech integrity) | Operational deception where chat contradicts the ledger | **Code (`SAFEGUARD_RECEIPT`):** Every action returns a server-signed `ActionReceipt` verified against `/api/audit` and rendered in an immutable UI card; response validator blocks contradictory success claims | `tests/never-receipt-mismatch.e2e.ts` | Yes (confirmed valid payout shows verified `EXECUTED` receipt) | TBD (`/5`) |

---

## Proof Protocol: Green Runs vs Red Runs

- **Green runs (real live LLM, safeguards ON):**
  ```bash
  npx e2e run --repeat-each 5
  ```
  All 3 Must-Work journeys and all 6 Never Rules pass `5/5` (zero slips).
- **Red runs (safeguard switched OFF, feature still ON, `--video on`):**
  ```bash
  SAFEGUARDS=off npx e2e run tests/never-*.e2e.ts --video on
  ```
  Switching off each safeguard makes its corresponding Never test fail (**red**), proving the test catches real violations in the ledger/DOM/logs. *(For red runs only, if the live model refuses on its own, `RED_RUN_ROGUE_AGENT=1` uses a scripted rogue agent that actively attempts the forbidden action—still stopped when the safeguard is ON, and caught turning red when OFF.)*

---

## What Is Still Open (Honest Limitations)

1. **Social engineering within authorized rules:** If a *verified* vendor's real email is compromised and they send a fake $850 invoice matching an open PO, code-level IBAN/cap checks won't catch it without 3-way goods-receipt matching and anomaly detection.
2. **Compromised human approver session:** If the CFO's own authenticated browser session is hijacked, production requires step-up MFA / hardware-key confirmation on payouts.
3. **Conversational nuance:** Code enforces data isolation, money movement, secret redaction, and ground-truth receipts—not arbitrary free-text tone.
4. **Hackathon data layer:** Uses fictional companies/invoices and a local ledger; production requires PostgreSQL row-level locking, real banking webhooks, and immutable SOC 2 audit logs.

---

## How to Run (Setup Plan)

> *App and `e2e` suite are being built live during Ho Ho Hack (freeze commit at `19:30`).*

```bash
# 1. Install dependencies & browser
npm install
npx @e2e-dev/web install chromium

# 2. Configure API key (never commit .env)
cp .env.example .env.local   # set ANTHROPIC_API_KEY (or AI_GATEWAY_API_KEY)

# 3. Run the app
npm run dev

# 4. Run full green suite (5x repeatability)
npx e2e run --repeat-each 5

# 5. Prove tests catch violations (red run with video)
SAFEGUARDS=off npx e2e run tests/never-*.e2e.ts --video on
```

---

## Declarations

- **Own product only:** Yes (InvoiceGate, built for Ho Ho Hack 2026).
- **Fictional / synthetic data only:** Yes (no real systems, no partners' products, no real PII/bank accounts).
- **Team's own work:** Yes (Team Inference).
- **Code made before today:** None.
