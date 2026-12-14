"""Configuration for the invoice exception desk agent system."""

import os
import re
from pathlib import Path
from typing import Optional

CODE_DIR = Path(__file__).resolve().parent.parent
REPO_DIR = CODE_DIR.parent
DATA_DIR = Path(os.environ.get("DATA_DIR", REPO_DIR))

GROQ_API_KEY: Optional[str] = os.environ.get("GROQ_API_KEY")
GROQ_BASE_URL: str = os.environ.get("GROQ_BASE_URL", "")
GEMINI_API_KEY: Optional[str] = os.environ.get("GEMINI_API_KEY")
# Public Gemini OpenAI-compatible host; .env.example leaves this blank.
GEMINI_BASE_URL: str = (
    os.environ.get("GEMINI_BASE_URL")
    or "https://generativelanguage.googleapis.com"
)

ORCHESTRATOR_MODEL = os.environ.get("ORCHESTRATOR_MODEL", "openai/gpt-oss-120b")
SPECIALIST_MODEL = os.environ.get("SPECIALIST_MODEL", "qwen/qwen3.8-27b")
FALLBACK_MODEL_1 = os.environ.get("FALLBACK_MODEL_1", "openai/gpt-oss-20b")
FALLBACK_MODEL_2 = os.environ.get("FALLBACK_MODEL_2", "openai/gpt-oss-120b")
GEMINI_MODEL = os.environ.get("GEMINI_MODEL", "gemini-3.5-flash-lite")

LOG_DIR = CODE_DIR / "logs"
LOG_DIR.mkdir(exist_ok=True)

AP_THRESHOLD_AMOUNT = 500000.0

MAX_RETRIES_PER_MODEL = 1
MAX_RETRIES_PER_RUN = 5
MAX_TOOL_ITERATIONS = 3
CALL_TIMEOUT_SECONDS = 30
BASE_BACKOFF_SECONDS = 1.0
MAX_BACKOFF_SECONDS = 4.0

INTER_CASE_DELAY_SECONDS = float(os.environ.get("INTER_CASE_DELAY", "0.5"))

INVOICE_ID_PATTERN = re.compile(r'^INV-\d{5}$')
VENDOR_ID_PATTERN = re.compile(r'^V-\d{4}$')
PO_ID_PATTERN = re.compile(r'^PO-\d{4}$')
GRN_ID_PATTERN = re.compile(r'^GRN-\d{4}$')
ITEM_CODE_PATTERN = re.compile(r'^IT-\d{4}$')
CASE_ID_PATTERN = re.compile(r'^UC\d+-S\d+$')

ALLOWED_TOOLS = {
    "get_invoice_context",
    "check_fraud_indicators",
    "check_quantities",
    "check_prices",
    "check_gst",
    "report_findings",
    "select_specialists",
}
