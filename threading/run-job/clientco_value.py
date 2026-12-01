"""
clientco booking value — per-activity price map (fetched live 2026-11-24).

The clientco manifest has NO revenue column (`balance` is the outstanding amount,
not revenue). So revenue is reconstructed from the clientco price API
(`clientcoGetActivityDetailsByActivityId` -> allowedPassengers.passengerType.basePrice).

Price TYPES (the basePrice means different things per activity kind):
  per_person — standard tour; value = passenger_count * price
  flat       — private tour; value = price (whole-group flat rate, NOT * headcount)
  per_piece  — rental/gear SKU; value = price (per piece)

MEASURED vs IMPUTED
-------------------
Everything below in PER_PERSON / FLAT / PER_PIECE is a MEASURED clientco list price.
Tour ids that had no basePrice (the quote-based private tours) are now priced by
`margin_imputation.IMPUTED_TOUR_PRICES`, which derives a flat rate from the
public fare x the family's measured private multiplier, and imputes the supplier
cost. Those rows are marked `has_cost_source = FALSE` in BigQuery.

`RETAIL` (gratuity, shipping fee, pre-booked/on-island gear, guide ferry ticket)
is deliberately NOT priced: it returns None and is dropped by `pick_clientco()` so a
gear rental or a tip can never be uploaded as a conversion.
"""

import sys

PER_PERSON = {
    "197": 72.00,    # Ferry Ticket (Round-Trip) - Scorpion Anchorage
    "168": 219.00,   # Adventure Sea Caves 10:30am
    "167": 219.00,   # Adventure Sea Caves 9:30am
    "211": 219.00,   # Adventure Sea Caves 10am
    "275": 219.00,   # Adventure Sea Caves 11:30am
    "210": 219.00,   # Adventure Sea Caves 11am
    "169": 159.00,   # Discovery Sea Caves 9:30am
    "170": 159.00,   # Discovery Sea Caves 12:30pm
    "173": 159.00,   # Discovery Sea Caves 10:30am
    "221": 159.00,   # Discovery Sea Caves 10am
    "222": 159.00,   # Discovery Sea Caves 1pm
    "174": 159.00,   # Discovery Sea Caves 1:30pm
    "268": 145.00,   # Discovery Sea Caves 11:30am
    "171": 285.00,   # Ultimate Sea Caves 9:30am
    "276": 285.00,   # Ultimate Sea Caves 10am
    "172": 299.00,   # Snorkel and Sea Caves 9:30am
    "277": 299.00,   # Snorkel and Sea Caves 10am
    "157": 165.00,   # Guided Snorkel 11am
    "158": 165.00,   # Guided Snorkel 1:30pm
    "57": 219.88,    # Santa Ynez Wine Tour
    "18": 59.00,     # Harbor Wildlife Kayak Tour
    "42": 89.00,     # Sunset Kayak Tour
    "6": 122.00,     # Gaviota Coast Kayak Tour
    "281": 145.00,   # Funk Zone Wine & Food Walking Tour
    "175": 139.00,   # Wine Country Shuttle
    "52": 125.00,    # Surf Lesson, 2 hour
    "3": 195.00,     # Surfing Lesson Full Day
    "53": 89.00,     # Stand Up Paddle Lesson
    "55": 259.00,    # Cupcake and Wine Tour
}

FLAT = {             # private tours: whole-group flat rate
    "161": 870.00,   # Private Custom Wine Country Tour
    "184": 976.00,   # Private Gaviota Coast Kayak Tour
    "185": 590.00,   # Private Harbor Wildlife Kayak Tour
    "205": 650.00,   # Private Wine Country Shuttle
    "207": 890.00,   # Private Sunset Kayak Tour
    "209": 598.00,   # Private Wine Country Shuttle (Saturdays)
    "217": 870.00,   # Private Santa Ynez Wine Tour (OTA)
    "218": 910.00,   # Private Cupcakes and Wine Tour (OTA)
    "284": 598.00,   # Private clientco Wine & Food Walking Tour
}

PER_PIECE = {        # rental/gear SKUs
    "256": 19.00,    # On Island - Fins
    "257": 39.00,    # On Island - Mask, Fins & Snorkel
    "258": 19.00,    # On Island - Snorkel & Mask
    "259": 69.00,    # On Island - Full Package (Snorkel Gear + Wetsuit)
    "260": 37.00,    # On Island - Wetsuit & Hood
    "138": 37.00,    # Pre-Booked - Wetsuit & Hood
    "139": 37.00,    # Pre-Booked - Wetsuit & Hood
    "143": 19.00,    # Pre-Booked - Fins
    "146": 64.00,    # Pre-Booked - Full Package
    "265": 54.00,    # Ferry - GUIDES ONLY
}

# RETAIL / NON-TOUR — never a booking of a tour, never a conversion.
# 144 shipping fee, 145 gratuity, 138/139/143/146 pre-booked gear,
# 256-260 on-island gear, 265 guide-only ferry ticket.
RETAIL = {
    "144": "Shipping/Lost Item Return Fee",
    "145": "GUIDE GRATUITY",
    "138": "Pre-Booked - Wetsuit & Hood",
    "139": "Pre-Booked - Wetsuit & Hood",
    "143": "Pre-Booked - Fins",
    "146": "Pre-Booked - Full Package",
    "256": "On Island - Fins",
    "257": "On Island - Mask, Fins & Snorkel",
    "258": "On Island - Snorkel & Mask",
    "259": "On Island - Full Package",
    "260": "On Island - Wetsuit & Hood",
    "265": "Ferry Ticket - GUIDES ONLY",
}

PRICE = {}
PRICE.update({k: ("per_person", v) for k, v in PER_PERSON.items()})
PRICE.update({k: ("flat", v) for k, v in FLAT.items()})
PRICE.update({k: ("per_piece", v) for k, v in PER_PIECE.items()})
PRICE.update({k: ("unpriced", None) for k in RETAIL})

# Backwards-compatible name: the old module called the unpriced set UNPRICED.
UNPRICED = RETAIL

_IMPUTED = None


def _warn(msg: str) -> None:
    """No PII ever reaches this module, so a plain stderr line is the log."""
    print(f"WARN clientco_value: {msg}", file=sys.stderr, flush=True)


def _imputed_prices() -> dict:
    """{activity_id: (price_model, price)} for the imputed tour prices.

    Imported lazily: `margin_imputation` imports this module for its measured
    price anchors, so a module-level import here would close a cycle. Lazy keeps
    both import orders working.
    """
    global _IMPUTED
    if _IMPUTED is None:
        try:
            from margin_imputation import IMPUTED_TOUR_PRICES
            _IMPUTED = dict(IMPUTED_TOUR_PRICES)
        except Exception as exc:          # noqa: BLE001 — never silent
            _IMPUTED = {}
            _warn(f"imputed tour prices unavailable ({type(exc).__name__}: {exc}); "
                  "imputed-only tours will return None and be skipped")
    return _IMPUTED


def clientco_value(activity_id, passenger_count):
    """Reconstructed revenue in USD for one clientco booking row, or None if retail.

    per_person -> passenger_count * price; flat -> price; per_piece -> price.
    Measured prices win; imputed tour prices are the fallback; retail returns None.
    """
    key = str(activity_id)
    entry = PRICE.get(key)
    if entry is None:
        entry = _imputed_prices().get(key)
    kind, price = entry if entry else ("unpriced", None)
    if price is None:
        return None
    if kind == "per_person":
        return round(price * (int(passenger_count) if passenger_count else 0), 2)
    return round(price, 2)   # flat or per-piece
