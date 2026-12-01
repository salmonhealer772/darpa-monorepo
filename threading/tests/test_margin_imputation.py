"""Proof for the margin imputation (dispatch-1) — offline, plus one live gate.

What is asserted, and why each one matters:

  (a) every real-tour activity_id in `darpa.daily_clientco` has a dim_activity_margin
      row — otherwise `clientco_value()` returns None and `pick_clientco()` silently drops
      the booking (the whole bug).
  (b) imputed rows carry `has_cost_source = FALSE` + a named `cost_source` — an
      imputed number must never be readable as a measured one.
  (c) retail SKUs are NOT in the table and are NOT priced.
  (d) the measured rows are untouched, and the MERGE cannot overwrite them.
  (e) the derivation itself: private multiplier is the median of measured
      private:public ratios; duration scaling only fires at >= 1.5x.

The fixtures are a snapshot of `darpa.daily_clientco` taken 2026-11-28 (query is in
the comment above LIVE_BOOKINGS). With DARPA_LIVE=1 the last test re-runs the
coverage query against BigQuery instead of the fixture.

Run: python3 -m pytest tests/test_margin_imputation.py -q
"""
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "run-job"))

import margin_imputation as mi          # noqa: E402
import clientco_value as zv                # noqa: E402

# SELECT activity_id, COUNT(*) FROM `darpa-pipeline.darpa.daily_clientco`
# GROUP BY activity_id   — 2026-11-28, 66 ids / 41,971 bookings.
LIVE_BOOKINGS = {
    "197": 12377, "168": 7557, "167": 3544, "57": 2278, "18": 1910, "42": 681,
    "211": 575, "6": 210, "175": 171, "281": 61, "52": 57, "3": 44, "275": 22,
    "210": 12, "53": 9,
    "170": 3804, "169": 3713, "173": 708, "221": 572, "222": 492, "172": 489,
    "171": 413, "174": 400, "161": 180, "145": 165, "146": 160, "55": 135,
    "157": 121, "186": 101, "259": 66, "158": 52, "258": 46, "277": 40,
    "261": 37, "276": 35, "185": 33, "144": 32, "257": 30, "260": 29, "205": 29,
    "256": 10, "184": 10, "217": 10, "265": 8, "214": 7, "253": 7, "187": 7,
    "138": 5, "268": 4, "207": 3, "252": 3, "280": 3, "216": 3, "263": 3,
    "143": 3, "209": 3, "266": 3, "279": 3, "218": 2, "139": 2, "269": 2,
    "284": 1, "267": 1, "283": 1, "278": 1, "285": 1,
}

# The 15 measured rows as they stood on 2026-11-25 (dim_activity_margin).
MEASURED_SNAPSHOT = {
    "3": (262.06, 0.0), "6": (161.00, 1.0), "18": (121.34, 0.0),
    "42": (121.34, 0.0), "52": (184.57, 0.0), "53": (121.34, 0.0),
    "57": (415.97, 78.76), "167": (499.55, 32.85), "168": (499.55, 32.85),
    "175": (415.97, 0.0), "197": (0.00, 66.96), "210": (499.55, 32.85),
    "211": (499.55, 32.85), "275": (499.55, 32.85), "281": (174.60, 70.00),
}


@pytest.fixture(scope="module")
def rows():
    return mi.imputed_rows()


@pytest.fixture(scope="module")
def ids(rows):
    return {r["activity_id"] for r in rows}


# ---------------------------------------------------------------- (a) coverage
def test_every_real_tour_now_has_a_margin_row(ids):
    """Every non-retail activity_id in daily_clientco is priced by the table."""
    tour_ids = {a for a in LIVE_BOOKINGS if a not in zv.RETAIL}
    missing = sorted(tour_ids - ids - set(mi.MEASURED_COST), key=int)
    assert missing == [], f"unpriced tour ids still dropped by pick_clientco: {missing}"


def test_every_tour_id_is_valuable(ids):
    """The functional proof: clientco_value() returns > 0 for every real tour."""
    for a in LIVE_BOOKINGS:
        v = zv.clientco_value(a, 2)
        if a in zv.RETAIL:
            assert v is None, f"retail {a} priced {v} — would upload as a conversion"
        else:
            assert v is not None and v > 0, f"tour {a} still unpriced (None)"


def test_coverage_of_bookings_exceeds_99pct(ids):
    """Coverage weighted by bookings, computed from the live fixture."""
    tour = sum(n for a, n in LIVE_BOOKINGS.items() if a not in zv.RETAIL)
    covered = sum(n for a, n in LIVE_BOOKINGS.items()
                  if a not in zv.RETAIL and (a in ids or a in mi.MEASURED_COST))
    pct = 100.0 * covered / tour
    assert pct > 99.0, f"coverage {pct:.2f}% of {tour} tour bookings"


