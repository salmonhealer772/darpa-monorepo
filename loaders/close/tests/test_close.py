"""Offline tests for darpa-close-loader: field mapping, join, channel, MERGE SQL.

No network, no BigQuery — synthetic Close payloads only. Run with `pytest -q`.

Two things are deliberately nailed down here:

  * the **17 lead + 22 opportunity columns the live tables already had** are
    unchanged, in the same order, with the same types (``ORIGINAL_*`` below) —
    the refactor into modules did not move a single existing column;
  * every column B1 added is projected, built, NULL when Close omits it, and
    covered by the generated MERGE.
"""
import base64
import json

import pytest
from google.api_core.exceptions import NotFound

import close_bq as bq
import close_client as client
import close_fields as fields
import main
import objects
from objects import lead, opportunity

INGESTED = "2026-11-24T01:02:03+00:00"

# A lead shaped exactly like GET /api/v1/lead/ returns it: the source value is
# reachable both flattened (`custom.<id>`) and inside the name-keyed dict.
LEAD = {
    "id": "lead_ABC",
    "name": "La Jolla Country Day School",
    "display_name": "10th Grade - LJCDS",
    "status_label": "Opportunity",
    "addresses": [{"address_1": "9490 Genesee Ave", "address_2": "",
                   "city": "La Jolla", "state": "CA", "zipcode": "92037"}],
    "contacts": [
        {"id": "cont_1", "name": "No Email Person", "emails": [], "phones": []},
        {"id": "cont_2", "name": "Jamie Rep", "title": "Teacher",
         "emails": [{"email": "redacted@example.com", "type": "office"}],
         "phones": [{"phone": "+185****0100",
                     "phone_formatted": "+1 858-555-0100", "type": "office"}]},
        {"id": "cont_3", "name": "Phone Only", "emails": [],
         "phones": [{"phone": "+180****0199",
                     "phone_formatted": "+1 805-555-0199", "type": "mobile"}]},
    ],
    "custom": {
        "How did they hear about us/contact us?*": ["Repeat", "Repeat from inbound"],
        "Trip Start Date": "2027-09-20",
        "Trip End Date": "2027-09-24",
        "Budget": "$400 per student",
        "Final Guest Count Given Prior to Trip": "32 total (28 students, 4 chaperones)",
        "County*": "San Diego County",
        "Activity Category": ["Beach Day", "Camping"],
    },
    "date_updated": "2026-11-24T00:46:59.689000+00:00",
    # --- fields B1 added ------------------------------------------------ #
    "status_id": "stat_hSR6xA0RkuvVVtHXQCuEgTrAC0IwsZjJQiMnmAVU2Sd",
    "date_created": "2026-11-20T18:12:44.512000+00:00",
    "created_by": "user_iEOFUycV5VTgHPqOhGwGWh24eI6kuzN8M4fidd6BMF4",
    "created_by_name": "Jessica Vazquez",
    "updated_by": "user_woCEKLplrbypomeqtTktHSLg1A6t6QH7GKnNd5XygGp",
    "updated_by_name": "Samantha Stolzoff",
    "description": "Google Drive: https://drive.google.com/drive/u/0/folders/abc",
    "url": "https://www.ljcds.org/",
    "html_url": "https://app.close.com/lead/lead_ABC/",
    "organization_id": "orga_OSntmuEfLPGr1awps2oop78TONzgM1vGZxD2bDinACE",
    "contact_ids": ["cont_1", "cont_2", "cont_3"],
    "contacts_summary": "Jamie Rep +2",
    "primary_address_full": "9490 Genesee Ave, La Jolla, CA 92037, United States",
    "primary_address_summary": "United States",
}
LEAD["custom.lcf_A91Dx7I1c6xlvBXnBiwVmgeTidAUWeC6Dx2d94Fjjnr"] = ["Repeat", "Repeat from inbound"]

