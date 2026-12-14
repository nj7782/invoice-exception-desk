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


def present(invoice_id, result, status):
    data = OrchestratorAgent(False).gather_invoice_data(invoice_id)
    if not data:
        return dict(agents=None, id=invoice_id, vendor="Source record unavailable",
                    po="unavailable", date="", status=status, result=result, items=[])
    invoice = data["invoice"]
    vendor_name = data["vendor"].name if data["vendor"] else invoice.vendor_id
    agents = None
    trace = Path(result["trace_id"]).name
    for entry in erp._read_jsonl(LOG_DIR / f"{trace}.jsonl"):
        if entry.get("tool_name") == "execution_plan":
            agents = json.loads(entry["result"])["completed"]
    return dict(id=invoice_id, vendor=vendor_name, po=invoice.po_id,
                date=invoice.invoice_date, status=status, result=result,
                items=[line.model_dump() for line in data["invoice_lines"]], agents=agents)


def export():
    rows = []
    for file in sorted((CODE_DIR / "tests/cases").glob("*.json")):
        case = json.loads(file.read_text())
        invoice_id = case["input"]["invoice_id"]
        agent = OrchestratorAgent(False)
        result = agent.process_invoice(invoice_id, case["case_id"], "demo-" + case["case_id"])
        row = present(invoice_id, result.model_dump(), "pending" if result.needs_human else "automatic")
        row["agents"] = agent.specialists_run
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