# --------------------------------------------------- (b) imputed is imputed
def test_imputed_rows_are_flagged_and_sourced(rows):
    assert rows, "no imputed rows"
    for r in rows:
        assert r["has_cost_source"] is False, r["activity_id"]
        assert r["is_tour"] is True, r["activity_id"]
        assert isinstance(r["cost_source"], str) and r["cost_source"].strip()
        assert r["cost_source"].startswith("imputed from "), r["cost_source"]
        assert r["updated_at"]
        assert r["price_adult"] and r["price_adult"] > 0


def test_imputed_rows_are_never_measured_ids(rows):
    for r in rows:
        assert r["activity_id"] not in mi.MEASURED_COST


# ------------------------------------------------------------------ (c) retail
def test_retail_ids_never_get_a_row(ids):
    leaked = sorted(set(zv.RETAIL) & ids)
    assert leaked == [], f"retail SKUs in the margin table: {leaked}"


def test_retail_ids_are_unpriced_and_not_in_the_imputation_table():
    for a in ("144", "145", "146", "138", "139", "143", "256", "257", "258",
              "259", "260", "265"):
        assert a in zv.RETAIL
        assert zv.clientco_value(a, 3) is None
        assert a not in mi.IMPUTED_TOUR_PRICES


# ------------------------------------------------- (d) measured rows untouched
def test_measured_costs_match_the_snapshot():
    """The module's measured reference is exactly what is in the table."""
    assert mi.MEASURED_COST == MEASURED_SNAPSHOT


def test_merge_cannot_overwrite_a_measured_row():
    sql = mi.merge_sql(mi.imputed_rows())
    assert "WHEN MATCHED AND COALESCE(T.has_cost_source, FALSE) = FALSE THEN" in sql
    assert "DELETE" not in sql.upper() and "TRUNCATE" not in sql.upper()
    assert sql.count("MERGE ") == 1
    assert "INSERT" in sql.upper()          # only the WHEN NOT MATCHED branch


def test_merge_is_idempotent_and_deterministic():
    now = __import__("datetime").datetime(2026, 11, 28, 12, 0, tzinfo=__import__("datetime").timezone.utc)
    a = mi.merge_sql(mi.imputed_rows(now))
    b = mi.merge_sql(mi.imputed_rows(now))
    assert a == b
    # the same ids appear exactly once each
    for r in mi.imputed_rows(now):
        assert a.count(f"STRUCT('{r['activity_id']}' AS activity_id") == 1


# --------------------------------------------------------- (e) the derivation
def test_private_multiplier_is_the_median_of_measured_ratios():
    import statistics
    kayak, wine = [], []
    for priv, pub in mi.PRIVATE_COUNTERPART.items():
        ratio = zv.FLAT[priv] / zv.PER_PERSON[pub]
        (kayak if mi._PRIVATE_FAMILY[priv] == "kayak" else wine).append(ratio)
    assert mi.PRIVATE_MULTIPLIER["kayak"] == round(statistics.median(kayak), 4)
    assert mi.PRIVATE_MULTIPLIER["wine"] == round(statistics.median(wine), 4)
    assert 8.0 <= mi.PRIVATE_MULTIPLIER["kayak"] <= 12.0
    assert 3.0 <= mi.PRIVATE_MULTIPLIER["wine"] <= 8.0


def test_derived_private_price_uses_the_public_fare_times_the_multiplier(rows):
    by = {r["activity_id"]: r for r in rows}
    m = mi.PRIVATE_MULTIPLIER["kayak"]
    assert by["186"]["price_model"] == "flat"
    assert by["186"]["price_adult"] == round(219.0 * m, 2)     # private Adventure
    assert by["187"]["price_adult"] == round(159.0 * m, 2)     # private Discovery
    assert by["252"]["price_adult"] == round(285.0 * m, 2)     # private Ultimate


def test_measured_flat_private_prices_are_used_verbatim(rows):
    by = {r["activity_id"]: r for r in rows}
    for aid in ("161", "184", "185", "205", "207", "209", "217", "218", "284"):
        assert by[aid]["price_model"] == "flat"
        assert by[aid]["price_adult"] == zv.FLAT[aid]