OPPORTUNITY = {
    "id": "oppo_XYZ",
    "lead_id": "lead_ABC",
    "lead_name": "10th Grade - LJCDS",
    "contact_id": "cont_2",
    "contact_name": "Jamie Rep",
    "value": 636260,
    "value_currency": "USD",
    "value_period": "one_time",
    "status_type": "won",
    "status_label": "Won - Final Payment Received",
    "date_won": "2027-09-20",
    "date_lost": None,
    "confidence": 100,
    "expected_value": 6362.6,
    "custom": {"Trip Start Date": "2027-09-20", "Trip End Date": "2027-09-24"},
    "date_updated": "2026-11-24T00:07:00.523000+00:00",
    # --- fields B1 added ------------------------------------------------ #
    "pipeline_id": "pipe_2p0RWPIEocrqvUhbQ0Okj8",
    "pipeline_name": "Repeat Client",
    "user_id": "user_wY5UyDsXOb5BcXubcBfjOXl7VyggiEVKFRx2lEvpdTB",
    "user_name": "Claire Faith",
    "date_created": "2026-11-25T18:49:20.720000+00:00",
    "status_id": "stat_o878YOCu3cFaimdRKz76zzTyeQePgyk9y3qUTqvwEGO",
    "status_display_name": "Repeat Client: Not rebooking",
    "value_formatted": "$6,362.60",
    "annualized_value": 636260,
    "annualized_expected_value": 6362.6,
    "created_by": "user_wY5UyDsXOb5BcXubcBfjOXl7VyggiEVKFRx2lEvpdTB",
    "created_by_name": "Claire Faith",
    "updated_by": "user_w5Yq3dNc0TsLWBoH0d3uDr5EpGGSAP0RjbnfIVR3Fcg",
    "updated_by_name": "Samantha Stolzoff",
    "note": "Deposit paid, contract signed.",
    "note_html": "<body><p>Deposit paid, contract signed.</p></body>",
    "is_stalled": False,
    "suggested_action": {"action": "change_status",
                         "details": {"status_id": "stat_abc"}},
    "stall_status": {"communication_issue": "no_issue",
                     "next_action": {"action": "adjust_close_date",
                                     "justification": "pushed twice"}},
    "attachments": [{"id": "att_1", "filename": "contract.pdf",
                     "content_type": "application/pdf", "size": 91234,
                     "url": "https://files.close.com/att_1"}],
    "organization_id": "orga_OSntmuEfLPGr1awps2oop78TONzgM1vGZxD2bDinACE",
}

# The live tables' columns BEFORE this change — measured with
# `bq show --schema darpa-pipeline:darpa.daily_close_lead` on 2026-11-29.
ORIGINAL_LEAD_17 = (
    ("lead_id", "STRING"), ("lead_name", "STRING"), ("status_label", "STRING"),
    ("address", "STRING"), ("lead_source", "STRING"),
    ("lead_source_channel", "STRING"), ("contacts_json", "STRING"),
    ("primary_email", "STRING"), ("primary_phone", "STRING"),
    ("trip_start_date", "DATE"), ("trip_end_date", "DATE"), ("budget", "STRING"),
    ("group_size", "STRING"), ("county", "STRING"), ("activity_category", "STRING"),
    ("date_updated", "TIMESTAMP"), ("ingested_at", "TIMESTAMP"),
)
ORIGINAL_OPPORTUNITY_22 = (
    ("opportunity_id", "STRING"), ("lead_id", "STRING"), ("lead_name", "STRING"),
    ("contact_id", "STRING"), ("contact_name", "STRING"),
    ("contact_email", "STRING"), ("contact_phone", "STRING"), ("value", "INT64"),
    ("value_currency", "STRING"), ("value_period", "STRING"),
    ("status_type", "STRING"), ("status_label", "STRING"), ("date_won", "DATE"),
    ("date_lost", "DATE"), ("confidence", "INT64"), ("expected_value", "FLOAT64"),
    ("lead_source", "STRING"), ("lead_source_channel", "STRING"),
    ("trip_start_date", "DATE"), ("trip_end_date", "DATE"),
    ("date_updated", "TIMESTAMP"), ("ingested_at", "TIMESTAMP"),
)

NEW_LEAD_COLUMNS = (
    "date_created", "status_id", "created_by", "created_by_name", "updated_by",
    "updated_by_name", "description", "url", "html_url", "organization_id",
    "contact_ids", "contacts_summary", "primary_address_full",
    "primary_address_summary",
)
NEW_OPPORTUNITY_COLUMNS = (
    "pipeline_id", "pipeline_name", "user_id", "user_name", "date_created",
    "status_id", "status_display_name", "value_formatted", "annualized_value",
    "annualized_expected_value", "created_by", "created_by_name", "updated_by",
    "updated_by_name", "note", "note_html", "is_stalled", "suggested_action",
    "stall_status", "attachments", "organization_id",
)


@pytest.fixture(autouse=True)
def _clean_context():
    """Every test starts with an empty run context and leaves one behind."""
    objects.bind_context(objects.Context())
    yield
    objects.bind_context(objects.Context())


def lead_rows(leads=None):
    return lead.build_rows(leads if leads is not None else [LEAD], INGESTED)


def opportunity_rows(opps=None, leads=None):
    leads_by_id = {"lead_ABC": LEAD} if leads is None else leads
    return opportunity.build_opportunity_rows(
        opps if opps is not None else [OPPORTUNITY], leads_by_id, INGESTED)


# --------------------------------------------------------------------------- #
# The existing tables are unchanged
# --------------------------------------------------------------------------- #

def test_lead_schema_keeps_the_original_17_columns_in_order():
    assert lead.SCHEMA[:len(ORIGINAL_LEAD_17) - 1] == ORIGINAL_LEAD_17[:-1]
    # ingested_at is still the last column of the table.
    assert lead.SCHEMA[-1] == ("ingested_at", "TIMESTAMP")


def test_opportunity_schema_keeps_the_original_22_columns_in_order():
    assert opportunity.SCHEMA[:len(ORIGINAL_OPPORTUNITY_22) - 1] == ORIGINAL_OPPORTUNITY_22[:-1]
    assert opportunity.SCHEMA[-1] == ("ingested_at", "TIMESTAMP")


