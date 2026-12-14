"""Deterministic guardrails for AP policy enforcement.

These rules are enforced in Python regardless of what the LLM says.
"""

from typing import List, Optional, Tuple
from app.models import InvoiceResult, SpecialistResult
from app.config import AP_THRESHOLD_AMOUNT


REASON_CODE_PRIORITY = [
    "DUPLICATE",
    "VENDOR_BLOCKED",
    "BANK_CHANGE_RISK",
    "UNKNOWN_PO",
    "MISSING_GRN",
    "QTY_SHORT",
    "PRICE_VARIANCE",
    "GST_MISMATCH",
]

ESCALATE_REASONS = {"DUPLICATE", "VENDOR_BLOCKED", "BANK_CHANGE_RISK", "UNKNOWN_PO"}
HOLD_REASONS = {"QTY_SHORT", "PRICE_VARIANCE", "GST_MISMATCH", "MISSING_GRN"}


def compute_decision_from_reasons(reason_codes: List[str]) -> Tuple[str, str, List[str]]:
    """
    Deterministically compute decision from reason codes.
    
    Returns (decision, main_reason, other_reasons)
    
    Rules from AP policy section 7:
    - CLEAN_MATCH -> pay
    - QTY_SHORT, PRICE_VARIANCE, GST_MISMATCH, MISSING_GRN -> hold
    - DUPLICATE, VENDOR_BLOCKED, BANK_CHANGE_RISK, UNKNOWN_PO -> escalate
    """
    main_reason = None
    for reason in REASON_CODE_PRIORITY:
        if reason in reason_codes:
            main_reason = reason
            break
    
    if main_reason is None:
        return "pay", "CLEAN_MATCH", []
    
    if main_reason in ESCALATE_REASONS:
        decision = "escalate"
    elif main_reason in HOLD_REASONS:
        decision = "hold"
    else:
        decision = "hold"
    
    other_reasons = [r for r in reason_codes if r != main_reason]
    other_reasons = list(dict.fromkeys(other_reasons))
    
    return decision, main_reason, other_reasons


def enforce_approval_rules(
    decision: str,
    amount: Optional[float],
    reason_code: str,
) -> bool:
    """
    Enforce AP policy approval rules deterministically.
    
    From AP policy section 8:
    - AP manager approves every hold and every escalation
    - AP manager approves any payment where invoice total > ₹5,00,000
    
    Returns True if human approval is required.
    """
    if decision in ("hold", "escalate"):
        return True
    
    if amount is not None and amount > AP_THRESHOLD_AMOUNT:
        return True
    
    return False


def validate_price_tolerance(
    invoice_price: float,
    expected_price: float,
    tolerance_pct: float = 2.0
) -> Tuple[bool, float]:
    """
    Validate price is within tolerance (Python computation).
    
    From AP policy section 3.3:
    - Price must be within +/- 2% of expected
    
    Returns (is_valid, variance_pct)
    """
    if expected_price <= 0:
        return invoice_price <= 0, 100.0
    
    variance_pct = abs(invoice_price - expected_price) / expected_price * 100
    is_valid = variance_pct <= tolerance_pct
    
    return is_valid, variance_pct


def validate_gst_total(
    invoice_gst_total: float,
    calculated_gst_total: float,
    tolerance: float = 1.0
) -> Tuple[bool, float]:
    """
    Validate GST total is within tolerance (Python computation).
    
    From AP policy section 3.5:
    - GST total must equal sum of line GST amounts within ₹1
    
    Returns (is_valid, difference)
    """
    diff = abs(invoice_gst_total - calculated_gst_total)
    is_valid = diff <= tolerance
    
    return is_valid, diff


def validate_quantity(
    invoiced_qty: int,
    received_qty: int,
) -> Tuple[bool, int]:
    """
    Validate quantity does not exceed received amount (Python computation).
    
    From AP policy section 3.2:
    - No tolerance on quantity
    - Invoiced quantity must not exceed received quantity
    
    Returns (is_valid, short_qty)
    """
    short_qty = invoiced_qty - received_qty
    is_valid = short_qty <= 0
    
    return is_valid, max(0, short_qty)


def apply_safe_default(
    result: InvoiceResult,
    had_errors: bool = False,
    specialists_disagreed: bool = False,
    validation_failed: bool = False,
    missing_data: bool = False,
) -> InvoiceResult:
    """
    Apply safe default: never auto-pay on failures.
    
    If any error condition is true:
    - Decision becomes 'escalate' or stays at 'hold'/'escalate'
    - needs_human is True
    - Reason is documented
    """
    if not (had_errors or specialists_disagreed or validation_failed or missing_data):
        return result
    
    safety_reasons = []
    if had_errors:
        safety_reasons.append("agent_errors_occurred")
    if specialists_disagreed:
        safety_reasons.append("specialist_disagreement")
    if validation_failed:
        safety_reasons.append("output_validation_failed")
    if missing_data:
        safety_reasons.append("missing_required_data")
    
    if result.decision == "pay":
        result.decision = "escalate"
        result.reason_code = "UNKNOWN_PO" if missing_data else result.reason_code
    
    result.needs_human = True
    
    if "safety_override" not in result.other_reasons:
        result.other_reasons.extend(safety_reasons)
    
    return result


def final_policy_check(result: InvoiceResult) -> InvoiceResult:
    """
    Final deterministic policy check regardless of LLM output.
    
    Enforces:
    1. Decision matches reason code (escalate/hold/pay)
    2. Approval rules are correctly applied
    3. Amount threshold rules are enforced
    """
    correct_decision, _, _ = compute_decision_from_reasons([result.reason_code])
    if result.decision != correct_decision:
        result.decision = correct_decision
    
    result.needs_human = enforce_approval_rules(
        result.decision,
        result.amount,
        result.reason_code,
    )
    
    return result
