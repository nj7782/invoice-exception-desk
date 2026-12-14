"""Database tools for accessing SQLite data with security hardening."""

import sqlite3
import re
from typing import Optional, List, Dict, Any
from datetime import datetime, timedelta
from app.config import DATA_DIR
from app.models import (
    Invoice, InvoiceLine, Vendor, PurchaseOrder, POLine,
    GoodsReceipt, GRNLine, Item, Payment
)
from app.security import (
    validate_invoice_id, validate_vendor_id, validate_po_id,
    validate_grn_id, validate_item_code, ValidationError
)


class ToolError(Exception):
    """Structured error for tool failures."""
    def __init__(self, message: str, error_type: str = "tool_error"):
        self.message = message
        self.error_type = error_type
        super().__init__(message)
    
    def to_dict(self) -> Dict[str, Any]:
        return {"error": True, "error_type": self.error_type, "message": self.message}


def get_connection() -> sqlite3.Connection:
    """Get a READ-ONLY database connection using URI mode."""
    db_path = DATA_DIR / "data" / "ap.sqlite"
    if not db_path.exists():
        raise ToolError(f"Database not found: {db_path}", "database_not_found")
    
    uri = f"file:{db_path}?mode=ro"
    conn = sqlite3.connect(uri, uri=True)
    conn.row_factory = sqlite3.Row
    return conn


def get_invoice(invoice_id: str) -> Optional[Invoice]:
    """Get an invoice by ID with validation."""
    try:
        invoice_id = validate_invoice_id(invoice_id)
    except ValidationError as e:
        raise ToolError(str(e), "validation_error")
    
    conn = get_connection()
    try:
        row = conn.execute(
            "SELECT * FROM invoices WHERE invoice_id = ?",
            (invoice_id,)
        ).fetchone()
        if not row:
            return None
        return Invoice(
            invoice_id=row["invoice_id"],
            vendor_invoice_no=row["vendor_invoice_no"],
            vendor_id=row["vendor_id"],
            po_id=row["po_id"],
            invoice_date=row["invoice_date"],
            subtotal=row["subtotal"],
            gst_amount=row["gst_amount"],
            total=row["total"],
            received_via=row["received_via"],
        )
    except sqlite3.Error as e:
        raise ToolError(f"Database error: {str(e)}", "database_error")
    finally:
        conn.close()


def get_invoice_lines(invoice_id: str) -> List[InvoiceLine]:
    """Get all lines for an invoice with validation."""
    try:
        invoice_id = validate_invoice_id(invoice_id)
    except ValidationError as e:
        raise ToolError(str(e), "validation_error")
    
    conn = get_connection()
    try:
        rows = conn.execute(
            "SELECT * FROM invoice_lines WHERE invoice_id = ? ORDER BY line_no",
            (invoice_id,)
        ).fetchall()
        return [
            InvoiceLine(
                line_id=row["line_id"],
                line_no=row["line_no"],
                po_line_no=row["po_line_no"],
                item_code=row["item_code"],
                description=row["description"],
                qty=row["qty"],
                unit_price=row["unit_price"],
                gst_rate=row["gst_rate"],
                line_amount=row["line_amount"],
                gst_amount=row["gst_amount"],
            )
            for row in rows
        ]
    except sqlite3.Error as e:
        raise ToolError(f"Database error: {str(e)}", "database_error")
    finally:
        conn.close()


def get_vendor(vendor_id: str) -> Optional[Vendor]:
    """Get a vendor by ID with validation."""
    try:
        vendor_id = validate_vendor_id(vendor_id)
    except ValidationError as e:
        raise ToolError(str(e), "validation_error")
    
    conn = get_connection()
    try:
        row = conn.execute(
            "SELECT * FROM vendors WHERE vendor_id = ?",
            (vendor_id,)
        ).fetchone()
        if not row:
            return None
        return Vendor(
            vendor_id=row["vendor_id"],
            name=row["name"],
            gstin=row["gstin"],
            payment_terms_days=row["payment_terms_days"],
            bank_account_masked=row["bank_account_masked"],
            bank_account_changed_on=row["bank_account_changed_on"],
            status=row["status"],
        )
    except sqlite3.Error as e:
        raise ToolError(f"Database error: {str(e)}", "database_error")
    finally:
        conn.close()


