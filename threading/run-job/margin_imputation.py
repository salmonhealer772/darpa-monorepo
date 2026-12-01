#!/usr/bin/env python3
"""margin_imputation.py — impute margin inputs for every unpriced tour type.

PROBLEM
-------
`darpa_margin_proof.dim_activity_margin` prices 15 activities; `darpa.daily_clientco`
carries 66 distinct `activity_id`s. With no margin row, `clientco_value()` returns
None, `pick_clientco()` drops the booking, and the uploader silently loses it —
~9,600 Discovery Sea Caves bookings alone. Retail SKUs are the opposite risk:
a gratuity or a gear rental must NEVER become a conversion.

WHAT IS MEASURED, WHAT IS IMPUTED
---------------------------------
* Revenue (`price_*`) is NOT invented here. Every target id already carries its
  live clientco list price in `clientco_value.PER_PERSON` / `clientco_value.FLAT` (fetched
  from `clientcoGetActivityDetailsByActivityId` on 2026-11-24). The one exception is
  the quote-based private tours, which have no clientco basePrice: their flat rate
  is derived as `public_adult_price x private_multiplier`, where the multiplier
  is the MEDIAN of the measured private:public ratios in the same product
  family (`PRIVATE_COUNTERPART` below) — data, not taste.
* Cost (`fixed_cost`, `per_guest_cost`) IS imputed, because only 15 products
  have a measured supplier cost. Rule: take the closest priced tour in the same
  family (`cost_anchor`) and scale it by duration ONLY when the target is at
  least `DURATION_SCALE_THRESHOLD` (1.5x) longer than the source. A shorter or
  equal tour keeps the measured block cost unchanged. Cost is therefore never
  imputed BELOW a measured value: an imputed margin is never flattered.

AUDIT TRAIL
-----------
Every imputed row is written with `has_cost_source = FALSE` and a `cost_source`
string naming the source activity, its measured cost, and the scaling applied.
An imputed number is never presented as a measured one, and an imputed row is
never allowed to overwrite a measured row (the MERGE is guarded on
`COALESCE(T.has_cost_source, FALSE) = FALSE`).

RETAIL
------
`RETAIL` (gratuity / shipping fee / pre-booked & on-island gear / guide ferry
ticket) gets NO row and keeps returning None from `clientco_value()`, so it can
never be uploaded as a conversion.

USAGE
-----
    GOOGLE_APPLICATION_CREDENTIALS=/root/marketing-key.json \\
      python3 run-job/margin_imputation.py            # dry run: rows + SQL only
      python3 run-job/margin_imputation.py --sql      # print the MERGE statement
      python3 run-job/margin_imputation.py --apply    # idempotent MERGE + verify
      python3 run-job/margin_imputation.py --verify   # verification queries only
"""
from __future__ import annotations

import argparse
import datetime as dt
import json
import os
import re
import statistics
import sys
import time
from pathlib import Path

import requests

try:  # google-auth is in requirements.txt
    import google.auth
    from google.auth.transport.requests import Request as AuthRequest
    from google.oauth2 import service_account
except ImportError:  # pragma: no cover
    raise SystemExit("google-auth missing: pip install -r requirements.txt")

_HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(_HERE))
# One-way import: clientco_value imports THIS module lazily (inside the function),
# so there is no cycle in either import order. See clientco_value._imputed_prices().
from clientco_value import FLAT, PER_PERSON, RETAIL  # noqa: E402

PROJECT = os.environ.get("GCP_PROJECT", "darpa-pipeline")
DIM_TABLE = os.environ.get("MARGIN_TABLE", f"{PROJECT}.darpa_margin_proof.dim_activity_margin")
BQ_clientco = os.environ.get("BQ_clientco", f"{PROJECT}.darpa.daily_clientco")
TIMEOUT = int(os.environ.get("HTTP_TIMEOUT", "180"))

# A target at least this many times longer than its cost anchor scales the
# measured block/per-guest cost; anything shorter keeps the measured cost as-is.
DURATION_SCALE_THRESHOLD = 1.5

# ---------------------------------------------------------------------- logging

EMAIL_RE = re.compile(r"[\w.+-]+@[\w-]+\.[\w.]+")
PHONE_RE = re.compile(r"\+?\d[\d\s().-]{6,}\d")


def log(msg: str = "") -> None:
    """Print with a redaction net (same PII net as main.py): nothing
    email- or phone-shaped survives into stdout / Cloud Logging."""
    msg = EMAIL_RE.sub("[REDACTED_EMAIL]", str(msg))
    msg = PHONE_RE.sub("[REDACTED_PHONE]", msg)
    print(msg, flush=True)


