import json
from http.client import HTTPConnection
from threading import Thread

import pytest

from app import desk
from app.tools import mock_system as erp


@pytest.fixture
def local_desk(tmp_path, monkeypatch):
    monkeypatch.setattr(erp, "DATA_DIR", tmp_path)
    server = desk.HTTPServer(("127.0.0.1", 0), desk.Desk)
    host = f"127.0.0.1:{server.server_port}"
    monkeypatch.setattr(desk, "HOST", host)
    thread = Thread(target=server.serve_forever, args=(0.02,), daemon=True)
    thread.start()

    def send(method, path, payload=None, origin="http://" + host):
        client = HTTPConnection(host, timeout=2)
        client.request(method, path, json.dumps(payload) if payload else None,
                       {"Origin": origin, "Content-Type": "application/json"})
        response = client.getresponse()
        body = response.read()
        client.close()
        return response.status, body

    yield send
    server.shutdown()
    server.server_close()
    thread.join()


@pytest.mark.parametrize("action", ["approve", "reject"])
def test_manager_decision_once(local_desk, action):
    invoice = "INV-20041"
    result = desk.OrchestratorAgent(False).process_invoice(invoice, "UC1-S02", "desk-test")
    erp.write_pending_approval(invoice, result.decision, result.reason_code, result.amount, result.model_dump())
    status, queue = local_desk("GET", "/api/queue")
    assert status == 200 and json.loads(queue)[0]["id"] == invoice
    path = "/api/decision"
    request = dict(id=invoice, action=action, trace="desk-test")
    assert local_desk("POST", path, request, "https://example.com")[0] == 403
    assert local_desk("POST", path, dict(request, trace="stale"))[0] == 409
    assert local_desk("POST", path, request)[0] == 200
    assert local_desk("POST", path, request)[0] == 409
    folder = erp.get_mock_system_dir()
    assert (folder / "erp_payment_status.jsonl").exists() == (action == "approve")
    assert (folder / "outbox/INV-20041.md").exists() == (action == "approve")
    assert len(erp._read_jsonl(folder / "approval_log.jsonl")) == 1


def test_missing_record_does_not_break_queue(local_desk):
    erp.write_pending_approval("INV-99999", "escalate", "UNKNOWN_PO", None, {"trace_id":"missing"})
    status, body = local_desk("GET", "/api/queue")
    assert status == 200 and json.loads(body)[0]["items"] == []