def test_lead_schema_is_the_17_plus_the_14_new_columns():
    names = [name for name, _ in lead.SCHEMA]
    assert len(names) == 31
    assert set(NEW_LEAD_COLUMNS) <= set(names)
    assert names[-2] == NEW_LEAD_COLUMNS[-1]      # new block sits before ingested_at


def test_opportunity_schema_is_the_22_plus_the_21_new_columns():
    names = [name for name, _ in opportunity.SCHEMA]
    assert len(names) == 43
    assert set(NEW_OPPORTUNITY_COLUMNS) <= set(names)
    assert names[-2] == NEW_OPPORTUNITY_COLUMNS[-1]


def test_original_columns_are_unchanged_and_still_in_relative_order():
    """The 17 / 22 live columns are still there, in the same relative order."""
    for original, current in ((ORIGINAL_LEAD_17, lead.SCHEMA),
                              (ORIGINAL_OPPORTUNITY_22, opportunity.SCHEMA)):
        original_names = [name for name, _ in original]
        positions = [i for i, (name, _) in enumerate(current) if name in original_names]
        assert [current[i][0] for i in positions] == original_names


def test_no_original_column_changed_type():
    for original, current in ((ORIGINAL_LEAD_17, lead.SCHEMA),
                              (ORIGINAL_OPPORTUNITY_22, opportunity.SCHEMA)):
        by_name = dict(current)
        for name, typ in original:
            assert by_name[name] == typ, name


def test_money_columns_of_the_new_block_are_cents_typed():
    by_name = dict(opportunity.SCHEMA)
    assert by_name["annualized_value"] == "INT64"
    assert by_name["annualized_expected_value"] == "FLOAT64"
    assert by_name["value"] == "INT64"


# --------------------------------------------------------------------------- #
# Custom field access
# --------------------------------------------------------------------------- #

def test_custom_value_reads_flattened_id_key():
    lead_obj = {"custom.lcf_X": ["A", "B"]}
    assert fields.custom_value(lead_obj, "lcf_X", "Some Name") == "A; B"


def test_custom_value_falls_back_to_name_key_with_and_without_star():
    assert fields.custom_value({"custom": {"County*": "Ventura"}}, "cf_Y", "County*") == "Ventura"
    assert fields.custom_value({"custom": {"County": "Ventura"}}, "cf_Y", "County*") == "Ventura"


def test_custom_value_falls_back_to_bare_id_key():
    assert fields.custom_value({"custom": {"lcf_X": "Z"}}, "lcf_X", "Nope") == "Z"


def test_custom_value_missing_is_none_not_empty_string():
    assert fields.custom_value({}, "lcf_X", "Nope") is None
    assert fields.custom_value({"custom": {"Other": ""}}, "lcf_X", "Nope") is None
    assert fields.custom_value({"custom.lcf_X": []}, "lcf_X", None) is None


# --------------------------------------------------------------------------- #
# Channel normalization
# --------------------------------------------------------------------------- #

@pytest.mark.parametrize("choice,channel", [
    ("Google", "google"),
    ("Search Engine", "search"),
    ("Facebook, Insta, Twitter, other Social Media", "facebook-social"),
    ("Called clientco directly (phone)", "direct"),
    ("Emailed us directly", "direct"),
    ("Online Chat", "direct"),
    ("Friend", "referral"),
    ("Hotel Referral", "referral"),
    ("DMC Referral", "referral"),
    ("School/fellow teacher Referral", "referral"),
    ("Visit clientco Referral", "referral"),
    ("Repeat", "repeat"),
    ("Repeat from inbound", "repeat"),
    ("Repeat from outbound", "repeat"),
    ('Previous "Did Not Book" lead', "repeat"),
    ("Outbound", "outbound"),
    ("Request for Proposal form - CTB website", "web-form"),
    ("Request for Proposal form - clientco website", "web-form"),
    ("Other", "other"),
    ("CINP", "other"),
    ("Chamber of Commerce Meeting 1/26", "other"),
])
def test_normalize_channel_maps_every_choice(choice, channel):
    assert fields.normalize_channel(choice) == channel


def test_normalize_channel_empty_is_null_not_other():
    assert fields.normalize_channel(None) is None
    assert fields.normalize_channel("") is None
    assert fields.normalize_channel("   ") is None


def test_normalize_channel_uses_first_of_a_multiselect():
    assert fields.normalize_channel("Repeat; Repeat from inbound") == "repeat"
    assert fields.normalize_channel("Google; Friend") == "google"


# --------------------------------------------------------------------------- #
# Contact resolution
# --------------------------------------------------------------------------- #

def test_resolve_contact_prefers_the_opportunitys_contact_id():
    contact = fields.resolve_contact(LEAD, "cont_3")
    assert contact["id"] == "cont_3"


def test_resolve_contact_falls_back_to_first_with_email():
    contact = fields.resolve_contact(LEAD, None)
    assert contact["id"] == "cont_2"


def test_resolve_contact_falls_back_to_first_with_phone():
    lead_obj = {"contacts": [{"id": "a", "emails": [], "phones": []},
                             {"id": "b", "emails": [], "phones": [{"phone": "+1"}]}]}
    assert fields.resolve_contact(lead_obj, None)["id"] == "b"


