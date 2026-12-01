"""The table descriptor every object module declares and main.py loops over.

One row here == one BigQuery table. Kept in its own module (not in
``objects/__init__.py``) so an object module can import it while the package is
still initialising, and so B2–B5 can reuse this class instead of declaring a
near-identical one.

The run loop only reads attributes, so an object module that defines its own
``TableSpec`` with these names — as objects/activity.py and
objects/engagement.py already do — plugs in unchanged.
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Callable


@dataclass(frozen=True)
class TableSpec:
    """A Close object landing in one BigQuery table.

    name    BigQuery table (no project/dataset) — the MERGE target
    schema  (column, BigQuery type) in write order; [0] is the MERGE key
    keys    the MERGE key columns
    build   (payloads, ingested_at) -> rows. Pure: no I/O, no clock.
    fetch   (get) -> payloads, where get(path, params) -> dict is the shared
            read-only Close client. The module never sees the API key.
    source  the endpoint(s) read, for logs and docs
    page_size  optional: Close caps `_limit` per endpoint (200 on /lead/ and
            /opportunity/, 100 on /outcome/ and /activity/) and rejects a larger
            page with HTTP 400 — a module declares its endpoint's ceiling here.
    """

    name: str
    schema: tuple[tuple[str, str], ...]
    keys: tuple[str, ...]
    build: Callable[[list[dict], str], list[dict]]
    fetch: Callable[..., list[dict]]
    source: str = ""
    page_size: int | None = None
