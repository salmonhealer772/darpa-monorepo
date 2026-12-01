"""Offline tests for objects/contact.py — synthetic payloads only.

No network, no BigQuery, no credentials: import the module, build rows from
synthetic Close payloads, and assert on the registry contract, the DDL / MERGE
text and the pagination guard rails (including the 15,000-row ``_skip`` ceiling
that makes the lead walk necessary).  Run from ``loaders/close/`` with
``pytest -q test_contact.py``.
"""
import importlib.util
import json
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
MODULE_PATH = HERE / "objects" / "contact.py"

spec = importlib.util.spec_from_file_location("close_object_contact", MODULE_PATH)
contact = importlib.util.module_from_spec(spec)
spec.loader.exec_module(contact)

INGESTED = "2026-11-29T20:00:00+00:00"


def _payload(**overrides):
    """A realistic Close contact: 3 emails, 2 phones, custom fields."""
    base = {
        "id": "cont_AAA",
        "lead_id": "lead_AAA",
        "name": "Dana Whitfield",
        "display_name": "Dana Whitfield",
        "title": "Activities Director",
        "emails": [
            {"email": "redacted@example.com", "type": "office", "is_unsubscribed": False},
            {"email": "redacted@example.com", "type": "home",
             "is_unsubscribed": True},
            {"email": "redacted@example.com", "type": "other",
             "is_unsubscribed": False},
        ],
        "phones": [
            {"phone": "+18055551234", "type": "office",
             "phone_formatted": "+1 805-555-1234", "country": "US"},
            {"phone": "+18055559876", "type": "mobile",
             "phone_formatted": "+1 805-555-9876", "country": "US"},
        ],
        "urls": [{"url": "https://linkedin.com/in/danaw", "type": "linkedin"}],
        "date_created": "2026-11-27T20:26:11.301000+00:00",
        "date_updated": "2026-11-27T20:26:35.748000+00:00",
        "created_by": "user_SKK",
        "updated_by": "user_SKK",
        "timezone": "America/Los_Angeles",
        "timezone_source": "inferred_from_phone_number",
        "custom": {"Decision Maker": True, "District": "clientco USD"},
    }
    base.update(overrides)
    return base


# --------------------------------------------------------------------------- #
# Registry contract (what objects/__init__.py + main.py require)
# --------------------------------------------------------------------------- #
def test_declares_the_registry_contract():
    assert contact.TABLE == "daily_close_contact"
    assert contact.ENDPOINT == "contact"
    assert contact.FIELDS and "emails" in contact.FIELDS and "custom" in contact.FIELDS
    assert contact.KEYS == ("contact_id",)
    # validate() in objects/__init__.py requires the key to be the first column.
    assert contact.SCHEMA[0][0] == contact.KEYS[0]
    assert callable(contact.build_rows)
    assert callable(contact.fetch)
    # The fetch entry point is called as fetch(get) and must not need the key.
    import inspect
    params = list(inspect.signature(contact.fetch).parameters)
    assert params[0] == "get", params
    assert "max_rows" in params


def test_every_field_the_row_builder_reads_is_requested_from_close():
    row_keys = set(contact.build_rows([_payload()], INGESTED)[0])
    assert row_keys == {name for name, _ in contact.SCHEMA}
    # Derived columns need no API field; the rest map straight onto FIELDS
    # (`id` lands as contact_id, `custom` lands as custom_json).
    derived = {"primary_email", "primary_phone", "ingested_at"}
    renamed = {"id": "contact_id", "custom": "custom_json"}
    expected = {renamed.get(name, name) for name in contact.FIELDS} | derived
    assert row_keys == expected, row_keys ^ expected