def test_resolve_contact_unknown_id_falls_back():
    assert fields.resolve_contact(LEAD, "cont_deleted")["id"] == "cont_2"


def test_resolve_contact_without_contacts_is_none():
    assert fields.resolve_contact({"contacts": []}, None) is None
    assert fields.resolve_contact(None, "cont_1") is None


def test_contact_phone_prefers_the_formatted_number():
    assert fields.contact_phone(LEAD["contacts"][1]) == "+1 858-555-0100"


# --------------------------------------------------------------------------- #
# Dates + numbers
# --------------------------------------------------------------------------- #

def test_to_date_accepts_plain_and_timestamp_forms():
    assert fields.to_date("2027-09-20") == "2027-09-20"
    assert fields.to_date("2026-11-24T00:07:00.523000+00:00") == "2026-11-23"  # 16:07 PST
    assert fields.to_date(None) is None
    assert fields.to_date("not-a-date") is None


def test_to_date_shifts_utc_midnight_into_the_business_day():
    # 01:00 UTC on the 25th is still the 24th in Pacific time.
    assert fields.to_date("2026-11-25T01:00:00+00:00") == "2026-11-24"


def test_to_timestamp_round_trips_and_rejects_garbage():
    assert fields.to_timestamp("2026-11-24T00:07:00.523000+00:00") == \
        "2026-11-24T00:07:00.523000+00:00"
    assert fields.to_timestamp("2026-11-24") is None


def test_to_bool_reads_close_booleans_and_nulls_out_junk():
    assert fields.to_bool(True) is True
    assert fields.to_bool(False) is False
    assert fields.to_bool("true") is True
    assert fields.to_bool(None) is None
    assert fields.to_bool("maybe") is None


def test_json_text_serialises_nested_values_and_nulls_out_empty():
    assert fields.json_text([{"a": 1}]) == '[{"a":1}]'
    assert fields.json_text({"action": "change_status"}) == '{"action":"change_status"}'
    assert fields.json_text([]) is None
    assert fields.json_text({}) is None
    assert fields.json_text(None) is None


def test_value_is_kept_in_raw_cents():
    assert opportunity_rows()[0]["value"] == 636260      # $6,362.60 — never / 100


# --------------------------------------------------------------------------- #
# Row building (the join)
# --------------------------------------------------------------------------- #

def test_build_opportunity_rows_denormalizes_lead_source_and_contact():
    rows = opportunity_rows()
    assert len(rows) == 1
    row = rows[0]
    assert row["opportunity_id"] == "oppo_XYZ"
    assert row["lead_id"] == "lead_ABC"
    assert row["contact_id"] == "cont_2"
    assert row["contact_email"] == "redacted@example.com"
    assert row["contact_phone"] == "+1 858-555-0100"
    assert row["lead_source"] == "Repeat; Repeat from inbound"
    assert row["lead_source_channel"] == "repeat"
    assert row["trip_start_date"] == "2027-09-20"
    assert row["value_period"] == "one_time"
    assert row["status_label"] == "Won - Final Payment Received"


def test_build_opportunity_rows_survives_a_missing_lead():
    row = opportunity_rows(leads={})[0]
    assert row["lead_source"] is None
    assert row["lead_source_channel"] is None
    assert row["contact_email"] is None
    assert row["value"] == 636260


def test_build_opportunity_rows_prefers_opportunity_trip_dates():
    opp = dict(OPPORTUNITY, **{"custom": {"Trip Start Date": "2027-10-01"}})
    rows = opportunity_rows([opp])
    assert rows[0]["trip_start_date"] == "2027-10-01"
    assert rows[0]["trip_end_date"] == "2027-09-24"      # falls back to the lead


def test_build_opportunity_rows_skips_a_row_without_an_id():
    assert opportunity_rows([{"lead_id": "x"}]) == []


def test_build_lead_rows_carries_json_attribution_and_scalars():
    row = lead_rows()[0]
    assert row["lead_id"] == "lead_ABC"
    assert row["lead_name"] == "10th Grade - LJCDS"
    assert row["address"] == "9490 Genesee Ave, La Jolla, CA, 92037"
    assert row["primary_email"] == "redacted@example.com"
    assert row["primary_phone"] == "+1 858-555-0100"
    assert row["lead_source_channel"] == "repeat"
    assert row["budget"] == "$400 per student"
    assert row["group_size"] == "32 total (28 students, 4 chaperones)"
    assert row["county"] == "San Diego County"
    assert row["activity_category"] == "Beach Day; Camping"
    assert row["trip_start_date"] == "2027-09-20"
    assert row["ingested_at"] == INGESTED
    contacts = json.loads(row["contacts_json"])
    assert [c["id"] for c in contacts] == ["cont_1", "cont_2", "cont_3"]


def test_build_lead_rows_with_no_contacts_is_null_not_a_crash():
    rows = lead_rows([{"id": "lead_Z", "name": "Empty", "contacts": []}])
    assert rows[0]["primary_email"] is None
    assert rows[0]["contacts_json"] is None


