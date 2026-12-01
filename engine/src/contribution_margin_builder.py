"""contribution_margin_builder — materialise ``darpa.daily_contribution_margin`` (the MMM target).

The target is **contribution margin per day**, and the MMM needs it dated by when
the money was *committed*. Two contracts this module enforces (both were broken):

1. **Grain = one row per GROUP RESERVATION (``booking_number``).**
   ``daily_clientco`` is one row per activity *leg* of a reservation (one row per
   ``booking_attribute_id`` / passenger group). A group that buys the Adventure Sea
   Caves tour (``168``) and adds the ferry upsell (``197``) emits two legs, each
   carrying the full party. Keying the target on the clientco row key counts that group
   twice; summing the passenger buckets across legs counts the people twice. This
   builder collapses every booking to exactly one ``daily_contribution_margin`` row:
   buckets are summed **inside** a leg and taken at party level across legs,
   and revenue/cost/contribution_margin are computed once per booking.

2. **Date = ``booking_created_at``, never the trip ``date``.**
   ``daily_clientco.date`` is the *departure* date. ``daily_contribution_margin.date`` is
   ``DATE(booking_created_at, 'America/Los_Angeles')`` — the business day the
   booking was created. ``booking_created_at`` is a TIMESTAMP column on
   ``daily_clientco``. The clientco manifest (``clientcoGetManifestEntireDayByDate``) has no
   booking-created element, so it is backfilled as the earliest ``ingested_at``
   seen for that ``booking_number`` and labelled ``derived_min_ingested_at``.

**Cost model** (SDD §2/§8, ``src/module.py``): variable cost is per departure
*plus* per guest — ``fixed_cost * ran_tours + per_guest_cost * guests`` with
``ran_tours = ceil(guests / MAX_TOUR_SIZE)``, ``MAX_TOUR_SIZE = 8``. The fixed
block belongs to a *departure* (date × activity × time slot), not to a booking:
two bookings on the same 9am sailing share one block. So the builder computes
contribution_margin at departure grain and allocates each departure's contribution_margin back to its
bookings pro-rata by guests. ``SUM(daily_contribution_margin.contribution_margin)`` therefore equals the
departure-level total exactly — no block is charged twice.

Non-tour SKUs (gratuity, fees, gear) and tours without a sourced cost
(``is_tour = FALSE`` / ``has_cost_source = FALSE``) contribute nothing and never
reach the target (§8.2/§8.3). Close won-deals that were never booked in clientco are
added as their own rows (``booking_number = 'close:<opportunity_id>'``), dated on
``date_won`` and labelled ``close_won_date``, exactly as §8.2 requires.

Usage::

    python -m src.contribution_margin_builder --seed-dim-documented   # dev seed: the 11 costed products
    python -m src.contribution_margin_builder --since 2026-01-01      # rebuild one window
    python -m src.contribution_margin_builder --dry-run               # print the SQL
"""
from __future__ import annotations

import argparse
import datetime as dt
import logging
import os

from google.cloud import bigquery

log = logging.getLogger("darpa-contribution_margin-builder")

DEFAULT_PROJECT = os.environ.get("BQ_PROJECT", "darpa-pipeline")
DEFAULT_DATASET = os.environ.get("BQ_DATASET", "darpa")
BUSINESS_TIMEZONE = "America/Los_Angeles"
MAX_TOUR_SIZE = 8  # §2: the cost sheet's 8-guest cap; a bigger departure pays N blocks
CLOSE_MARGIN_RATE = 0.20  # group-sale (Close/CTB) margin is ESTIMATED at 20% — no cost model exists yet

clientco_TABLE = "daily_clientco"
DIM_TABLE = "dim_activity_margin"
DIM_DATASET = "darpa_margin_proof"  # live imputed margin table
CONTRIBUTION_MARGIN_TABLE = "daily_contribution_margin"
CLOSE_TABLE = "daily_close_opportunity"

# --------------------------------------------------------------------------- #
# A *development* seed for dim_activity_contribution_margin: exactly the products whose
# per-departure cost dollars are documented in SDD §2, plus the departure-time
# variants §2 says inherit the same block. It is NOT the full 66-row dim of §8.1
# (that is built from the clientco price snapshot); it exists so this module can be
# run and tested without one.
# (activity_id, activity_name, brand_id, price_model, price_adult, price_child,
#  fixed_cost, per_guest_cost, is_tour, has_cost_source, cost_source)
# --------------------------------------------------------------------------- #
SEA_CAVES = [("168", "Adventure Sea Caves (10:30am)", "199.0"),
             ("167", "Adventure Sea Caves (9:30am)", "219.0"),
             ("211", "Adventure Sea Caves (10am)", "219.0"),
             ("275", "Adventure Sea Caves (11:30am)", "219.0"),
             ("210", "Adventure Sea Caves (11am)", "219.0")]

