# AI assistance and verification

Grok Bot and its cloud coding agent generated the initial Python implementation, tests, architecture and documentation under candidate direction. The candidate requested an independent review from OpenAI Codex and asked it to implement the improvements, including a frontend and deployment. Grok Bot was also asked to evaluate the revised branch with the configured model providers and prepare a narrated walkthrough.

## What changed after review

Codex reproduced an unsafe payment recommendation on INV-20041 by mocking a plan without a goods receipt check. It added required-plan validation, evidence checks and bounded retries, fixed an escalation override, expanded evaluation fixtures and built the approval interface. The new fixtures use source records from the pack. Cases 01–05 reuse supplied invoices. Cases 11–25 include an already-paid duplicate, a missing PO and additional quantity, tax, price, receipt and threshold examples.

Automated checks include offline pytest, deterministic evaluation, and browser exercises of local and simulated decisions. Scores reflect the stated execution mode. A live model run may include fallback.

## Recording scope

The original development took place in a cloud agent environment. Codex worked from a GitHub checkout. The private configuration was restored locally from the personalized starter archive during review, after some work had already been completed. The setup checker reported ALL SET but no prior recorded activity in this checkout. Neither this setup result nor the Git history establishes that the supplied editor hooks captured Grok or Codex sessions. No activity events were reconstructed. The starter hook files remain unchanged.

OpenAI image generation produced the illustrated HLD and LLD slides from the routing logic and the UC1-S02 evidence.