# --------------------------------------------------------------------------- #
# The columns B1 added
# --------------------------------------------------------------------------- #

def test_build_lead_rows_populates_every_new_column():
    row = lead_rows()[0]
    assert row["date_created"] == "2026-11-20T18:12:44.512000+00:00"
    assert row["status_id"] == LEAD["status_id"]
    assert row["created_by"] == LEAD["created_by"]
    assert row["created_by_name"] == "Jessica Vazquez"
    assert row["updated_by"] == LEAD["updated_by"]
    assert row["updated_by_name"] == "Samantha Stolzoff"
    assert row["description"].startswith("Google Drive:")
    assert row["url"] == "https://www.ljcds.org/"
    assert row["html_url"] == "https://app.close.com/lead/lead_ABC/"
    assert row["organization_id"] == LEAD["organization_id"]
    assert json.loads(row["contact_ids"]) == ["cont_1", "cont_2", "cont_3"]
    assert row["contacts_summary"] == "Jamie Rep +2"
    assert row["primary_address_full"] == LEAD["primary_address_full"]
    assert row["primary_address_summary"] == "United States"


def test_build_lead_rows_leaves_new_columns_null_when_close_omits_them():
    row = lead_rows([{"id": "lead_MIN"}])[0]
    for name in NEW_LEAD_COLUMNS:
        assert row[name] is None, name


def test_build_opportunity_rows_populates_every_new_column():
    row = opportunity_rows()[0]
    assert row["pipeline_id"] == "pipe_2p0RWPIEocrqvUhbQ0Okj8"
    assert row["pipeline_name"] == "Repeat Client"
    assert row["user_id"] == OPPORTUNITY["user_id"]
    assert row["user_name"] == "Claire Faith"
    assert row["date_created"] == "2026-11-25T18:49:20.720000+00:00"
    assert row["status_id"] == OPPORTUNITY["status_id"]
    assert row["status_display_name"] == "Repeat Client: Not rebooking"
    assert row["value_formatted"] == "$6,362.60"
    assert row["annualized_value"] == 636260           # cents
    assert row["annualized_expected_value"] == 6362.6  # cents, weighted
    assert row["created_by"] == OPPORTUNITY["created_by"]
    assert row["created_by_name"] == "Claire Faith"
    assert row["updated_by_name"] == "Samantha Stolzoff"
    assert row["note"] == "Deposit paid, contract signed."
    assert row["note_html"].startswith("<body>")
    assert row["is_stalled"] is False
    assert json.loads(row["suggested_action"])["action"] == "change_status"
    assert json.loads(row["stall_status"])["communication_issue"] == "no_issue"
    assert json.loads(row["attachments"])[0]["filename"] == "contract.pdf"
    assert row["organization_id"] == OPPORTUNITY["organization_id"]


def test_build_opportunity_rows_leaves_new_columns_null_when_close_omits_them():
    row = opportunity_rows([{"id": "oppo_MIN", "lead_id": "lead_ABC"}])[0]
    for name in NEW_OPPORTUNITY_COLUMNS:
        assert row[name] is None, name


def test_an_empty_value_formatted_is_null_not_an_empty_string():
    row = opportunity_rows([dict(OPPORTUNITY, value_formatted="")])[0]
    assert row["value_formatted"] is None


def test_is_stalled_false_survives_the_round_trip():
    row = opportunity_rows()[0]
    assert row["is_stalled"] is False
    assert json.dumps([row])              # False must not become NULL


# --------------------------------------------------------------------------- #
# Dedupe
# --------------------------------------------------------------------------- #

def test_dedupe_collapses_identical_rows():
    rows = [{"opportunity_id": "a", "value": 1, "ingested_at": "t"},
            {"opportunity_id": "a", "value": 1, "ingested_at": "t"}]
    assert len(bq.dedupe_rows(rows, ("opportunity_id",), "t")) == 1


def test_dedupe_raises_on_a_conflicting_key():
    rows = [{"opportunity_id": "a", "value": 1, "ingested_at": "t"},
            {"opportunity_id": "a", "value": 2, "ingested_at": "t"}]
    with pytest.raises(bq.ConflictingDuplicateError):
        bq.dedupe_rows(rows, ("opportunity_id",), "t")


# --------------------------------------------------------------------------- #
# Pagination (stub transport — the `get` callable, not the network)
# --------------------------------------------------------------------------- #

def test_fetch_all_pages_until_has_more_is_false():
    pages = [
        {"data": [{"id": "1"}, {"id": "2"}], "has_more": True, "total_results": 3},
        {"data": [{"id": "3"}], "has_more": False, "total_results": 3},
    ]
    seen = []

    def get(path, params=None):
        seen.append(params["_skip"])
        return pages.pop(0)

    rows = client.fetch_all("lead", get, "id", 2, 10)
    assert [r["id"] for r in rows] == ["1", "2", "3"]
    assert seen == [0, 2]