# ------------------------------------------------- measured reference (read-only)
# The 15 rows already in dim_activity_margin, as of 2026-11-25. These are
# MEASURED supplier costs and are never rewritten by this module.

MEASURED_COST = {          # activity_id -> (fixed_cost, per_guest_cost)
    "3":   (262.06, 0.0),    # Surf Full Day
    "6":   (161.00, 1.0),    # Gaviota Coast Kayak
    "18":  (121.34, 0.0),    # Harbor Wildlife Kayak
    "42":  (121.34, 0.0),    # Sunset Kayak
    "52":  (184.57, 0.0),    # Surf Lesson 2hr
    "53":  (121.34, 0.0),    # Stand Up Paddle
    "57":  (415.97, 78.76),  # Santa Ynez Wine
    "167": (499.55, 32.85),  # Adventure Sea Caves 9:30am
    "168": (499.55, 32.85),  # Adventure Sea Caves 10:30am
    "175": (415.97, 0.0),    # Wine Country Shuttle
    "197": (0.00, 66.96),    # Ferry Scorpion
    "210": (499.55, 32.85),  # Adventure Sea Caves 11am
    "211": (499.55, 32.85),  # Adventure Sea Caves 10am
    "275": (499.55, 32.85),  # Adventure Sea Caves 11:30am
    "281": (174.60, 70.00),  # Funk Zone Wine & Food
}

MEASURED_NAME = {
    "3": "Surf Full Day", "6": "Gaviota Coast Kayak", "18": "Harbor Wildlife Kayak",
    "42": "Sunset Kayak", "52": "Surf Lesson 2hr", "53": "Stand Up Paddle",
    "57": "Santa Ynez Wine", "167": "Adventure Sea Caves (9:30am)",
    "168": "Adventure Sea Caves (10:30am)", "175": "Wine Country Shuttle",
    "197": "Ferry Scorpion", "210": "Adventure Sea Caves (11am)",
    "211": "Adventure Sea Caves (10am)", "275": "Adventure Sea Caves (11:30am)",
    "281": "Funk Zone Wine & Food",
}

BRAND = {                  # brand_id of the 15 measured rows (dim convention)
    "3": 1, "6": 1, "18": 1, "42": 1, "52": 1, "53": 1,
    "57": 3, "175": 3, "281": 3,
    "167": 2, "168": 2, "210": 2, "211": 2, "275": 2, "197": 2,
    "55": 3,   # Cupcake and Wine Tour — wine family, unpriced sibling of 57
}

# Duration on the water / on tour (hours), from the activity names. Only used to
# decide whether the duration scale fires (>= 1.5x the cost anchor). EVERY cost
# anchor must appear here — cost_for() raises rather than defaulting, because a
# silent default is how a 5hr wine tour gets scaled as if it were 2.75hr.
DURATION_H = {
    # sea caves family
    "168": 2.75,   # Adventure Sea Caves  "2.5-3hr on water"
    "169": 1.25,   # Discovery            "1-1.5hr on water"
    "171": 5.50,   # Ultimate             "5-6hr on water"
    "172": 3.00,   # Snorkel and Sea Caves — same put-in, slightly longer day
    # kayak / surf / paddle (brand 1)
    "18": 1.50,    # Harbor Wildlife Kayak — 1.5hr harbour paddle
    "42": 2.00,    # Sunset Kayak
    "6": 3.00,     # Gaviota Coast Kayak
    "52": 2.00,    # Surf Lesson 2hr
    "53": 1.50,    # Stand Up Paddle Lesson
    "3": 6.00,     # Surfing Lesson Full Day
    # wine (brand 3)
    "57": 5.00,    # Santa Ynez Wine Tour — wine-country van day
    "175": 5.00,   # Wine Country Shuttle — wine-country van day
    "281": 3.00,   # Funk Zone Wine & Food Walking Tour
    "55": 3.00,    # Cupcake and Wine Tour — downtown walking tour
    # snorkel
    "157": 2.00,   # Guided Snorkel — snorkel-bay half day
}

# The one measured child differential in the table (Adventure Sea Caves child
# $199 vs adult $219 on 168). Applied to imputed children in the same family and
# to nobody else — elsewhere a child is charged the adult rate.
CHILD_DIFFERENTIAL = {168: (199.0, 219.0)}