def test_duration_scaling_only_fires_at_one_and_a_half_times(rows):
    by = {r["activity_id"]: r for r in rows}
    fixed, per_guest = mi.MEASURED_COST["168"]
    # Ultimate (5.5hr vs 2.75hr = 2.0x) scales
    assert by["171"]["fixed_cost"] == round(fixed * 2.0, 2)
    assert by["171"]["per_guest_cost"] == round(per_guest * 2.0, 2)
    # Discovery (1.25hr) does NOT scale down below the measured block
    assert by["169"]["fixed_cost"] == fixed
    assert by["169"]["per_guest_cost"] == per_guest
    # Snorkel and Sea Caves (3.0hr vs 2.75hr = 1.09x) does not scale
    assert by["172"]["fixed_cost"] == fixed


def test_every_cost_anchor_has_a_documented_duration():
    """No silent duration default: a wrong default silently rescales a cost."""
    for t in mi.TARGETS:
        assert t["cost"] in mi.DURATION_H, f"target {t['id']} anchor {t['cost']}"


def test_wine_tours_are_not_duration_scaled(rows):
    """Wine tours are ~5hr against a ~5hr anchor: ratio 1.0, no scaling.
    (A sea-caves default duration used to scale these 1.82x — that is the bug
    this test locks out.)"""
    by = {r["activity_id"]: r for r in rows}
    for aid in ("161", "205", "209", "217", "218", "55", "284"):
        anchor = next(t["cost"] for t in mi.TARGETS if t["id"] == aid)
        fixed, per_guest = mi.MEASURED_COST[anchor]
        assert by[aid]["fixed_cost"] == fixed, aid
        assert by[aid]["per_guest_cost"] == per_guest, aid


def test_walking_wine_tours_use_the_walking_tour_block():
    """Cupcake and private Cupcake are walking tours -> Funk Zone block, not the
    wine-country van block."""
    anchors = {t["id"]: t["cost"] for t in mi.TARGETS}
    assert anchors["55"] == "281" and anchors["218"] == "281"
    assert mi.MEASURED_COST["281"] == (174.60, 70.00)


def test_child_differential_only_where_measured(rows):
    by = {r["activity_id"]: r for r in rows}
    ratio = 199.0 / 219.0
    assert by["169"]["price_child"] == round(159.0 * ratio, 2)
    assert by["169"]["price_senior"] == by["169"]["price_adult"] == 159.0
    # a wine private has no measured child rate -> adult fare
    assert by["161"]["price_child"] == by["161"]["price_adult"] == 870.0


def test_imputed_price_map_agrees_with_the_rows(rows):
    mp = mi.imputed_price_map()
    assert set(mp) == {r["activity_id"] for r in rows}
    for r in rows:
        assert mp[r["activity_id"]] == (r["price_model"], r["price_adult"])


def test_clientco_value_keeps_measured_semantics():
    assert zv.clientco_value("168", 2) == 438.00          # per-person x pax
    assert zv.clientco_value("185", 9) == 590.00          # flat: never x pax
    assert zv.clientco_value("197", 0) == 0.00            # zero pax, priced id
    assert zv.clientco_value("145", 3) is None            # gratuity
    assert zv.clientco_value("not-an-id", 2) is None      # unknown stays unknown


def test_log_redacts_pii():
    """The housekeeping rule: nothing email/phone-shaped survives the log."""
    assert "redacted@example.com" not in mi.EMAIL_RE.sub("X", "redacted@example.com")
    assert mi.PHONE_RE.search("+1 (805) 555-1234")


# ------------------------------------------------------- (f) the image ships it
def test_upload_image_ships_the_imputation_module():
    """The upload job image must COPY margin_imputation.py, or the whole fix is
    inert in production: `clientco_value()` imports it lazily, catches the
    ImportError, warns, and every quote-based private tour returns None while
    `pick_clientco()` silently drops the booking."""
    import re
    dockerfile = (ROOT / "Dockerfile").read_text()
    copied = re.findall(r"^COPY\s+run-job/(\S+)\s+\.", dockerfile, re.MULTILINE)
    assert "clientco_value.py" in copied, copied
    assert "margin_imputation.py" in copied, (
        f"Dockerfile copies only {copied}: imputed tours would price as None "
        "and be skipped by the deployed upload job")


# ---------------------------------------------------------------- live gate
@pytest.mark.skipif(
    __import__("os").environ.get("DARPA_LIVE") != "1",
    reason="set DARPA_LIVE=1 (with GOOGLE_APPLICATION_CREDENTIALS) for the live coverage query",
)
def test_live_coverage_against_bigquery():
    cov = mi.bq_query(mi.coverage_sql())[0]
    assert float(cov["covered_pct"]) > 99.0, cov
    assert int(cov["unpriced_ids"]) == 0, cov
    assert int(mi.bq_query(mi.retail_sql())[0]["n"]) == 0