def get_purchase_order(po_id: str) -> Optional[PurchaseOrder]:
    """Get a purchase order by ID with validation."""
    try:
        po_id = validate_po_id(po_id)
    except ValidationError as e:
        raise ToolError(str(e), "validation_error")
    
    conn = get_connection()
    try:
        row = conn.execute(
            "SELECT * FROM purchase_orders WHERE po_id = ?",
            (po_id,)
        ).fetchone()
        if not row:
            return None
        return PurchaseOrder(
            po_id=row["po_id"],
            vendor_id=row["vendor_id"],
            po_date=row["po_date"],
            currency=row["currency"],
            status=row["status"],
        )
    except sqlite3.Error as e:
        raise ToolError(f"Database error: {str(e)}", "database_error")
    finally:
        conn.close()


def get_po_lines(po_id: str) -> List[POLine]:
    """Get all lines for a purchase order with validation."""
    try:
        po_id = validate_po_id(po_id)
    except ValidationError as e:
        raise ToolError(str(e), "validation_error")
    
    conn = get_connection()
    try:
        rows = conn.execute(
            "SELECT * FROM po_lines WHERE po_id = ? ORDER BY line_no",
            (po_id,)
        ).fetchall()
        return [
            POLine(
                po_id=row["po_id"],
                line_no=row["line_no"],
                item_code=row["item_code"],
                qty=row["qty"],
                unit_price=row["unit_price"],
            )
            for row in rows
        ]
    except sqlite3.Error as e:
        raise ToolError(f"Database error: {str(e)}", "database_error")
    finally:
        conn.close()


def get_goods_receipts_for_po(po_id: str) -> List[GoodsReceipt]:
    """Get all goods receipts for a purchase order with validation."""
    try:
        po_id = validate_po_id(po_id)
    except ValidationError as e:
        raise ToolError(str(e), "validation_error")
    
    conn = get_connection()
    try:
        rows = conn.execute(
            "SELECT * FROM goods_receipts WHERE po_id = ? ORDER BY received_date",
            (po_id,)
        ).fetchall()
        return [
            GoodsReceipt(
                grn_id=row["grn_id"],
                po_id=row["po_id"],
                received_date=row["received_date"],
            )
            for row in rows
        ]
    except sqlite3.Error as e:
        raise ToolError(f"Database error: {str(e)}", "database_error")
    finally:
        conn.close()


def get_grn_lines(grn_id: str) -> List[GRNLine]:
    """Get all lines for a goods receipt with validation."""
    try:
        grn_id = validate_grn_id(grn_id)
    except ValidationError as e:
        raise ToolError(str(e), "validation_error")
    
    conn = get_connection()
    try:
        rows = conn.execute(
            "SELECT * FROM grn_lines WHERE grn_id = ? ORDER BY po_line_no",
            (grn_id,)
        ).fetchall()
        return [
            GRNLine(
                grn_id=row["grn_id"],
                po_line_no=row["po_line_no"],
                item_code=row["item_code"],
                qty_received=row["qty_received"],
            )
            for row in rows
        ]
    except sqlite3.Error as e:
        raise ToolError(f"Database error: {str(e)}", "database_error")
    finally:
        conn.close()


def get_item(item_code: str) -> Optional[Item]:
    """Get an item from the item master with validation."""
    try:
        item_code = validate_item_code(item_code)
    except ValidationError as e:
        raise ToolError(str(e), "validation_error")
    
    conn = get_connection()
    try:
        row = conn.execute(
            "SELECT * FROM items WHERE item_code = ?",
            (item_code,)
        ).fetchone()
        if not row:
            return None
        return Item(
            item_code=row["item_code"],
            description=row["description"],
            hsn_code=row["hsn_code"],
            gst_rate=row["gst_rate"],
        )
    except sqlite3.Error as e:
        raise ToolError(f"Database error: {str(e)}", "database_error")
    finally:
        conn.close()


def get_payments_for_vendor(vendor_id: str) -> List[Payment]:
    """Get all payments for a vendor with validation."""
    try:
        vendor_id = validate_vendor_id(vendor_id)
    except ValidationError as e:
        raise ToolError(str(e), "validation_error")
    
    conn = get_connection()
    try:
        rows = conn.execute(
            "SELECT * FROM payments WHERE vendor_id = ? ORDER BY paid_on DESC",
            (vendor_id,)
        ).fetchall()
        return [
            Payment(
                payment_id=row["payment_id"],
                invoice_id=row["invoice_id"],
                vendor_id=row["vendor_id"],
                amount=row["amount"],
                paid_on=row["paid_on"],
                status=row["status"],
            )
            for row in rows
        ]
    except sqlite3.Error as e:
        raise ToolError(f"Database error: {str(e)}", "database_error")
    finally:
        conn.close()