# ------------------------------------------------ private-tour price derivation
# Measured private flat rate -> the public product it privatises. The ratio
# flat/public is the private multiplier; we take the MEDIAN per product family.
PRIVATE_COUNTERPART = {
    "185": "18",    # Private Harbor Wildlife     590 /  59 = 10.00
    "184": "6",     # Private Gaviota Coast       976 / 122 =  8.00
    "207": "42",    # Private Sunset              890 /  89 = 10.00
    "161": "57",    # Private Custom Wine         870 / 219.88
    "205": "175",   # Private Wine Shuttle        650 / 139
    "209": "175",   # Private Wine Shuttle (Sat)  598 / 139
    "217": "57",    # Private Santa Ynez (OTA)    870 / 219.88
    "218": "55",    # Private Cupcakes (OTA)      910 / 259
    "284": "281",   # Private SB Wine & Food      598 / 145
}

# Product family used to pick the private multiplier. `sea_caves` has no measured
# private rate of its own (brand 2) — it borrows the kayak family, which is the
# same operator, same guides and same boat/van block (documented in DECISIONS.md).
_SOURCE_FAMILY = {"18": "kayak", "6": "kayak", "42": "kayak",
                  "57": "wine", "175": "wine", "281": "wine", "55": "wine"}
_PRIVATE_FAMILY = {"185": "kayak", "184": "kayak", "207": "kayak",
                   "161": "wine", "205": "wine", "209": "wine",
                   "217": "wine", "218": "wine", "284": "wine"}

# Sea-caves private tours (brand 2) borrow the kayak multiplier.
SEA_CAVES_BORROWS = "kayak"


def _median(xs: list[float]) -> float:
    return float(statistics.median(xs))


def _family_multiplier(family: str) -> float:
    """Median measured private:public ratio for one product family."""
    ratios = []
    for priv, pub in PRIVATE_COUNTERPART.items():
        if _PRIVATE_FAMILY[priv] != family:
            continue
        public_price = PER_PERSON.get(pub) or FLAT.get(pub)
        if not public_price:
            raise RuntimeError(f"no measured public price for {priv}<-{pub}")
        ratios.append(FLAT[priv] / public_price)
    if not ratios:
        raise RuntimeError(f"no measured private rate in family {family!r}")
    return _median(ratios)


PRIVATE_MULTIPLIER = {f: round(_family_multiplier(f), 4) for f in ("kayak", "wine")}

