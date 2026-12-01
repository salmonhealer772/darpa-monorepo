"""Offline tests for the B5 Close object modules (dimensions + engagement).

Synthetic payloads only — no network, no BigQuery, no credentials.
Run from ``loaders/close/`` with ``pytest -q test_dimensions_engagement.py``.
"""
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE / "objects"))

import dimensions  # noqa: E402
import engagement  # noqa: E402

INGESTED = "2026-11-29T22:50:00+00:00"
MODULES = (dimensions, engagement)
SPECS = {spec.name: spec for module in MODULES for spec in module.TABLES}


def _user(**overrides):
    base = {
        "id": "user_AAA",
        "first_name": "Riley",
        "last_name": "Rep",
        "email": "redacted@example.com",
        "email_verified_at": "2025-09-08T17:35:22.939000+00:00",
        "last_used_timezone": "America/Los_Angeles",
        "organizations": ["orga_AAA"],
        "date_created": "2015-12-09T00:55:57.643000+00:00",
        "date_updated": "2026-07-21T16:13:14.387000+00:00",
    }
    base.update(overrides)
    return base


def _subscription(**overrides):
    base = {
        "id": "sub_AAA",
        "sequence_id": "seq_AAA",
        "lead_id": "lead_AAA",
        "contact_id": "cont_AAA",
        "status": "finished",
        "status_reason": "reply-received",
        "pause_reason": None,
        "start_date": None,
        "contact_email": "redacted@example.com",
        "contact_phone": None,
        "calls_assigned_to": ["user_AAA"],
        "sender_email": "redacted@example.com",
        "sender_name": "clientco Group Sales Team",
        "sender_account_id": "emailacct_AAA",
        "from_phone_number_id": "phon_AAA",
        "initial_email_id": None,
        "created_by_id": "user_AAA",
        "updated_by_id": None,
        "date_created": "2023-08-01T00:28:24.789963",
        "date_updated": "2025-06-06T15:40:38.029661",
    }
    base.update(overrides)
    return base


def _form_submission(**overrides):
    base = {
        "id": "acti_AAA",
        "_type": "FormSubmission",
        "lead_id": "lead_AAA",
        "contact_id": "cont_AAA",
        "user_id": None,
        "user_name": None,
        "form_id": "form_AAA",
        "form_configuration_id": "formcfg_AAA",
        "form_name": "CTB RFP",
        "source_url": "https://clientco.com/team-building/?utm_source=google&gclid=X",
        "source_url_normalized": "https://clientco.com/team-building/",
        "origin": "https://clientco.com",
        "ip_address": "203.0.113.9",
        "activity_at": "2026-11-01T15:04:05.000000+00:00",
        "values": {"formfld_abc": "22"},
        "values_by_name": {"Group size": "22"},
        "date_created": "2026-11-01T15:04:05.000000+00:00",
        "date_updated": "2026-11-01T15:04:05.000000+00:00",
    }
    base.update(overrides)
    return base


def _pager(pages):
    """pages: list of (data, has_more) served in order; records the params sent."""
    state = {"i": 0, "calls": []}

    def get(path, params):
        state["calls"].append((path, dict(params)))
        data, has_more = pages[min(state["i"], len(pages) - 1)]
        state["i"] += 1
        return {"data": data, "has_more": has_more}
    get.calls = state["calls"]
    return get


# --------------------------------------------------------------------------- #
# Contract conformance (objects/__init__.py validate(), enforced offline)
# --------------------------------------------------------------------------- #
def test_every_table_spec_honours_the_registry_contract():
    for module in MODULES:
        assert module.TABLES, f"{module.__name__} declares no TABLES"
        for spec in module.TABLES:
            assert spec.name and spec.schema and spec.keys
            assert callable(spec.build) and callable(spec.fetch)
            assert spec.source
            columns = [c for c, _ in spec.schema]
            assert spec.keys[0] == columns[0], f"{spec.name}: key is not column 1"
            assert set(spec.keys).issubset(columns)
            assert len(columns) == len(set(columns)), f"{spec.name}: duplicate column"


def test_tables_and_keys_are_the_expected_six():
    assert set(SPECS) == {
        "dim_close_user", "dim_close_group", "dim_close_outcome",
        "daily_close_sequence", "daily_close_sequence_subscription",
        "daily_close_form_submission"}
    assert {name: spec.keys for name, spec in SPECS.items()} == {
        "dim_close_user": ("user_id",),
        "dim_close_group": ("group_id",),
        "dim_close_outcome": ("outcome_id",),
        "daily_close_sequence": ("sequence_id",),
        "daily_close_sequence_subscription": ("subscription_id",),
        "daily_close_form_submission": ("submission_id",),
    }


