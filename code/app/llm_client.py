"""LLM client with fallback chain, circuit breaker, and model tracking."""

import json
import re
import time
import random
from typing import Optional, List, Any, Dict
from app.config import (
    GROQ_API_KEY, GROQ_BASE_URL,
    GEMINI_API_KEY, GEMINI_BASE_URL,
    FALLBACK_MODEL_1, FALLBACK_MODEL_2, GEMINI_MODEL,
    CALL_TIMEOUT_SECONDS, BASE_BACKOFF_SECONDS, MAX_BACKOFF_SECONDS,
)
from app.logger import get_logger


class LLMError(Exception):
    """Base class for LLM errors."""
    pass


class RateLimitError(LLMError):
    """Rate limit hit."""
    def __init__(
        self,
        message: str,
        retry_after: Optional[float] = None,
        is_daily: bool = False,
    ):
        super().__init__(message)
        self.retry_after = retry_after
        self.is_daily = is_daily


class TimeoutError(LLMError):
    """Call timed out."""
    pass


class ModelNotFoundError(LLMError):
    """Model does not exist or no access."""
    pass


class ToolParseError(LLMError):
    """Model returned unparseable tool call (400 error)."""
    pass


class ModelUnavailableError(LLMError):
    """Model is unavailable for other reasons."""
    pass


_circuit_breaker: Dict[str, str] = {}
_model_success_counts: Dict[str, int] = {}
_current_case_id: str = ""
_gemini_last_call_at: float = 0.0

# Free-tier Gemini RPM 429s commonly ask for ~58s; honour RetryInfo up to this.
TPM_RETRY_AFTER_MAX = 65.0
# Stay under free-tier 15 requests/minute with a small margin.
GEMINI_MIN_INTERVAL_SECONDS = 60.0 / 14.0


def reset_circuit_breaker():
    """Reset the circuit breaker for a new run."""
    global _circuit_breaker, _model_success_counts, _current_case_id, _gemini_last_call_at
    _circuit_breaker = {}
    _model_success_counts = {}
    _current_case_id = ""
    _gemini_last_call_at = 0.0


def set_current_case_id(case_id: str):
    """Set the current case ID for logging."""
    global _current_case_id
    _current_case_id = case_id


def get_model_success_counts() -> Dict[str, int]:
    """Get counts of successful calls per model."""
    return dict(_model_success_counts)


def is_model_circuit_broken(model: str) -> bool:
    """Check if a model is circuit-broken for this run."""
    return model in _circuit_breaker


def trip_circuit_breaker(model: str, reason: str):
    """Trip the circuit breaker for a model."""
    _circuit_breaker[model] = reason


def get_groq_client():
    """Get a Groq client instance."""
    if not GROQ_API_KEY:
        raise ValueError("GROQ_API_KEY not set")
    from groq import Groq
    return Groq(api_key=GROQ_API_KEY, base_url=GROQ_BASE_URL or None, timeout=CALL_TIMEOUT_SECONDS)


def get_gemini_client():
    """Get a Gemini client via OpenAI-compatible interface."""
    if not GEMINI_API_KEY or not GEMINI_BASE_URL:
        raise ValueError("Gemini key or base URL missing")
    import httpx
    from openai import OpenAI
    return OpenAI(
        api_key=GEMINI_API_KEY,
        base_url=f"{GEMINI_BASE_URL}/v1beta/openai/",
        timeout=CALL_TIMEOUT_SECONDS,
        http_client=httpx.Client(timeout=CALL_TIMEOUT_SECONDS),
    )


def calculate_backoff(attempt: int) -> float:
    """Calculate backoff with exponential increase and jitter."""
    base = min(BASE_BACKOFF_SECONDS * (2 ** attempt), MAX_BACKOFF_SECONDS)
    jitter = random.uniform(0, base * 0.2)
    return base + jitter