def test_fetch_all_refuses_a_repeated_object():
    pages = [
        {"data": [{"id": "1"}], "has_more": True},
        {"data": [{"id": "1"}], "has_more": True},
    ]
    with pytest.raises(client.CloseApiError):
        client.fetch_all("lead", lambda *a, **k: pages.pop(0), "id", 1, 10)


def test_fetch_all_honours_the_max_rows_cap():
    get = lambda *a, **k: {"data": [{"id": "1"}, {"id": "2"}], "has_more": True}
    assert len(client.fetch_all("lead", get, "id", 2, 10, max_rows=2)) == 2


def test_fetch_all_raises_when_all_pages_are_exhausted():
    get = lambda *a, **k: {"data": [{"id": "x"}], "has_more": True}
    with pytest.raises(client.CloseApiError):
        client.fetch_all("lead", get, "id", 1, 3)


def test_projection_keeps_order_dedupes_and_refuses_empty():
    assert client.projection(("id", "name", "id")) == "id,name"
    assert client.projection("id,name") == "id,name"
    with pytest.raises(ValueError):
        client.projection(())


def test_client_for_issues_get_and_never_leaks_the_key(monkeypatch):
    calls = []

    def fake_close_get(path, api_key, params=None, **kwargs):
        calls.append((path, params, "api_key_not_logged"))
        assert api_key == "api_key_not_logged"        # the closure holds it
        return {"data": [], "has_more": False}

    monkeypatch.setattr(client, "close_get", fake_close_get)
    get = client.client_for("api_key_not_logged")
    assert get("lead", {"_limit": 1}) == {"data": [], "has_more": False}
    assert calls == [("lead", {"_limit": 1}, "api_key_not_logged")]


# --------------------------------------------------------------------------- #
# Request shape + MERGE SQL
# --------------------------------------------------------------------------- #

def test_auth_header_is_basic_key_with_empty_password():
    assert client.auth_header("api_abc") == \
        "Basic " + base64.b64encode(b"api_abc:").decode("ascii")


@pytest.mark.parametrize("spec", [lead.TABLES[0], opportunity.TABLES[0]])
def test_merge_sql_is_keyed_and_covers_every_column(spec):
    sql = bq.build_merge_sql("p.d.t", spec.schema, spec.keys)
    assert "MERGE `p.d.t` AS T" in sql
    assert f"ON T.{spec.keys[0]} = S.{spec.keys[0]}" in sql
    assert f"UPDATE SET {spec.keys[0]} = S.{spec.keys[0]}" not in sql
    for name, _ in spec.schema:
        assert f"AS {name}" in sql
        assert f"S.{name}" in sql


def test_merge_sql_never_keys_on_a_payload_column():
    for spec in objects.specs():
        columns = [name for name, _ in spec.schema]
        assert spec.keys[0] == columns[0]
        assert set(spec.keys).issubset(columns)


@pytest.mark.parametrize("module,rows_fn", [
    (lead, lambda: lead_rows()),
    (opportunity, lambda: opportunity_rows()),
])
def test_schemas_cover_every_row_field(module, rows_fn):
    row = rows_fn()[0]
    assert set(row) == {name for name, _ in module.SCHEMA}


def test_every_row_value_is_json_serialisable():
    json.dumps([opportunity_rows()[0]])   # would raise on a datetime/date object
    json.dumps([lead_rows()[0]])


def test_selected_columns_carry_their_declared_types():
    assert bq.select_expression("value", "INT64") == "CAST(JSON_VALUE(r, '$.value') AS INT64)"
    assert bq.select_expression("is_stalled", "BOOL") == \
        "CAST(JSON_VALUE(r, '$.is_stalled') AS BOOL)"
    assert bq.select_expression("annualized_value", "INT64").startswith("CAST(")
    with pytest.raises(ValueError):
        bq.select_expression("x", "GEOGRAPHY")


# --------------------------------------------------------------------------- #
# The `_fields` projection covers the schema
# --------------------------------------------------------------------------- #

@pytest.mark.parametrize("module", [lead, opportunity])
def test_every_column_is_either_projected_or_derived(module):
    projected = set(module.FIELDS) | set(module.DERIVED)
    for name, _ in module.SCHEMA:
        assert name in projected, f"{module.NAME}.{name} is never populated"


@pytest.mark.parametrize("module,new_columns", [
    (lead, NEW_LEAD_COLUMNS), (opportunity, NEW_OPPORTUNITY_COLUMNS)])
def test_every_new_b1_column_is_requested_from_close(module, new_columns):
    for name in new_columns:
        assert name in module.FIELDS, name


# --------------------------------------------------------------------------- #
# Schema reconciliation against an existing table
# --------------------------------------------------------------------------- #

def test_missing_columns_returns_only_what_the_table_lacks():
    existing = [("lead_id", "STRING"), ("date_created", "TIMESTAMP")]
    missing = [name for name, _ in bq.missing_columns(lead.SCHEMA, existing)]
    assert "date_created" not in missing
    assert "pipeline_id" not in missing
    assert "contacts_summary" in missing


