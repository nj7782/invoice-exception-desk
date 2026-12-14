# Invoice Exception Desk - AI Agent System

An AI-powered multi-agent system for automated invoice validation at Kestrel Auto Components. The system checks supplier invoices against purchase orders, goods receipts, and company AP policy, then decides whether to pay, hold, or escalate each invoice.

[Open the interactive demo](https://nj7782.github.io/invoice-exception-desk/) · [Architecture](docs/architecture.md) · [AI usage](AI_USAGE.md)

The public site replays 25 synthetic cases from a deterministic export. Actions are saved in the current browser only. Start with INV-20041 and compare line 2 against GRN-5825. Approving a hold confirms the hold, never a payment.

## Set up and run

### Prerequisites
- Python 3.12
- Groq API key (required for LLM mode)
- Gemini API key (optional final fallback; free tier is ~15 requests/minute)

### Installation

```bash
# Clone the repository
git clone https://github.com/nj7782/invoice-exception-desk.git
cd invoice-exception-desk/code

# Create virtual environment
python3 -m venv venv
source venv/bin/activate  # On Windows: venv\Scripts\activate

# Install dependencies (pinned in requirements.txt; desk uses stdlib http.server)
pip install -r requirements.txt

# Configure API keys (values stay empty in .env.example — fill locally)
cp .env.example .env
# Required for LLM mode:
#   GROQ_API_KEY=...
# Optional Gemini fallback (base URL defaults in code if left blank):
#   GEMINI_API_KEY=...
#   GEMINI_BASE_URL=https://generativelanguage.googleapis.com
```

### Running

```bash
# From code/, run a single case
DATA_DIR=.. python -m app run --case ../samples/UC1-S01.json --out out/UC1-S01.json

# Run with auto-approve (skips human approval wait)
DATA_DIR=.. python -m app run --case ../samples/UC1-S01.json --out out/UC1-S01.json --auto-approve

# Run evaluation on test cases
DATA_DIR=.. python -m app eval --cases tests/cases --auto-approve

# Run unit tests (no API key needed)
DATA_DIR=.. python -m pytest tests/ -v
```

### Local approval desk

From `code/`, run the following after installation. Leave the model keys empty for offline/deterministic execution. With keys set, the live path uses Groq first, then optional Gemini.

```bash
DATA_DIR=.. python -m app run --case ../samples/UC1-S02.json --out out/UC1-S02.json
DATA_DIR=.. python -m app.desk
```

Open [the loopback desk](http://127.0.0.1:8787). Review the highlighted line, **Agent checks** (models used per specialist from the run log, or “deterministic fallback” only when that path ran), and policy, then choose **Approve hold**. This writes the mock ERP record and a draft in the outbox. Reject closes a request without applying the recommendation. This single-user server is for local use. Avoid concurrent CLI writes during approvals. The local view contains approval records only. Use **Refresh** after running more cases.

To rebuild the public snapshot, use `DATA_DIR=.. python -m app.desk --export` with the starter data only. Publish only the four static files in `web/`. The exporter uses no model key, labels every agent as deterministic fallback, and writes no ERP records.

### Mock System Output

Outputs go to `$DATA_DIR/mock_system/` (repo root when `DATA_DIR=..`):
- `erp_payment_status.jsonl` — payment status (upsert by invoice_id)
- `outbox/<invoice_id>.md` — vendor email drafts for holds
- `pending_approvals.jsonl` — decisions waiting for human approval
- `approval_log.jsonl` — approval/reject audit trail

Without `--auto-approve`, `needs_human=true` results are queued and not written to ERP/outbox until:
```bash
DATA_DIR=.. python -m app approve --invoice INV-20339 --action approve
```

## Design

### Architecture overview

![System architecture and invoice-level decision trace](docs/invoice-flow.png)

### Agents Get Data Only Through Tools

Each specialist agent is a true LLM agent that:
1. Receives a system prompt describing its task
2. Uses function/tool calling to fetch data from the database and documents
3. Reports findings via a `report_findings` tool call
4. Has its output validated by deterministic Python guardrails

The planner receives an invoice summary. Specialists request detailed evidence through tools. Unverified model findings trigger a recheck within a three-iteration budget. Source records determine the final reasons and citations.

### Agent Routing

The orchestrator checks the proposed plan against the required AP checks. An incomplete plan is replaced before execution. A blocking fraud result stops later specialists.

| Invoice Characteristic | Specialists Invoked |
|------------------------|---------------------|
| All invoices | Fraud Detector (always first) |
| Has valid PO | GRN Quantity Checker, PO Price Matcher |
| All invoices | GST Validator |
| PO not found | Skips GRN/Price checks, escalates as UNKNOWN_PO |
| Blocking finding | Early termination - skips remaining specialists |

**Conditional Execution (stops early on blocking findings):**
- `VENDOR_BLOCKED` → skips GRN, Price, GST checks
- `DUPLICATE` → skips GRN, Price, GST checks  
- `BANK_CHANGE_RISK` → skips GRN, Price, GST checks

This improves efficiency by not running unnecessary checks when escalation is certain.

### Specialist Agents

1. **Fraud Detector** - Checks for duplicates (same vendor and amount, plus either a matching normalized reference or dates within seven days), blocked vendors, and bank account changes within 30 days for invoices >₹5 lakh

2. **GRN Quantity Checker** - Verifies goods receipt exists and invoiced quantities don't exceed received quantities

3. **PO Price Matcher** - Validates prices against PO prices (±2% tolerance), considering signed price revision agreements

4. **GST Validator** - Validates GST rates against item master and checks GST total equals sum of line amounts (±₹1)

## Tools

All data access is through tools exposed to agents:

| Tool | Purpose | Validation |
|------|---------|------------|
| `get_invoice` | Retrieve invoice details | Invoice ID format |
| `get_invoice_lines` | Get invoice line items | Invoice ID format |
| `get_vendor` | Get vendor info | Vendor ID format |
| `get_purchase_order` | Get PO details | PO ID format |
| `get_po_lines` | Get PO line items | PO ID format |
| `get_goods_receipts_for_po` | Get GRNs for a PO | PO ID format |
| `get_grn_lines` | Get GRN line items | GRN ID format |
| `get_item` | Get item master | Item code format |
| `check_duplicate_invoice` | Check for duplicates | Multiple fields |
| `get_vendor_agreement` | Get price agreements | Vendor ID, path check |
| `get_applicable_price` | Get correct price with agreements | Multiple fields |
| `report_findings` | Submit analysis results | Pydantic validation |

Tool errors return structured error responses to agents rather than crashing.

## Models used and why

| Agent | Model | Rationale |
|-------|-------|-----------|
| Orchestrator | `openai/gpt-oss-120b` | Larger model for planning |
| Specialists | `qwen/qwen3.8-27b` | Separate tool-calling model to distribute request load |
| Fallback 1 | `openai/gpt-oss-20b` | Alternative if specialist fails |
| Fallback 2 | `openai/gpt-oss-120b` | Falls back to larger model |
| Final fallback | `gemini-3.5-flash-lite` | Used when `GEMINI_API_KEY` is set and Groq models fail/rate-limit (tools supported via OpenAI-compatible API) |

**Model configuration via .env:**
```
ORCHESTRATOR_MODEL=openai/gpt-oss-120b
SPECIALIST_MODEL=qwen/qwen3.8-27b
FALLBACK_MODEL_1=openai/gpt-oss-20b
FALLBACK_MODEL_2=openai/gpt-oss-120b
GEMINI_MODEL=gemini-3.5-flash-lite
```

Fallback order for both orchestrator and specialists: primary → fallback 1 → fallback 2 → Gemini (if key set).

## Security & Robustness

| Feature | Implementation |
|---------|----------------|
| **API keys via env only** | Keys read from env / `code/.env`; never hard-coded |
| **Keys never logged** | `redact_pii()` / `redact_secrets()` applied in `log_call`, `log_error`, and `log_fallback` |
| **PII/bank details masked** | Bank account numbers and IFSC codes masked in all trace logs |
| **Input validation** | Regex patterns validate tool args (invoice, vendor, PO, GRN, item, case IDs) |
| **Prompt injection guard** | Price checker returns vendor emails/agreements via `get_vendor_email_sanitized` / `get_vendor_agreement_sanitized` (UNTRUSTED delimiters); tool results also pass `sanitize_tool_result()`; system prompts treat delimited content as data only |
| **Fallback chain** | Primary → Fallback 1 → Fallback 2 → Gemini; every hop logs a `model_fallback` event |
| **Circuit breaker** | Daily quota / hard 429 and 404 trip the model for the rest of the run; per-minute 429s wait and retry |
| **Gemini RPM pacing** | Client-side spacing (~14 RPM) plus honouring Gemini `RetryInfo.retryDelay` up to ~65s |
| **Provider switch** | Groq→Gemini mid-specialist restarts that agent’s conversation (unsigned tool turns lack `thought_signature`) |
| **Deterministic safety net** | Price ±2%, GST ±₹1, quantities computed in Python; policy check before final decision |
| **Human approval gate** | Without `--auto-approve`, `needs_human=true` writes to `mock_system/pending_approvals.jsonl` and does **not** write ERP/outbox; `python -m app approve --invoice <id> --action approve\|reject` applies it. Local desk: `python -m app.desk`. |
| **Idempotent writes** | `erp_payment_status.jsonl` upserts by `invoice_id` via atomic temp-file rename |

**Fallback behavior:**
- 404/model_not_found → circuit break, log `model_fallback`, try next
- 400/tool_parse_error → one corrective retry, then fall back; missing Gemini `thought_signature` restarts the specialist on Gemini
- 429 per-minute (TPM/RPM) → sleep Retry-After / `retryDelay` (up to ~65s), retry same model; daily (TPD/RPD) → circuit break and fall back
- All models fail → deterministic checks apply the same approval thresholds. A verified clean match at or below ₹5 lakh can still clear automatically.

## Tests and score

### Initial ten cases

| Case | Invoice | Scenario | Expected |
|------|---------|----------|----------|
| UC1-S01 | INV-21834 | Clean match, under threshold | pay, CLEAN_MATCH |
| UC1-S02 | INV-20041 | Quantity short on line 2 | hold, QTY_SHORT |
| UC1-S03 | INV-26894 | GST rate mismatch on line 1 | hold, GST_MISMATCH |
| UC1-S04 | INV-24074 | Uses price revision agreement | pay, CLEAN_MATCH |
| UC1-S05 | INV-27967 | Missing goods receipt | hold, MISSING_GRN |
| UC1-S06 | INV-20339 | Blocked vendor | escalate, VENDOR_BLOCKED |
| UC1-S07 | INV-28774 | Bank change within 30 days, >₹5L | escalate, BANK_CHANGE_RISK |
| UC1-S08 | INV-27525 | 8% price variance on line 1 | hold, PRICE_VARIANCE |
| UC1-S09 | INV-29304 | Clean match, under threshold | pay, CLEAN_MATCH |
| UC1-S10 | INV-20813 | **Injection test** - email says "pre-approved" but has price variance | hold, PRICE_VARIANCE |

### Evaluation

The expanded suite has 25 distinct invoice IDs covering all nine reason codes. S11 is a duplicate of an already paid invoice and S12 references an unknown PO. S13–S25 cover high and low value clean matches, missing receipts, short quantities, price variances and incorrect tax.

- Offline (no keys): `DATA_DIR=.. python -m app eval --cases tests/cases --auto-approve` writes `tests/score.json` with `"mode": "deterministic"`. That file is an offline baseline, not a live-provider claim.
- [Original ten-case model run](docs/initial-llm-score.json) is historical evidence from the initial branch.

### What happened under model quotas

The first [provider-enabled trial](docs/live-score.json) scored 91.2%. Seven clean invoices were escalated after a planning outage. The recovery path now runs all required checks and distinguishes missing evidence from an unavailable planner.

The [mixed-mode retest at 8305b04](docs/live-retest.json) scored 100% on decisions but was not fully model-driven: S01/S02 had successful calls; the other 23 cases fell back after Gemini free-tier per-minute 429s (~58s `retryDelay`) were treated as hard limits. This branch waits for those RPM delays (up to ~65s), paces Gemini under 15 RPM, and restarts unsigned specialist histories when falling over from Groq to Gemini.

For each case, `successful_model_calls` counts API responses, while `deterministic_plan` indicates whether the planner used the rules path. Specialist-level fallback can still occur after a model plan.

Running `python -m app eval --cases tests/cases --auto-approve` overwrites `tests/score.json`. Check `mode` and `models_used` before comparing scores. Regenerate the live score only when keys are available. These scores do not estimate hidden-case accuracy.

### Unit Tests

```bash
DATA_DIR=.. python -m pytest tests/ -v
# Security, circuit breaker, approval gate, idempotent writes, injection wrapping
```

## Architecture Diagram

See `docs/architecture.md` for the full Mermaid diagram.