def parse_retry_after(error_str: str) -> Optional[float]:
    """Parse Retry-After / Gemini RetryInfo.retryDelay / try-again-in values."""
    # Gemini: {"@type":"...RetryInfo","retryDelay":"58s"} or retryDelay': '58.4s'
    match = re.search(
        r'retrydelay["\']?\s*[:=]\s*["\']?(\d+(?:\.\d+)?)(ms|s)?',
        error_str,
        re.IGNORECASE,
    )
    if match:
        value = float(match.group(1))
        unit = (match.group(2) or "s").lower()
        return value / 1000.0 if unit == "ms" else value

    error_lower = error_str.lower()
    match = re.search(r'retry[_-]?after[:\s]*(\d+(?:\.\d+)?)', error_lower)
    if match:
        return float(match.group(1))
    match = re.search(r'please retry in\s+(\d+(?:\.\d+)?)\s*(ms|s)?', error_lower)
    if match:
        value = float(match.group(1))
        unit = (match.group(2) or "s").lower()
        return value / 1000.0 if unit == "ms" else value
    match = re.search(r'try again in\s+(\d+(?:\.\d+)?)\s*s', error_lower)
    if match:
        return float(match.group(1))
    match = re.search(r'please try again in\s+(\d+(?:\.\d+)?)\s*(?:m|min)', error_lower)
    if match:
        return float(match.group(1)) * 60.0
    match = re.search(r'please try again in\s+(\d+(?:\.\d+)?)\s*s', error_lower)
    if match:
        return float(match.group(1))
    return None


def is_daily_rate_limit(error_str: str) -> bool:
    """True if this is a per-day limit (TPD/RPD) that should circuit-break."""
    error_lower = error_str.lower()
    compact = error_lower.replace("_", "").replace("-", "")
    if "perminute" in compact:
        # quotaId like GenerateRequestsPerMinute... beats FreeTier wording
        return False
    return (
        "tokens per day" in error_lower
        or "requests per day" in error_lower
        or "perday" in compact
        or "tpd" in error_lower
        or "rpd" in error_lower
        or "per day" in error_lower
        or "daily" in error_lower
    )


def is_per_minute_rate_limit(error_str: str, retry_after: Optional[float] = None) -> bool:
    """True if this is a TPM/RPM limit that should wait-and-retry."""
    if is_daily_rate_limit(error_str):
        return False
    error_lower = error_str.lower()
    compact = error_lower.replace("_", "").replace("-", "")
    if (
        "tokens per minute" in error_lower
        or "requests per minute" in error_lower
        or "tpm" in error_lower
        or "rpm" in error_lower
        or "per minute" in error_lower
        or "perminute" in compact
    ):
        return True
    # Gemini free-tier RPM often only sends RESOURCE_EXHAUSTED + retryDelay ~58s.
    if retry_after is not None and 0 < retry_after <= TPM_RETRY_AFTER_MAX:
        return True
    return False


def _pace_gemini_calls() -> None:
    """Client-side spacing so Gemini stays under free-tier ~15 RPM."""
    global _gemini_last_call_at
    now = time.time()
    wait = GEMINI_MIN_INTERVAL_SECONDS - (now - _gemini_last_call_at)
    if _gemini_last_call_at > 0 and wait > 0:
        time.sleep(wait)
    _gemini_last_call_at = time.time()


def _messages_need_gemini_restart(messages: List[Dict[str, Any]]) -> bool:
    """True when history has tool turns without Gemini thought_signature."""
    return any(
        m.get("tool_calls") and not any(
            tc.get("extra_content", {}).get("google", {}).get("thought_signature")
            for tc in m["tool_calls"]
        )
        for m in messages
    )


