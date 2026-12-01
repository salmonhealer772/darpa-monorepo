"""DARPA pipeline status endpoint.

Reads the newest run in ``darpa_ops.dq_results`` (via the ``v_current_status`` view) and answers
the only question anyone actually asks: "is the pipeline working right now?"

    GET /status   -> JSON signal (signal, ok/degraded/down, age, counts, reason, per-check rows)
                     HTTP 200 for OK / DEGRADED, HTTP 503 for DOWN (so `curl -f` and any
                     uptime checker work without parsing anything)
    GET /         -> one-line plain-text verdict, for humans and `curl` in a terminal
    GET /checks   -> the per-check array on its own
    GET /healthz  -> always 200 while this process is serving (liveness of the endpoint itself)

The signal is derived from data, not from loader exit codes, and the view returns DOWN when the
monitor itself has gone quiet (dead-man's switch), so a dead monitor cannot look healthy.

NO email, NO paging: the delivery mechanism is this endpoint.
"""

from __future__ import annotations

import json
import logging
import os
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

from google.cloud import bigquery

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
log = logging.getLogger("dq-status")

PROJECT = os.environ.get("GCP_PROJECT", "darpa-pipeline")
DATASET = os.environ.get("DQ_DATASET", "darpa_ops")
PORT = int(os.environ.get("PORT", "8088"))
CACHE_TTL = float(os.environ.get("STATUS_CACHE_SECONDS", "15"))

VIEW_SQL = f"""
SELECT run_ts, age_minutes, n_fail, n_warn, n_pass, n_info, n_error, n_critical_fail,
       status, reason, checks
FROM `{PROJECT}.{DATASET}.v_current_status`
"""

_lock = threading.Lock()
_cache: dict = {"at": 0.0, "payload": None}


def _fetch() -> dict:
    """Query the status view, with a short cache so a burst of hits is cheap."""
    now = time.time()
    with _lock:
        if _cache["payload"] is not None and now - _cache["at"] < CACHE_TTL:
            return _cache["payload"]

    try:
        client = bigquery.Client(project=PROJECT)
        rows = list(client.query(VIEW_SQL).result(timeout=30))
        if not rows:
            raise RuntimeError("status view returned no row")
        r = dict(rows[0])
        signal = str(r.get("status") or "DOWN").upper()
        payload = {
            "signal": signal,
            "ok": signal == "OK",
            "degraded": signal == "DEGRADED",
            "down": signal == "DOWN",
            "reason": r.get("reason"),
            "project": PROJECT,
            "dataset": DATASET,
            "run_ts": r["run_ts"].isoformat() if r.get("run_ts") else None,
            "age_minutes": r.get("age_minutes"),
            "counts": {
                "pass": r.get("n_pass", 0),
                "warn": r.get("n_warn", 0),
                "fail": r.get("n_fail", 0),
                "info": r.get("n_info", 0),
                "error": r.get("n_error", 0),
                "critical_fail": r.get("n_critical_fail", 0),
            },
            "checks": [dict(c) for c in (r.get("checks") or [])],
            "served_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(now)),
            "source": f"{PROJECT}.{DATASET}.dq_results",
        }
    except Exception as exc:  # noqa: BLE001 - the endpoint must always answer
        log.exception("status query failed")
        payload = {
            "signal": "DOWN",
            "ok": False,
            "degraded": False,
            "down": True,
            "reason": f"status query failed: {type(exc).__name__}: {exc}"[:500],
            "project": PROJECT,
            "dataset": DATASET,
            "run_ts": None,
            "age_minutes": None,
            "counts": {},
            "checks": [],
            "served_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(now)),
            "source": f"{PROJECT}.{DATASET}.dq_results",
        }

    with _lock:
        _cache["at"] = now
        _cache["payload"] = payload
    return payload


class Handler(BaseHTTPRequestHandler):
    server_version = "darpa-dq-status/1.0"

    def _send(self, code: int, body: bytes, ctype: str) -> None:
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self) -> None:  # noqa: N802 - stdlib naming
        path = self.path.split("?")[0].rstrip("/") or "/"

        if path == "/healthz":
            return self._send(200, b"ok\n", "text/plain; charset=utf-8")

        if path in ("/status", "/checks", "/"):
            payload = _fetch()
            if path == "/checks":
                body = json.dumps(payload["checks"], indent=2).encode()
                return self._send(200, body, "application/json")
            if path == "/":
                line = (f"{payload['signal']} - {payload['reason']} "
                        f"(run={payload['run_ts']}, age={payload['age_minutes']} min)\n")
                return self._send(200, line.encode(), "text/plain; charset=utf-8")
            body = json.dumps(payload, indent=2).encode()
            code = 503 if payload["signal"] == "DOWN" else 200
            return self._send(code, body, "application/json")

        return self._send(404, b'{"error":"not found","routes":["/status","/checks","/healthz"]}\n',
                          "application/json")

    def log_message(self, fmt: str, *args) -> None:  # quieter logs
        log.info("%s - %s", self.address_string(), fmt % args)


def main() -> None:
    log.info("serving status on :%d (project=%s dataset=%s)", PORT, PROJECT, DATASET)
    ThreadingHTTPServer(("0.0.0.0", PORT), Handler).serve_forever()


if __name__ == "__main__":
    main()
