"""
darpa-close-loader — hourly Close.com CRM -> BigQuery.

Flow:
  1. Read the Close.com API key from Secret Manager. The value is never logged,
     never written to disk and never baked into the image.
  2. Ask the object registry which tables this build streams, then pull each one
     through the shared read-only client (GET only), paginated with
     _skip / _limit until has_more is false, backing off on HTTP 429. Today that
     is /lead/ and /opportunity/ — B2–B5 add a module to objects/ and it is
     picked up here without a change to this file.
  3. Build rows with the module's own pure builder. The lead index is bound as
     the run context first, so an opportunity can be denormalized with its lead's
     attribution source ("How did they hear about us/contact us?") and primary
     contact email/phone — neither lives on the opportunity object.
  4. MERGE each table on its declared key (`daily_close_opportunity` on
     opportunity_id, `daily_close_lead` on lead_id) — idempotent, zero duplicates.
     A table that is missing a declared column gets it ADDed first.
  5. Assert, per table, that the merged set holds no duplicate key.

What this loader deliberately does NOT do:
  It never writes to Close: the only requests are GETs on list endpoints, all of
  them issued by close_client. `value` is stored raw in CENTS (636260 =
  $6,362.60) and is never converted, and never summed across value_period
  (one_time / monthly / annual).

Layout:
  main.py          this file — CLI + the run loop, object-agnostic
  close_client.py  auth, the _fields projection, paging (GET only)
  close_fields.py  custom-field resolution + value coercion (pure)
  close_bq.py      the MERGE helper, schema reconciliation, uniqueness assertion
  objects/         one module per object; objects/__init__.py is the registry

Env:
  BQ_PROJECT                    (required) e.g. darpa-pipeline
  BQ_DATASET                    (required) e.g. darpa
  CLOSE_SECRET_PROJECT          (optional, default darpa-pipeline)
  CLOSE_SECRET_NAME             (optional, default darpa-close-key)
  CLOSE_BASE_URL                (optional, default https://api.close.com/api/v1/)
  CLOSE_PAGE_SIZE               (optional, default 200) objects per page
  CLOSE_MAX_PAGES               (optional, default 500) pagination safety valve
  CLOSE_RETRIES                 (optional, default 5) attempts per page
  CLOSE_RETRY_DELAY_SECONDS     (optional, default 5) first backoff, doubles
  MERGE_CHUNK_SIZE              (optional, default 1000) rows per MERGE query
  MERGE_RETRIES                 (optional, default 4) attempts when the streaming
                                buffer blocks us
  MERGE_RETRY_DELAY_SECONDS     (optional, default 60) first backoff, doubles

CLI:
  --dry-run             fetch + build rows + log, write nothing to BigQuery
  --assert-only         skip the pull and only run the uniqueness assertions
  --max-leads N         stop the lead pull after N rows (smoke testing)
  --max-opportunities N stop the opportunity pull after N rows (smoke testing)
"""
import argparse
import datetime
import logging
import os
import sys
import time

from google.cloud import bigquery

import objects
from close_bq import assert_unique, dedupe_rows, upsert_bq
from close_client import client_for, get_secret
from objects import lead as lead_object

log = logging.getLogger("darpa-close-loader")


def _table_id(project: str, dataset: str, table: str) -> str:
    return f"{project}.{dataset}.{table}"


def _fetch_options(args) -> dict[str, dict]:
    """Per-table pull options — currently only the --max-* smoke caps.

    Options are passed only to a spec whose ``fetch`` accepts them, so an
    object module that does not care about smoke caps is untouched.
    """
    options = {
        "daily_close_lead": {"max_rows": args.max_leads},
        "daily_close_opportunity": {"max_rows": args.max_opportunities},
    }
    return {table: {k: v for k, v in opts.items() if v is not None}
            for table, opts in options.items()}


def main() -> None:
    parser = argparse.ArgumentParser(
        description="Close.com leads + opportunities -> BigQuery")
    parser.add_argument("--dry-run", action="store_true",
                        help="fetch and build rows, write nothing to BigQuery")
    parser.add_argument("--assert-only", action="store_true",
                        help="skip the pull and only run the uniqueness assertions")
    parser.add_argument("--max-leads", type=int, default=None,
                        help="stop the lead pull after N rows (smoke testing)")
    parser.add_argument("--max-opportunities", type=int, default=None,
                        help="stop the opportunity pull after N rows (smoke testing)")
    args = parser.parse_args()

    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s %(levelname)s %(message)s",
        stream=sys.stdout,
    )

    project = os.environ["BQ_PROJECT"]
    dataset = os.environ["BQ_DATASET"]
    secret_project = os.environ.get("CLOSE_SECRET_PROJECT", "darpa-pipeline")
    secret_name = os.environ.get("CLOSE_SECRET_NAME", "darpa-close-key")

    tables = objects.specs()
    objects.validate(tables)
    log.info("streaming %d table(s): %s", len(tables),
             ", ".join(f"{spec.name} ({len(spec.schema)} cols)" for spec in tables))

    if args.assert_only:
        client = bigquery.Client(project=project)
        for spec in tables:
            assert_unique(client, _table_id(project, dataset, spec.name), spec.keys)
        log.info("done (assert-only)")
        return

    api_key = get_secret(secret_project, secret_name)
    get = client_for(api_key)

    started = time.time()
    options = _fetch_options(args)
    payloads: dict[str, list[dict]] = {}
    for spec in tables:
        opts = options.get(spec.name) or {}
        payloads[spec.name] = spec.fetch(get, **opts) if opts else spec.fetch(get)
        log.info("%s: %d record(s) pulled from %s",
                 spec.name, len(payloads[spec.name]), getattr(spec, "source", "Close"))

    log.info("fetched %s in %.0fs",
             ", ".join(f"{len(payloads[spec.name])} for {spec.name}" for spec in tables),
             time.time() - started)

    if not any(payloads[spec.name] for spec in tables):
        raise RuntimeError("Close returned zero objects for every streamed table — "
                           "refusing to treat an empty tenant as a successful run")

    ingested_at = datetime.datetime.now(datetime.timezone.utc).isoformat()
    # Bind the lead index as the run context *before* any row is built: the
    # opportunity builder joins against it (and against nothing else).
    objects.bind_context(objects.Context(leads_by_id={
        str(lead.get("id")): lead
        for lead in payloads.get(lead_object.TABLE) or [] if lead.get("id")}))

    built: dict[str, list[dict]] = {}
    for spec in tables:
        built[spec.name] = dedupe_rows(spec.build(payloads[spec.name], ingested_at),
                                       spec.keys, spec.name)

    for module in objects.ENABLED:
        summary = getattr(module, "log_summary", None)
        table = getattr(module, "TABLE", None)
        if callable(summary) and table in built:
            summary(built[table])

    if args.dry_run:
        log.info("dry run: %s built, nothing written",
                 " + ".join(f"{len(built[spec.name])} {spec.name} row(s)"
                            for spec in tables))
        log.info("done (dry run)")
        return

    for spec in tables:
        upsert_bq(built[spec.name], project, dataset, spec.name,
                  spec.schema, spec.keys)

    client = bigquery.Client(project=project)
    for spec in tables:
        assert_unique(client, _table_id(project, dataset, spec.name), spec.keys)
    log.info("done in %.0fs", time.time() - started)


if __name__ == "__main__":
    main()
