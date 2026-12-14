"""Orchestrator agent that plans and coordinates specialist agents."""

import json
from typing import Dict, Any, List, Optional
from app.agents.base import BaseAgent
from app.agents.po_price_matcher import POPriceMatcherAgent
from app.agents.grn_quantity_checker import GRNQuantityCheckerAgent
from app.agents.gst_validator import GSTValidatorAgent
from app.agents.fraud_detector import FraudDetectorAgent
from app.models import (
    OrchestratorPlan, SpecialistResult, InvoiceResult,
    Invoice, InvoiceLine, Vendor, PurchaseOrder
)
from app.tools.database import (
    get_invoice, get_invoice_lines, get_vendor, get_purchase_order, ToolError
)
from app.tools.context import get_invoice_context
from app.llm_client import call_llm, parse_tool_arguments, LLMError
from app.tools.definitions import ORCHESTRATOR_TOOLS
from app.config import ORCHESTRATOR_MODEL, AP_THRESHOLD_AMOUNT
from app.guardrails import (
    compute_decision_from_reasons, enforce_approval_rules,
    apply_safe_default, final_policy_check
)
from app.logger import get_logger


SPECIALIST_CLASSES = {
    "fraud_detector": FraudDetectorAgent,
    "grn_quantity_checker": GRNQuantityCheckerAgent,
    "po_price_matcher": POPriceMatcherAgent,
    "gst_validator": GSTValidatorAgent,
}

BLOCKING_REASON_CODES = {"VENDOR_BLOCKED", "DUPLICATE", "BANK_CHANGE_RISK"}


