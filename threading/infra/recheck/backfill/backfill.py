"""Backfill `google_ads` to the maximum historical depth Google Ads will serve.

Reuses the frozen stream contract in `infra/recheck/streams/` — no stream
module is edited; this only re-runs them with wider windows.

Depths (live-verified 2026-11-28):
  * `click_view` (gclid) is capped by Google at 90 days: a single-day query for
    day -91 returns HTTP 400 "The requested date is too old." Backfill = 90.
  * Every other ranged resource answers 3+ years back, but
    `WHERE segments.date DURING LAST_1095_DAYS` is rejected with HTTP 400
    (INVALID_ARGUMENT), while an explicit
    `segments.date BETWEEN '<start>' AND '<end>'` is accepted for the full
    1095-day span. So ranged streams are rewritten to BETWEEN windows.
  * `snapshot` streams have no date segment: run unchanged.

Re-runs are idempotent: `run_streams` MERGE-writes on each stream's merge keys,
so re-running only fills dates that are not already in the tables.

Read-only against the Ads account. Logs carry row counts only, never row values.

Usage (on the host, project darpa-pipeline):
    GOOGLE_APPLICATION_CREDENTIALS=/path/ads-key.json \\
        /opt/darpa/venv-margin/bin/python -m backfill [options]

Options:
    --dry-run            print the plan (streams x windows) and exit
    --only NAME[,NAME]   run only these stream names
    --chunk-days N       ranged window size in days (default 30, or
                         BACKFILL_CHUNK_DAYS). 30 is the proven-safe default:
                         wider windows are fewer queries but the largest
                         resources (search_term, expanded_landing_page,
                         ad_group_ad_asset_view) trip BigQuery's on-demand
                         CPU-per-byte guard on the MERGE at 365 days.
    --click-days N       click_view window (hard ceiling 90; default 90)
    --ranged-days N      ranged window in days (default 1095)
"""
from __future__ import annotations

import argparse
import dataclasses
import datetime as dt
import os
import re
import sys

_HERE = os.path.dirname(os.path.abspath(__file__))
_RECHECK = os.path.dirname(_HERE)          # infra/recheck
if _RECHECK not in sys.path:
    sys.path.insert(0, _RECHECK)

# `streams` is a namespace package; importing it (not the loose modules) keeps a
# single copy of framework.Stream shared by every stream module.
from streams.framework import Stream, log, run_streams  # noqa: E402
from streams import account, click_view, demographics, granular, shopping, structure  # noqa: E402

PROJECT = "darpa-pipeline"

CLICK_VIEW_DAYS = 90       # API ceiling — never exceed, it 400s
RANGED_DAYS = 1095         # 3 years
DEFAULT_CHUNK_DAYS = 30

MODULES = (click_view, account, structure, granular, demographics, shopping)

# `WHERE segments.date DURING LAST_30_DAYS` (structure, granular, shopping) or
# `... LAST_{days}_DAYS` (demographics, substituted by the framework).
_DURING = re.compile(
    r"WHERE\s+segments\.date\s+DURING\s+(?:LAST_\d+_DAYS|LAST_\{days\}_DAYS)",
    re.IGNORECASE,
)


def all_streams() -> list[Stream]:
    return [stream for module in MODULES for stream in module.STREAMS]


def date_bounds(days: int, today: dt.date | None = None) -> tuple[dt.date, dt.date]:
    """(start, end) for a `days`-long window ending yesterday (UTC)."""
    today = today or dt.datetime.now(dt.timezone.utc).date()
    end = today - dt.timedelta(days=1)
    start = end - dt.timedelta(days=max(days, 1) - 1)
    return start, end


def range_query(query: str, start: dt.date, end: dt.date) -> str:
    """Replace the stream's DURING filter with an explicit BETWEEN window."""
    replacement = f"WHERE segments.date BETWEEN '{start.isoformat()}' AND '{end.isoformat()}'"
    new_query, hits = _DURING.subn(replacement, query)
    if hits != 1:
        raise ValueError(f"expected exactly one DURING date filter, found {hits}")
    return new_query


def chunk_bounds(start: dt.date, end: dt.date, size: int) -> list[tuple[dt.date, dt.date]]:
    size = max(size, 1)
    windows: list[tuple[dt.date, dt.date]] = []
    cursor = start
    while cursor <= end:
        stop = min(cursor + dt.timedelta(days=size - 1), end)
        windows.append((cursor, stop))
        cursor = stop + dt.timedelta(days=1)
    return windows


