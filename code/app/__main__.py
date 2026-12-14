"""Entry point for your system. Run these from the code/ folder:

    python -m app run --case ../samples/UC1-S01.json --out out/UC1-S01.json
    python -m app run --case <case.json> --out <result.json> --auto-approve
    python -m app approve --invoice <invoice_id> --action approve|reject
    python -m app eval --cases tests/cases --auto-approve

Keep the command names and options. Everything behind them is yours to build,
in this package or in modules it imports.

eval writes tests/score.json when it runs tests/cases, in this format:
    {"cases": 20, "score": 85.0, "per_case": [{"case_id": "...", "score": 1.0}]}
score is 0 to 100; each per_case score is 0 to 1.
"""
import argparse
import json
import os
import sys
import time
import uuid
from pathlib import Path

CODE_DIR = Path(__file__).resolve().parent.parent
REPO_DIR = CODE_DIR.parent


def load_env_file(path: Path) -> None:
    """Load KEY=value lines from code/.env. Variables already set take priority."""
    if not path.is_file():
        return
    for line in path.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if line and not line.startswith("#") and "=" in line:
            key, value = line.split("=", 1)
            os.environ.setdefault(key.strip(), value.strip())


load_env_file(CODE_DIR / ".env")

DATA_DIR = Path(os.environ.get("DATA_DIR", REPO_DIR))


def run_case(case: dict, auto_approve: bool) -> dict:
    """Run one case end to end and return its result (format: ../schema/result.schema.json)."""
    from app.agents.orchestrator import OrchestratorAgent
    from app.logger import create_logger
    from app.tools.mock_system import apply_decision, write_pending_approval
    from app.config import GROQ_API_KEY
    from app.security import validate_case_file, ValidationError
    from app.guardrails import apply_safe_default
    from app.models import InvoiceResult
    
    try:
        validate_case_file(case)
    except ValidationError as e:
        return {
            "case_id": case.get("case_id", "UNKNOWN"),
            "decision": "escalate",
            "reason_code": "UNKNOWN_PO",
            "amount": None,
            "citations": [],
            "needs_human": True,
            "trace_id": f"error-{uuid.uuid4().hex[:8]}",
            "other_reasons": [f"validation_error: {str(e)}"],
            "lines": [],
        }
    
    case_id = case["case_id"]
    invoice_id = case["input"]["invoice_id"]
    
    trace_id = f"trace-{case_id}-{uuid.uuid4().hex[:8]}"
    logger = create_logger(trace_id)
    
    use_llm = bool(GROQ_API_KEY)
    orchestrator = OrchestratorAgent(use_llm=use_llm)
    
    try:
        result = orchestrator.process_invoice(invoice_id, case_id, trace_id)
    except Exception as e:
        logger.log_error("main", f"Unexpected error: {str(e)}")
        result = apply_safe_default(
            InvoiceResult(
                case_id=case_id,
                decision="escalate",
                reason_code="UNKNOWN_PO",
                amount=None,
                citations=[invoice_id],
                needs_human=True,
                trace_id=trace_id,
                other_reasons=[f"unexpected_error: {str(e)}"],
                lines=[],
            ),
            had_errors=True,
        )
    
    result_dict = result.model_dump()
    
    if result.needs_human and not auto_approve:
        write_pending_approval(
            invoice_id=invoice_id,
            decision=result.decision,
            reason_code=result.reason_code,
            amount=result.amount,
            result=result_dict,
        )
    else:
        apply_decision(
            invoice_id=invoice_id,
            decision=result.decision,
            reason_code=result.reason_code,
            amount=result.amount,
            lines=result_dict.get("lines", []),
        )
    
    return result_dict


def approve_invoice(invoice_id: str, action: str) -> bool:
    """Apply a pending approval decision for an invoice."""
    from app.tools.mock_system import approve_pending, get_pending_approval
    
    pending = get_pending_approval(invoice_id)
    if not pending:
        print(f"No pending approval found for invoice {invoice_id}", file=sys.stderr)
        return False
    
    if approve_pending(invoice_id, action):
        print(f"Invoice {invoice_id}: {action}d successfully")
        return True
    else:
        print(f"Failed to {action} invoice {invoice_id}", file=sys.stderr)
        return False