# --------------------------------------------------------------------------- #
# Row building — the reason the table exists
# --------------------------------------------------------------------------- #
def test_every_email_and_phone_lands_as_a_row_value():
    rows = contact.build_rows([_payload()], INGESTED)
    assert len(rows) == 1
    row = rows[0]
    emails = json.loads(row["emails"])
    phones = json.loads(row["phones"])
    # The whole point: the 2nd and 3rd address are queryable, not just the first.
    assert [e["email"] for e in emails] == [
        "redacted@example.com", "redacted@example.com", "redacted@example.com",
    ]
    assert emails[1]["is_unsubscribed"] is True
    assert [e["type"] for e in emails] == ["office", "home", "other"]
    assert len(phones) == 2
    assert phones[1]["phone"] == "+18055559876"
    assert phones[1]["phone_formatted"] == "+1 805-555-9876"
    assert phones[1]["type"] == "mobile"
    assert row["primary_email"] == "redacted@example.com"
    assert row["primary_phone"] == "+1 805-555-1234"
    assert row["contact_id"] == "cont_AAA"
    assert row["lead_id"] == "lead_AAA"
    assert row["title"] == "Activities Director"
    assert row["timezone_source"] == "inferred_from_phone_number"


def test_single_email_and_single_phone_are_unchanged_by_the_array_columns():
    row = contact.build_rows([_payload(phones=[], emails=[
        {"email": "redacted@example.com", "type": "office", "is_unsubscribed": False}],
    )], INGESTED)[0]
    assert len(json.loads(row["emails"])) == 1
    assert row["primary_email"] == "redacted@example.com"
    assert row["phones"] is None          # phones: [] -> NULL, not "[]"
    assert row["primary_phone"] is None


def test_empty_and_missing_nested_arrays_become_null_not_empty_strings():
    payload = _payload(emails=[], phones=None, urls=[])
    payload.pop("custom")
    row = contact.build_rows([payload], INGESTED)[0]
    assert row["emails"] is None
    assert row["phones"] is None
    assert row["urls"] is None
    assert row["primary_email"] is None
    assert row["primary_phone"] is None
    assert row["custom_json"] is None


def test_contact_with_no_id_is_skipped():
    assert contact.build_rows([{"name": "no id"}], INGESTED) == []
    assert contact.build_rows([], INGESTED) == []


def test_timestamps_kept_only_when_close_sent_a_real_time():
    row = contact.build_rows(
        [_payload(date_created="2026-11-27", date_updated="not-a-date")], INGESTED)[0]
    assert row["date_created"] is None      # a bare date is not promoted to midnight
    assert row["date_updated"] is None
    row = contact.build_rows([_payload()], INGESTED)[0]
    assert row["date_created"] == "2026-11-27T20:26:11.301000+00:00"
    assert row["ingested_at"] == INGESTED


def test_custom_fields_captured_from_both_documented_shapes():
    """`/contact/` returns `custom` as a map; lead-inline contacts flatten it."""
    named = json.loads(contact.build_rows([_payload()], INGESTED)[0]["custom_json"])
    assert named["Decision Maker"] is True
    assert named["District"] == "clientco USD"

    inline = _payload()
    inline.pop("custom")
    inline["custom.ccf_cjoDEABk4Dw64EHwYFYJCRYZKkw0sw3ZRJyAGRaZHyA"] = "buyer"
    flat = json.loads(contact.build_rows([inline], INGESTED)[0]["custom_json"])
    assert flat == {"ccf_cjoDEABk4Dw64EHwYFYJCRYZKkw0sw3ZRJyAGRaZHyA": "buyer"}


def test_urls_kept_as_structured_json():
    row = contact.build_rows([_payload()], INGESTED)[0]
    assert json.loads(row["urls"]) == [{"url": "https://linkedin.com/in/danaw",
                                        "type": "linkedin"}]


def test_summary_counts_measure_the_match_rate_lift():
    rows = contact.build_rows(
        [_payload(), _payload(id="cont_BBB", emails=[], phones=[])], INGESTED)
    summary = contact.summarise_contacts(rows)
    assert summary["rows"] == 2
    assert summary["with_email"] == 1
    assert summary["with_multiple_emails"] == 1
    assert summary["with_multiple_phones"] == 1
    assert summary["distinct_leads"] == 1


# --------------------------------------------------------------------------- #
# Pagination guard rails (fake client — no network)
# --------------------------------------------------------------------------- #
def _pager(routes):
    """Build a ``get`` hook replaying canned pages per path.

    ``routes`` maps a path ("contact"/"lead") to a list of payload dicts (or an
    Exception to raise).  Returns (get, calls) where calls records (path, params).
    """
    queues = {path: list(pages) for path, pages in routes.items()}
    calls = []

    def get(path, params):
        calls.append((path, dict(params)))
        item = queues[path].pop(0)
        if isinstance(item, Exception):
            raise item
        return item
    return get, calls


