# AI assistance and verification

AI coding tools were used throughout this assignment.

**Grok Build cloud agents** (Cursor) generated and iterated on the Python agent system under candidate direction: orchestrator and specialists, tools, guardrails, fallback/circuit-breaker logic, unit tests, evaluation harness, architecture notes and README. Follow-up cloud agent runs investigated live-eval failures (Gemini per-minute 429s, Groq→Gemini `thought_signature` breaks, desk UI labels) and applied fixes inside `code/` only.

**OpenAI Codex** was asked for an independent review and to implement improvements, including the local approval desk UI, static demo export, evidence/plan validation hardening, expanded fixtures and deployment of the public demo site.

**OpenAI image generation** produced the illustrated HLD and LLD slides from the routing logic and the UC1-S02 evidence.

The candidate directed the work, reviewed the code, and is responsible for every part of the submission.

## What changed after review

Codex reproduced an unsafe payment recommendation on INV-20041 by mocking a plan without a goods receipt check. It added required-plan validation, evidence checks and bounded retries, fixed an escalation override, expanded evaluation fixtures and built the approval interface. The new fixtures use source records from the pack. Cases 01–05 reuse supplied invoices. Cases 11–25 include an already-paid duplicate, a missing PO and additional quantity, tax, price, receipt and threshold examples.

Automated checks include offline pytest and a deterministic (no API key) evaluation. Browser exercises cover the local desk and the static demo. Live model scores depend on provider quotas; a run may mix model calls with deterministic specialist fallback. Do not treat `tests/score.json` from an offline pass as a live-provider result — regenerate it with keys set for the submission live eval.

## Recording scope

Development used Grok Build cloud agents and a Codex GitHub checkout. The private AZ4C hook configuration was restored locally from the personalized starter archive during review, after some work had already been completed. The setup checker reported ALL SET but no prior recorded activity in that checkout. Neither that setup result nor the Git history establishes that the supplied editor hooks captured every Grok or Codex session. No activity events were reconstructed. The starter hook files remain unchanged.
