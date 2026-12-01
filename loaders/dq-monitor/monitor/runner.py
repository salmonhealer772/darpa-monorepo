"""Run the DARPA data-quality checks once and append one row per check to darpa_ops.dq_results.

Read-only against the warehouse: every check is a SELECT. The only write is to dq_results, which
is this job's own bookkeeping table.

Exit code is 0 whenever the results were recorded (a FAIL check is a recorded finding, not a job
failure - the job's contract is "measure and record", the /status endpoint is what escalates).
Exit code is 1 only if the results could not be written, so a broken monitor is loud in the
orchestrator's own logs.
"""

from __future__ import annotations

import json
import logging
import os
import sys
import uuid
from datetime import datetime, timezone

from google.cloud import bigquery

from .checks import CHECKS

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
log = logging.getLogger("dq-monitor")

PROJECT = os.environ.get("GCP_PROJECT", "darpa-pipeline")
DATASET = os.environ.get("DQ_DATASET", "darpa_ops")
RESULTS_TABLE = f"{PROJECT}.{DATASET}.dq_results"

STATUS_RANK = {"ERROR": 4, "FAIL": 3, "WARN": 2, "INFO": 1, "PASS": 0}


def _run_check(client: bigquery.Client, chk, run_id: str) -> dict:
    """Execute one check and return its result row."""
    cfg = bigquery.QueryJobConfig()
    if chk.needs_run_id:
        cfg.query_parameters = [
            bigquery.ScalarQueryParameter("run_id", "STRING", run_id),
        ]
    try:
        rows = list(client.query(chk.sql, job_config=cfg).result(timeout=180))
        if not rows:
            raise RuntimeError("check returned no rows")
        r = dict(rows[0])
        status = str(r.get("status") or "ERROR").upper()
        value = r.get("value")
        detail = str(r.get("detail") or "")
    except Exception as exc:  # noqa: BLE001 - one broken check must not kill the run
        log.exception("check %s failed", chk.name)
        status, value, detail = "ERROR", None, f"{type(exc).__name__}: {exc}"[:900]
    return {
        "check_name": chk.name,
        "check_type": chk.check_type,
        "table_name": chk.table,
        "status": status,
        "value": float(value) if value is not None else None,
        "detail": detail,
        "known_issue": chk.known_issue,
    }


def main() -> int:
    run_id = str(uuid.uuid4())
    run_ts = datetime.now(timezone.utc).isoformat()
    client = bigquery.Client(project=PROJECT)

    results = []
    for chk in CHECKS:
        row = _run_check(client, chk, run_id)
        row["run_id"] = run_id
        row["run_ts"] = run_ts
        results.append(row)
        log.info("%-28s %-5s %s", row["check_name"], row["status"], row["detail"])

    # insert_rows_json wants the exact column names of the table
    payload = [
        {k: r[k] for k in
         ("run_id", "run_ts", "check_name", "check_type", "table_name", "status", "value",
          "detail", "known_issue")}
        for r in results
    ]
    errors = client.insert_rows_json(RESULTS_TABLE, payload)
    if errors:
        log.error("insert into %s failed: %s", RESULTS_TABLE, errors)
        print(json.dumps({"run_id": run_id, "written": False, "errors": errors}))
        return 1

    counts: dict[str, int] = {}
    for r in results:
        counts[r["status"]] = counts.get(r["status"], 0) + 1
    worst = max(results, key=lambda r: STATUS_RANK.get(r["status"], 0))
    summary = {
        "run_id": run_id,
        "run_ts": run_ts,
        "written": len(payload),
        "table": RESULTS_TABLE,
        "counts": counts,
        "worst_check": {"check_name": worst["check_name"], "status": worst["status"]},
    }
    log.info("wrote %d rows to %s (%s)", len(payload), RESULTS_TABLE, counts)
    print(json.dumps(summary))
    return 0


if __name__ == "__main__":
    sys.exit(main())