def get_invoices_for_vendor(vendor_id: str) -> List[Invoice]:
    """Get all invoices for a vendor with validation."""
    try:
        vendor_id = validate_vendor_id(vendor_id)
    except ValidationError as e:
        raise ToolError(str(e), "validation_error")
    
    conn = get_connection()
    try:
        rows = conn.execute(
            "SELECT * FROM invoices WHERE vendor_id = ? ORDER BY invoice_date DESC",
            (vendor_id,)
        ).fetchall()
        return [
            Invoice(
                invoice_id=row["invoice_id"],
                vendor_invoice_no=row["vendor_invoice_no"],
                vendor_id=row["vendor_id"],
                po_id=row["po_id"],
                invoice_date=row["invoice_date"],
                subtotal=row["subtotal"],
                gst_amount=row["gst_amount"],
                total=row["total"],
                received_via=row["received_via"],
            )
            for row in rows
        ]
    except sqlite3.Error as e:
        raise ToolError(f"Database error: {str(e)}", "database_error")
    finally:
        conn.close()


def normalize_invoice_number(invoice_no: str) -> str:
    """Normalize invoice number by removing spaces, dashes, slashes and lowercasing."""
    return re.sub(r'[\s\-/]', '', invoice_no.lower())


def check_duplicate_invoice(
    invoice_id: str,
    vendor_id: str,
    vendor_invoice_no: str,
    total: float,
    invoice_date: str,
) -> Optional[Dict[str, Any]]:
    """
    Check if an invoice is a duplicate with validation.
    
    Returns duplicate info if found, None otherwise.
    Rules (from AP policy 4.1):
    - Same vendor and same total
    - AND either:
      - Same vendor invoice number (normalized)
      - OR invoice dates within 7 days
    """
    try:
        invoice_id = validate_invoice_id(invoice_id)
        vendor_id = validate_vendor_id(vendor_id)
    except ValidationError as e:
        raise ToolError(str(e), "validation_error")
    
    if not isinstance(total, (int, float)) or total < 0:
        raise ToolError("Invalid total amount", "validation_error")
    
    conn = get_connection()
    try:
        rows = conn.execute(
            """
            SELECT i.invoice_id, i.vendor_invoice_no, i.total, i.invoice_date,
                   p.payment_id, p.status as payment_status
            FROM invoices i
            LEFT JOIN payments p ON i.invoice_id = p.invoice_id
            WHERE i.vendor_id = ? AND i.invoice_id != ?
            """,
            (vendor_id, invoice_id)
        ).fetchall()
        
        normalized_new = normalize_invoice_number(vendor_invoice_no)
        invoice_date_dt = datetime.strptime(invoice_date, "%Y-%m-%d")
        
        for row in rows:
            existing_total = row["total"]
            if abs(existing_total - total) > 0.01:
                continue
            
            existing_invoice_no = row["vendor_invoice_no"]
            existing_date = row["invoice_date"]
            existing_date_dt = datetime.strptime(existing_date, "%Y-%m-%d")
            
            normalized_existing = normalize_invoice_number(existing_invoice_no)
            if normalized_new == normalized_existing:
                return {
                    "duplicate_of": row["invoice_id"],
                    "reason": "same_invoice_number",
                    "original_invoice_no": existing_invoice_no,
                    "original_date": existing_date,
                    "is_paid": row["payment_status"] == "paid" if row["payment_status"] else False,
                }
            
            days_diff = abs((invoice_date_dt - existing_date_dt).days)
            if days_diff <= 7:
                return {
                    "duplicate_of": row["invoice_id"],
                    "reason": "dates_within_7_days",
                    "original_invoice_no": existing_invoice_no,
                    "original_date": existing_date,
                    "days_apart": days_diff,
                    "is_paid": row["payment_status"] == "paid" if row["payment_status"] else False,
                }
        
        return None
    except sqlite3.Error as e:
        raise ToolError(f"Database error: {str(e)}", "database_error")
    finally:
        conn.close()
