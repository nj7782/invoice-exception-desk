"""Tests for model fallback chain (no API key required)."""

import json
import pytest
import os
import sys
from pathlib import Path
from unittest.mock import patch, MagicMock

sys.path.insert(0, str(Path(__file__).parent.parent))

from app.llm_client import (
    calculate_backoff, RateLimitError, TimeoutError, ModelUnavailableError
)
from app.config import BASE_BACKOFF_SECONDS, MAX_BACKOFF_SECONDS


class TestBackoffCalculation:
    """Tests for exponential backoff with jitter."""
    
    def test_backoff_increases_exponentially(self):
        backoff_0 = calculate_backoff(0)
        backoff_1 = calculate_backoff(1)
        backoff_2 = calculate_backoff(2)
        
        assert backoff_0 < backoff_1 < backoff_2
    
    def test_backoff_has_jitter(self):
        backoffs = [calculate_backoff(1) for _ in range(10)]
        assert len(set(backoffs)) > 1
    
    def test_backoff_respects_max(self):
        for attempt in range(10):
            backoff = calculate_backoff(attempt)
            assert backoff <= MAX_BACKOFF_SECONDS * 1.3
    
    def test_backoff_base_value(self):
        base_backoff = calculate_backoff(0)
        assert BASE_BACKOFF_SECONDS <= base_backoff <= BASE_BACKOFF_SECONDS * 1.3


class TestFallbackChain:
    """Tests for the model fallback chain logic."""
    
    def test_rate_limit_error_raised(self):
        err = RateLimitError("429 Too Many Requests")
        assert "429" in str(err)
    
    def test_timeout_error_raised(self):
        err = TimeoutError("Request timed out")
        assert "timed out" in str(err)
    
    def test_model_unavailable_error_raised(self):
        err = ModelUnavailableError("Model not available")
        assert "not available" in str(err)
    
    def test_model_not_found_error_raised(self):
        from app.llm_client import ModelNotFoundError
        err = ModelNotFoundError("404 model_not_found")
        assert "404" in str(err) or "not_found" in str(err)
    
    def test_model_not_found_detection(self):
        from app.llm_client import is_model_not_found_error
        assert is_model_not_found_error("404 model_not_found") == True
        assert is_model_not_found_error("does not exist or you do not have access") == True
        assert is_model_not_found_error("429 rate limit") == False


class TestRetryBudget:
    """Tests for the per-run retry budget."""
    
    def test_retry_budget_initialization(self):
        from app.logger import create_logger, get_retry_budget
        from app.config import MAX_RETRIES_PER_RUN
        
        create_logger("test-budget")
        assert get_retry_budget() == MAX_RETRIES_PER_RUN
    
    def test_retry_budget_consumption(self):
        from app.logger import create_logger, get_retry_budget, consume_retry
        
        create_logger("test-consume")
        initial = get_retry_budget()
        
        assert consume_retry() == True
        assert get_retry_budget() == initial - 1
    
    def test_retry_budget_exhaustion(self):
        from app.logger import create_logger, consume_retry, get_retry_budget
        
        create_logger("test-exhaust")
        
        while get_retry_budget() > 0:
            assert consume_retry() == True
        
        assert consume_retry() == False


class TestFallbackLogging:
    """Tests that fallbacks are properly logged."""
    
    def test_logger_logs_fallback(self):
        from app.logger import ModelCallLogger
        import json
        import tempfile
        
        with tempfile.TemporaryDirectory() as tmpdir:
            tmppath = Path(tmpdir)
            
            class TestLogger(ModelCallLogger):
                def __init__(self, trace_id: str):
                    self.trace_id = trace_id
                    self.log_file = tmppath / f"{trace_id}.jsonl"
                    self.call_count = 0
            
            logger = TestLogger("test-fallback-log")
            logger.log_fallback(
                from_model="primary-model",
                to_model="fallback-model",
                reason="Rate limit hit",
                agent="fraud_detector",
                case_id="UC1-S01"
            )
            
            with open(logger.log_file) as f:
                entry = json.loads(f.readline())
            
            assert entry["event"] == "model_fallback"
            assert entry["from_model"] == "primary-model"
            assert entry["to_model"] == "fallback-model"
            assert entry["agent"] == "fraud_detector"
            assert entry["case_id"] == "UC1-S01"