ACTIVITY_CONTRIBUTION_MARGIN_SEED: tuple[tuple, ...] = (
    ("6",   "Gaviota Coast Kayak",   1, "per_person", 122.00, 122.00, 161.00, 1.00,  True, True,  "Haskells 2023 $161 + $1/guest"),
    ("18",  "Harbor Wildlife Kayak", 1, "per_person",  59.00,  59.00, 121.34, 0.00,  True, True,  "Fun Paddle $121.34 block"),
    ("42",  "Sunset Kayak",          1, "per_person",  89.00,  89.00, 121.34, 0.00,  True, True,  "Fun Paddle $121.34 block"),
    ("53",  "Stand Up Paddle",       1, "per_person",  89.00,  89.00, 121.34, 0.00,  True, True,  "Fun Paddle $121.34 block"),
    ("52",  "Surf Lesson 2hr",       1, "per_person", 125.00, 125.00, 184.57, 0.00,  True, True,  "Surf 2026 2hr $184.57"),
    ("3",   "Surf Full Day",         1, "per_person", 195.00, 195.00, 262.06, 0.00,  True, True,  "Surf 2026 full day $262.06"),
    ("57",  "Santa Ynez Wine",       3, "per_person", 219.88, 219.88, 415.97, 78.76, True, True,  "Wine Spring 2026 $415.97 + $78.76/guest"),
    ("175", "Wine Country Shuttle",  3, "per_person", 139.00, 139.00, 415.97, 0.00,  True, True,  "Wine Spring 2026 $415.97 flat"),
    ("281", "Funk Zone Wine & Food", 3, "per_person", 145.00, 145.00, 174.60, 70.00, True, True,  "Wine Spring 2026 UWWT $174.60 + $70/guest"),
    ("197", "Ferry Scorpion",        2, "per_person",  72.00,  57.00,   0.00, 66.96, True, True,  "resale: 93% of the $72 fare"),
    *[(aid, name, 2, "per_person", 219.00,
       199.00 if aid == "168" else 219.00,  # only 168's child fare is documented
       499.55, 32.85, True, True, "CHI Profitability 2024 $499.55 + ~15% NPS")
      for aid, name, _ in SEA_CAVES],
)

CONTRIBUTION_MARGIN_SCHEMA: tuple[tuple[str, str], ...] = (
    ("date", "DATE"),
    ("brand_id", "INT64"),
    ("booking_number", "STRING"),
    ("booking_created_at", "TIMESTAMP"),
    ("booking_created_at_source", "STRING"),
    ("adults", "INT64"),
    ("children", "INT64"),
    ("seniors", "INT64"),
    ("students", "INT64"),
    ("infants", "INT64"),
    ("passengers", "INT64"),
    ("legs", "INT64"),
    ("priced_legs", "INT64"),
    ("unpriced_legs", "INT64"),
    ("revenue", "FLOAT64"),
    ("cost", "FLOAT64"),
    ("contribution_margin", "FLOAT64"),
    ("contribution_margin_clientco", "FLOAT64"),
    ("contribution_margin_close", "FLOAT64"),
    ("data_quality", "STRING"),
)
CONTRIBUTION_MARGIN_COLUMNS = tuple(name for name, _ in CONTRIBUTION_MARGIN_SCHEMA)

DIM_SCHEMA: tuple[tuple[str, str], ...] = (
    ("activity_id", "STRING"),
    ("activity_name", "STRING"),
    ("brand_id", "INT64"),
    ("price_model", "STRING"),
    ("price_adult", "FLOAT64"),
    ("price_child", "FLOAT64"),
    ("price_senior", "FLOAT64"),
    ("price_student", "FLOAT64"),
    ("fixed_cost", "FLOAT64"),
    ("per_guest_cost", "FLOAT64"),
    ("is_tour", "BOOL"),
    ("has_cost_source", "BOOL"),
    ("cost_source", "STRING"),
    ("updated_at", "TIMESTAMP"),
)


# --------------------------------------------------------------------------- #
# SQL
# --------------------------------------------------------------------------- #

