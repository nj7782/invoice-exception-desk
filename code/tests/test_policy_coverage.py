import json
from unittest.mock import patch
import pytest
from app.agents.orchestrator import OrchestratorAgent
from app.tools.database import ToolError


@pytest.mark.parametrize("invoice,reason", [
    ("INV-20041", "QTY_SHORT"), ("INV-28126", "DUPLICATE"),
    ("INV-26894", "GST_MISMATCH"), ("INV-27525", "PRICE_VARIANCE"),
    ("INV-23146", "UNKNOWN_PO"), ("INV-27967", "MISSING_GRN"),
])
def test_empty_model_plan_cannot_waive_required_checks(invoice, reason):
    proposal = dict(run_fraud=False, run_grn=False, run_price=False, run_gst=False)
    response = {"tool_calls": [{"name": "select_specialists", "arguments": json.dumps(proposal)}]}
    with patch("app.agents.orchestrator.call_llm", return_value=response), \
            patch("app.agents.base.call_llm", return_value={"tool_calls": []}):
        result = OrchestratorAgent().process_invoice(invoice, "UC1-S02", "test")
    assert result.reason_code == reason
    assert result.decision != "pay" and result.needs_human


def test_recovered_error_does_not_revert_to_pay():
    agent = OrchestratorAgent(False)
    with patch.object(agent.specialists["gst_validator"], "run", side_effect=ToolError("timeout")):
        result = agent.process_invoice("INV-21834", "UC1-S01", "test")
    assert result.decision == "escalate" and result.needs_human


def test_model_must_retry_unsubstantiated_fraud():
    agent = OrchestratorAgent()
    specialist = agent.specialists["fraud_detector"]
    data = agent.gather_invoice_data("INV-21834")
    def report(codes):
        return {"content": "", "tool_calls": [{"id": "t", "name": "report_findings",
                "arguments": json.dumps({"reason_codes": codes, "citations": [], "issues": []})}]}
    with patch("app.agents.base.call_llm", side_effect=[report(["DUPLICATE"]), report([])]) as llm:
        result = specialist.run_with_llm(data)
    assert llm.call_count == 2 and not result.reason_codes
    assert result.details["llm_verified"]


@pytest.mark.parametrize("invoice,decision,approval", [
    ("INV-21834", "pay", False),
    ("INV-20007", "pay", True),
    ("INV-20041", "hold", True),
    ("INV-28126", "escalate", True),
])
def test_planner_outage_still_requires_verified_evidence(invoice, decision, approval):
    from app.llm_client import RateLimitError
    agent = OrchestratorAgent()
    with patch("app.agents.orchestrator.call_llm", side_effect=RateLimitError("quota")):
        result = agent.process_invoice(invoice, "UC1-S01", "test")
    assert agent.deterministic_fallback
    assert (result.decision, result.needs_human) == (decision, approval)


def test_missing_specialist_evidence_blocks_payment():
    agent = OrchestratorAgent(False)
    with patch.object(agent, "run_specialists", return_value=[]):
        result = agent.process_invoice("INV-21834", "UC1-S01", "test")
    assert result.decision == "escalate" and result.needs_human


def test_gemini_continuation_stays_on_its_provider():
    from unittest.mock import Mock
    from openai.types.chat import ChatCompletionMessageToolCall
    from app import llm_client
    extra = {"google": {"thought_signature": "opaque-test-value"}}
    raw = ChatCompletionMessageToolCall(id="call1", type="function", extra_content=extra,
        function={"name": "report_findings", "arguments": '{"reason_codes":["DUPLICATE"],"citations":[]}'})
    client = Mock()
    response = client.chat.completions.create.return_value
    response.usage = None
    response.choices = [Mock(message=Mock(content="", tool_calls=[raw]))]
    agent = OrchestratorAgent()
    data = agent.gather_invoice_data("INV-21834")
    def send(**kwargs):
        return llm_client.call_single_model(client, is_gemini=True, **kwargs)
    with patch("app.agents.base.call_llm", side_effect=send), patch.dict(llm_client._model_success_counts, {}):
        agent.specialists["fraud_detector"].run_with_llm(data)
        messages = client.chat.completions.create.call_args.kwargs["messages"]
        assert messages[2]["tool_calls"][0]["extra_content"] == extra
        llm_client.call_single_model(client, "other", messages, "test")
        outbound = client.chat.completions.create.call_args.kwargs["messages"]
        assert "extra_content" not in outbound[2]["tool_calls"][0]


def test_provider_switch_restarts_unsigned_tool_history():
    from unittest.mock import Mock
    from app import llm_client
    client = Mock()
    response = client.chat.completions.create.return_value
    response.usage = None
    response.choices = [Mock(message=Mock(content="", tool_calls=[]))]
    history = [
        {"role": "system", "content": "Verify receipts"},
        {"role": "user", "content": "Check INV-20041"},
        {"role": "assistant", "tool_calls": [{"id": "groq-1", "function": {}}]},
        {"role": "tool", "tool_call_id": "groq-1", "content": "old result"},
    ]
    with patch.dict(llm_client._model_success_counts, {}):
        result = llm_client.call_single_model(client, "gemini", history, "test", is_gemini=True)
    assert result["restart_history"]
    assert client.chat.completions.create.call_args.kwargs["messages"] == history[:2]
    assert len(history) == 4