class OrchestratorAgent:
    """
    Orchestrator agent that:
    1. Analyzes the invoice to understand what checks are needed
    2. Plans which specialist agents to invoke
    3. Runs specialists with conditional execution (stops on blocking findings)
    4. Makes the final decision with deterministic guardrails
    """
    
    name = "orchestrator"
    description = "Plans and coordinates invoice checks"
    
    def __init__(self, use_llm: bool = True):
        self.use_llm = use_llm
        self.specialists = {
            name: cls() for name, cls in SPECIALIST_CLASSES.items()
        }
        self.had_errors = False
        self.deterministic_fallback = False
        self.specialists_run: List[str] = []
        self.specialists_skipped: List[str] = []
    
    def gather_invoice_data(self, invoice_id: str) -> Optional[Dict[str, Any]]:
        """Gather all invoice-related data with error handling."""
        try:
            invoice = get_invoice(invoice_id)
            if not invoice:
                return None
            
            invoice_lines = get_invoice_lines(invoice_id)
            vendor = get_vendor(invoice.vendor_id)
            po = get_purchase_order(invoice.po_id)
            
            return {
                "invoice": invoice,
                "invoice_lines": invoice_lines,
                "vendor": vendor,
                "po": po,
            }
        except ToolError as e:
            logger = get_logger()
            if logger:
                logger.log_error(self.name, str(e), {"invoice_id": invoice_id})
            self.had_errors = True
            return None
    
    def plan_specialists_llm(self, invoice_data: Dict[str, Any]) -> OrchestratorPlan:
        """Use LLM to plan which specialists to run."""
        invoice = invoice_data["invoice"]
        invoice_lines = invoice_data["invoice_lines"]
        vendor = invoice_data["vendor"]
        po = invoice_data["po"]
        
        system_prompt = """You are an accounts payable orchestrator. Select specialists to run.

Specialists:
1. fraud_detector - ALWAYS run first. Checks duplicates, blocked vendors, bank changes.
2. grn_quantity_checker - Checks goods receipt quantities. Only if PO exists.
3. po_price_matcher - Checks prices against PO/agreements. Only if PO exists.
4. gst_validator - Validates GST rates and totals. Always run.

IMPORTANT: If fraud_detector finds issues, other specialists will be skipped.
Call select_specialists with your choices."""

        invoice_summary = {
            "invoice_id": invoice.invoice_id,
            "vendor_id": invoice.vendor_id,
            "vendor_name": vendor.name if vendor else "Unknown",
            "vendor_status": vendor.status if vendor else "Unknown",
            "po_id": invoice.po_id,
            "po_exists": po is not None,
            "total": invoice.total,
            "num_lines": len(invoice_lines),
            "invoice_date": invoice.invoice_date,
        }
        
        user_prompt = f"""Invoice: {json.dumps(invoice_summary)}

Call select_specialists with run_fraud=true always, and others based on po_exists."""

        messages = [
            {"role": "system", "content": system_prompt},
            {"role": "user", "content": user_prompt},
        ]
        
        try:
            response = call_llm(
                model=ORCHESTRATOR_MODEL,
                messages=messages,
                agent_name=self.name,
                tools=ORCHESTRATOR_TOOLS,
                tool_choice="auto",
            )
            
            if response["tool_calls"]:
                for tc in response["tool_calls"]:
                    if tc["name"] == "select_specialists":
                        args = parse_tool_arguments(tc["arguments"])
                        specialists = []
                        if args.get("run_fraud", True):
                            specialists.append("fraud_detector")
                        if args.get("run_grn", False) and po:
                            specialists.append("grn_quantity_checker")
                        if args.get("run_price", False) and po:
                            specialists.append("po_price_matcher")
                        if args.get("run_gst", False):
                            specialists.append("gst_validator")
                        
                        return OrchestratorPlan(
                            invoice_id=invoice.invoice_id,
                            specialists_to_run=specialists,
                            reasoning=args.get("reasoning", ""),
                            invoice_summary=invoice_summary,
                        )
            
            self.deterministic_fallback = True
            return self.plan_specialists_deterministic(invoice_data)
            
        except LLMError as e:
            logger = get_logger()
            if logger:
                logger.log_error(self.name, f"LLM planning failed: {str(e)}")
            # Losing the planner is recoverable. The full rules path must still
            # establish every required check before a clean match is accepted.
            self.deterministic_fallback = True
            return self.plan_specialists_deterministic(invoice_data)
    
    def plan_specialists_deterministic(self, invoice_data: Dict[str, Any]) -> OrchestratorPlan:
        """Deterministically plan which specialists to run based on invoice characteristics."""
        invoice = invoice_data["invoice"]
        invoice_lines = invoice_data["invoice_lines"]
        vendor = invoice_data["vendor"]
        po = invoice_data["po"]
        
        specialists = []
        reasoning_parts = []
        
        specialists.append("fraud_detector")
        reasoning_parts.append("Always check fraud first")
        
        if po is not None:
            specialists.append("grn_quantity_checker")
            reasoning_parts.append("PO exists - check GRN")
            
            specialists.append("po_price_matcher")
            reasoning_parts.append("Check prices")
        else:
            reasoning_parts.append("PO not found - skip GRN/price checks")
        
        specialists.append("gst_validator")
        reasoning_parts.append("Validate GST")
        
        invoice_summary = {
            "invoice_id": invoice.invoice_id,
            "vendor_id": invoice.vendor_id,
            "vendor_name": vendor.name if vendor else "Unknown",
            "vendor_status": vendor.status if vendor else "Unknown",
            "po_id": invoice.po_id,
            "po_exists": po is not None,
            "total": invoice.total,
            "num_lines": len(invoice_lines),
        }
        
        return OrchestratorPlan(
            invoice_id=invoice.invoice_id,
            specialists_to_run=specialists,
            reasoning="; ".join(reasoning_parts),
            invoice_summary=invoice_summary,
        )
    
    def run_specialists(
        self,
        invoice_data: Dict[str, Any],
        specialists_to_run: List[str],
        use_llm: bool = True,
    ) -> List[SpecialistResult]:
        """
        Run selected specialists with conditional execution.
        
        Stops early if fraud_detector finds blocking issues.
        """
        results = []
        self.specialists_run = []
        self.specialists_skipped = []
        blocking_found = False
        
        for specialist_name in specialists_to_run:
            if blocking_found:
                self.specialists_skipped.append(specialist_name)
                continue
                
            if specialist_name in self.specialists:
                self.specialists_run.append(specialist_name)
                specialist = self.specialists[specialist_name]
                try:
                    result = specialist.run(invoice_data, use_llm=use_llm)
                    results.append(result)
                    
                    if specialist_name == "fraud_detector":
                        for code in result.reason_codes:
                            if code in BLOCKING_REASON_CODES:
                                blocking_found = True
                                break
                                
                except (ToolError, Exception) as e:
                    logger = get_logger()
                    if logger:
                        logger.log_error(
                            specialist_name,
                            f"Specialist failed: {str(e)}",
                            {"invoice_id": invoice_data["invoice"].invoice_id}
                        )
                    self.had_errors = True
                    det_result = specialist.run_deterministic(invoice_data)
                    det_result.details["fallback_mode"] = "deterministic"
                    det_result.details["fallback_reason"] = str(e)
                    results.append(det_result)
                    
                    if specialist_name == "fraud_detector":
                        for code in det_result.reason_codes:
                            if code in BLOCKING_REASON_CODES:
                                blocking_found = True
                                break
        
        return results
    
    def aggregate_results(
        self,
        invoice_data: Dict[str, Any],
        specialist_results: List[SpecialistResult],
        plan: OrchestratorPlan,
    ) -> InvoiceResult:
        """Aggregate specialist results with deterministic guardrails."""
        invoice = invoice_data["invoice"]
        po = invoice_data["po"]
        
        all_reason_codes = []
        all_citations = []
        all_issues = []
        all_line_results = []
        
        for result in specialist_results:
            all_reason_codes.extend(result.reason_codes)
            all_citations.extend(result.citations)
            all_issues.extend(result.issues_found)
            all_line_results.extend(result.line_results)
        
        if po is None:
            all_reason_codes.append("UNKNOWN_PO")
            all_issues.append(f"PO {invoice.po_id} not found in system")
            all_citations.append(invoice.po_id)
        
        all_citations = list(dict.fromkeys(all_citations))
        
        decision, main_reason, other_reasons = compute_decision_from_reasons(all_reason_codes)
        
        needs_human = enforce_approval_rules(decision, invoice.total, main_reason)
        
        lines_data = [
            {
                "line_id": lr.line_id,
                "issues": lr.issues,
                "details": lr.details,
            }
            for lr in all_line_results
            if lr.issues
        ]
        
        result = InvoiceResult(
            case_id="",
            decision=decision,
            reason_code=main_reason,
            amount=invoice.total,
            citations=all_citations,
            needs_human=needs_human,
            trace_id="",
            other_reasons=other_reasons,
            lines=lines_data,
        )
        
        result = final_policy_check(result)
        
        return result
    
    def process_invoice(self, invoice_id: str, case_id: str, trace_id: str) -> InvoiceResult:
        """Process a single invoice end to end with safety checks."""
        self.had_errors = False
        self.deterministic_fallback = False
        self.specialists_run = []
        self.specialists_skipped = []
        missing_data = False
        
        logger = get_logger()
        
        invoice_data = self.gather_invoice_data(invoice_id)
        
        if not invoice_data:
            missing_data = True
            return apply_safe_default(
                InvoiceResult(
                    case_id=case_id,
                    decision="escalate",
                    reason_code="UNKNOWN_PO",
                    amount=None,
                    citations=[invoice_id],
                    needs_human=True,
                    trace_id=trace_id,
                    other_reasons=["invoice_not_found"],
                    lines=[],
                ),
                missing_data=True,
            )
        
        if self.use_llm:
            try:
                plan = self.plan_specialists_llm(invoice_data)
            except Exception as e:
                if logger:
                    logger.log_error(self.name, f"Planning failed: {str(e)}")
                self.deterministic_fallback = True
                plan = self.plan_specialists_deterministic(invoice_data)
        else:
            self.deterministic_fallback = True
            plan = self.plan_specialists_deterministic(invoice_data)
        
        # A model may propose a subset, but cannot waive AP-POL §§3–6.
        # A blocking fraud result still stops downstream work in run_specialists.
        required = self.plan_specialists_deterministic(invoice_data)
        if plan.specialists_to_run != required.specialists_to_run:
            if logger:
                logger.log_error(self.name, "Incomplete or invalid specialist plan", {
                    "proposed": plan.specialists_to_run, "required": required.specialists_to_run
                })
            plan = required
        missing_data = not invoice_data["vendor"] or not invoice_data["invoice_lines"]

        use_llm_for_specialists = self.use_llm and not self.deterministic_fallback
        
        specialist_results = self.run_specialists(
            invoice_data,
            plan.specialists_to_run,
            use_llm=use_llm_for_specialists,
        )
        
        if logger:
            logger.log_tool_result(self.name, "execution_plan", json.dumps({
                "planned": plan.specialists_to_run,
                "completed": self.specialists_run,
                "skipped": self.specialists_skipped,
            }))
        result = self.aggregate_results(invoice_data, specialist_results, plan)
        if result.decision == "pay":
            completed = {r.specialist for r in specialist_results}
            if completed != set(required.specialists_to_run):
                self.had_errors = True
        result.case_id = case_id
        result.trace_id = trace_id
        
        if self.deterministic_fallback:
            result.other_reasons.append("deterministic_fallback")
            if logger:
                logger.log_error(
                    self.name,
                    "Using deterministic fallback for entire run",
                    {"case_id": case_id}
                )
        
        result = apply_safe_default(
            result,
            had_errors=self.had_errors,
            missing_data=missing_data,
        )
        
        return result
    
    def get_execution_summary(self) -> Dict[str, Any]:
        """Get summary of which specialists were run vs skipped."""
        return {
            "specialists_run": self.specialists_run,
            "specialists_skipped": self.specialists_skipped,
            "deterministic_fallback": self.deterministic_fallback,
        }