# ------------------------------------------------------------------- the targets
# Each target: id, clientco activity_name (verbatim from daily_clientco), brand,
# price_mode, price_anchor, cost_anchor, duration, note.
#   price_mode "per_person"      -> price_adult = PER_PERSON[id]      (measured)
#   price_mode "flat"            -> price_adult = FLAT[id]            (measured)
#   price_mode "derived_private" -> price_adult = PER_PERSON[anchor] x multiplier
TARGETS: list[dict] = [
    # --- Discovery Sea Caves: the 1-1.5hr sibling of Adventure Sea Caves ------
    {"id": "169", "name": "Discovery Sea Caves Kayak Tour (1-1.5hr on water; 9:30am tour)",
     "brand": 2, "mode": "per_person", "anchor": "169", "cost": "168", "dur": 1.25,
     "note": "shorter sibling of Adventure Sea Caves"},
    {"id": "170", "name": "Discovery Sea Caves Kayak Tour (1-1.5hr on water; 12:30pm tour)",
     "brand": 2, "mode": "per_person", "anchor": "170", "cost": "168", "dur": 1.25,
     "note": "shorter sibling of Adventure Sea Caves"},
    {"id": "173", "name": "Discovery Sea Caves Kayak Tour (1-1.5hr on water; 10:30am tour)",
     "brand": 2, "mode": "per_person", "anchor": "173", "cost": "168", "dur": 1.25,
     "note": "shorter sibling of Adventure Sea Caves"},
    {"id": "221", "name": "Discovery Sea Caves Kayak Tour (1-1.5hr on water; 10am tour)",
     "brand": 2, "mode": "per_person", "anchor": "221", "cost": "168", "dur": 1.25,
     "note": "shorter sibling of Adventure Sea Caves"},
    {"id": "222", "name": "Discovery Sea Caves Kayak Tour (1-1.5hr on water; 1pm tour)",
     "brand": 2, "mode": "per_person", "anchor": "222", "cost": "168", "dur": 1.25,
     "note": "shorter sibling of Adventure Sea Caves"},
    {"id": "174", "name": "Discovery Sea Caves Kayak Tour (1-1.5hr on water; 1:30pm tour)",
     "brand": 2, "mode": "per_person", "anchor": "174", "cost": "168", "dur": 1.25,
     "note": "shorter sibling of Adventure Sea Caves"},
    {"id": "268", "name": "Discovery Sea Caves Kayak Tour (1-1.5hr on water; 11:30am tour)",
     "brand": 2, "mode": "per_person", "anchor": "268", "cost": "168", "dur": 1.25,
     "note": "shorter sibling of Adventure Sea Caves"},
    # --- Ultimate Sea Caves: the 5-6hr sibling, scaled UP ---------------------
    {"id": "171", "name": "Ultimate Sea Caves Kayak Tour (5-6hr on water, 9:30am tour)",
     "brand": 2, "mode": "per_person", "anchor": "171", "cost": "168", "dur": 5.5,
     "note": "longer sibling of Adventure Sea Caves (scaled by duration)"},
    {"id": "276", "name": "Ultimate Sea Caves Kayak Tour (5-6hr on water, 10am tour)",
     "brand": 2, "mode": "per_person", "anchor": "276", "cost": "168", "dur": 5.5,
     "note": "longer sibling of Adventure Sea Caves (scaled by duration)"},
    # --- Snorkel family ------------------------------------------------------
    {"id": "172", "name": "Snorkel and Sea Caves Kayak Tour (9:30am)",
     "brand": 2, "mode": "per_person", "anchor": "172", "cost": "168", "dur": 3.0,
     "note": "same put-in and guide block as Adventure Sea Caves"},
    {"id": "277", "name": "Snorkel and Sea Caves Kayak Tour (10am)",
     "brand": 2, "mode": "per_person", "anchor": "277", "cost": "168", "dur": 3.0,
     "note": "same put-in and guide block as Adventure Sea Caves"},
    {"id": "157", "name": "Guided Snorkel Excursion (11am)",
     "brand": 2, "mode": "per_person", "anchor": "157", "cost": "18", "dur": 2.0,
     "note": "nearest priced kayak/snorkel block (Harbor Wildlife Kayak)"},
    {"id": "158", "name": "Guided Snorkel Excursion (1:30pm)",
     "brand": 2, "mode": "per_person", "anchor": "158", "cost": "18", "dur": 2.0,
     "note": "nearest priced kayak/snorkel block (Harbor Wildlife Kayak)"},
    # --- public wine sibling --------------------------------------------------
    {"id": "55", "name": "Cupcake and Wine Tour",
     "brand": 3, "mode": "per_person", "anchor": "55", "cost": "281", "dur": 3.0,
     "note": "wine family walking tour, priced sibling Funk Zone Wine & Food"},
    # --- private tours with a MEASURED clientco flat rate (revenue measured) ------
    {"id": "161", "name": "Private Custom Wine Country Tour",
     "brand": 3, "mode": "flat", "anchor": "161", "cost": "57", "dur": 5.0,
     "note": "private multiplier of Santa Ynez Wine"},
    {"id": "184", "name": "Private Gaviota Coast Kayak Tour",
     "brand": 1, "mode": "flat", "anchor": "184", "cost": "6", "dur": 3.0,
     "note": "private multiplier of Gaviota Coast Kayak"},
    {"id": "185", "name": "Private Harbor Wildlife Kayak Tour",
     "brand": 1, "mode": "flat", "anchor": "185", "cost": "18", "dur": 2.0,
     "note": "private multiplier of Harbor Wildlife Kayak"},
    {"id": "205", "name": "Private Wine Country Shuttle",
     "brand": 3, "mode": "flat", "anchor": "205", "cost": "175", "dur": 5.0,
     "note": "private multiplier of Wine Country Shuttle"},
    {"id": "207", "name": "Private Sunset Kayak Tour",
     "brand": 1, "mode": "flat", "anchor": "207", "cost": "42", "dur": 2.0,
     "note": "private multiplier of Sunset Kayak"},
    {"id": "209", "name": "Private Wine Country Shuttle (Saturdays)",
     "brand": 3, "mode": "flat", "anchor": "209", "cost": "175", "dur": 5.0,
     "note": "private multiplier of Wine Country Shuttle"},
    {"id": "217", "name": "Private Santa Ynez Wine Tour (for OTAs)",
     "brand": 3, "mode": "flat", "anchor": "217", "cost": "57", "dur": 5.0,
     "note": "private multiplier of Santa Ynez Wine"},
    {"id": "218", "name": "Private Cupcakes and Wine Tour (for OTAs)",
     "brand": 3, "mode": "flat", "anchor": "218", "cost": "281", "dur": 3.0,
     "note": "private multiplier of the Cupcake and Wine walking tour"},
    {"id": "284", "name": "Private clientco Wine & Food Walking Tour",
     "brand": 3, "mode": "flat", "anchor": "284", "cost": "281", "dur": 3.0,
     "note": "private multiplier of Funk Zone Wine & Food"},
    # --- private tours with NO clientco basePrice: flat derived from public fare ---
    {"id": "186", "name": "Private Adventure Sea Caves Kayak Tour (2.5-3hr on water, 10:30am tour)",
     "brand": 2, "mode": "derived_private", "anchor": "168", "cost": "168", "dur": 2.75,
     "note": "private Adventure Sea Caves"},
    {"id": "261", "name": "Private Adventure Sea Caves Kayak Tour (2.5-3hr on water, 9:30am tour)",
     "brand": 2, "mode": "derived_private", "anchor": "167", "cost": "168", "dur": 2.75,
     "note": "private Adventure Sea Caves"},
    {"id": "266", "name": "Private Adventure Sea Caves Kayak Tour (2.5-3hr on water, 10am tour)",
     "brand": 2, "mode": "derived_private", "anchor": "211", "cost": "168", "dur": 2.75,
     "note": "private Adventure Sea Caves"},
    {"id": "187", "name": "Private Discovery Sea Cave Kayak Tour at 12:30pm",
     "brand": 2, "mode": "derived_private", "anchor": "170", "cost": "168", "dur": 1.25,
     "note": "private Discovery Sea Caves"},
    {"id": "263", "name": "Private Discovery Sea Cave Kayak Tour (9:30am)",
     "brand": 2, "mode": "derived_private", "anchor": "169", "cost": "168", "dur": 1.25,
     "note": "private Discovery Sea Caves"},
    {"id": "267", "name": "Private Discovery Sea Cave Kayak Tour (11:30am)",
     "brand": 2, "mode": "derived_private", "anchor": "268", "cost": "168", "dur": 1.25,
     "note": "private Discovery Sea Caves"},
    {"id": "278", "name": "Private Discovery Sea Cave Kayak Tour at 1:30pm",
     "brand": 2, "mode": "derived_private", "anchor": "174", "cost": "168", "dur": 1.25,
     "note": "private Discovery Sea Caves"},
    {"id": "279", "name": "Private Discovery Sea Cave Kayak Tour at 1:00pm",
     "brand": 2, "mode": "derived_private", "anchor": "222", "cost": "168", "dur": 1.25,
     "note": "private Discovery Sea Caves"},
    {"id": "280", "name": "Private Discovery Sea Cave Kayak Tour (10:00am)",
     "brand": 2, "mode": "derived_private", "anchor": "221", "cost": "168", "dur": 1.25,
     "note": "private Discovery Sea Caves"},
    {"id": "283", "name": "Private Discovery Sea Cave Kayak Tour (10:30am)",
     "brand": 2, "mode": "derived_private", "anchor": "173", "cost": "168", "dur": 1.25,
     "note": "private Discovery Sea Caves"},
    {"id": "252", "name": "Private Ultimate Sea Caves Kayak Tour",
     "brand": 2, "mode": "derived_private", "anchor": "171", "cost": "168", "dur": 5.5,
     "note": "private Ultimate Sea Caves"},
    {"id": "253", "name": "Private Snorkel and Sea Caves Kayak Tour",
     "brand": 2, "mode": "derived_private", "anchor": "172", "cost": "168", "dur": 3.0,
     "note": "private Snorkel and Sea Caves"},
    {"id": "269", "name": "Private Guided Snorkel Excursion (11am)",
     "brand": 2, "mode": "derived_private", "anchor": "157", "cost": "18", "dur": 2.0,
     "note": "private Guided Snorkel"},
    {"id": "214", "name": "Private Surf Lesson, 2 hour",
     "brand": 1, "mode": "derived_private", "anchor": "52", "cost": "52", "dur": 2.0,
     "note": "private Surf Lesson 2hr"},
    {"id": "216", "name": "Private Stand Up Paddle Lesson",
     "brand": 1, "mode": "derived_private", "anchor": "53", "cost": "53", "dur": 1.5,
     "note": "private Stand Up Paddle"},
    {"id": "285", "name": "Private Hike",
     "brand": 1, "mode": "derived_private", "anchor": "18", "cost": "18", "dur": 2.0,
     "note": "no public hike product: anchored to the cheapest public kayak product"},
]

