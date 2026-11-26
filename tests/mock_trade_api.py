#!/usr/bin/env python3
"""
Project 10 Lightweight Mock Trade API Sidecar (Port 8110, 100% Python stdlib).

Used ONLY when `source_mode = 'mock'` (deterministic Section 232 variance verification
in Scenario 2 and simulated HTTP 403 error-trigger testing in Scenario 5).
Scenario 1 (`source_mode = 'live'`) hits the REAL U.S. Federal Register JSON API and
REAL USITC Harmonized Tariff Schedule REST API directly!
"""

import json
import os
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlparse

PORT = int(os.environ.get("PORT", "8110"))
FIXTURE_PATH = os.environ.get(
    "FIXTURE_PATH",
    os.path.join(os.path.dirname(os.path.abspath(__file__)), "fixtures", "section_232_fixture.json"),
)

STATE_LOCK = threading.Lock()
STATE = {"mode": "normal"}

MOCK_USITC_ROWS = [
    {
        "htsno": "7318.15.20",
        "indent": "2",
        "description": "Bolts and bolts and their nuts or washers entered or exported in the same shipment",
        "general": "Free",
        "special": "",
        "other": "3.5%",
    },
    {
        "htsno": "7318.15.2030",
        "indent": "4",
        "description": "Having shanks or threads with a diameter of 6 mm or more, of alloy steel",
        "general": "Free",
        "special": "",
        "other": "3.5%",
    },
    {
        "htsno": "8481.80.90",
        "indent": "2",
        "description": "Taps, cocks, valves and similar appliances; other",
        "general": "2%",
        "special": "Free (A,AU,BH,CL,CO,D,E,IL,JO,KR,MA,OM,P,PA,PE,S,SG)",
        "other": "35%",
    },
    {
        "htsno": "8481.80.9050",
        "indent": "4",
        "description": "Other industrial ball valves",
        "general": "2%",
        "special": "Free (A,AU,BH,CL,CO,D,E,IL,JO,KR,MA,OM,P,PA,PE,S,SG)",
        "other": "35%",
    },
    {
        "htsno": "8504.40.9550",
        "indent": "4",
        "description": "Static converters; other industrial DC-DC power supplies",
        "general": "Free",
        "special": "",
        "other": "35%",
    },
]


def load_fedreg_fixture():
    candidates = [
        FIXTURE_PATH,
        "/app/fixtures/section_232_fixture.json",
        os.path.join(os.path.dirname(os.path.abspath(__file__)), "fixtures", "section_232_fixture.json"),
    ]
    for path in candidates:
        if os.path.exists(path):
            with open(path, "r", encoding="utf-8") as fh:
                return json.load(fh)
    return {"count": 0, "results": []}


class MockTradeHandler(BaseHTTPRequestHandler):
    def _send_json(self, status_code: int, payload):
        body = json.dumps(payload).encode("utf-8")
        self.send_response(status_code)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, fmt, *args):
        print(f"[proj10-mock-trade] {self.address_string()} - {fmt % args}", flush=True)

    def do_GET(self):
        parsed = urlparse(self.path)
        path = parsed.path
        qs = parse_qs(parsed.query)

        if path == "/health":
            with STATE_LOCK:
                mode = STATE["mode"]
            return self._send_json(
                200,
                {"status": "ok", "service": "proj10-mock-trade", "mode": mode},
            )

        if path == "/admin/mode":
            with STATE_LOCK:
                mode = STATE["mode"]
            return self._send_json(200, {"ok": True, "mode": mode})

        if path == "/api/v1/documents.json":
            with STATE_LOCK:
                mode = STATE["mode"]
            if mode == "force_403":
                return self._send_json(
                    403,
                    {
                        "error": "forbidden",
                        "status": 403,
                        "message": "Simulated Federal Register API HTTP 403 Forbidden WAF/rate block",
                    },
                )
            if mode == "force_503":
                return self._send_json(
                    503,
                    {
                        "error": "service_unavailable",
                        "status": 503,
                        "message": "Simulated Federal Register API HTTP 503 Service Unavailable",
                    },
                )
            fixture = load_fedreg_fixture()
            return self._send_json(200, fixture)

        if path == "/reststop/search":
            with STATE_LOCK:
                mode = STATE["mode"]
            if mode == "force_403":
                return self._send_json(
                    403,
                    {
                        "error": "forbidden",
                        "status": 403,
                        "message": "Simulated USITC HTS REST API HTTP 403 Forbidden block",
                    },
                )
            if mode == "force_503":
                return self._send_json(
                    503,
                    {
                        "error": "service_unavailable",
                        "status": 503,
                        "message": "Simulated USITC HTS REST API HTTP 503 Service Unavailable",
                    },
                )
            keyword = (qs.get("keyword", [""])[0] or "").strip()
            if keyword:
                clean_kw = keyword.replace(".", "")
                matched = [
                    row
                    for row in MOCK_USITC_ROWS
                    if clean_kw in row["htsno"].replace(".", "")
                    or (len(clean_kw) >= 6 and row["htsno"].replace(".", "").startswith(clean_kw[:6]))
                ]
                return self._send_json(200, matched)
            return self._send_json(200, MOCK_USITC_ROWS)

        return self._send_json(404, {"error": "not_found", "path": path})

    def do_POST(self):
        parsed = urlparse(self.path)
        if parsed.path == "/admin/mode":
            length = int(self.headers.get("Content-Length", "0") or "0")
            raw = self.rfile.read(length) if length > 0 else b"{}"
            try:
                data = json.loads(raw.decode("utf-8"))
            except Exception:
                return self._send_json(400, {"ok": False, "error": "invalid_json"})
            mode = str(data.get("mode", "normal")).strip().lower()
            if mode not in ("normal", "force_403", "force_503"):
                return self._send_json(
                    400,
                    {"ok": False, "error": "invalid_mode", "allowed": ["normal", "force_403", "force_503"]},
                )
            with STATE_LOCK:
                STATE["mode"] = mode
                current_mode = STATE["mode"]
            return self._send_json(200, {"ok": True, "mode": current_mode})

        return self._send_json(404, {"error": "not_found", "path": parsed.path})


if __name__ == "__main__":
    server = ThreadingHTTPServer(("0.0.0.0", PORT), MockTradeHandler)
    with STATE_LOCK:
        initial_mode = STATE["mode"]
    print(f"[proj10-mock-trade] Listening on 0.0.0.0:{PORT} (mode={initial_mode})", flush=True)
    server.serve_forever()
