# Architecture Diagram

## System Overview

```mermaid
flowchart TD
    subgraph Input
        CASE[Case JSON<br/>invoice_id]
    end

    subgraph Orchestrator["Orchestrator Agent"]
        PLAN[Plan Specialists<br/>LLM or Deterministic]
        GATHER[Gather Invoice Data]
        AGG[Aggregate Results]
        GUARD[Apply Guardrails]
    end

    subgraph Specialists["Specialist Agents"]
        FRAUD[Fraud Detector<br/>duplicates, blocked, bank]
        GRN[GRN Quantity Checker<br/>qty received vs invoiced]
        PRICE[PO Price Matcher<br/>price ±2%, agreements]
        GST[GST Validator<br/>rates, totals]
    end

    subgraph Tools["Data Tools"]
        DB[(SQLite<br/>read-only)]
        DOCS[Documents<br/>path-safe]
    end

    subgraph Security["Security Layer"]
        VAL[Input Validation<br/>ID patterns]
        SAFE[Safe Defaults<br/>never auto-pay on error]
        REDACT[Secret Redaction<br/>in logs]
        INJECT[Injection Defense<br/>untrusted delimiters]
    end

    subgraph Output
        RESULT[Result JSON<br/>decision, reason, citations]
        ERP[Mock ERP<br/>payment status]
        EMAIL[Vendor Email<br/>hold notification]
    end

    CASE --> VAL
    VAL --> GATHER
    GATHER --> DB
    GATHER --> PLAN
    
    PLAN --> FRAUD
    PLAN --> GRN
    PLAN --> PRICE
    PLAN --> GST
    
    FRAUD --> DB
    GRN --> DB
    PRICE --> DB
    PRICE --> DOCS
    GST --> DB
    
    DOCS --> INJECT
    
    FRAUD --> AGG
    GRN --> AGG
    PRICE --> AGG
    GST --> AGG
    
    AGG --> GUARD
    GUARD --> SAFE
    
    SAFE --> RESULT
    RESULT --> ERP
    RESULT --> EMAIL
```

## Model Fallback Chain

```mermaid
flowchart LR
    subgraph Groq["Groq API"]
        P[Primary<br/>orchestrator / specialist]
        F1[Fallback 1<br/>gpt-oss-20b]
        F2[Fallback 2<br/>gpt-oss-120b]
    end

    subgraph Google["Google API"]
        G[gemini-3.5-flash-lite<br/>optional]
    end

    subgraph Fallback["Fallback Logic"]
        RPM[Wait retryDelay<br/>up to ~65s for RPM]
        DET[Deterministic<br/>checks]
    end

    P -->|RPM 429| RPM
    RPM -->|ok| P
    P -->|daily 429 / 404 / fail| F1
    F1 -->|fail| F2
    F2 -->|fail| G
    G -->|RPM 429| RPM
    G -->|no key / daily / fail| DET
```

Defaults: orchestrator `openai/gpt-oss-120b`, specialists `qwen/qwen3.8-27b`, then `openai/gpt-oss-20b` → `openai/gpt-oss-120b` → Gemini when `GEMINI_API_KEY` is set. Gemini calls are paced under free-tier ~15 RPM. Crossing from Groq tool turns into Gemini restarts that specialist so `thought_signature` is not required from Groq history.

## Decision Flow

```mermaid
flowchart TD
    START[Invoice] --> CHECK{All Checks<br/>Pass?}
    
    CHECK -->|Yes| CLEAN[CLEAN_MATCH]
    CHECK -->|No| ISSUES[Collect Issues]
    
    ISSUES --> PRIORITY{Highest Priority<br/>Reason?}
    
    PRIORITY -->|DUPLICATE| ESC1[escalate]
    PRIORITY -->|VENDOR_BLOCKED| ESC2[escalate]
    PRIORITY -->|BANK_CHANGE_RISK| ESC3[escalate]
    PRIORITY -->|UNKNOWN_PO| ESC4[escalate]
    PRIORITY -->|MISSING_GRN| HOLD1[hold]
    PRIORITY -->|QTY_SHORT| HOLD2[hold]
    PRIORITY -->|PRICE_VARIANCE| HOLD3[hold]
    PRIORITY -->|GST_MISMATCH| HOLD4[hold]
    
    CLEAN --> AMOUNT{Amount ><br/>₹5 lakh?}
    AMOUNT -->|Yes| APPROVE1[needs_human: true]
    AMOUNT -->|No| PAY[pay<br/>needs_human: false]
    
    APPROVE1 --> PAY
    
    ESC1 --> APPROVE2[needs_human: true]
    ESC2 --> APPROVE2
    ESC3 --> APPROVE2
    ESC4 --> APPROVE2
    HOLD1 --> APPROVE3[needs_human: true]
    HOLD2 --> APPROVE3
    HOLD3 --> APPROVE3
    HOLD4 --> APPROVE3
```

## Specialist Selection Matrix

| Invoice State | Fraud Detector | GRN Checker | Price Matcher | GST Validator |
|---------------|----------------|-------------|---------------|---------------|
| Normal invoice | ✓ | ✓ | ✓ | ✓ |
| PO not found | ✓ | ✗ | ✗ | ✓ |
| Blocked vendor (early) | ✓ → escalate | - | - | - |
| Bank change + >₹5L | ✓ → escalate | - | - | - |

## Security Layers

```mermaid
flowchart LR
    subgraph Input["Input Layer"]
        I1[Case File<br/>Validation]
        I2[ID Pattern<br/>Matching]
    end

    subgraph Data["Data Layer"]
        D1[Read-Only<br/>SQLite]
        D2[Parameterized<br/>Queries]
        D3[Path Traversal<br/>Prevention]
    end

    subgraph LLM["LLM Layer"]
        L1[Untrusted Data<br/>Delimiters]
        L2[Tool-Based<br/>Decisions]
        L3[Fallback<br/>Chain]
    end

    subgraph Output["Output Layer"]
        O1[Secret<br/>Redaction]
        O2[Deterministic<br/>Guardrails]
        O3[Safe<br/>Defaults]
    end

    Input --> Data --> LLM --> Output
```

## Walkthrough visuals

![High-level routing and evidence sources](hld.png)

![Line-level trace for INV-20041](lld.png)