def score_case(result: dict, expected: dict) -> float:
    """Score one result against its expected answer, from 0 to 1."""
    score = 0.0
    max_score = 0.0
    
    max_score += 1.0
    if result.get("decision") == expected.get("decision"):
        score += 1.0
    
    max_score += 1.0
    expected_reasons = expected.get("reason_code", [])
    if isinstance(expected_reasons, str):
        expected_reasons = [expected_reasons]
    if result.get("reason_code") in expected_reasons:
        score += 1.0
    
    max_score += 1.0
    expected_amount = expected.get("amount", {})
    if isinstance(expected_amount, dict):
        exp_value = expected_amount.get("value")
        tolerance = expected_amount.get("tolerance", 1.0)
    else:
        exp_value = expected_amount
        tolerance = 1.0
    
    result_amount = result.get("amount")
    if exp_value is not None and result_amount is not None:
        if abs(result_amount - exp_value) <= tolerance:
            score += 1.0
    elif exp_value is None and result_amount is None:
        score += 1.0
    
    max_score += 1.0
    if result.get("needs_human") == expected.get("needs_human"):
        score += 1.0
    
    must_cite = expected.get("must_cite", [])
    if must_cite:
        max_score += 1.0
        result_citations = result.get("citations", [])
        all_found = all(cite in result_citations for cite in must_cite)
        if all_found:
            score += 1.0
    
    return score / max_score if max_score > 0 else 0.0


def cmd_run(args) -> None:
    case = json.loads(Path(args.case).read_text(encoding="utf-8"))
    result = run_case(case, args.auto_approve)
    out = Path(args.out)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(result, indent=2, ensure_ascii=False), encoding="utf-8")