def plan(click_days: int = CLICK_VIEW_DAYS,
         ranged_days: int = RANGED_DAYS,
         chunk_days: int = DEFAULT_CHUNK_DAYS,
         today: dt.date | None = None) -> list[tuple[str, list[Stream]]]:
    """One (stream name, streams-to-run) entry per source stream."""
    if click_days > CLICK_VIEW_DAYS:
        raise ValueError(f"click_view ceiling is {CLICK_VIEW_DAYS} days, got {click_days}")

    ranged_start, ranged_end = date_bounds(ranged_days, today)
    grouped: list[tuple[str, list[Stream]]] = []

    for stream in all_streams():
        if stream.mode == "snapshot":
            grouped.append((stream.name, [stream]))
        elif stream.mode == "single_day":
            # click_view: framework walks one day per query; widen the walk only.
            if stream.name != "click_view":
                raise ValueError(f"unexpected single_day stream {stream.name!r}")
            grouped.append((stream.name,
                            [dataclasses.replace(stream, days=click_days)]))
        elif stream.mode == "ranged":
            if stream.name == "click_view":
                raise ValueError("click_view must never take a ranged window")
            windows = chunk_bounds(ranged_start, ranged_end, chunk_days)
            grouped.append((stream.name, [
                dataclasses.replace(
                    stream,
                    days=ranged_days,
                    query=range_query(stream.query, start, stop),
                )
                for start, stop in windows
            ]))
        else:
            raise ValueError(f"stream {stream.name!r}: unknown mode {stream.mode!r}")

    return grouped


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--dry-run", action="store_true")
    parser.add_argument("--only", default="")
    parser.add_argument("--chunk-days", type=int,
                        default=int(os.environ.get("BACKFILL_CHUNK_DAYS", DEFAULT_CHUNK_DAYS)))
    parser.add_argument("--click-days", type=int, default=CLICK_VIEW_DAYS)
    parser.add_argument("--ranged-days", type=int, default=RANGED_DAYS)
    parser.add_argument("--project", default=PROJECT)
    args = parser.parse_args(argv)

    grouped = plan(args.click_days, args.ranged_days, args.chunk_days)
    wanted = {name.strip() for name in args.only.split(",") if name.strip()}
    if wanted:
        known = {name for name, _ in grouped}
        unknown = wanted - known
        if unknown:
            parser.error(f"unknown stream(s): {', '.join(sorted(unknown))}")
        grouped = [entry for entry in grouped if entry[0] in wanted]

    ranged_start, ranged_end = date_bounds(args.ranged_days)
    click_start, click_end = date_bounds(args.click_days)
    log(f"[backfill] click_view: {args.click_days}d "
        f"({click_start}..{click_end}); ranged: {args.ranged_days}d "
        f"({ranged_start}..{ranged_end}) in {args.chunk_days}d chunks; "
        f"project={args.project}")

    if args.dry_run:
        for name, streams in grouped:
            for stream in streams:
                window = ""
                if stream.mode == "ranged":
                    match = re.search(r"BETWEEN '([^']+)' AND '([^']+)'", stream.query)
                    window = f" {match.group(1)}..{match.group(2)}" if match else ""
                elif stream.mode == "single_day":
                    window = f" last {stream.days}d"
                log(f"[plan] {name:32s} mode={stream.mode:10s}{window}")
        log(f"[plan] {len(grouped)} streams, "
            f"{sum(len(s) for _, s in grouped)} queries")
        return 0

    totals: dict[str, int] = {}
    failures: list[str] = []
    for name, streams in grouped:
        log(f"[backfill] === {name} ({len(streams)} quer{'y' if len(streams) == 1 else 'ies'})")
        written = 0
        for stream in streams:
            result = run_streams([stream], project=args.project)
            rows = int(result.get(name, 0) or 0)
            if rows == 0:
                # 0 rows is legitimate for an empty resource, but it is also what
                # run_streams reports after swallowing an error — surface it.
                log(f"[backfill] WARN {name}: 0 row(s) for this window")
            written += rows
        totals[name] = written
        if written == 0:
            failures.append(name)
        log(f"[backfill] {name}: {written} row(s) across {len(streams)} quer"
            f"{'y' if len(streams) == 1 else 'ies'}")

    log("")
    log(f"[backfill] {'stream':34s} {'rows':>10s}")
    for name, rows in totals.items():
        log(f"[backfill] {name:34s} {rows:>10d}")
    if failures:
        log(f"[backfill] streams that wrote 0 rows: {', '.join(failures)}")
    log(f"[backfill] done: {len(totals)} streams, {sum(totals.values())} rows written "
        f"(MERGE, idempotent)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