class TestCircuitBreaker:
    """Tests for the per-run circuit breaker."""
    
    def test_circuit_breaker_starts_empty(self):
        from app.llm_client import reset_circuit_breaker, is_model_circuit_broken
        
        reset_circuit_breaker()
        assert is_model_circuit_broken("some-model") == False
    
    def test_circuit_breaker_trips_on_model(self):
        from app.llm_client import (
            reset_circuit_breaker, trip_circuit_breaker, is_model_circuit_broken
        )
        
        reset_circuit_breaker()
        trip_circuit_breaker("bad-model", "429 rate_limit")
        
        assert is_model_circuit_broken("bad-model") == True
        assert is_model_circuit_broken("good-model") == False
    
    def test_circuit_breaker_persists_across_calls(self):
        from app.llm_client import (
            reset_circuit_breaker, trip_circuit_breaker, is_model_circuit_broken
        )
        
        reset_circuit_breaker()
        trip_circuit_breaker("model-a", "400 tool_parse")
        trip_circuit_breaker("model-b", "429 rate_limit")
        
        assert is_model_circuit_broken("model-a") == True
        assert is_model_circuit_broken("model-b") == True
        
        reset_circuit_breaker()
        assert is_model_circuit_broken("model-a") == False
        assert is_model_circuit_broken("model-b") == False


class TestModelSuccessCounts:
    """Tests for tracking successful model calls."""
    
    def test_model_success_counts_start_empty(self):
        from app.llm_client import reset_circuit_breaker, get_model_success_counts
        
        reset_circuit_breaker()
        counts = get_model_success_counts()
        assert counts == {}
    
    def test_model_success_counts_track_models(self):
        import app.llm_client as llm_client
        
        llm_client.reset_circuit_breaker()
        
        llm_client._model_success_counts["model-a"] = 5
        llm_client._model_success_counts["model-b"] = 3
        
        counts = llm_client.get_model_success_counts()
        assert counts["model-a"] == 5
        assert counts["model-b"] == 3
        
        llm_client.reset_circuit_breaker()


class TestRetryAfterParsing:
    """Tests for parsing Retry-After from error messages."""
    
    def test_parse_retry_after_seconds(self):
        from app.llm_client import parse_retry_after
        
        assert parse_retry_after("retry_after: 5") == 5.0
        assert parse_retry_after("Retry-After: 10") == 10.0
        assert parse_retry_after("retry_after:3.5") == 3.5
        assert parse_retry_after("Please try again in 7s") == 7.0
    
    def test_parse_gemini_retry_delay(self):
        from app.llm_client import parse_retry_after

        gemini = (
            "Error code: 429 - {'error': {'code': 429, 'status': 'RESOURCE_EXHAUSTED', "
            "'details': [{'@type': 'type.googleapis.com/google.rpc.RetryInfo', "
            "'retryDelay': '58s'}]}}"
        )
        assert parse_retry_after(gemini) == 58.0
        assert parse_retry_after("retryDelay': '58.4s'") == 58.4
        assert parse_retry_after("Please retry in 34.4s") == 34.4
        assert parse_retry_after('retryDelay": "2500ms"') == 2.5

    def test_parse_retry_after_missing(self):
        from app.llm_client import parse_retry_after
        
        assert parse_retry_after("429 Too Many Requests") is None
        assert parse_retry_after("Rate limit exceeded") is None