def test_type_comparison_accepts_bigquery_legacy_names():
    existing = [("value", "INTEGER"), ("expected_value", "FLOAT"),
                ("is_stalled", "BOOLEAN")]
    assert bq.mismatched_columns(opportunity.SCHEMA, existing) == []
    bad = [("value", "STRING")]
    assert bq.mismatched_columns(opportunity.SCHEMA, bad) == [
        "value: table=STRING declared=INT64"]


class _FakeTable:
    def __init__(self, schema):
        self.schema = [_FakeField(name, typ) for name, typ in schema]


class _FakeField:
    def __init__(self, name, field_type):
        self.name = name
        self.field_type = field_type


class _FakeJob:
    job_id = "job_fake"

    def result(self):
        return None


class _FakeBQ:
    """Just enough of bigquery.Client to exercise ensure_table offline."""

    def __init__(self, existing_schema=None):
        self.existing_schema = existing_schema
        self.queries = []
        self.created = None

    def get_table(self, table_id):
        if self.existing_schema is None:
            raise NotFound(f"{table_id} not found")
        return _FakeTable(self.existing_schema)

    def create_table(self, table):
        self.created = table
        return table

    def query(self, sql, **kwargs):
        self.queries.append(sql)
        return _FakeJob()


def test_ensure_table_creates_a_missing_table_with_the_declared_schema():
    fake = _FakeBQ(existing_schema=None)
    added = bq.ensure_table(fake, "p.d.daily_close_lead", lead.SCHEMA)
    assert added == []
    assert [f.name for f in fake.created.schema] == [n for n, _ in lead.SCHEMA]
    assert fake.queries == []


def test_ensure_table_adds_only_the_missing_columns_and_never_drops_or_retypes():
    fake = _FakeBQ(existing_schema=ORIGINAL_LEAD_17)
    added = bq.ensure_table(fake, "p.d.daily_close_lead", lead.SCHEMA)
    assert added == list(NEW_LEAD_COLUMNS)
    assert len(fake.queries) == len(NEW_LEAD_COLUMNS)
    for sql in fake.queries:
        assert sql.startswith("ALTER TABLE `p.d.daily_close_lead` ADD COLUMN IF NOT EXISTS")
        assert "DROP" not in sql.upper()
        assert "ALTER COLUMN" not in sql.upper()


def test_ensure_table_is_a_no_op_when_the_table_already_matches():
    fake = _FakeBQ(existing_schema=list(lead.SCHEMA))
    assert bq.ensure_table(fake, "p.d.daily_close_lead", lead.SCHEMA) == []
    assert fake.queries == []


# --------------------------------------------------------------------------- #
# The registry / table contract
# --------------------------------------------------------------------------- #

def test_registry_streams_the_two_live_tables_first():
    """The two live tables are always streamed, in this order. Other object
    modules may be wired in behind them — the registry must not forbid that."""
    names = [spec.name for spec in objects.specs()]
    assert names[:2] == ["daily_close_lead", "daily_close_opportunity"]
    assert len(names) == len(set(names))          # one spec per table


def test_a_table_spec_carries_everything_the_loop_needs():
    for spec in objects.specs():
        assert spec.keys[0] == spec.schema[0][0]
        assert callable(spec.build) and callable(spec.fetch)
        assert spec.source.startswith("GET /api/v1/")


def test_registry_contract_validates():
    objects.validate()


def test_a_broken_spec_is_rejected_by_validate():
    broken = objects.TableSpec("t", (("not_the_key", "STRING"),), ("id",),
                               lambda p, i: [], lambda g: [], "GET /x/")
    with pytest.raises(RuntimeError):
        objects.validate((broken,))


def test_a_duplicate_table_is_rejected_by_validate():
    spec = objects.TableSpec("t", (("id", "STRING"),), ("id",),
                             lambda p, i: [], lambda g: [], "GET /x/")
    with pytest.raises(RuntimeError):
        objects.validate((spec, spec))


def test_a_foreign_table_spec_plugs_in_unchanged():
    """B3/B5 declare their own TableSpec dataclass. The loop duck-types, so a
    foreign spec with the same attributes must validate and drive the same SQL."""
    from dataclasses import dataclass

    @dataclass(frozen=True)
    class TheirSpec:                      # their field order, not ours
        name: str
        schema: tuple
        keys: tuple
        fetch: object
        build: object
        source: str

    theirs = TheirSpec("daily_close_activity",
                       (("activity_id", "STRING"), ("lead_id", "STRING")),
                       ("activity_id",),
                       lambda get, **kw: [{"id": "acti_1"}],
                       lambda payloads, ingested_at: [
                           {"activity_id": "acti_1", "lead_id": "lead_1",
                            "ingested_at": ingested_at}],
                       "GET /api/v1/activity/")
    objects.validate((theirs,))            # must not raise
    rows = theirs.build(theirs.fetch(lambda p, q=None: {"data": [], "has_more": False}),
                        INGESTED)
    assert bq.dedupe_rows(rows, theirs.keys, theirs.name)[0]["activity_id"] == "acti_1"
    sql = bq.build_merge_sql("p.d.daily_close_activity", theirs.schema, theirs.keys)
    assert "MERGE `p.d.daily_close_activity` AS T" in sql
    assert "T.activity_id = S.activity_id" in sql