def test_column_counts():
    assert {name: len(spec.schema) for name, spec in SPECS.items()} == {
        "dim_close_user": 11,
        "dim_close_group": 8,
        "dim_close_outcome": 10,
        "daily_close_sequence": 14,
        "daily_close_sequence_subscription": 21,
        "daily_close_form_submission": 18,
    }


def test_rows_match_their_schema_exactly():
    samples = {
        "dim_close_user": [_user()],
        "dim_close_group": [{"id": "grp_AAA", "name": "CTB", "members": ["user_a"]}],
        "dim_close_outcome": [{"id": "outcome_AAA", "name": "Qualified"}],
        "daily_close_sequence": [{"id": "seq_AAA", "name": "S"}],
        "daily_close_sequence_subscription": [_subscription()],
        "daily_close_form_submission": [_form_submission()],
    }
    for name, spec in SPECS.items():
        rows = spec.build(samples[name], INGESTED)
        assert len(rows) == 1
        assert list(rows[0]) == [c for c, _ in spec.schema], name


# --------------------------------------------------------------------------- #
# Row building
# --------------------------------------------------------------------------- #
def test_user_row_derives_full_name_and_keeps_raw_email():
    row = SPECS["dim_close_user"].build([_user()], INGESTED)[0]
    assert row["user_id"] == "user_AAA"
    assert row["full_name"] == "Riley Rep"
    assert row["email"] == "redacted@example.com"          # raw PII by design
    assert row["organizations_json"] == '["orga_AAA"]'
    assert row["email_verified_at"].endswith("+00:00")


def test_user_without_names_has_null_full_name_not_empty_string():
    row = SPECS["dim_close_user"].build(
        [_user(first_name=None, last_name=None)], INGESTED)[0]
    assert row["full_name"] is None


def test_group_member_list_and_count():
    row = SPECS["dim_close_group"].build([{
        "id": "grp_AAA", "name": "clientco", "organization_id": "orga_AAA",
        "members": ["user_a", "user_b"],
        "date_created": "2024-02-01T10:00:00.000000+00:00",
    }], INGESTED)[0]
    assert row["member_count"] == 2
    assert row["members_json"] == '["user_a","user_b"]'


def test_outcome_type_and_applies_to_kept():
    row = SPECS["dim_close_outcome"].build([{
        "id": "outcome_AAA", "name": "Qualified", "description": "d",
        "type": "answered", "applies_to": ["call", "meeting"],
        "organization_id": "orga_AAA", "created_by": "user_AAA",
    }], INGESTED)[0]
    assert row["outcome_type"] == "answered"
    assert row["applies_to_json"] == '["call","meeting"]'


def test_object_without_id_is_skipped():
    assert SPECS["dim_close_user"].build([{"first_name": "x"}], INGESTED) == []
    assert SPECS["daily_close_sequence"].build([{"name": "x"}], INGESTED) == []


def test_sequence_step_count_and_boolean_stay_typed():
    row = SPECS["daily_close_sequence"].build([{
        "id": "seq_AAA", "name": "2023 SBCC", "status": "paused",
        "owner_id": "user_AAA", "allow_manual_enrollment": True,
        "steps": [{"step_type": "email"}, {"step_type": "call"}],
        "schedule": {"ranges": []},
        "date_created": "2023-07-31T23:52:23.336023",
    }], INGESTED)[0]
    assert row["step_count"] == 2
    assert row["allow_manual_enrollment"] is True
    assert row["date_created"] == "2023-07-31T23:52:23.336023"   # naive UTC kept


def test_subscription_keeps_behaviour_and_raw_contact_pii():
    row = SPECS["daily_close_sequence_subscription"].build(
        [_subscription()], INGESTED)[0]
    assert row["status"] == "finished"
    assert row["status_reason"] == "reply-received"
    assert row["contact_email"] == "redacted@example.com"
    assert row["calls_assigned_to_json"] == '["user_AAA"]'
    assert row["start_date"] is None


def test_subscription_start_date_is_a_date_when_present():
    row = SPECS["daily_close_sequence_subscription"].build(
        [_subscription(start_date="2023-08-01")], INGESTED)[0]
    assert row["start_date"] == "2023-08-01"


def test_form_submission_keeps_source_url_and_formfld_values():
    row = SPECS["daily_close_form_submission"].build([_form_submission()], INGESTED)[0]
    assert "gclid=X" in row["source_url"]
    assert row["source_url_normalized"] == "https://clientco.com/team-building/"
    assert row["values_json"] == '{"formfld_abc":"22"}'
    assert row["values_by_name_json"] == '{"Group size":"22"}'
    assert row["activity_at"].endswith("+00:00")