class TestTPMVsTPDRateLimits:
    """Per-minute waits/retries; per-day circuit-breaks."""
    
    def test_classify_daily_vs_per_minute(self):
        from app.llm_client import is_daily_rate_limit, is_per_minute_rate_limit
        
        assert is_daily_rate_limit("429 tokens per day limit")
        assert is_daily_rate_limit("requests per day exceeded")
        assert is_daily_rate_limit("quotaId GenerateRequestsPerDayPerProjectPerModel-FreeTier")
        assert is_per_minute_rate_limit("429 tokens per minute", retry_after=5.0)
        assert is_per_minute_rate_limit("Rate limit", retry_after=8.0)
        assert is_per_minute_rate_limit("RESOURCE_EXHAUSTED", retry_after=58.0)
        assert is_per_minute_rate_limit("GenerateRequestsPerMinutePerProjectPerModel-FreeTier")
        assert not is_per_minute_rate_limit("tokens per day", retry_after=8.0)
        assert not is_per_minute_rate_limit(
            "GenerateRequestsPerDayPerProjectPerModel-FreeTier", retry_after=58.0
        )
    
    def test_tpm_waits_and_retries_same_model(self, tmp_path, monkeypatch):
        from app.logger import ModelCallLogger, set_logger
        from app.llm_client import (
            reset_circuit_breaker, call_llm, RateLimitError, is_model_circuit_broken
        )
        import app.llm_client as llm_client
        
        reset_circuit_breaker()
        
        class TestLogger(ModelCallLogger):
            def __init__(self):
                self.trace_id = "test-tpm"
                self.log_file = tmp_path / "test-tpm.jsonl"
                self.call_count = 0
        
        logger = TestLogger()
        set_logger(logger)
        
        calls = {"n": 0}
        
        def fake_call_single(*args, **kwargs):
            calls["n"] += 1
            model = kwargs.get("model") or args[1]
            if model == "tpm-model" and calls["n"] == 1:
                raise RateLimitError(
                    "429 Rate limit reached for tokens per minute. Please try again in 2s.",
                    retry_after=2.0,
                    is_daily=False,
                )
            return {"content": "ok", "tool_calls": [], "tokens_in": 1, "tokens_out": 1}
        
        monkeypatch.setattr(llm_client, "call_single_model", fake_call_single)
        monkeypatch.setattr(llm_client, "get_groq_client", lambda: MagicMock())
        monkeypatch.setattr(llm_client, "GROQ_API_KEY", "test-key")
        monkeypatch.setattr(llm_client, "GEMINI_API_KEY", None)
        monkeypatch.setattr(llm_client, "FALLBACK_MODEL_1", "other-a")
        monkeypatch.setattr(llm_client, "FALLBACK_MODEL_2", "other-b")
        monkeypatch.setattr(llm_client.time, "sleep", lambda s: None)
        
        result = call_llm(
            model="tpm-model",
            messages=[{"role": "user", "content": "hi"}],
            agent_name="test_agent",
        )
        
        assert result["content"] == "ok"
        assert calls["n"] == 2
        assert not is_model_circuit_broken("tpm-model")
        
        entries = [json.loads(line) for line in logger.log_file.read_text().strip().splitlines()]
        waits = [e for e in entries if e.get("event") == "rate_limit_wait"]
        assert len(waits) == 1
        assert waits[0]["seconds"] == 2.0
        assert waits[0]["model"] == "tpm-model"
    
    def test_tpd_trips_circuit_breaker(self, tmp_path, monkeypatch):
        from app.logger import ModelCallLogger, set_logger
        from app.llm_client import (
            reset_circuit_breaker, call_llm, RateLimitError,
            ModelNotFoundError, is_model_circuit_broken
        )
        import app.llm_client as llm_client
        
        reset_circuit_breaker()
        
        class TestLogger(ModelCallLogger):
            def __init__(self):
                self.trace_id = "test-tpd"
                self.log_file = tmp_path / "test-tpd.jsonl"
                self.call_count = 0
        
        set_logger(TestLogger())
        
        def fake_call_single(*args, **kwargs):
            model = kwargs.get("model") or args[1]
            if model == "tpd-model":
                raise RateLimitError(
                    "429 Rate limit reached for tokens per day",
                    retry_after=3600.0,
                    is_daily=True,
                )
            raise ModelNotFoundError(f"Model {model} not found")
        
        monkeypatch.setattr(llm_client, "call_single_model", fake_call_single)
        monkeypatch.setattr(llm_client, "get_groq_client", lambda: MagicMock())
        monkeypatch.setattr(llm_client, "GROQ_API_KEY", "test-key")
        monkeypatch.setattr(llm_client, "GEMINI_API_KEY", None)
        monkeypatch.setattr(llm_client, "FALLBACK_MODEL_1", "fb-a")
        monkeypatch.setattr(llm_client, "FALLBACK_MODEL_2", "fb-b")
        
        with pytest.raises(Exception):
            call_llm(
                model="tpd-model",
                messages=[{"role": "user", "content": "hi"}],
                agent_name="test_agent",
            )
        
        assert is_model_circuit_broken("tpd-model")

    def test_gemini_rpm_58s_waits_without_circuit_break(self, tmp_path, monkeypatch):
        from app.logger import ModelCallLogger, set_logger
        from app.llm_client import (
            reset_circuit_breaker, call_llm, RateLimitError, is_model_circuit_broken,
            TPM_RETRY_AFTER_MAX,
        )
        import app.llm_client as llm_client

        assert TPM_RETRY_AFTER_MAX >= 60.0
        reset_circuit_breaker()

        class TestLogger(ModelCallLogger):
            def __init__(self):
                self.trace_id = "test-gemini-rpm"
                self.log_file = tmp_path / "test-gemini-rpm.jsonl"
                self.call_count = 0

        logger = TestLogger()
        set_logger(logger)
        slept = []
        calls = {"n": 0}

        def fake_call_single(*args, **kwargs):
            calls["n"] += 1
            model = kwargs.get("model") or args[1]
            if model == "gemini-rpm" and calls["n"] == 1:
                raise RateLimitError(
                    "Error code: 429 - retryDelay': '58s' RESOURCE_EXHAUSTED",
                    retry_after=58.0,
                    is_daily=False,
                )
            return {"content": "ok", "tool_calls": [], "tokens_in": 1, "tokens_out": 1}

        monkeypatch.setattr(llm_client, "call_single_model", fake_call_single)
        monkeypatch.setattr(llm_client, "get_groq_client", lambda: MagicMock())
        monkeypatch.setattr(llm_client, "GROQ_API_KEY", "test-key")
        monkeypatch.setattr(llm_client, "GEMINI_API_KEY", None)
        monkeypatch.setattr(llm_client, "FALLBACK_MODEL_1", "other-a")
        monkeypatch.setattr(llm_client, "FALLBACK_MODEL_2", "other-b")
        monkeypatch.setattr(llm_client.time, "sleep", lambda s: slept.append(s))

        result = call_llm(
            model="gemini-rpm",
            messages=[{"role": "user", "content": "hi"}],
            agent_name="test_agent",
        )

        assert result["content"] == "ok"
        assert slept == [58.0]
        assert calls["n"] == 2
        assert not is_model_circuit_broken("gemini-rpm")
        entries = [json.loads(line) for line in logger.log_file.read_text().strip().splitlines()]
        waits = [e for e in entries if e.get("event") == "rate_limit_wait"]
        assert waits and waits[0]["seconds"] == 58.0

    def test_gemini_daily_quota_still_trips_breaker(self, tmp_path, monkeypatch):
        from app.logger import ModelCallLogger, set_logger
        from app.llm_client import (
            reset_circuit_breaker, call_llm, RateLimitError,
            ModelNotFoundError, is_model_circuit_broken,
        )
        import app.llm_client as llm_client

        reset_circuit_breaker()
        set_logger(ModelCallLogger("test-gemini-rpd"))
        # Point logger file into tmp
        from app.logger import get_logger
        get_logger().log_file = tmp_path / "test-gemini-rpd.jsonl"

        def fake_call_single(*args, **kwargs):
            model = kwargs.get("model") or args[1]
            if model == "gemini-rpd":
                raise RateLimitError(
                    "429 quotaId GenerateRequestsPerDayPerProjectPerModel-FreeTier",
                    retry_after=58.0,
                    is_daily=True,
                )
            raise ModelNotFoundError(f"Model {model} not found")

        monkeypatch.setattr(llm_client, "call_single_model", fake_call_single)
        monkeypatch.setattr(llm_client, "get_groq_client", lambda: MagicMock())
        monkeypatch.setattr(llm_client, "GROQ_API_KEY", "test-key")
        monkeypatch.setattr(llm_client, "GEMINI_API_KEY", None)
        monkeypatch.setattr(llm_client, "FALLBACK_MODEL_1", "fb-a")
        monkeypatch.setattr(llm_client, "FALLBACK_MODEL_2", "fb-b")
        monkeypatch.setattr(llm_client.time, "sleep", lambda s: (_ for _ in ()).throw(AssertionError("should not wait")))

        with pytest.raises(Exception):
            call_llm(
                model="gemini-rpd",
                messages=[{"role": "user", "content": "hi"}],
                agent_name="test_agent",
            )

        assert is_model_circuit_broken("gemini-rpd")


