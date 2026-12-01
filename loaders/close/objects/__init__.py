"""One module per Close.com object, plus the registry that wires them.

**The table contract** (what ``main.py`` loops over). One row of the loop == one
BigQuery table, described by a spec carrying:

    name     str    BigQuery table (no project/dataset)  ("daily_close_lead")
    schema   tuple  (column, BigQuery type) in write order; [0] is the key
    keys     tuple  MERGE key columns
    build    Callable[[list[dict], str], list[dict]]
                    (payloads, ingested_at) -> rows. Pure: no I/O, no clock —
                    ``ingested_at`` is passed in so a run is reproducible.
    fetch    Callable[[get], list[dict]]
                    ``get(path, params) -> dict`` is this loader's read-only
                    client bound to the API key; the module never sees the key.
    source   str    the endpoint(s) it reads, for logs and docs.

**Two module shapes are supported**, because the five engineers converged on two
in parallel and both are in the tree. A module may declare either:

  1. ``TABLES`` — a tuple of specs (objects/lead.py, objects/opportunity.py,
     objects/activity.py). One module can land several tables.
  2. the module-level form — ``NAME``, ``ENDPOINT``, ``TABLE``, ``FIELDS``,
     ``SCHEMA``, ``KEYS``, ``DERIVED``, ``build_rows`` and optionally ``fetch``
     (objects/dimensions.py, engagement.py — one module, several tables via
     ``TABLES``; the module-level form is what lead/opportunity/contact/event
     use). ``specs_for()`` adapts this shape into a spec.

Whichever a module uses, ``main.py`` pulls it with the shared client, dedupes it
on ``keys``, MERGEs it into ``name``, adds any columns the table is missing and
asserts the key is unique — the same path the lead and opportunity tables take.

**How to wire a module.** Add it to ``MODULES`` below (one import + one entry).
It is deliberately *not* enough to drop the file in: a half-written module must
not be able to break the hourly pull of the two live tables.
``objects.explain(module)`` reports what a module would contribute, and
``objects.validate()`` refuses a broken table.

**Rule for every module:** GET only, cash in CENTS (never divided here), absent →
NULL (never a fabricated ``0``/``""``/``"other"``), PII stored raw exactly as
Close sends it, one row per stable Close id.
"""
from __future__ import annotations

import inspect
import os

from .table_spec import TableSpec
from .run_context import Context, bind as bind_context, current as current_context
from . import lead, opportunity, contact, activity, event, dimensions, engagement

# Every object module wired into the run, in fetch order. Leads are pulled
# before opportunities because an opportunity is denormalized from its lead.
#
# What each module lands (11 tables):
#   objects/lead.py         B1  daily_close_lead
#   objects/opportunity.py  B1  daily_close_opportunity
#   objects/contact.py      B2  daily_close_contact
#   objects/activity.py     B3  daily_close_activity
#   objects/event.py        B4  daily_close_event
#   objects/dimensions.py   B5  dim_close_user, dim_close_group, dim_close_outcome
#   objects/engagement.py   B5  daily_close_sequence,
#                               daily_close_sequence_subscription,
#                               daily_close_form_submission
#
# Both module shapes in this package are wired here as-is: lead/opportunity/
# contact/event declare the module-level form, activity/dimensions/engagement
# declare a ``TABLES`` tuple. ``specs_for()`` adapts whichever one it finds.
# Every module's ``fetch`` takes the shared ``get(path, params)`` callable —
# none of them needs the API key.
MODULES: tuple = (lead, opportunity, contact, activity, event,
                  dimensions, engagement)

# Modules that actually stream on this run.
ENABLED: tuple = tuple(m for m in MODULES if getattr(m, "ENABLED", True))


def _accepts_context(build_rows) -> bool:
    """True when a module-level build_rows takes (payloads, context, ingested_at)."""
    try:
        params = [p for p in inspect.signature(build_rows).parameters.values()
                  if p.kind in (p.POSITIONAL_ONLY, p.POSITIONAL_OR_KEYWORD)]
    except (TypeError, ValueError):
        return False
    return len(params) >= 3


