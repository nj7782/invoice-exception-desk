"""JSONL logging for all model calls with secret redaction."""

import json
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Optional, Any
from app.config import LOG_DIR
from app.security import redact_secrets, redact_pii


class ModelCallLogger:
    """Logs all LLM model calls to a JSONL file with secret redaction."""
    
    def __init__(self, trace_id: str):
        self.trace_id = trace_id
        self.log_file = LOG_DIR / f"{trace_id}.jsonl"
        self.call_count = 0
    
    def log_call(
        self,
        agent: str,
        model: str,
        prompt: str,
        response: str,
        tokens_in: Optional[int] = None,
        tokens_out: Optional[int] = None,
        latency_ms: float = 0,
        error: Optional[str] = None,
        tool_calls: Optional[list] = None,
        fallback_from: Optional[str] = None,
        retry_count: int = 0,
    ) -> None:
        """Log a single model call with secret and PII redaction."""
        self.call_count += 1
        
        prompt_redacted = redact_pii(prompt)
        response_redacted = redact_pii(response)
        error_redacted = redact_pii(error) if error else None
        
        # Keep enough of the last user/tool message to show UNTRUSTED email content
        prompt_summary = prompt_redacted[:2000] + "..." if len(prompt_redacted) > 2000 else prompt_redacted
        response_summary = response_redacted[:500] + "..." if len(response_redacted) > 500 else response_redacted
        
        entry = {
            "timestamp": datetime.now(timezone.utc).isoformat(),
            "trace_id": self.trace_id,
            "call_number": self.call_count,
            "agent": agent,
            "model": model,
            "prompt_summary": prompt_summary,
            "response_summary": response_summary,
            "tokens_in": tokens_in,
            "tokens_out": tokens_out,
            "latency_ms": round(latency_ms, 2),
            "error": error_redacted,
            "tool_calls": tool_calls,
            "fallback_from": fallback_from,
            "retry_count": retry_count,
        }
        
        with open(self.log_file, "a", encoding="utf-8") as f:
            f.write(json.dumps(entry, ensure_ascii=False) + "\n")
    
    def log_fallback(
        self,
        from_model: str,
        to_model: str,
        reason: str,
        agent: str = "",
        case_id: str = "",
    ) -> None:
        """Log a model fallback event with agent and case context."""
        entry = {
            "timestamp": datetime.now(timezone.utc).isoformat(),
            "trace_id": self.trace_id,
            "event": "model_fallback",
            "from_model": from_model,
            "to_model": to_model,
            "reason": redact_pii(reason),
            "agent": agent,
            "case_id": case_id,
        }
        
        with open(self.log_file, "a", encoding="utf-8") as f:
            f.write(json.dumps(entry, ensure_ascii=False) + "\n")
    
    def log_error(self, agent: str, error: str, context: dict = None) -> None:
        """Log an error event with PII redaction."""
        entry = {
            "timestamp": datetime.now(timezone.utc).isoformat(),
            "trace_id": self.trace_id,
            "event": "error",
            "agent": agent,
            "error": redact_pii(error),
            "context": context,
        }
        
        with open(self.log_file, "a", encoding="utf-8") as f:
            f.write(json.dumps(entry, ensure_ascii=False) + "\n")
    
    def log_rate_limit_wait(
        self,
        model: str,
        seconds: float,
        agent: str = "",
        case_id: str = "",
        reason: str = "",
    ) -> None:
        """Log a TPM/RPM wait before retrying the same model."""
        entry = {
            "timestamp": datetime.now(timezone.utc).isoformat(),
            "trace_id": self.trace_id,
            "event": "rate_limit_wait",
            "model": model,
            "seconds": round(seconds, 2),
            "agent": agent,
            "case_id": case_id,
            "reason": redact_pii(reason),
        }
        with open(self.log_file, "a", encoding="utf-8") as f:
            f.write(json.dumps(entry, ensure_ascii=False) + "\n")
    
    def log_tool_result(
        self,
        agent: str,
        tool_name: str,
        result: str,
        case_id: str = "",
    ) -> None:
        """Log a tool result (redacted, truncated) for trace evidence."""
        redacted = redact_pii(result)
        if len(redacted) > 2000:
            redacted = redacted[:2000] + "..."
        entry = {
            "timestamp": datetime.now(timezone.utc).isoformat(),
            "trace_id": self.trace_id,
            "event": "tool_result",
            "agent": agent,
            "tool_name": tool_name,
            "result": redacted,
            "case_id": case_id,
        }
        with open(self.log_file, "a", encoding="utf-8") as f:
            f.write(json.dumps(entry, ensure_ascii=False) + "\n")
    
    def get_log_path(self) -> Path:
        """Return the path to the log file."""
        return self.log_file


_current_logger: Optional[ModelCallLogger] = None
_retry_budget: int = 0


def get_logger() -> Optional[ModelCallLogger]:
    """Get the current logger instance."""
    return _current_logger


def set_logger(logger: ModelCallLogger) -> None:
    """Set the current logger instance."""
    global _current_logger
    _current_logger = logger


def create_logger(trace_id: str) -> ModelCallLogger:
    """Create and set a new logger for a trace."""
    global _retry_budget
    from app.config import MAX_RETRIES_PER_RUN
    
    logger = ModelCallLogger(trace_id)
    set_logger(logger)
    _retry_budget = MAX_RETRIES_PER_RUN
    return logger


def get_retry_budget() -> int:
    """Get remaining retry budget for this run."""
    return _retry_budget


def consume_retry() -> bool:
    """Consume one retry from the budget. Returns False if exhausted."""
    global _retry_budget
    if _retry_budget > 0:
        _retry_budget -= 1
        return True
    return False