def build_contribution_margin_sql(
    clientco_source: str | None = None,
    dim_source: str | None = None,
    close_source: str | None = None,
    include_close: bool = True,
    since: dt.date | None = None,
    until: dt.date | None = None,
) -> str:
    """Return the contribution_margin-building query.

    Args:
        clientco_source: SQL yielding the ``daily_clientco`` columns used below.
        dim_source: SQL yielding ``dim_activity_contribution_margin`` (§8.1 columns).
        close_source: SQL yielding ``daily_close_opportunity``.
        include_close: Add Close won-deal contribution_margin (``False`` for a clientco-only run).
        since: Inclusive lower bound on the contribution_margin ``date`` (business day).
        until: Inclusive upper bound on the contribution_margin ``date``.

    Returns:
        BigQuery Standard SQL with exactly one row per ``booking_number``
        (plus one row per eligible Close opportunity).
    """
    clientco = _relation(clientco_source, DEFAULT_PROJECT, DEFAULT_DATASET, clientco_TABLE)
    dim = _relation(dim_source, DEFAULT_PROJECT, DIM_DATASET, DIM_TABLE)
    close = _relation(close_source, DEFAULT_PROJECT, DEFAULT_DATASET, CLOSE_TABLE)

    bounds: list[str] = []
    if since is not None:
        bounds.append(f"date >= DATE '{since.isoformat()}'")
    if until is not None:
        bounds.append(f"date <= DATE '{until.isoformat()}'")
    where = ("WHERE " + " AND ".join(bounds)) if bounds else ""

    close_cte = f"""
, close_contribution_margin AS (
  -- Quote-only group business sold by phone, never through clientco. Deals tagged
  -- "Booked in clientco" are already in daily_clientco and would double count (§8.3).
  -- Revenue = the deal value (Close stores cents). Cost/margin are ESTIMATED:
  -- no per-event cost model exists for clientco yet, so we apply a
  -- flat {int(CLOSE_MARGIN_RATE * 100)}% contribution margin and mark it estimated.
  SELECT
    'close:' || CAST(opportunity_id AS STRING) AS booking_number,
    date_won AS close_date,
    4 AS brand_id,                             -- clientco
    SUM(value) / 100.0 AS revenue,             -- real revenue (Close stores cents)
    SUM(value) / 100.0 * {CLOSE_MARGIN_RATE} AS contribution_margin  -- ESTIMATED
  FROM {close}
  WHERE status_type = 'won'
    AND status_label != 'Booked in clientco'
    AND date_won IS NOT NULL
    AND date_won >= (SELECT MIN(date) FROM {clientco})
    AND date_won <= (SELECT MAX(date) FROM {clientco})
  GROUP BY opportunity_id, date_won
),
close_rows AS (
  SELECT
    close_date AS date,
    brand_id,
    booking_number,
    CAST(close_date AS TIMESTAMP) AS booking_created_at,
    'close_won_date' AS booking_created_at_source,
    0 AS adults, 0 AS children, 0 AS seniors, 0 AS students, 0 AS infants, 0 AS passengers,
    1 AS legs, 0 AS priced_legs, 0 AS unpriced_legs,
    revenue, revenue * (1 - {CLOSE_MARGIN_RATE}) AS cost, contribution_margin,
    0.0 AS contribution_margin_clientco, contribution_margin AS contribution_margin_close,
    'CLOSE_WON_ESTIMATED_20PCT' AS data_quality
  FROM close_contribution_margin
)""" if include_close else ""

    return f"""
WITH booked AS (
  -- One timestamp per GROUP RESERVATION. Prefer the warehouse value (manifest or
  -- backfilled derived value); fall back to first sighting and say so.
  SELECT
    booking_number,
    COALESCE(MAX(booking_created_at), MIN(ingested_at)) AS booking_created_at,
    COALESCE(
      MAX(booking_created_at_source),
      IF(COUNTIF(booking_created_at IS NOT NULL) > 0,
         'manifest', 'derived_min_ingested_at')
    ) AS booking_created_at_source
  FROM {clientco}
  GROUP BY booking_number
),

-- One row per (booking, activity, trip day, time slot). SUM inside a leg is how
-- two separate passenger groups on one sailing recombine; buckets are never
-- summed ACROSS legs, because every leg already carries the full party.
legs AS (
  SELECT
    booking_number,
    CAST(activity_id AS STRING) AS activity_id,
    date AS trip_date,
    activity_time,
    CONCAT(CAST(date AS STRING), '|', CAST(activity_id AS STRING), '|',
           COALESCE(activity_time, CONCAT('bk:', booking_number))) AS departure_key,
    SUM(IFNULL(adults, 0))   AS adults,
    SUM(IFNULL(children, 0)) AS children,
    SUM(IFNULL(seniors, 0))  AS seniors,
    SUM(IFNULL(students, 0)) AS students,
    SUM(IFNULL(infants, 0))  AS infants
  FROM {clientco}
  GROUP BY booking_number, activity_id, trip_date, activity_time, departure_key
),

priced AS (
  SELECT
    l.*,
    d.activity_id IS NOT NULL            AS in_dim,
    IFNULL(d.is_tour, FALSE)             AS is_tour,
    IFNULL(d.has_cost_source, FALSE)     AS has_cost_source,
    IFNULL(d.brand_id, 0)                AS brand_id,
    IFNULL(d.fixed_cost, 0.0)            AS fixed_cost,
    IFNULL(d.per_guest_cost, 0.0)        AS per_guest_cost,
    l.adults + l.children + l.seniors + l.students AS guests,
    -- flat / per-piece products are priced once, not per head
    CASE
      WHEN d.price_model IN ('flat', 'per_piece')
        THEN IFNULL(d.price_adult, 0.0)
      ELSE IFNULL(d.price_adult, 0.0)   * l.adults
         + IFNULL(d.price_child, 0.0)   * l.children
         + IFNULL(d.price_senior, 0.0)  * l.seniors
         + IFNULL(d.price_student, 0.0) * l.students
    END AS leg_revenue,
    l.adults + l.children + l.seniors + l.students AS leg_guests
  FROM legs AS l
  LEFT JOIN {dim} AS d ON d.activity_id = l.activity_id
),

-- The fixed block belongs to the DEPARTURE, not the booking: charge it once per
-- ran tour (ceil(guests/8)) for everyone on that sailing.
departures AS (
  SELECT
    departure_key,
    SUM(guests)                                        AS guests,
    SUM(leg_revenue)                                   AS revenue,
    ANY_VALUE(fixed_cost)                              AS fixed_cost,
    SUM(guests * per_guest_cost)                       AS per_guest_cost
  FROM priced
  WHERE is_tour AND has_cost_source
  GROUP BY departure_key
),

departure_contribution_margin AS (
  SELECT
    departure_key, guests, revenue,
    revenue
      - fixed_cost * CAST(CEIL(guests / {MAX_TOUR_SIZE}) AS INT64)
      - per_guest_cost AS contribution_margin
  FROM departures
),

-- Allocate each departure's contribution_margin back to its bookings pro-rata by guests, so
-- one booking = one row and SUM(contribution_margin) still equals the departure-level total.
allocated AS (
  SELECT
    p.booking_number,
    p.brand_id,
    p.leg_revenue,
    p.guests,
    p.adults, p.children, p.seniors, p.students, p.infants,
    p.is_tour,
    p.has_cost_source,
    p.in_dim,
    IF(p.is_tour AND p.has_cost_source,
       SAFE_DIVIDE(dm.contribution_margin * p.guests, NULLIF(dm.guests, 0)),
       0.0) AS leg_contribution_margin
  FROM priced AS p
  LEFT JOIN departure_contribution_margin AS dm USING (departure_key)
),

booked_totals AS (
  -- Revenue / cost / contribution_margin computed ONCE per booking_number.
  SELECT
    a.booking_number,
    ARRAY_AGG(a.brand_id ORDER BY a.leg_revenue DESC LIMIT 1)[OFFSET(0)]
      AS brand_id,
    MAX(a.adults)   AS adults,
    MAX(a.children) AS children,
    MAX(a.seniors)  AS seniors,
    MAX(a.students) AS students,
    MAX(a.infants)  AS infants,
    SUM(IF(a.is_tour AND a.has_cost_source, a.leg_revenue, 0.0)) AS revenue,
    SUM(a.leg_contribution_margin)   AS contribution_margin,
    COUNT(*)                                        AS legs,
    COUNTIF(a.is_tour AND a.has_cost_source)        AS priced_legs,
    COUNTIF(NOT (a.is_tour AND a.has_cost_source))  AS unpriced_legs
  FROM allocated AS a
  GROUP BY a.booking_number
  HAVING COUNTIF(a.is_tour AND a.has_cost_source) > 0
)
{close_cte},
clientco_rows AS (
  SELECT
    DATE(b.booking_created_at, '{BUSINESS_TIMEZONE}') AS date,
    t.brand_id,
    t.booking_number,
    b.booking_created_at,
    b.booking_created_at_source,
    t.adults, t.children, t.seniors, t.students, t.infants,
    t.adults + t.children + t.seniors + t.students + t.infants AS passengers,
    t.legs, t.priced_legs, t.unpriced_legs,
    ROUND(t.revenue, 2)                        AS revenue,
    ROUND(t.revenue - t.contribution_margin, 2)             AS cost,
    ROUND(t.contribution_margin, 2)                         AS contribution_margin,
    ROUND(t.contribution_margin, 2)                         AS contribution_margin_clientco,
    0.0                                        AS contribution_margin_close,
    CASE
      WHEN t.unpriced_legs > 0 THEN 'PARTIAL'
      ELSE 'OK'
    END AS data_quality
  FROM booked_totals AS t
  JOIN booked AS b USING (booking_number)
)

SELECT * FROM (
  SELECT * FROM clientco_rows
  {'UNION ALL SELECT * FROM close_rows' if include_close else ''}
)
{where}
"""