def _default_fetch(module):
    """The shared pager over a module-level ENDPOINT + FIELDS declaration."""
    from close_client import fetch_all, projection

    endpoint = getattr(module, "ENDPOINT", None)
    declared = getattr(module, "FIELDS", ())

    def fetch(get, *, max_rows: int | None = None) -> list[dict]:
        # Close caps _limit per endpoint: 200 on /lead/ and /opportunity/, 100 on
        # /outcome/ and /activity/ — a larger page is a 400, not a bigger page.
        ceiling = int(getattr(module, "PAGE_SIZE", os.environ.get("CLOSE_PAGE_SIZE", "200")))
        page_size = max(1, min(200, ceiling))
        max_pages = max(1, int(os.environ.get("CLOSE_MAX_PAGES", "500")))
        return fetch_all(endpoint, get, projection(declared), page_size, max_pages,
                         max_rows=max_rows)

    return fetch


def specs_for(module) -> tuple:
    """The table specs a module contributes, whichever shape it declares."""
    tables = getattr(module, "TABLES", None)
    if tables:
        return tuple(tables)
    if not all(hasattr(module, attr) for attr in ("TABLE", "SCHEMA", "KEYS", "build_rows")):
        return ()

    build_rows = module.build_rows
    wants_context = _accepts_context(build_rows)

    def build(payloads, ingested_at):
        if wants_context:
            return build_rows(payloads, current_context(), ingested_at)
        return build_rows(payloads, ingested_at)

    declared_fetch = getattr(module, "fetch", None)
    fetch = declared_fetch if callable(declared_fetch) else _default_fetch(module)

    return (TableSpec(
        name=module.TABLE,
        schema=tuple(module.SCHEMA),
        keys=tuple(module.KEYS),
        build=build,
        fetch=fetch,
        source=f"GET /api/v1/{getattr(module, 'ENDPOINT', '')}/",
    ),)


def specs(module_list=None) -> tuple:
    """Every table this run will stream, in MODULES order."""
    out: list = []
    for module in (module_list if module_list is not None else ENABLED):
        out.extend(specs_for(module))
    return tuple(out)


def explain(module) -> str:
    """One readable line per table a module would contribute (wiring aid)."""
    try:
        specs_ = specs_for(module)
    except Exception as exc:  # noqa: BLE001 — a wiring aid must never raise
        return f"{getattr(module, 'NAME', module)!s}: NOT ADAPTABLE ({exc})"
    if not specs_:
        return f"{getattr(module, 'NAME', module)!s}: no table contract"
    return "; ".join(f"{s.name} <- {s.source} ({len(s.schema)} cols, key {s.keys})"
                     for s in specs_)


def validate(spec_list=None) -> None:
    """Fail fast if a declared table does not honour the contract.

    Cheap insurance against a half-registered module: a duplicate table, a
    missing callable, a key that is not the first column, a duplicate column.
    """
    tables: set[str] = set()
    for spec in (spec_list if spec_list is not None else specs()):
        name = getattr(spec, "name", "?")
        for attr in ("name", "schema", "keys", "build", "fetch"):
            if not hasattr(spec, attr):
                raise RuntimeError(f"{name}: table spec is missing {attr}")
        if not callable(spec.build) or not callable(spec.fetch):
            raise RuntimeError(f"{name}: build and fetch must be callable")
        if name in tables:
            raise RuntimeError(f"duplicate table {name!r}")
        tables.add(name)
        columns = [column for column, _ in spec.schema]
        if not spec.keys or spec.keys[0] != columns[0]:
            raise RuntimeError(f"{name}: the MERGE key must be the first column")
        if not set(spec.keys).issubset(columns):
            raise RuntimeError(f"{name}: MERGE key {spec.keys} is not a column")
        types = {column: typ for column, typ in spec.schema}
        if len(types) != len(columns):
            raise RuntimeError(f"{name}: duplicate column name in the schema")