class TestGeminiToolCalling:
    """Gemini OpenAI-compatible endpoint must receive tools."""
    
    def test_tools_are_sent_to_gemini(self, monkeypatch):
        from app.llm_client import call_single_model
        
        captured = {}
        
        class FakeFunction:
            def __init__(self):
                self.name = "report_findings"
                self.arguments = '{"issues":[],"reason_codes":[],"citations":[]}'
        
        class FakeToolCall:
            def __init__(self):
                self.id = "call_gemini_1"
                self.function = FakeFunction()
        
        class FakeMessage:
            def __init__(self):
                self.content = ""
                self.tool_calls = [FakeToolCall()]
        
        class FakeChoice:
            def __init__(self):
                self.message = FakeMessage()
        
        class FakeUsage:
            prompt_tokens = 10
            completion_tokens = 5
        
        class FakeResponse:
            def __init__(self):
                self.choices = [FakeChoice()]
                self.usage = FakeUsage()
        
        class FakeCompletions:
            def create(self, **kwargs):
                captured.update(kwargs)
                return FakeResponse()
        
        class FakeChat:
            completions = FakeCompletions()
        
        class FakeClient:
            chat = FakeChat()
        
        tools = [{
            "type": "function",
            "function": {
                "name": "report_findings",
                "parameters": {"type": "object", "properties": {}},
            },
        }]
        
        result = call_single_model(
            client=FakeClient(),
            model="gemini-3.5-flash-lite",
            messages=[{"role": "user", "content": "check invoice"}],
            agent_name="fraud_detector",
            tools=tools,
            is_gemini=True,
        )
        
        assert "tools" in captured
        assert captured["tools"] == tools
        assert captured["tool_choice"] == "required"
        assert result["tool_calls"][0]["name"] == "report_findings"
        assert "issues" in result["tool_calls"][0]["arguments"]
    
    def test_gemini_in_fallback_chain_when_key_set(self, monkeypatch):
        from app.llm_client import reset_circuit_breaker, call_llm, ModelNotFoundError
        import app.llm_client as llm_client
        
        reset_circuit_breaker()
        
        models_seen = []
        
        def fake_call_single(*args, **kwargs):
            model = kwargs.get("model") or args[1]
            models_seen.append(model)
            is_gemini = kwargs.get("is_gemini", False)
            tools = kwargs.get("tools")
            if model == "gemini-3.5-flash-lite":
                assert is_gemini is True
                assert tools is not None
                return {
                    "content": "",
                    "tool_calls": [{"id": "1", "name": "report_findings", "arguments": "{}"}],
                    "tokens_in": 1,
                    "tokens_out": 1,
                }
            raise ModelNotFoundError(f"Model {model} not found")
        
        monkeypatch.setattr(llm_client, "call_single_model", fake_call_single)
        monkeypatch.setattr(llm_client, "get_groq_client", lambda: MagicMock())
        monkeypatch.setattr(llm_client, "get_gemini_client", lambda: MagicMock())
        monkeypatch.setattr(llm_client, "GROQ_API_KEY", "test-key")
        monkeypatch.setattr(llm_client, "GEMINI_API_KEY", "test-gemini-key")
        monkeypatch.setattr(llm_client, "GEMINI_MODEL", "gemini-3.5-flash-lite")
        monkeypatch.setattr(llm_client, "FALLBACK_MODEL_1", "fb-a")
        monkeypatch.setattr(llm_client, "FALLBACK_MODEL_2", "fb-b")
        
        result = call_llm(
            model="primary-model",
            messages=[{"role": "user", "content": "hi"}],
            agent_name="fraud_detector",
            tools=[{"type": "function", "function": {"name": "report_findings"}}],
        )
        
        assert "gemini-3.5-flash-lite" in models_seen
        assert result["tool_calls"][0]["name"] == "report_findings"