def _relation(source: str | None, project: str, dataset: str, table: str) -> str:
    """A usable ``FROM`` relation: a parenthesised subquery or the warehouse table."""
    if source is None:
        return f"`{project}.{dataset}.{table}`"
    text = source.strip()
    if text.startswith("`") or text.startswith("("):
        return text
    return f"({text})"


def seed_dim_sql(dim_table: str) -> str:
    """MERGE the documented §2 cost rows into ``dim_activity_contribution_margin`` (idempotent)."""
    values = []
    for (activity_id, name, brand_id, price_model, price_adult, price_child,
         fixed_cost, per_guest_cost, is_tour, has_cost_source, cost_source) in ACTIVITY_CONTRIBUTION_MARGIN_SEED:
        values.append(
            f"('{activity_id}', '{name.replace(chr(39), chr(39) * 2)}', {brand_id}, "
            f"'{price_model}', {price_adult}, {price_child}, {price_adult}, {price_adult}, "
            f"{fixed_cost}, {per_guest_cost}, {str(bool(is_tour)).upper()}, "
            f"{str(bool(has_cost_source)).upper()}, "
            f"'{cost_source.replace(chr(39), chr(39) * 2)}')"
        )
    source = ",\n    ".join(values)
    return f"""
MERGE `{dim_table}` AS d
USING (
  SELECT * FROM UNNEST(ARRAY<STRUCT<
      activity_id STRING, activity_name STRING, brand_id INT64, price_model STRING,
      price_adult FLOAT64, price_child FLOAT64, price_senior FLOAT64, price_student FLOAT64,
      fixed_cost FLOAT64, per_guest_cost FLOAT64, is_tour BOOL, has_cost_source BOOL,
      cost_source STRING>>[
    {source}
  ])
) AS s
ON d.activity_id = s.activity_id
WHEN MATCHED THEN UPDATE SET
  activity_name = s.activity_name, brand_id = s.brand_id,
  price_model = s.price_model, price_adult = s.price_adult,
  price_child = s.price_child, price_senior = s.price_senior,
  price_student = s.price_student, fixed_cost = s.fixed_cost,
  per_guest_cost = s.per_guest_cost, is_tour = s.is_tour,
  has_cost_source = s.has_cost_source, cost_source = s.cost_source,
  updated_at = CURRENT_TIMESTAMP()
WHEN NOT MATCHED THEN INSERT
  (activity_id, activity_name, brand_id, price_model, price_adult, price_child,
   price_senior, price_student, fixed_cost, per_guest_cost, is_tour,
   has_cost_source, cost_source, updated_at)
  VALUES (s.activity_id, s.activity_name, s.brand_id, s.price_model, s.price_adult,
          s.price_child, s.price_senior, s.price_student, s.fixed_cost,
          s.per_guest_cost, s.is_tour, s.has_cost_source, s.cost_source,
          CURRENT_TIMESTAMP())
"""


