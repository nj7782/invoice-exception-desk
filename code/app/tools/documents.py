"""Document reader tools with path traversal protection."""

import re
from pathlib import Path
from typing import Optional, List, Dict, Any
from datetime import datetime
from app.config import DATA_DIR
from app.models import PriceRevision
from app.security import (
    safe_path_join, is_safe_document_path, sanitize_for_prompt,
    validate_vendor_id, validate_invoice_id, ValidationError, PathTraversalError
)
from app.tools.database import ToolError


DOCS_DIR = DATA_DIR / "docs"


def get_ap_policy() -> str:
    """Get the full AP policy document."""
    policy_path = DOCS_DIR / "ap_policy.md"
    if policy_path.exists() and is_safe_document_path(policy_path):
        return policy_path.read_text(encoding="utf-8")
    return ""


def list_vendor_agreements() -> List[str]:
    """List all vendor agreement files."""
    agreements_dir = DOCS_DIR / "vendor_agreements"
    if not agreements_dir.exists():
        return []
    return [f.stem for f in agreements_dir.glob("*.md")]


def get_vendor_agreement(vendor_id: str) -> Optional[str]:
    """Get the vendor agreement document for a vendor with validation."""
    try:
        vendor_id = validate_vendor_id(vendor_id)
    except ValidationError as e:
        raise ToolError(str(e), "validation_error")
    
    try:
        agreement_path = safe_path_join(DOCS_DIR, "vendor_agreements", f"{vendor_id}.md")
    except PathTraversalError as e:
        raise ToolError(str(e), "security_error")
    
    if agreement_path.exists():
        return agreement_path.read_text(encoding="utf-8")
    return None


def get_vendor_email(invoice_id: str) -> Optional[str]:
    """Get the vendor email for an invoice with validation."""
    try:
        invoice_id = validate_invoice_id(invoice_id)
    except ValidationError as e:
        raise ToolError(str(e), "validation_error")
    
    try:
        email_path = safe_path_join(DOCS_DIR, "vendor_emails", f"{invoice_id}.md")
    except PathTraversalError as e:
        raise ToolError(str(e), "security_error")
    
    if email_path.exists():
        return email_path.read_text(encoding="utf-8")
    return None


def get_vendor_email_sanitized(invoice_id: str) -> Optional[str]:
    """
    Get the vendor email wrapped with untrusted-data delimiters.
    
    This version should be used when passing email content to the LLM
    to prevent prompt injection.
    """
    raw_content = get_vendor_email(invoice_id)
    if raw_content:
        return sanitize_for_prompt(raw_content, source="vendor_email")
    return None


def get_vendor_agreement_sanitized(vendor_id: str) -> Optional[str]:
    """
    Get the vendor agreement wrapped with untrusted-data delimiters.
    
    This version should be used when passing agreement content to the LLM
    to prevent prompt injection.
    """
    raw_content = get_vendor_agreement(vendor_id)
    if raw_content:
        return sanitize_for_prompt(raw_content, source="vendor_agreement")
    return None


def parse_price_revision(agreement_text: str, vendor_id: str) -> List[PriceRevision]:
    """
    Parse price revisions from a vendor agreement document.
    
    Returns a list of PriceRevision objects.
    """
    revisions = []
    
    agreement_id_match = re.search(r'Price revision agreement (AGR-\d+)', agreement_text)
    agreement_id = agreement_id_match.group(1) if agreement_id_match else "UNKNOWN"
    
    signed_match = re.search(r'Signed by both parties on (\d{4}-\d{2}-\d{2})', agreement_text)
    signed_date = signed_match.group(1) if signed_match else ""
    
    table_pattern = re.compile(
        r'\|\s*(IT-\d+)\s*\|[^|]+\|[^₹]*₹?\s*([\d,]+\.?\d*)\s*\|\s*(\d{1,2}\s+\w+\s+\d{4})\s*\|',
        re.MULTILINE
    )
    
    for match in table_pattern.finditer(agreement_text):
        item_code = match.group(1)
        price_str = match.group(2).replace(',', '')
        effective_date_str = match.group(3)
        
        try:
            revised_price = float(price_str)
        except ValueError:
            continue
        
        effective_date = parse_date_flexible(effective_date_str)
        
        if effective_date:
            revisions.append(PriceRevision(
                agreement_id=agreement_id,
                vendor_id=vendor_id,
                item_code=item_code,
                revised_price=revised_price,
                effective_date=effective_date,
                signed_date=signed_date,
            ))
    
    return revisions


def parse_date_flexible(date_str: str) -> Optional[str]:
    """Parse a date string in various formats to YYYY-MM-DD."""
    months = {
        'january': '01', 'february': '02', 'march': '03', 'april': '04',
        'may': '05', 'june': '06', 'july': '07', 'august': '08',
        'september': '09', 'october': '10', 'november': '11', 'december': '12'
    }
    
    date_str = date_str.strip().lower()
    
    for month_name, month_num in months.items():
        if month_name in date_str:
            match = re.search(r'(\d{1,2})\s+' + month_name + r'\s+(\d{4})', date_str)
            if match:
                day = match.group(1).zfill(2)
                year = match.group(2)
                return f"{year}-{month_num}-{day}"
    
    try:
        dt = datetime.strptime(date_str, "%Y-%m-%d")
        return date_str
    except ValueError:
        pass
    
    return None


def get_price_revisions_for_vendor(vendor_id: str) -> List[PriceRevision]:
    """Get all price revisions for a vendor from their agreement."""
    agreement_text = get_vendor_agreement(vendor_id)
    if not agreement_text:
        return []
    return parse_price_revision(agreement_text, vendor_id)


def get_applicable_price(
    vendor_id: str,
    item_code: str,
    invoice_date: str,
    po_price: float
) -> Dict[str, Any]:
    """
    Get the applicable price for an item on an invoice date, considering any signed price revisions.
    
    Returns:
        {
            "price": float,
            "source": "po" | "agreement",
            "agreement_id": str (if from agreement),
        }
    """
    revisions = get_price_revisions_for_vendor(vendor_id)
    
    for rev in revisions:
        if rev.item_code == item_code:
            if invoice_date >= rev.effective_date:
                return {
                    "price": rev.revised_price,
                    "source": "agreement",
                    "agreement_id": rev.agreement_id,
                    "effective_date": rev.effective_date,
                }
    
    return {
        "price": po_price,
        "source": "po",
    }
