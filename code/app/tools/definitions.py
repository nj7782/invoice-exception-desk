"""Simplified tool definitions for fast LLM execution."""

ORCHESTRATOR_TOOLS = [
    {
        "type": "function",
        "function": {
            "name": "select_specialists",
            "description": "Select specialists to run. Call after analyzing invoice context.",
            "parameters": {
                "type": "object",
                "properties": {
                    "run_fraud": {"type": "boolean", "description": "Run fraud detector"},
                    "run_grn": {"type": "boolean", "description": "Run GRN quantity checker"},
                    "run_price": {"type": "boolean", "description": "Run price matcher"},
                    "run_gst": {"type": "boolean", "description": "Run GST validator"},
                    "reasoning": {"type": "string", "description": "Brief explanation"},
                },
                "required": ["run_fraud", "run_grn", "run_price", "run_gst", "reasoning"]
            }
        }
    }
]

FRAUD_DETECTOR_TOOLS = [
    {
        "type": "function",
        "function": {
            "name": "check_fraud_indicators",
            "description": "Check for duplicates, blocked vendor, bank change risk. Returns all findings.",
            "parameters": {
                "type": "object",
                "properties": {
                    "invoice_id": {"type": "string"},
                    "vendor_id": {"type": "string"},
                    "vendor_invoice_no": {"type": "string"},
                    "total": {"type": "number"},
                    "invoice_date": {"type": "string"},
                    "vendor_status": {"type": "string"},
                    "bank_changed_on": {"type": ["string", "null"], "description": "Date when bank account changed, or null if not changed"},
                },
                "required": ["invoice_id", "vendor_id", "vendor_invoice_no", "total", "invoice_date", "vendor_status"]
            }
        }
    },
    {
        "type": "function",
        "function": {
            "name": "report_findings",
            "description": "Report your findings. Call when done.",
            "parameters": {
                "type": "object",
                "properties": {
                    "issues": {"type": "array", "items": {"type": "string"}},
                    "reason_codes": {"type": "array", "items": {"type": "string"}},
                    "citations": {"type": "array", "items": {"type": "string"}},
                },
                "required": ["issues", "reason_codes", "citations"]
            }
        }
    }
]

GRN_CHECKER_TOOLS = [
    {
        "type": "function",
        "function": {
            "name": "check_quantities",
            "description": "Check GRN exists and quantities match. Returns all findings.",
            "parameters": {
                "type": "object",
                "properties": {
                    "invoice_id": {"type": "string"},
                    "po_id": {"type": "string"},
                },
                "required": ["invoice_id", "po_id"]
            }
        }
    },
    {
        "type": "function",
        "function": {
            "name": "report_findings",
            "description": "Report your findings. Call when done.",
            "parameters": {
                "type": "object",
                "properties": {
                    "issues": {"type": "array", "items": {"type": "string"}},
                    "reason_codes": {"type": "array", "items": {"type": "string"}},
                    "citations": {"type": "array", "items": {"type": "string"}},
                },
                "required": ["issues", "reason_codes", "citations"]
            }
        }
    }
]

PRICE_MATCHER_TOOLS = [
    {
        "type": "function",
        "function": {
            "name": "check_prices",
            "description": "Check prices against PO and agreements. Returns all findings.",
            "parameters": {
                "type": "object",
                "properties": {
                    "invoice_id": {"type": "string"},
                    "po_id": {"type": "string"},
                    "vendor_id": {"type": "string"},
                    "invoice_date": {"type": "string"},
                },
                "required": ["invoice_id", "po_id", "vendor_id", "invoice_date"]
            }
        }
    },
    {
        "type": "function",
        "function": {
            "name": "report_findings",
            "description": "Report your findings. Call when done.",
            "parameters": {
                "type": "object",
                "properties": {
                    "issues": {"type": "array", "items": {"type": "string"}},
                    "reason_codes": {"type": "array", "items": {"type": "string"}},
                    "citations": {"type": "array", "items": {"type": "string"}},
                },
                "required": ["issues", "reason_codes", "citations"]
            }
        }
    }
]

GST_VALIDATOR_TOOLS = [
    {
        "type": "function",
        "function": {
            "name": "check_gst",
            "description": "Check GST rates and totals. Returns all findings.",
            "parameters": {
                "type": "object",
                "properties": {
                    "invoice_id": {"type": "string"},
                    "invoice_gst_total": {"type": "number"},
                },
                "required": ["invoice_id", "invoice_gst_total"]
            }
        }
    },
    {
        "type": "function",
        "function": {
            "name": "report_findings",
            "description": "Report your findings. Call when done.",
            "parameters": {
                "type": "object",
                "properties": {
                    "issues": {"type": "array", "items": {"type": "string"}},
                    "reason_codes": {"type": "array", "items": {"type": "string"}},
                    "citations": {"type": "array", "items": {"type": "string"}},
                },
                "required": ["issues", "reason_codes", "citations"]
            }
        }
    }
]