# --------------------------------------------------------------------------- #
# Pagination guard rails (through each spec's fetch(get))
# --------------------------------------------------------------------------- #
def test_fetch_walks_offset_pages_until_has_more_false():
    get = _pager([([_user(id="user_1")], True), ([_user(id="user_2")], False)])
    rows = SPECS["dim_close_user"].fetch(get)
    assert [r["id"] for r in rows] == ["user_1", "user_2"]
    assert [c[1]["_skip"] for c in get.calls] == [0, 1]


def test_fetch_sends_the_declared_projection():
    get = _pager([([], False)])
    SPECS["dim_close_user"].fetch(get)
    path, params = get.calls[0]
    assert path == "user"
    assert params["_fields"] == ",".join(dimensions.USER_FIELDS)
    assert params["_limit"] == 200 and params["_skip"] == 0


def test_endpoints_with_a_100_row_ceiling_ask_for_100():
    """Close answers HTTP 400 to _limit=200 on /outcome/ and /form_submission/."""
    for name in ("dim_close_outcome", "daily_close_form_submission"):
        spec = SPECS[name]
        get = _pager([([], False)])
        spec.fetch(get)
        assert get.calls[0][1]["_limit"] == 100, name
        assert spec.page_size == 100, name


def test_default_endpoints_ask_for_200():
    for name in ("dim_close_user", "dim_close_group", "daily_close_sequence",
                 "daily_close_sequence_subscription"):
        spec = SPECS[name]
        get = _pager([([], False)])
        spec.fetch(get)
        assert get.calls[0][1]["_limit"] == 200, name


def test_repeated_id_across_pages_raises():
    get = _pager([([_user(id="user_1")], True), ([_user(id="user_1")], False)])
    try:
        SPECS["dim_close_user"].fetch(get)
    except dimensions.DimensionsPagingError as exc:
        assert "twice" in str(exc)
    else:
        raise AssertionError("expected DimensionsPagingError")


def test_has_more_with_empty_page_raises():
    try:
        SPECS["dim_close_group"].fetch(_pager([([], True)]))
    except dimensions.DimensionsPagingError as exc:
        assert "empty page" in str(exc)
    else:
        raise AssertionError("expected DimensionsPagingError")


def test_subscription_fetch_walks_every_sequence_and_rejects_cross_sequence_dupes():
    calls = []

    def get(path, params):
        calls.append((path, dict(params)))
        if path == "sequence":
            return {"data": [{"id": "seq_A"}, {"id": "seq_B"}], "has_more": False}
        seq = params["sequence_id"]
        return {"data": [_subscription(id=f"sub_{seq}", sequence_id=seq)],
                "has_more": False}

    rows = SPECS["daily_close_sequence_subscription"].fetch(get)
    assert [r["id"] for r in rows] == ["sub_seq_A", "sub_seq_B"]
    assert [c[0] for c in calls] == ["sequence", "sequence_subscription",
                                     "sequence_subscription"]
    assert calls[1][1]["sequence_id"] == "seq_A"
    assert "_fields" in calls[1][1]

    def duplicating(path, params):
        if path == "sequence":
            return {"data": [{"id": "seq_A"}, {"id": "seq_B"}], "has_more": False}
        return {"data": [_subscription(id="sub_SAME",
                                       sequence_id=params["sequence_id"])],
                "has_more": False}

    try:
        SPECS["daily_close_sequence_subscription"].fetch(duplicating)
    except dimensions.DimensionsPagingError as exc:
        assert "more than one sequence" in str(exc)
    else:
        raise AssertionError("expected DimensionsPagingError")


# --------------------------------------------------------------------------- #
# DDL / MERGE
# --------------------------------------------------------------------------- #
def test_ddl_lists_every_column_in_schema_order():
    for spec in SPECS.values():
        ddl = dimensions.create_table_ddl(f"p.d.{spec.name}", spec.schema)
        positions = [ddl.index(f"  {name} {typ}") for name, typ in spec.schema]
        assert positions == sorted(positions)


def test_merge_is_keyed_and_never_updates_the_key():
    for spec in SPECS.values():
        sql = dimensions.build_merge_sql(f"p.d.{spec.name}", spec.schema, spec.keys)
        key = spec.keys[0]
        assert f"ON T.{key} = S.{key}" in sql
        update_clause = sql.split("UPDATE SET", 1)[1].split("WHEN NOT MATCHED", 1)[0]
        assert f"{key} = S.{key}" not in update_clause
