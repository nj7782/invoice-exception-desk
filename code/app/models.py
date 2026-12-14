"""Pydantic models for the invoice exception desk system."""

from typing import List, Optional, Literal
from pydantic import BaseModel, Field


class InvoiceLine(BaseModel):
    """A line item from an invoice."""
    line_id: str
    line_no: int
    po_line_no: int
    item_code: str
    description: str
    qty: int
    unit_price: float
    gst_rate: int
    line_amount: float
    gst_amount: float


class Invoice(BaseModel):
    """An invoice record."""
    invoice_id: str
    vendor_invoice_no: str
    vendor_id: str
    po_id: str
    invoice_date: str
    subtotal: float
    gst_amount: float
    total: float
    received_via: str
    lines: List[InvoiceLine] = Field(default_factory=list)


class Vendor(BaseModel):
    """A vendor record."""
    vendor_id: str
    name: str
    gstin: str
    payment_terms_days: int
    bank_account_masked: str
    bank_account_changed_on: Optional[str]
    status: str


class PurchaseOrder(BaseModel):
    """A purchase order record."""
    po_id: str
    vendor_id: str
    po_date: str
    currency: str
    status: str


class POLine(BaseModel):
    """A purchase order line."""
    po_id: str
    line_no: int
    item_code: str
    qty: int
    unit_price: float


class GoodsReceipt(BaseModel):
    """A goods receipt note record."""
    grn_id: str
    po_id: str
    received_date: str


class GRNLine(BaseModel):
    """A goods receipt line."""
    grn_id: str
    po_line_no: int
    item_code: str
    qty_received: int


class Item(BaseModel):
    """An item master record."""
    item_code: str
    description: str
    hsn_code: str
    gst_rate: int


class Payment(BaseModel):
    """A payment record."""
    payment_id: str
    invoice_id: str
    vendor_id: str
    amount: float
    paid_on: str
    status: str


class PriceRevision(BaseModel):
    """A price revision from a vendor agreement."""
    agreement_id: str
    vendor_id: str
    item_code: str
    revised_price: float
    effective_date: str
    signed_date: str


ReasonCode = Literal[
    "CLEAN_MATCH",
    "QTY_SHORT",
    "PRICE_VARIANCE",
    "GST_MISMATCH",
    "DUPLICATE",
    "BANK_CHANGE_RISK",
    "VENDOR_BLOCKED",
    "MISSING_GRN",
    "UNKNOWN_PO"
]

Decision = Literal["pay", "hold", "escalate"]


class LineCheckResult(BaseModel):
    """Result of checking a single invoice line."""
    line_id: str
    issues: List[str] = Field(default_factory=list)
    reason_codes: List[ReasonCode] = Field(default_factory=list)
    details: dict = Field(default_factory=dict)


class SpecialistResult(BaseModel):
    """Result from a specialist agent."""
    specialist: str
    issues_found: List[str] = Field(default_factory=list)
    reason_codes: List[ReasonCode] = Field(default_factory=list)
    citations: List[str] = Field(default_factory=list)
    details: dict = Field(default_factory=dict)
    line_results: List[LineCheckResult] = Field(default_factory=list)


class OrchestratorPlan(BaseModel):
    """The orchestrator's plan for checking an invoice."""
    invoice_id: str
    specialists_to_run: List[str]
    reasoning: str
    invoice_summary: dict = Field(default_factory=dict)


class InvoiceResult(BaseModel):
    """Final result for an invoice check."""
    case_id: str
    decision: Decision
    reason_code: ReasonCode
    amount: Optional[float]
    citations: List[str]
    needs_human: bool
    trace_id: str
    other_reasons: List[str] = Field(default_factory=list)
    lines: List[dict] = Field(default_factory=list)
