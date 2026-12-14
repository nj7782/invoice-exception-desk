"""Local single-user approval desk and static demo exporter."""
import json
import sys
from pathlib import Path
from http.server import HTTPServer, BaseHTTPRequestHandler
from urllib.parse import urlsplit

from app.agents.orchestrator import OrchestratorAgent
from app.config import CODE_DIR, LOG_DIR
from app.tools import mock_system as erp

WEB = CODE_DIR / "web"
HOST = "127.0.0.1:8787"


def _trace_agent_summary(trace_id):
    """Build per-agent model labels and fallback flags from the run log."""
    agents = None
    models_by_agent = {}
    deterministic_agents = set()
    planner_deterministic = False
    for entry in erp._read_jsonl(LOG_DIR / f"{Path(trace_id).name}.jsonl"):
        agent = entry.get("agent") or ""
        if entry.get("tool_name") == "execution_plan":
            try:
                agents = json.loads(entry["result"]).get("completed")
            except (TypeError, json.JSONDecodeError):
                pass
        model = entry.get("model")
        if agent and model and not entry.get("error"):
            used = models_by_agent.setdefault(agent, [])
            if model not in used:
                used.append(model)
        error = (entry.get("error") or "").lower()
        if agent and (
            "falling back to deterministic" in error
            or "using deterministic" in error
            or "llm mode failed" in error
        ):
            deterministic_agents.add(agent)
        if "using deterministic fallback for entire run" in error:
            planner_deterministic = True
        if entry.get("event") == "error" and "llm planning failed" in error:
            planner_deterministic = True
    return agents, models_by_agent, deterministic_agents, planner_deterministic


def present(invoice_id, result, status):
    data = OrchestratorAgent(False).gather_invoice_data(invoice_id)
    if not data:
        return dict(agents=None, agent_models={}, agent_modes={}, id=invoice_id,
                    vendor="Source record unavailable", po="unavailable", date="",
                    status=status, result=result, items=[], run_label="No source records")
    invoice = data["invoice"]
    vendor_name = data["vendor"].name if data["vendor"] else invoice.vendor_id
    agents, models_by_agent, deterministic_agents, planner_deterministic = _trace_agent_summary(
        result.get("trace_id", "")
    )
    other_reasons = result.get("other_reasons") or []
    if "deterministic_fallback" in other_reasons:
        planner_deterministic = True
    agent_modes = {}
    for name in agents or []:
        if name in models_by_agent:
            agent_modes[name] = ", ".join(models_by_agent[name])
            if name in deterministic_agents:
                agent_modes[name] += " · then deterministic fallback"
        elif name in deterministic_agents or planner_deterministic:
            agent_modes[name] = "deterministic fallback"
        else:
            agent_modes[name] = "no model calls recorded"
    orch_models = models_by_agent.get("orchestrator") or []
    if planner_deterministic and not orch_models:
        run_label = "Planner: deterministic fallback"
    elif orch_models:
        run_label = "Planner models: " + ", ".join(orch_models)
        if planner_deterministic:
            run_label += " · planner later used deterministic fallback"
    elif agents is None:
        run_label = "Open the local run log for this trace"
    else:
        run_label = "Model calls recorded in the run log"
    case_id = result.get("case_id") or ""
    if case_id:
        run_label = f"{run_label} · {case_id}"
    return dict(
        id=invoice_id,
        vendor=vendor_name,
        po=invoice.po_id,
        date=invoice.invoice_date,
        status=status,
        result=result,
        items=[line.model_dump() for line in data["invoice_lines"]],
        agents=agents,
        agent_models=models_by_agent,
        agent_modes=agent_modes,
        run_label=run_label,
    )


def export():
    rows = []
    for file in sorted((CODE_DIR / "tests/cases").glob("*.json")):
        case = json.loads(file.read_text())
        invoice_id = case["input"]["invoice_id"]
        agent = OrchestratorAgent(False)
        result = agent.process_invoice(invoice_id, case["case_id"], "demo-" + case["case_id"])
        row = present(invoice_id, result.model_dump(), "pending" if result.needs_human else "automatic")
        row["agents"] = agent.specialists_run
        # Exporter always runs without model keys.
        row["agent_modes"] = {name: "deterministic fallback" for name in agent.specialists_run}
        row["run_label"] = f"Deterministic export · {case['case_id']}"
        rows.append(row)
    (WEB / "demo.json").write_text(json.dumps(rows, ensure_ascii=False, indent=2) + "\n")


class Desk(BaseHTTPRequestHandler):
    def reply(self, body, mime="application/json", status=200):
        self.send_response(status)
        self.send_header("Content-Type", mime + "; charset=utf-8")
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Frame-Options", "DENY")
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):
        path = urlsplit(self.path).path
        if self.headers.get("Host") != HOST:
            return self.send_error(403)
        if path == "/api/queue":
            records = erp._read_jsonl(erp.get_mock_system_dir() / "pending_approvals.jsonl")
            rows = [present(r["invoice_id"], r["result"], r["status"]) for r in records]
            return self.reply(json.dumps(rows).encode())
        files = {"/": ("index.html", "text/html"), "/desk.css": ("desk.css", "text/css"),
                 "/desk.js": ("desk.js", "text/javascript")}
        if path not in files:
            return self.send_error(404)
        name, mime = files[path]
        body = (WEB / name).read_bytes().replace(b'data-mode="demo"', b'data-mode="local"')
        self.reply(body, mime)

    def do_POST(self):
        if (self.path != "/api/decision" or self.headers.get("Host") != HOST
                or self.headers.get("Origin") != "http://" + HOST
                or self.headers.get("Content-Type") != "application/json"):
            return self.send_error(403)
        try:
            size = int(self.headers.get("Content-Length", "0"))
            if not 0 < size <= 1024:
                raise ValueError()
            payload = json.loads(self.rfile.read(size))
            invoice, action, trace = (payload[k] for k in ("id", "action", "trace"))
            if action not in ("approve", "reject"):
                raise ValueError()
        except (KeyError, ValueError, TypeError):
            return self.send_error(400)
        entry = erp.get_pending_approval(invoice)
        if not entry or trace != entry["result"]["trace_id"]:
            return self.send_error(409)
        if not erp.approve_pending(invoice, action, "local-manager"):
            return self.send_error(409)
        self.reply(b'{"ok":true}')


if __name__ == "__main__":
    if sys.argv[1:] == ["--export"]:
        export()
    else:
        print(f"Open http://{HOST}", flush=True)
        HTTPServer(("127.0.0.1", 8787), Desk).serve_forever()
