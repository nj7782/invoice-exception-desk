# Invoice Exception Desk - AI Agent System

An AI-powered multi-agent system for automated invoice validation at Kestrel Auto Components. The system checks supplier invoices against purchase orders, goods receipts, and company AP policy, then decides whether to pay, hold, or escalate each invoice.

[Open the interactive demo](https://nj7782.github.io/invoice-exception-desk/) · [Architecture](docs/architecture.md) · [AI usage](AI_USAGE.md)

The public site replays 25 synthetic cases from a deterministic export. Actions are saved in the current browser only. Start with INV-20041 and compare line 2 against GRN-5825. Approving a hold confirms the hold, never a payment.

## Set up and run

### Prerequisites
- Python 3.12
- Groq API key (required for LLM mode)
- Gemini API key (optional, for fallback)

### Installation

```bash
# Clone the repository
git clone https://github.com/nj7782/invoice-exception-desk.git
cd invoice-exception-desk/code

# Create virtual environment
python3 -m venv venv
source venv/bin/activate  # On Windows: venv\Scripts\activate

# Install dependencies
pip install -r requirements.txt

# Configure API keys
cp .env.example .env
# Edit .env and add your GROQ_API_KEY (and optionally GEMINI_API_KEY)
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

From `code/`, run the following after installation. Leave the model keys empty for offline execution. The live path uses Groq first, with optional Gemini fallback.

```bash
DATA_DIR=.. python -m app run --case ../samples/UC1-S02.json --out out/UC1-S02.json
DATA_DIR=.. python -m app.desk
```

Open [the loopback desk](http://127.0.0.1:8787). Review the highlighted line, agent checks and policy, then choose **Approve hold**. This writes the mock ERP record and a draft in the outbox. Reject closes a request without applying the recommendation. This single-user server is for local use. Avoid concurrent CLI writes during approvals. The local view contains approval records only. Use **Refresh** after running more cases.

To rebuild the public snapshot, use `DATA_DIR=.. python -m app.desk --export` with the starter data only. Publish only the four static files in `web/`. The exporter uses no model key and writes no ERP records.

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

### Architecture Overview

```
┌─────────────────────────────────────────────────────────────────┐
│                        ORCHESTRATOR AGENT                        │
│  - Uses LLM to plan which specialists to run                     │
│  - Calls tools to gather invoice data                            │
│  - Aggregates results with deterministic guardrails              │
└───────────────────────────┬─────────────────────────────────────┘
                            │
        ┌───────────────────┼───────────────────┐
        │                   │                   │
        ▼                   ▼                   ▼
┌───────────────┐  ┌───────────────┐  ┌───────────────┐  ┌───────────────┐
│ FRAUD         │  │ GRN QUANTITY  │  │ PO PRICE      │  │ GST           │
│ DETECTOR      │  │ CHECKER       │  │ MATCHER       │  │ VALIDATOR     │
│               │  │               │  │               │  │               │
│ LLM + Tools   │  │ LLM + Tools   │  │ LLM + Tools   │  │ LLM + Tools   │
│ - Duplicates  │  │ - GRN exists  │  │ - Price ±2%   │  │ - GST rates   │
│ - Blocked     │  │ - Qty match   │  │ - Agreements  │  │ - GST totals  │
│ - Bank risk   │  │               │  │               │  │               │
└───────┬───────┘  └───────┬───────┘  └───────┬───────┘  └───────┬───────┘
        │                   │                   │                   │
        └───────────────────┼───────────────────┘
                            ▼
                    ┌───────────────┐
                    │  DETERMINISTIC │
                    │   GUARDRAILS   │
                    │               │
                    │ - Policy rules │
                    │ - Safe defaults│
                    │ - Approval chk │
                    └───────────────┘
                            │
                            ▼
                    ┌───────────────┐
                    │  MOCK SYSTEM   │
                    │               │
                    │ - ERP status   │
                    │ - Vendor email │
                    └───────────────┘
```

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
| Specialists | `qwen/qwen3.8-27b` | Better tool calling, lower rate limits |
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
| **Circuit breaker** | After 429/400/404 on a model, skip it for the rest of the run; short Retry-After (<5s) honored once |
| **Deterministic safety net** | Price ±2%, GST ±₹1, quantities computed in Python; policy check before final decision |
| **Human approval gate** | Without `--auto-approve`, `needs_human=true` writes to `mock_system/pending_approvals.jsonl` and does **not** write ERP/outbox; `python -m app approve --invoice <id> --action approve\|reject` applies it |
| **Idempotent writes** | `erp_payment_status.jsonl` upserts by `invoice_id` via atomic temp-file rename |

**Fallback behavior:**
- 404/model_not_found → circuit break, log `model_fallback`, try next
- 400/tool_parse_error → circuit break, log `model_fallback`, try next
- 429/rate_limit → honor Retry-After if <5s, else circuit break and fall back
- All models fail → deterministic-only mode (never auto-pay)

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

- [25-case offline evaluation](tests/score.json) scored 100% in deterministic mode.
- [Original ten-case model run](docs/initial-llm-score.json) is historical evidence from the initial branch.

Running `python -m app eval --cases tests/cases --auto-approve` overwrites the current score. Check the mode and model counters before comparing scores. The five supplied sample invoices are included. These scores do not estimate hidden-case accuracy.

### Unit Tests

```bash
DATA_DIR=.. python -m pytest tests/ -v
# Security, circuit breaker, approval gate, idempotent writes, injection wrapping
```

## Architecture Diagram

See `docs/architecture.md` for the full Mermaid diagram.
