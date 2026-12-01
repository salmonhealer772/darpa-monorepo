"""Integration guard: the registry wires all seven object modules.

B1 shipped ``objects/__init__.py`` with only lead/opportunity imported and a
PENDING list for the four modules B2–B5 were writing in parallel. An unwired
module is silent: the run succeeds, logs "streaming N tables", and simply never
pulls the objects — so this test pins the wiring itself.

Offline only: no network, no BigQuery, no credentials. The fake ``get`` returns
an empty page so each module's real pager is exercised without an HTTP call.
"""
import objects

INGESTED = "2026-11-29T00:00:00+00:00"

WIRED_MODULES = ("lead", "opportunity", "contact", "activity", "event",
                 "dimensions", "engagement")

EXPECTED_TABLES = (
    "daily_close_lead",
    "daily_close_opportunity",
    "daily_close_contact",
    "daily_close_activity",
    "daily_close_event",
    "dim_close_user",
    "dim_close_group",
    "dim_close_outcome",
    "daily_close_sequence",
    "daily_close_sequence_subscription",
    "daily_close_form_submission",
)


def _names(modules):
    return tuple(m.__name__.rsplit(".", 1)[-1] for m in modules)


def test_every_object_module_is_registered():
    assert _names(objects.MODULES) == WIRED_MODULES
    assert _names(objects.ENABLED) == WIRED_MODULES


def test_registry_lands_every_expected_table():
    names = tuple(spec.name for spec in objects.specs())
    assert names == EXPECTED_TABLES
    assert len(set(names)) == len(names)   # no duplicate table


def test_registry_contract_is_valid():
    objects.validate()                     # raises on a broken spec


def test_every_spec_builds_and_fetches():
    """Each wired table adapts to the shared client and builder contract."""
    calls = []

    def fake_get(path, params=None):
        calls.append(path)
        return {"data": [], "has_more": False, "cursor_next": None}

    for spec in objects.specs():
        assert spec.build([], INGESTED) == [], spec.name
        assert spec.fetch(fake_get) == [], spec.name
        assert calls[-1], spec.name        # the shared client was actually used


def test_event_exposes_the_registry_names():
    """B4's module used object-specific names; the aliases must stay in place."""
    from objects import event

    assert event.SCHEMA is event.EVENT_SCHEMA
    assert event.KEYS is event.EVENT_KEYS
    assert event.build_rows is event.build_event_rows
    assert event.fetch is event.fetch_events