# Private price derivation: which family multiplier a private target uses.
_PRIVATE_FAMILY_OF_TARGET = {
    "186": "kayak", "261": "kayak", "266": "kayak",      # sea caves -> kayak block
    "187": "kayak", "263": "kayak", "267": "kayak", "278": "kayak",
    "279": "kayak", "280": "kayak", "283": "kayak",
    "252": "kayak", "253": "kayak", "269": "kayak", "214": "kayak",
    "216": "kayak", "285": "kayak",
}


def _esc(s: str) -> str:
    """Single-quote escape for a BigQuery SQL string literal."""
    return str(s).replace("\\", "\\\\").replace("'", "\\'")


def price_for(target: dict) -> tuple[str, float]:
    """(price_model, price_adult) for one target."""
    mode, anchor = target["mode"], target["anchor"]
    if mode == "per_person":
        if anchor not in PER_PERSON:
            raise RuntimeError(f"target {target['id']}: no measured per-person price for {anchor}")
        return "per_person", float(PER_PERSON[anchor])
    if mode == "flat":
        if anchor not in FLAT:
            raise RuntimeError(f"target {target['id']}: no measured flat price for {anchor}")
        return "flat", float(FLAT[anchor])
    if mode == "derived_private":
        if anchor not in PER_PERSON:
            raise RuntimeError(f"target {target['id']}: no public price to derive from {anchor}")
        fam = _PRIVATE_FAMILY_OF_TARGET.get(target["id"], SEA_CAVES_BORROWS)
        return "flat", round(float(PER_PERSON[anchor]) * PRIVATE_MULTIPLIER[fam], 2)
    raise RuntimeError(f"target {target['id']}: unknown price mode {mode!r}")