# --------------------------------------------------------------------------- #
# BigQuery plumbing
# --------------------------------------------------------------------------- #

def ensure_dim(client: bigquery.Client, dim_table: str) -> None:
    """Create ``dim_activity_contribution_margin`` if absent and MERGE in the documented seed."""
    schema = [bigquery.SchemaField(name, typ) for name, typ in DIM_SCHEMA]
    table = bigquery.Table(dim_table, schema=schema)
    table.description = ("SDD §8.1 contribution_margin inputs. The --seed-dim-documented path fills "
                         "only the 11 costed products of §2, not the full 66-row dim.")
    client.create_table(table, exists_ok=True)
    client.query(seed_dim_sql(dim_table)).result()
    log.info("dim_activity_contribution_margin present and seeded with %d documented products",
             len(ACTIVITY_CONTRIBUTION_MARGIN_SEED))


def ensure_contribution_margin_table(client: bigquery.Client, contribution_margin_table: str) -> None:
    """Create ``daily_contribution_margin`` with its declared schema if it does not exist."""
    schema = [bigquery.SchemaField(name, typ) for name, typ in CONTRIBUTION_MARGIN_SCHEMA]
    table = bigquery.Table(contribution_margin_table, schema=schema)
    table.description = (
        "MMM target: one row per clientco group reservation (booking_number) plus one per "
        "eligible Close won-deal, dated by the booking date in America/Los_Angeles."
    )
    client.create_table(table, exists_ok=True)


