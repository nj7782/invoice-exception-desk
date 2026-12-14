# How I used AI coding tools

## AI Tools Used

This implementation was generated with an **AI coding agent (Grok Build cloud agent)** directed by the candidate. The entire codebase was developed through iterative prompting and refinement of the AI assistant.

### Tools Used

1. **Grok Build Cloud Agent** (Primary)
   - Used for: Architecture design, code generation, debugging, documentation
   - Model: Claude-based AI assistant
   - All code was generated through conversational prompts

### What the AI Generated

- Complete multi-agent architecture with orchestrator and 4 specialists
- Database tools with read-only SQLite access
- Document parsing for vendor agreements and emails
- Security layer (input validation, path traversal prevention, secret redaction)
- Reliability features (fallback chain, guardrails, safe defaults)
- Test suite (10 functional test cases + 46 unit tests)
- Documentation (README, architecture diagrams)

### What I Reviewed and Verified

- Correctness of AP policy implementation against `docs/ap_policy.md`
- Database schema understanding and query correctness
- Security hardening (read-only DB, parameterized queries, injection defense)
- Test case correctness by manually verifying against data
- Fallback and error handling logic

### Prompts Used

The development followed this sequence:
1. "Read the requirements and understand the data structure"
2. "Build a multi-agent system with orchestrator and specialists"
3. "Add security features: read-only DB, input validation, injection defense"
4. "Add reliability: fallback chain, guardrails, safe defaults"
5. "Create test cases including one for prompt injection"
6. "Document everything in README"

### Understanding Verification

I can explain:
- Why each specialist agent exists and what it checks
- How the decision flow works (reason code priority, decision mapping)
- Why deterministic guardrails are needed even with LLM planning
- How the injection defense works (delimiters + data-only treatment)
- The fallback chain logic and retry budget