class TestToolParseCorrectiveRetry:
    """400 tool_use_failed retries once with corrective message."""
    
    def test_tool_parse_retries_with_corrective_message(self, tmp_path, monkeypatch):
        from app.logger import ModelCallLogger, set_logger
        from app.llm_client import reset_circuit_breaker, call_llm, ToolParseError
        import app.llm_client as llm_client
        
        reset_circuit_breaker()
        
        class TestLogger(ModelCallLogger):
            def __init__(self):
                self.trace_id = "test-tool-parse"
                self.log_file = tmp_path / "test-tool-parse.jsonl"
                self.call_count = 0
        
        set_logger(TestLogger())
        
        calls = {"n": 0, "messages": []}
        
        def fake_call_single(*args, **kwargs):
            calls["n"] += 1
            msgs = kwargs.get("messages") or args[2]
            calls["messages"].append(msgs)
            if calls["n"] == 1:
                raise ToolParseError("400 tool_use_failed: plain text instead of tool call")
            return {
                "content": "",
                "tool_calls": [{"id": "1", "name": "report_findings", "arguments": "{}"}],
                "tokens_in": 1,
                "tokens_out": 1,
            }
        
        monkeypatch.setattr(llm_client, "call_single_model", fake_call_single)
        monkeypatch.setattr(llm_client, "get_groq_client", lambda: MagicMock())
        monkeypatch.setattr(llm_client, "GROQ_API_KEY", "test-key")
        monkeypatch.setattr(llm_client, "GEMINI_API_KEY", None)
        monkeypatch.setattr(llm_client, "FALLBACK_MODEL_1", "fb-a")
        monkeypatch.setattr(llm_client, "FALLBACK_MODEL_2", "fb-b")
        
        result = call_llm(
            model="flaky-tools",
            messages=[{"role": "user", "content": "check invoice"}],
            agent_name="fraud_detector",
            tools=[{"type": "function", "function": {"name": "report_findings"}}],
        )
        
        assert calls["n"] == 2
        assert result["tool_calls"][0]["name"] == "report_findings"
        second_msgs = calls["messages"][1]
        assert any(
            "report_findings" in (m.get("content") or "")
            for m in second_msgs
            if m.get("role") == "user"
        )


if __name__ == "__main__":
    pytest.main([__file__, "-v"])