def rebuild(
    client: bigquery.Client,
    contribution_margin_table: str,
    dim_table: str,
    close_table: str,
    since: dt.date | None = None,
    until: dt.date | None = None,
) -> str:
    """Build ``daily_contribution_margin``. Full rebuild by default; windowed DELETE+INSERT otherwise.

    Returns:
        The job id of the executed statement.
    """
    sql = build_contribution_margin_sql(dim_source=f"`{dim_table}`",
                           close_source=f"`{close_table}`",
                           since=since, until=until)
    if since is None and until is None:
        ddl = f"""
CREATE OR REPLACE TABLE `{contribution_margin_table}` AS
{sql}
"""
        job = client.query(ddl).result()
        log.info("rebuilt %s in full (job %s)", contribution_margin_table, job.job_id if job else "?")
        return job.job_id if job else ""

    ensure_contribution_margin_table(client, contribution_margin_table)
    lo = since or dt.date(1970, 1, 1)
    hi = until or dt.date(9999, 12, 31)
    script = f"""
DELETE FROM `{contribution_margin_table}`
WHERE date BETWEEN DATE '{lo.isoformat()}' AND DATE '{hi.isoformat()}';
INSERT INTO `{contribution_margin_table}` ({', '.join(CONTRIBUTION_MARGIN_COLUMNS)})
{sql};
"""
    job = client.query(script).result()
    log.info("rebuilt %s for %s..%s (job %s)", contribution_margin_table, lo, hi,
             job.job_id if job else "?")
    return job.job_id if job else ""


def table_id(project: str, dataset: str, name: str) -> str:
    """Fully-qualified BigQuery table id."""
    return f"{project}.{dataset}.{name}"


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--project", default=DEFAULT_PROJECT)
    parser.add_argument("--dataset", default=DEFAULT_DATASET)
    parser.add_argument("--since", type=dt.date.fromisoformat)
    parser.add_argument("--until", type=dt.date.fromisoformat)
    parser.add_argument("--seed-dim-documented", action="store_true",
                        help="create + seed the 11 documented §2 products (dev only)")
    parser.add_argument("--ensure-only", action="store_true",
                        help="create the tables, do not run the contribution_margin build")
    parser.add_argument("--dry-run", action="store_true", help="print the SQL and exit")
    args = parser.parse_args(argv)

    logging.basicConfig(level=logging.INFO,
                        format="%(asctime)s %(levelname)s %(message)s")
    dim_table = table_id(DEFAULT_PROJECT, DIM_DATASET, DIM_TABLE)
    contribution_margin_table = table_id(args.project, args.dataset, CONTRIBUTION_MARGIN_TABLE)
    close_table = table_id(args.project, args.dataset, CLOSE_TABLE)
    # the ledger + Close always come from the source dataset
    source_close = table_id(DEFAULT_PROJECT, DEFAULT_DATASET, CLOSE_TABLE)

    if args.dry_run:
        print(build_contribution_margin_sql(dim_source=f"`{dim_table}`",
                               close_source=f"`{source_close}`",
                               since=args.since, until=args.until))
        return 0

    client = bigquery.Client(project=args.project)
    if args.seed_dim_documented:
        ensure_dim(client, dim_table)
    if args.ensure_only:
        ensure_contribution_margin_table(client, contribution_margin_table)
        return 0
    rebuild(client, contribution_margin_table, dim_table, source_close,
            since=args.since, until=args.until)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