def test_a_module_level_table_plugs_in_unchanged():
    """The B5 shape: NAME/ENDPOINT/TABLE/FIELDS/SCHEMA/KEYS/build_rows(objects,
    context, ingested_at). specs_for() must adapt it without touching the module."""
    from types import SimpleNamespace

    module = SimpleNamespace(
        NAME="dim_group",
        ENDPOINT="group",
        TABLE="dim_close_group",
        FIELDS=("id", "name"),
        SCHEMA=(("group_id", "STRING"), ("name", "STRING")),
        KEYS=("group_id",),
        DERIVED=("group_id", "ingested_at"),
        ENABLED=True,
        build_rows=lambda objects, context, ingested_at: [
            {"group_id": "grp_1", "name": "Coastal", "ingested_at": ingested_at}],
    )
    specs = objects.specs_for(module)
    assert len(specs) == 1
    spec = specs[0]
    assert spec.name == "dim_close_group"
    objects.validate(specs)
    rows = spec.build([{"id": "grp_1"}], INGESTED)
    assert rows[0]["group_id"] == "grp_1"
    sql = bq.build_merge_sql(f"p.d.{spec.name}", spec.schema, spec.keys)
    for name, _ in spec.schema:
        assert f"AS {name}" in sql and f"S.{name}" in sql


def test_a_module_level_page_size_is_honoured():
    """/outcome/ (and /activity/) cap _limit at 100 and 400 on anything bigger, so
    a module must be able to declare the endpoint's ceiling."""
    from types import SimpleNamespace

    module = SimpleNamespace(
        NAME="dim_outcome", ENDPOINT="outcome", TABLE="dim_close_outcome",
        FIELDS=("id", "name"), PAGE_SIZE=100,
        SCHEMA=(("outcome_id", "STRING"),), KEYS=("outcome_id",),
        build_rows=lambda payloads, ingested_at: [],
    )
    spec = objects.specs_for(module)[0]
    seen = []

    def get(path, params=None):
        seen.append(params["_limit"])
        return {"data": [], "has_more": False}

    spec.fetch(get)
    assert seen == [100]


def test_the_spec_builder_joins_against_the_bound_run_context():
    """opportunity.TABLES[0].build is the contract entry point; it must see the
    lead index main.py binds after the lead pull."""
    spec = opportunity.TABLES[0]
    assert spec.build([OPPORTUNITY], INGESTED)[0]["lead_source_channel"] is None
    objects.bind_context(objects.Context(leads_by_id={"lead_ABC": LEAD}))
    assert spec.build([OPPORTUNITY], INGESTED)[0]["lead_source_channel"] == "repeat"


def test_lead_spec_fetch_uses_the_shared_client(monkeypatch):
    seen = {}

    def get(path, params=None):
        seen["path"] = path
        seen["fields"] = params["_fields"]
        return {"data": [LEAD], "has_more": False, "total_results": 1}

    rows = lead.TABLES[0].fetch(get)
    assert [r["id"] for r in rows] == ["lead_ABC"]
    assert seen["path"] == "lead"
    assert "contacts_summary" in seen["fields"]          # a B1 column is projected


# --------------------------------------------------------------------------- #
# The run loop (--dry-run must touch BigQuery not at all)
# --------------------------------------------------------------------------- #

def test_dry_run_builds_rows_and_never_touches_bigquery(monkeypatch):
    def fake_secret(project_id, name, version="latest"):
        return "api_key_not_logged"

    def fake_get(path, params=None):
        if path == "lead":
            return {"data": [LEAD], "has_more": False, "total_results": 1}
        if path == "opportunity":
            return {"data": [OPPORTUNITY], "has_more": False, "total_results": 1}
        # any other wired object module pulls nothing in this test
        return {"data": [], "has_more": False, "total_results": 0}

    monkeypatch.setenv("BQ_PROJECT", "p")
    monkeypatch.setenv("BQ_DATASET", "d")
    monkeypatch.setattr(main, "get_secret", fake_secret)
    monkeypatch.setattr(main, "client_for", lambda key: fake_get)
    monkeypatch.setattr(main, "upsert_bq",
                        lambda *a, **k: pytest.fail("dry run wrote to BigQuery"))
    monkeypatch.setattr(main.bigquery, "Client",
                        lambda *a, **k: pytest.fail("dry run built a BigQuery client"))
    monkeypatch.setattr(main.sys, "argv", ["main.py", "--dry-run"])
    main.main()


def test_dry_run_refuses_an_empty_tenant(monkeypatch):
    monkeypatch.setenv("BQ_PROJECT", "p")
    monkeypatch.setenv("BQ_DATASET", "d")
    monkeypatch.setattr(main, "get_secret", lambda *a, **k: "k")
    monkeypatch.setattr(main, "client_for",
                        lambda key: lambda path, params=None: {"data": [], "has_more": False})
    monkeypatch.setattr(main.sys, "argv", ["main.py", "--dry-run"])
    with pytest.raises(RuntimeError):
        main.main()