def cost_for(target: dict) -> tuple[float, float, str]:
    """(fixed_cost, per_guest_cost, basis) imputed from the cost anchor."""
    anchor = target["cost"]
    if anchor not in MEASURED_COST:
        raise RuntimeError(f"target {target['id']}: cost anchor {anchor} has no measured cost")
    fixed, per_guest = MEASURED_COST[anchor]
    if target["id"] in MEASURED_COST:  # never impute over a measured row
        raise RuntimeError(f"target {target['id']} already has a measured cost")
    src_dur = DURATION_H.get(anchor)
    if not src_dur:
        raise RuntimeError(f"cost anchor {anchor}: no documented duration in DURATION_H")
    ratio = (target["dur"] / src_dur) if src_dur else 1.0
    if ratio >= DURATION_SCALE_THRESHOLD:
        basis = (f"duration x{ratio:.2f} ({target['dur']:g}hr vs {src_dur:g}hr)")
        return round(fixed * ratio, 2), round(per_guest * ratio, 2), basis
    basis = "block cost held at source (never imputed below measured)"
    return round(fixed, 2), round(per_guest, 2), basis


def child_price(target: dict, adult: float, model: str) -> float:
    """Child fare: the one measured differential (168: 199/219) in its family,
    otherwise the adult fare (no discount assumed)."""
    if model != "per_person":
        return adult
    for src, (child, grown) in CHILD_DIFFERENTIAL.items():
        if target["cost"] == str(src) or target["id"] == str(src):
            return round(adult * (child / grown), 2)
    return adult


def imputed_rows(now: dt.datetime | None = None) -> list[dict]:
    """The full set of imputed dim_activity_margin rows (deterministic order)."""
    stamp = (now or dt.datetime.now(dt.timezone.utc)).strftime("%Y-%m-%dT%H:%M:%SZ")
    rows: list[dict] = []
    seen: set[str] = set()
    for t in sorted(TARGETS, key=lambda r: int(r["id"])):
        aid = t["id"]
        if aid in seen:
            raise RuntimeError(f"duplicate target {aid}")
        seen.add(aid)
        if aid in RETAIL:
            raise RuntimeError(f"retail SKU {aid} must never get a margin row")
        if aid in MEASURED_COST:
            raise RuntimeError(f"target {aid} collides with a measured row")
        model, adult = price_for(t)
        fixed, per_guest, basis = cost_for(t)
        src_name = MEASURED_NAME.get(t["cost"], t["cost"])
        src_fixed, src_per_guest = MEASURED_COST[t["cost"]]
        source = (f"imputed from {src_name} ({t['cost']}) "
                  f"${src_fixed:,.2f} block + ${src_per_guest:,.2f}/guest; "
                  f"{basis}; {t['note']}")
        rows.append({
            "activity_id": aid,
            "activity_name": t["name"],
            "brand_id": int(t["brand"]),
            "price_model": model,
            "price_adult": round(adult, 2),
            "price_child": child_price(t, adult, model),
            "price_senior": round(adult, 2),
            "price_student": round(adult, 2),
            "fixed_cost": fixed,
            "per_guest_cost": per_guest,
            "is_tour": True,
            "has_cost_source": False,
            "cost_source": source,
            "updated_at": stamp,
        })
    return rows


def imputed_price_map() -> dict[str, tuple[str, float]]:
    """{activity_id: (price_model, price)} for clientco_value() to consume."""
    out: dict[str, tuple[str, float]] = {}
    for r in imputed_rows():
        out[r["activity_id"]] = (r["price_model"], float(r["price_adult"]))
    return out


IMPUTED_TOUR_PRICES = imputed_price_map()   # built at import; pure arithmetic

# ------------------------------------------------------------------- BigQuery