def test_fetch_walks_offset_pages_and_requests_the_projection():
    get, calls = _pager({"contact": [
        {"data": [_payload(), _payload(id="cont_BBB")], "has_more": True},
        {"data": [_payload(id="cont_CCC")], "has_more": False},
    ]})
    contacts = contact.fetch_contacts(get, page_size=2)
    assert [c["id"] for c in contacts] == ["cont_AAA", "cont_BBB", "cont_CCC"]
    assert [c[1]["_skip"] for c in calls] == [0, 2]
    assert calls[0][0] == "contact"
    assert calls[0][1]["_limit"] == 2
    assert "emails" in calls[0][1]["_fields"] and "custom" in calls[0][1]["_fields"]


def test_offset_ceiling_raises_instead_of_truncating_silently():
    """Close caps /contact/ at _skip<=15000; a partial list must never look whole."""
    get, _ = _pager({"contact": [
        {"data": [_payload(), _payload(id="cont_BBB")], "has_more": True},
        {"data": [_payload(id="cont_CCC"), _payload(id="cont_DDD")], "has_more": True},
    ]})
    try:
        contact.fetch_contacts(get, page_size=2, skip_ceiling=3)
    except contact.ContactPagingError as exc:
        assert "ceiling" in str(exc)
        # The rows read before the ceiling are handed back, not thrown away.
        assert [c["id"] for c in exc.partial] == ["cont_AAA", "cont_BBB", "cont_CCC",
                                                  "cont_DDD"]
    else:  # pragma: no cover
        raise AssertionError("the offset ceiling was passed without an error")


def test_repeated_contact_across_pages_raises_instead_of_double_counting():
    get, _ = _pager({"contact": [
        {"data": [_payload()], "has_more": True},
        {"data": [_payload()], "has_more": False},
    ]})
    try:
        contact.fetch_contacts(get, page_size=1)
    except contact.ContactPagingError as exc:
        assert "cont_AAA" in str(exc)
    else:  # pragma: no cover
        raise AssertionError("a repeated contact id was silently accepted")


def test_has_more_with_an_empty_page_raises():
    get, _ = _pager({"contact": [{"data": [], "has_more": True}]})
    try:
        contact.fetch_contacts(get)
    except contact.ContactPagingError as exc:
        assert "empty page" in str(exc)
    else:  # pragma: no cover
        raise AssertionError("an empty page claiming has_more was accepted")


def test_max_contacts_cap_stops_the_pull():
    get, _ = _pager({"contact": [
        {"data": [_payload(), _payload(id="cont_BBB")], "has_more": True}]})
    contacts = contact.fetch_contacts(get, page_size=2, max_contacts=1)
    assert [c["id"] for c in contacts] == ["cont_AAA"]


def test_lead_walk_collects_inline_contacts_and_fills_a_missing_lead_id():
    get, calls = _pager({"lead": [
        {"data": [{"id": "lead_A", "contacts": [
            _payload(lead_id=None),
            _payload(id="cont_BBB"),
        ]}], "has_more": True},
        {"data": [{"id": "lead_B", "contacts": [
            _payload(id="cont_BBB"),           # same person, seen again
            _payload(id="cont_CCC", lead_id=None),
        ]}], "has_more": False},
    ]})
    contacts = contact.fetch_contacts_via_leads(get, page_size=1)
    by_id = {c["id"]: c for c in contacts}
    assert sorted(by_id) == ["cont_AAA", "cont_BBB", "cont_CCC"]
    assert by_id["cont_AAA"]["lead_id"] == "lead_A"   # injected from the parent
    assert by_id["cont_CCC"]["lead_id"] == "lead_B"
    assert calls[0][0] == "lead"
    assert calls[0][1]["_fields"] == "id,contacts"