def cmd_eval(args) -> None:
    from app.config import (
        INTER_CASE_DELAY_SECONDS, GROQ_API_KEY,
        ORCHESTRATOR_MODEL, SPECIALIST_MODEL, FALLBACK_MODEL_1, FALLBACK_MODEL_2, GEMINI_MODEL
    )
    from app.agents.orchestrator import OrchestratorAgent
    from app.logger import create_logger
    from app.tools.mock_system import apply_decision, write_pending_approval
    from app.llm_client import reset_circuit_breaker, set_current_case_id, get_model_success_counts
    
    cases_dir = Path(args.cases).resolve()
    expected_dir = cases_dir / "expected"
    if not expected_dir.is_dir():
        expected_dir = cases_dir.parent / "expected"
    per_case = []
    case_files = sorted(cases_dir.glob("*.json"))
    
    use_llm = bool(GROQ_API_KEY)
    mode = "llm" if use_llm else "deterministic"
    
    reset_circuit_breaker()
    
    print(f"Mode: {mode}")
    if use_llm:
        print(f"Models: {ORCHESTRATOR_MODEL}, {SPECIALIST_MODEL}, {FALLBACK_MODEL_1}")
    print()
    
    for i, case_file in enumerate(case_files):
        if i > 0 and INTER_CASE_DELAY_SECONDS > 0:
            time.sleep(INTER_CASE_DELAY_SECONDS)
        
        case = json.loads(case_file.read_text(encoding="utf-8"))
        expected_file = expected_dir / case_file.name
        if not expected_file.exists():
            print(f"{case['case_id']}: No expected file found", file=sys.stderr)
            per_case.append({
                "case_id": case["case_id"],
                "score": 0.0,
                "specialists_run": [],
                "specialists_skipped": [],
            })
            continue
        expected = json.loads(expected_file.read_text(encoding="utf-8"))
        
        case_id = case["case_id"]
        invoice_id = case["input"]["invoice_id"]
        trace_id = f"trace-{case_id}-{uuid.uuid4().hex[:8]}"
        logger = create_logger(trace_id)
        
        set_current_case_id(case_id)
        
        orchestrator = OrchestratorAgent(use_llm=use_llm)
        calls_before = sum(get_model_success_counts().values())

        try:
            result = orchestrator.process_invoice(invoice_id, case_id, trace_id)
            exec_summary = orchestrator.get_execution_summary()
            
            result_dict = result.model_dump()
            
            if result.needs_human and not args.auto_approve:
                write_pending_approval(
                    invoice_id=invoice_id,
                    decision=result.decision,
                    reason_code=result.reason_code,
                    amount=result.amount,
                    result=result_dict,
                )
            else:
                apply_decision(
                    invoice_id=invoice_id,
                    decision=result.decision,
                    reason_code=result.reason_code,
                    amount=result.amount,
                    lines=result_dict.get("lines", []),
                )
            
            out = CODE_DIR / "out" / case_file.name
            out.parent.mkdir(parents=True, exist_ok=True)
            out.write_text(json.dumps(result_dict, indent=2, ensure_ascii=False), encoding="utf-8")
            case_score = score_case(result_dict, expected)
            
        except Exception as e:
            print(f"{case_id}: {type(e).__name__}: {e}", file=sys.stderr)
            case_score = 0.0
            exec_summary = {"specialists_run": [], "specialists_skipped": [], "deterministic_fallback": True}
        
        per_case.append({
            "case_id": case_id,
            "score": case_score,
            "successful_model_calls": sum(get_model_success_counts().values()) - calls_before,
            "deterministic_plan": exec_summary["deterministic_fallback"],
            "specialists_run": exec_summary["specialists_run"],
            "specialists_skipped": exec_summary["specialists_skipped"],
        })
        
        run_str = ",".join(exec_summary["specialists_run"]) or "none"
        skip_str = ",".join(exec_summary["specialists_skipped"]) or "none"
        fb = " (fallback)" if exec_summary["deterministic_fallback"] else ""
        print(f"{case_id}  {case_score:.2f}  run=[{run_str}] skip=[{skip_str}]{fb}")
    
    total = round(100 * sum(c["score"] for c in per_case) / len(per_case), 1) if per_case else 0.0
    print(f"\nScore: {total}% over {len(per_case)} cases")
    
    model_counts = get_model_success_counts()
    
    if cases_dir.is_relative_to(CODE_DIR / "tests"):
        report = {
            "cases": len(per_case),
            "score": total,
            "mode": mode,
            "models": {
                "orchestrator": ORCHESTRATOR_MODEL,
                "specialist": SPECIALIST_MODEL,
                "fallback_1": FALLBACK_MODEL_1,
                "fallback_2": FALLBACK_MODEL_2,
                "gemini": GEMINI_MODEL,
            },
            "models_used": model_counts,
            "per_case": per_case,
        }
        (CODE_DIR / "tests" / "score.json").write_text(json.dumps(report, indent=2), encoding="utf-8")


def cmd_approve(args) -> None:
    success = approve_invoice(args.invoice, args.action)
    sys.exit(0 if success else 1)


def main() -> None:
    parser = argparse.ArgumentParser(prog="python -m app", description="UC1: Invoice exception desk")
    sub = parser.add_subparsers(dest="command", required=True)

    p = sub.add_parser("run", help="run one case end to end and write the result")
    p.add_argument("--case", required=True, help="case JSON file")
    p.add_argument("--out", required=True, help="where to write the result JSON")
    p.add_argument("--auto-approve", action="store_true", help="approve at the approval step without waiting")
    p.set_defaults(func=cmd_run)

    p = sub.add_parser("eval", help="run every case in a folder and print the score")
    p.add_argument("--cases", required=True, help="folder of case JSON files")
    p.add_argument("--auto-approve", action="store_true", help="approve at the approval step without waiting")
    p.set_defaults(func=cmd_eval)

    p = sub.add_parser("approve", help="apply a pending approval decision")
    p.add_argument("--invoice", required=True, help="invoice ID to approve/reject")
    p.add_argument("--action", required=True, choices=["approve", "reject"])
    p.set_defaults(func=cmd_approve)

    args = parser.parse_args()
    args.func(args)


if __name__ == "__main__":
    main()