def _credentials():
    scopes = ["https://www.googleapis.com/auth/bigquery"]
    key = os.environ.get("GOOGLE_APPLICATION_CREDENTIALS")
    try:
        if key:
            return service_account.Credentials.from_service_account_file(key, scopes=scopes)
        creds, _ = google.auth.default(scopes=scopes)
        return creds
    except Exception as exc:                       # noqa: BLE001 — log, then raise
        log(f"ERROR: cannot load BigQuery credentials: {exc}")
        raise


_CREDS = None


def _token() -> str:
    global _CREDS
    if _CREDS is None:
        _CREDS = _credentials()
    if not _CREDS.valid:
        _CREDS.refresh(AuthRequest())
    return _CREDS.token


def _headers() -> dict:
    return {"Authorization": f"Bearer {_token()}", "Content-Type": "application/json"}


def _run(sql: str) -> dict:
    """Submit a query job and return the completed response body."""
    url = f"https://bigquery.googleapis.com/bigquery/v2/projects/{PROJECT}/queries"
    try:
        r = requests.post(url, headers=_headers(),
                          json={"query": sql, "useLegacySql": False, "timeoutMs": 120000},
                          timeout=TIMEOUT)
        if r.status_code != 200:
            raise RuntimeError(f"BigQuery query failed {r.status_code}: {r.text[:400]}")
        body = r.json()
        while not body.get("jobComplete"):
            jid = body["jobReference"]["jobId"]
            loc = body["jobReference"].get("location", "US")
            time.sleep(2)
            body = requests.get(
                f"https://bigquery.googleapis.com/bigquery/v2/projects/{PROJECT}/queries/{jid}",
                headers=_headers(), params={"location": loc}, timeout=TIMEOUT)
            if body.status_code != 200:
                raise RuntimeError(f"BigQuery poll failed {body.status_code}: {body.text[:400]}")
            body = body.json()
        return body
    except Exception as exc:                       # noqa: BLE001 — log, then raise
        log(f"ERROR: BigQuery call failed: {type(exc).__name__}: {exc}")
        raise


def bq_query(sql: str) -> list[dict]:
    body = _run(sql)
    names = [f["name"] for f in body.get("schema", {}).get("fields", [])]
    return [{names[i]: c.get("v") for i, c in enumerate(row["f"])}
            for row in body.get("rows", [])]


def bq_exec(sql: str) -> dict:
    return _run(sql)


# --------------------------------------------------------------------- the SQL


def _struct(row: dict) -> str:
    return ("STRUCT('{activity_id}' AS activity_id, '{activity_name}' AS activity_name, "
            "{brand_id} AS brand_id, '{price_model}' AS price_model, "
            "{price_adult} AS price_adult, {price_child} AS price_child, "
            "{price_senior} AS price_senior, {price_student} AS price_student, "
            "{fixed_cost} AS fixed_cost, {per_guest_cost} AS per_guest_cost, "
            "TRUE AS is_tour, FALSE AS has_cost_source, '{cost_source}' AS cost_source, "
            "TIMESTAMP '{updated_at}' AS updated_at)"
            ).format(activity_id=_esc(row["activity_id"]),
                     activity_name=_esc(row["activity_name"]),
                     brand_id=row["brand_id"], price_model=_esc(row["price_model"]),
                     price_adult=row["price_adult"], price_child=row["price_child"],
                     price_senior=row["price_senior"], price_student=row["price_student"],
                     fixed_cost=row["fixed_cost"], per_guest_cost=row["per_guest_cost"],
                     cost_source=_esc(row["cost_source"]),
                     updated_at=row["updated_at"])


def merge_sql(rows: list[dict] | None = None, table: str | None = None) -> str:
    """Idempotent MERGE. Measured rows are guarded out (`has_cost_source` TRUE
    is never matched by an imputed id anyway, and the UPDATE is further gated)."""
    rows = imputed_rows() if rows is None else rows
    table = table or DIM_TABLE
    values = ",\n    ".join(_struct(r) for r in rows)
    cols = ("activity_id, activity_name, brand_id, price_model, price_adult, price_child, "
            "price_senior, price_student, fixed_cost, per_guest_cost, is_tour, "
            "has_cost_source, cost_source, updated_at")
    sets = ", ".join(f"{c} = S.{c}" for c in cols.split(", ") if c != "activity_id")
    return f"""MERGE `{table}` T
USING (
  SELECT * FROM UNNEST([
    {values}
  ])
) S
ON T.activity_id = S.activity_id
WHEN MATCHED AND COALESCE(T.has_cost_source, FALSE) = FALSE THEN
  UPDATE SET {sets}
WHEN NOT MATCHED THEN
  INSERT ({cols})
  VALUES ({', '.join('S.' + c for c in cols.split(', '))})"""