def _truncate_to_task_messages(messages: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """Keep system + first user turn so a specialist can restart on Gemini."""
    return [m for m in messages if m.get("role") in ("system", "user")][:2]


def is_thought_signature_error(error_str: str) -> bool:
    """Gemini 400 when prior tool calls lack thought_signature (cross-provider)."""
    lower = error_str.lower()
    return "thought_signature" in lower or "function call is missing a thought" in lower


def is_model_not_found_error(error_str: str) -> bool:
    """Check if error indicates model not found (404)."""
    return "404" in error_str or "model_not_found" in error_str.lower() or "does not exist" in error_str.lower()


def is_tool_parse_error(error_str: str) -> bool:
    """Check if error indicates tool call parse failure (400)."""
    error_lower = error_str.lower()
    return (
        "400" in error_str and (
            "parsing failed" in error_lower or
            "parse tool call" in error_lower or
            "tool call validation" in error_lower or
            "could not be parsed" in error_lower or
            "failed to parse" in error_lower or
            "tool_use_failed" in error_lower or
            "tool use failed" in error_lower or
            "json" in error_lower
        )
    ) or "tool_use_failed" in error_lower


def is_rate_limit_error(error_str: str) -> bool:
    """Check if error indicates rate limit."""
    return "429" in error_str or "rate" in error_str.lower() or "tokens per day" in error_str.lower()


def is_timeout_error(error_str: str) -> bool:
    """Check if error indicates timeout."""
    return "timeout" in error_str.lower() or "timed out" in error_str.lower()


def _prompt_summary_from_messages(messages: List[Dict[str, Any]]) -> str:
    """Build a prompt summary that includes the last user/tool message."""
    last_relevant = ""
    for msg in reversed(messages):
        role = msg.get("role", "")
        if role in ("user", "tool"):
            content = msg.get("content") or ""
            if isinstance(content, str) and content.strip():
                last_relevant = f"[{role}] {content}"
                break
    
    full = json.dumps(messages, ensure_ascii=False)
    if last_relevant:
        # Prefer showing the last user/tool content (where UNTRUSTED email appears)
        combined = last_relevant[:1800]
        if len(last_relevant) > 1800:
            combined += "..."
        return combined
    return full[:500] + ("..." if len(full) > 500 else "")


def call_single_model(
    client,
    model: str,
    messages: List[Dict[str, Any]],
    agent_name: str,
    tools: Optional[List[Dict[str, Any]]] = None,
    temperature: float = 0.0,
    max_tokens: int = 2048,
    is_gemini: bool = False,
) -> Dict[str, Any]:
    """Call a single model once (no internal retries)."""
    logger = get_logger()
    # A Groq tool turn has no Gemini signature. Restart that specialist from
    # its task when crossing providers, so Gemini can request its own evidence.
    restart = is_gemini and _messages_need_gemini_restart(messages)
    if restart:
        messages = _truncate_to_task_messages(messages)
    prompt_text = _prompt_summary_from_messages(messages)
    
    start_time = time.time()
    try:
        kwargs = {
            "model": model,
            "messages": messages,
            "temperature": temperature,
            "max_tokens": max_tokens,
        }
        # Keep opaque Gemini continuation metadata on its own provider.
        if not is_gemini and any(m.get("tool_calls") for m in messages):
            kwargs["messages"] = [
                {**m, "tool_calls": [
                    {k: v for k, v in tc.items() if k != "extra_content"}
                    for tc in m["tool_calls"]
                ]} if m.get("tool_calls") else m
                for m in messages
            ]
        # Gemini OpenAI-compatible endpoint supports tools + tool_choice
        if tools:
            kwargs["tools"] = tools
            kwargs["tool_choice"] = "required"

        if is_gemini:
            _pace_gemini_calls()
        
        response = client.chat.completions.create(**kwargs)
        latency_ms = (time.time() - start_time) * 1000
        
        choice = response.choices[0]
        content = choice.message.content or ""
        tool_calls_raw = getattr(choice.message, 'tool_calls', None) or []
        
        tool_calls = []
        for i, tc in enumerate(tool_calls_raw):
            fn = getattr(tc, "function", None)
            name = getattr(fn, "name", None) if fn is not None else getattr(tc, "name", None)
            args = getattr(fn, "arguments", "{}") if fn is not None else getattr(tc, "arguments", "{}")
            if not isinstance(args, str):
                args = json.dumps(args)
            tool_calls.append({
                "id": getattr(tc, "id", None) or f"call_{i}",
                "name": name,
                "arguments": args,
            })
        
            extra = getattr(tc, "extra_content", None)
            if is_gemini and isinstance(extra, dict):
                tool_calls[-1]["extra_content"] = extra

        tokens_in = response.usage.prompt_tokens if response.usage else None
        tokens_out = response.usage.completion_tokens if response.usage else None
        
        if logger:
            logger.log_call(
                agent=agent_name,
                model=model,
                prompt=prompt_text,
                response=content[:200],
                tokens_in=tokens_in,
                tokens_out=tokens_out,
                latency_ms=latency_ms,
                tool_calls=[tc["name"] for tc in tool_calls] if tool_calls else None,
                retry_count=0,
            )
        
        _model_success_counts[model] = _model_success_counts.get(model, 0) + 1
        
        return {
            "content": content,
            "restart_history": restart,
            "tool_calls": tool_calls,
            "tokens_in": tokens_in,
            "tokens_out": tokens_out,
        }
        
    except Exception as e:
        latency_ms = (time.time() - start_time) * 1000
        error_str = str(e)
        
        if logger:
            logger.log_call(
                agent=agent_name,
                model=model,
                prompt=prompt_text,
                response="",
                latency_ms=latency_ms,
                error=error_str[:200],
                retry_count=0,
            )
        
        if is_model_not_found_error(error_str):
            raise ModelNotFoundError(f"Model {model} not found") from e
        
        if is_thought_signature_error(error_str):
            raise ToolParseError(
                f"Missing thought_signature on {model}: {error_str[:120]}"
            ) from e

        if is_tool_parse_error(error_str):
            raise ToolParseError(f"Tool parse error on {model}: {error_str[:120]}") from e
        
        if is_rate_limit_error(error_str):
            retry_after = parse_retry_after(error_str)
            raise RateLimitError(
                error_str,
                retry_after=retry_after,
                is_daily=is_daily_rate_limit(error_str),
            ) from e
        
        if is_timeout_error(error_str):
            raise TimeoutError(error_str) from e
        
        raise ModelUnavailableError(error_str) from e


def _get_client(provider: str):
    if provider == "groq":
        return get_groq_client(), False
    return get_gemini_client(), True


def call_llm(
    model: str,
    messages: List[Dict[str, Any]],
    agent_name: str,
    tools: Optional[List[Dict[str, Any]]] = None,
    tool_choice: Optional[str] = None,
    temperature: float = 0.0,
    max_tokens: int = 2048,
) -> Dict[str, Any]:
    """
    Call the LLM with fallback chain and circuit breaker.
    
    - TPM/RPM 429: sleep Retry-After / Gemini retryDelay (<=65s) and retry same model
    - TPD/RPD 429: circuit-break for the rest of the run
    - Cross-provider Gemini thought_signature 400: restart conversation on Gemini
    - 400 tool_use_failed: retry once with corrective message, then fall back
    """
    logger = get_logger()
    
    models_to_try = [
        ("groq", model),
        ("groq", FALLBACK_MODEL_1),
        ("groq", FALLBACK_MODEL_2),
    ]
    if GEMINI_API_KEY:
        models_to_try.append(("gemini", GEMINI_MODEL))
    
    seen = set()
    unique_models = []
    for pm in models_to_try:
        if pm[1] not in seen:
            seen.add(pm[1])
            unique_models.append(pm)
    
    last_error = None
    previous_model = None
    
    for provider, current_model in unique_models:
        if is_model_circuit_broken(current_model):
            reason = _circuit_breaker[current_model]
            if logger and previous_model is None:
                logger.log_fallback(
                    from_model=current_model,
                    to_model="(skipped - circuit broken)",
                    reason=f"Circuit breaker: {reason}",
                    agent=agent_name,
                    case_id=_current_case_id,
                )
            continue
        
        active_messages = messages
        try:
            client, is_gemini = _get_client(provider)
            if is_gemini and _messages_need_gemini_restart(active_messages):
                active_messages = _truncate_to_task_messages(active_messages)
            
            result = call_single_model(
                client=client,
                model=current_model,
                messages=active_messages,
                agent_name=agent_name,
                tools=tools,
                temperature=temperature,
                max_tokens=max_tokens,
                is_gemini=is_gemini,
            )
            if is_gemini and active_messages is not messages:
                result = {**result, "restart_history": True}
            return result
            
        except ModelNotFoundError as e:
            trip_circuit_breaker(current_model, "404 model_not_found")
            if logger:
                logger.log_fallback(
                    from_model=current_model,
                    to_model="(next in chain)",
                    reason="404 model_not_found",
                    agent=agent_name,
                    case_id=_current_case_id,
                )
            previous_model = current_model
            last_error = e
            continue
            
        except ToolParseError as e:
            client, is_gemini = _get_client(provider)
            # Cross-provider tool history: restart specialist on Gemini once.
            if is_gemini and is_thought_signature_error(str(e)):
                restarted = _truncate_to_task_messages(messages)
                try:
                    result = call_single_model(
                        client=client,
                        model=current_model,
                        messages=restarted,
                        agent_name=agent_name,
                        tools=tools,
                        temperature=temperature,
                        max_tokens=max_tokens,
                        is_gemini=True,
                    )
                    return {**result, "restart_history": True}
                except Exception as restart_err:
                    if logger:
                        logger.log_fallback(
                            from_model=current_model,
                            to_model="(next in chain)",
                            reason=f"thought_signature restart failed: {type(restart_err).__name__}",
                            agent=agent_name,
                            case_id=_current_case_id,
                        )
                    previous_model = current_model
                    last_error = e
                    continue

            # Retry once on same model with a corrective nudge
            corrective = list(active_messages) + [{
                "role": "user",
                "content": "You must respond by calling report_findings (or the required tool). Do not reply with plain text.",
            }]
            try:
                result = call_single_model(
                    client=client,
                    model=current_model,
                    messages=corrective,
                    agent_name=agent_name,
                    tools=tools,
                    temperature=temperature,
                    max_tokens=max_tokens,
                    is_gemini=is_gemini,
                )
                if is_gemini and active_messages is not messages:
                    result = {**result, "restart_history": True}
                return result
            except Exception as retry_err:
                if logger:
                    logger.log_fallback(
                        from_model=current_model,
                        to_model="(next in chain)",
                        reason=f"400 tool_parse_error after corrective retry: {type(retry_err).__name__}",
                        agent=agent_name,
                        case_id=_current_case_id,
                    )
                previous_model = current_model
                last_error = e
                continue
            
        except RateLimitError as e:
            retry_after = e.retry_after
            if retry_after is None and is_per_minute_rate_limit(str(e), None):
                # Gemini sometimes omits RetryInfo; wait one RPM window.
                retry_after = min(60.0, TPM_RETRY_AFTER_MAX)
            can_wait = (
                not e.is_daily
                and not is_daily_rate_limit(str(e))
                and is_per_minute_rate_limit(str(e), retry_after)
                and retry_after is not None
                and 0 < retry_after <= TPM_RETRY_AFTER_MAX
            )
            
            if can_wait:
                wait_s = float(retry_after)
                if logger:
                    logger.log_rate_limit_wait(
                        model=current_model,
                        seconds=wait_s,
                        agent=agent_name,
                        case_id=_current_case_id,
                        reason=str(e)[:200],
                    )
                time.sleep(wait_s)
                try:
                    client, is_gemini = _get_client(provider)
                    retry_messages = active_messages
                    if is_gemini and _messages_need_gemini_restart(retry_messages):
                        retry_messages = _truncate_to_task_messages(retry_messages)
                    result = call_single_model(
                        client=client,
                        model=current_model,
                        messages=retry_messages,
                        agent_name=agent_name,
                        tools=tools,
                        temperature=temperature,
                        max_tokens=max_tokens,
                        is_gemini=is_gemini,
                    )
                    if is_gemini and retry_messages is not messages:
                        result = {**result, "restart_history": True}
                    return result
                except RateLimitError as e2:
                    # Second failure: if still per-minute, fall through to next model
                    # without circuit-breaking unless daily
                    if e2.is_daily or is_daily_rate_limit(str(e2)):
                        trip_circuit_breaker(current_model, "429 tokens_per_day")
                    if logger:
                        logger.log_fallback(
                            from_model=current_model,
                            to_model="(next in chain)",
                            reason=f"429 after wait retry (retry_after={e2.retry_after})",
                            agent=agent_name,
                            case_id=_current_case_id,
                        )
                    previous_model = current_model
                    last_error = e2
                    continue
                except Exception as e2:
                    if logger:
                        logger.log_fallback(
                            from_model=current_model,
                            to_model="(next in chain)",
                            reason=f"retry after TPM wait failed: {type(e2).__name__}",
                            agent=agent_name,
                            case_id=_current_case_id,
                        )
                    previous_model = current_model
                    last_error = e2
                    continue
            
            # Daily limit or unrecoverable rate limit → circuit break
            trip_circuit_breaker(
                current_model,
                "429 tokens_per_day" if (e.is_daily or is_daily_rate_limit(str(e))) else "429 rate_limit",
            )
            if logger:
                logger.log_fallback(
                    from_model=current_model,
                    to_model="(next in chain)",
                    reason=f"429 rate_limit (daily={e.is_daily}, retry_after={retry_after})",
                    agent=agent_name,
                    case_id=_current_case_id,
                )
            previous_model = current_model
            last_error = e
            continue
            
        except (TimeoutError, ModelUnavailableError, LLMError) as e:
            if logger:
                logger.log_fallback(
                    from_model=current_model,
                    to_model="(next in chain)",
                    reason=str(type(e).__name__),
                    agent=agent_name,
                    case_id=_current_case_id,
                )
            previous_model = current_model
            last_error = e
            continue
        
        except ValueError as e:
            if "API_KEY not set" in str(e) or "Gemini key or base URL missing" in str(e):
                continue
            raise
    
    raise LLMError(f"All models failed. Last: {last_error}")


def parse_tool_arguments(arguments: str) -> dict:
    """Parse tool call arguments from JSON string."""
    try:
        return json.loads(arguments)
    except json.JSONDecodeError:
        return {}