def test_union_survives_the_offset_ceiling_and_prefers_the_contact_resource():
    get, _ = _pager({
        "contact": [
            {"data": [_payload(title="Canonical title")], "has_more": True},
            {"data": [_payload(id="cont_MORE")], "has_more": True},
            # second page pushes _skip past the ceiling -> ContactPagingError
        ],
        "lead": [
            {"data": [{"id": "lead_A", "contacts": [
                _payload(title="Inline title"),
                _payload(id="cont_HIDDEN", lead_id="lead_A"),
            ]}], "has_more": False},
        ],
    })
    original = contact.fetch_contacts

    def patched(source, *, page_size=None, max_pages=None, max_contacts=None):
        return original(source, page_size=1, max_pages=max_pages,
                        max_contacts=max_contacts, skip_ceiling=1)

    try:
        contact.fetch_contacts = patched
        contacts = contact.fetch_all_contacts(get)
    finally:
        contact.fetch_contacts = original
    by_id = {c["id"]: c for c in contacts}
    assert sorted(by_id) == ["cont_AAA", "cont_HIDDEN", "cont_MORE"]
    assert by_id["cont_AAA"]["title"] == "Canonical title"   # resource wins
    assert by_id["cont_HIDDEN"]["lead_id"] == "lead_A"       # nobody is lost


def test_fetch_entry_point_applies_the_smoke_cap_to_both_sources():
    get, calls = _pager({
        "contact": [{"data": [_payload(), _payload(id="cont_BBB")], "has_more": True}],
        "lead": [{"data": [{"id": "lead_A", "contacts": [
            _payload(id="cont_CCC"), _payload(id="cont_DDD", lead_id="lead_A")]}],
            "has_more": True}],
    })
    contacts = contact.fetch(get, max_rows=2)
    assert len(contacts) <= 2
    assert {c[0] for c in calls} == {"contact", "lead"}


# --------------------------------------------------------------------------- #
# DDL / MERGE text
# --------------------------------------------------------------------------- #
def test_schema_ddl_lists_every_column_in_order():
    ddl = contact.create_table_ddl("darpa-pipeline.darpa.daily_close_contact")
    assert ddl.startswith("CREATE TABLE IF NOT EXISTS "
                          "`darpa-pipeline.darpa.daily_close_contact` (")
    for name, typ in contact.SCHEMA:
        assert f"{name} {typ}" in ddl, f"{name} missing from the DDL"
    assert ddl.index("contact_id STRING") < ddl.index("lead_id STRING")
    assert ddl.index("emails STRING") < ddl.index("phones STRING")
    assert ddl.index("ingested_at TIMESTAMP") > ddl.index("date_updated TIMESTAMP")


def test_merge_is_keyed_on_contact_id_and_never_updates_the_key():
    sql = contact.build_merge_sql("p.d.daily_close_contact")
    assert "MERGE `p.d.daily_close_contact` AS T" in sql
    assert "ON T.contact_id = S.contact_id" in sql
    update_clause = sql.split("WHEN MATCHED THEN")[1].split("WHEN NOT MATCHED")[0]
    assert "contact_id = S.contact_id" not in update_clause
    assert "emails = S.emails" in update_clause
    assert "TIMESTAMP(JSON_VALUE(r, '$.ingested_at'))" in sql


def test_module_imports_without_gcp_sdk_or_sibling_modules():
    # Import-safety: the object module must not drag in the GCP/BQ SDKs, the
    # shared client or a sibling object — that keeps it loadable inside
    # objects/__init__.py and testable offline.  Checked in a fresh interpreter
    # so another test module having imported google.cloud cannot mask it.
    import subprocess

    code = (
        "import importlib.util, sys\n"
        f"spec = importlib.util.spec_from_file_location('c', {str(MODULE_PATH)!r})\n"
        "module = importlib.util.module_from_spec(spec)\n"
        "spec.loader.exec_module(module)\n"
        "print(sorted(k for k in sys.modules if k.split('.')[0] in "
        "('google', 'urllib', 'requests')))\n"
    )
    result = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True)
    assert result.returncode == 0, result.stderr
    assert result.stdout.strip() == "[]", result.stdout

    source = MODULE_PATH.read_text(encoding="utf-8")
    for forbidden in ("import requests", "from objects", "import main",
                      "import close_client", "urllib"):
        assert forbidden not in source