def _retail_list() -> str:
    return ", ".join(f"'{_esc(k)}'" for k in sorted(RETAIL, key=int))


def coverage_sql(table: str | None = None) -> str:
    """Real-tour booking coverage: share of non-retail daily_clientco bookings whose
    activity_id now has a margin row."""
    table = table or DIM_TABLE
    return f"""WITH z AS (
  SELECT activity_id, COUNT(*) AS bookings
  FROM `{BQ_clientco}`
  WHERE activity_id IS NOT NULL
    AND activity_id NOT IN ({_retail_list()})
  GROUP BY activity_id
),
m AS (SELECT activity_id FROM `{table}`)
SELECT
  SUM(z.bookings)                                            AS tour_bookings,
  SUM(IF(m.activity_id IS NULL, 0, z.bookings))              AS covered_bookings,
  ROUND(100 * SAFE_DIVIDE(SUM(IF(m.activity_id IS NULL, 0, z.bookings)), SUM(z.bookings)), 2) AS covered_pct,
  COUNTIF(m.activity_id IS NULL)                             AS unpriced_ids,
  STRING_AGG(IF(m.activity_id IS NULL, z.activity_id, NULL), ',' ORDER BY z.activity_id) AS unpriced_list
FROM z LEFT JOIN m USING (activity_id)"""


def measured_sql(table: str | None = None) -> str:
    """The measured rows must be byte-identical to MEASURED_COST after the MERGE."""
    table = table or DIM_TABLE
    return f"""SELECT activity_id, fixed_cost, per_guest_cost, has_cost_source
FROM `{table}`
WHERE COALESCE(has_cost_source, FALSE) = TRUE
ORDER BY CAST(activity_id AS INT64)"""


def retail_sql(table: str | None = None) -> str:
    table = table or DIM_TABLE
    return (f"SELECT COUNT(*) AS n FROM `{table}` "
            f"WHERE activity_id IN ({_retail_list()})")


def verify() -> dict:
    """Run the three proof queries. Returns the evidence, logging each line."""
    out: dict = {}
    for name, sql in (("coverage", coverage_sql()), ("measured", measured_sql()),
                      ("retail", retail_sql())):
        rows = bq_query(sql)
        out[name] = rows
        log(f"  {name}: {json.dumps(rows)[:600]}")
    return out


# ------------------------------------------------------------------------ main


def _summary(rows: list[dict]) -> str:
    per = sum(1 for r in rows if r["price_model"] == "per_person")
    flat = sum(1 for r in rows if r["price_model"] == "flat")
    return (f"{len(rows)} imputed rows ({per} per_person, {flat} flat); "
            f"private multipliers: " + ", ".join(f"{k}={v}" for k, v in PRIVATE_MULTIPLIER.items()))


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="impute dim_activity_margin for unpriced tours")
    ap.add_argument("--apply", action="store_true", help="run the MERGE (default: dry run)")
    ap.add_argument("--sql", action="store_true", help="print the MERGE statement and exit")
    ap.add_argument("--verify", action="store_true", help="run verification queries only")
    ap.add_argument("--json", action="store_true", help="print the rows as JSON")
    a = ap.parse_args(argv)

    rows = imputed_rows()
    log(f"margin_imputation: {_summary(rows)}")
    log(f"  retail SKUs excluded ({len(RETAIL)}): {', '.join(sorted(RETAIL, key=int))}")

    if a.json:
        print(json.dumps(rows, indent=2, sort_keys=True))
        return 0
    if a.sql:
        print(merge_sql(rows))
        return 0
    if a.verify:
        ev = verify()
        cov = ev["coverage"][0]
        log(f"RESULT: coverage {cov['covered_pct']}% of {cov['tour_bookings']} tour bookings, "
            f"unpriced_ids={cov['unpriced_ids']} retail_rows={ev['retail'][0]['n']}")
        return 0

    if not a.apply:
        log("DRY RUN — no write. Re-run with --apply to MERGE into "
            f"{DIM_TABLE}. Statement is {len(merge_sql(rows))} chars.")
        return 0

    log(f"applying MERGE into {DIM_TABLE} …")
    try:
        bq_exec(merge_sql(rows))
    except Exception as exc:                       # noqa: BLE001 — logged by _run, re-raised
        log(f"ERROR: MERGE failed, table left as-is: {type(exc).__name__}: {exc}")
        raise
    log("MERGE ok — verifying")
    ev = verify()
    cov = ev["coverage"][0]
    log(f"RESULT: coverage {cov['covered_pct']}% of {cov['tour_bookings']} tour bookings, "
        f"unpriced_ids={cov['unpriced_ids']} retail_rows={ev['retail'][0]['n']} "
        f"imputed_rows={len(rows)}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
