"""Demographics / geography / audience slices -> `google_ads.*`.

B4 of the 2026-11-28 stream expansion. The "who": age, gender, geography,
location, distance, and the audience/interest/topic layer. Ten resources, all
read-only on the Ads account (`googleAds:searchStream` only):

  * age_range_view            (ranged)   — impressions/clicks per age bracket
  * gender_view               (ranged)   — impressions/clicks per gender
  * geographic_view           (ranged)   — country / location_type reach
  * location_view             (ranged)   — campaign x geo-target criterion
  * distance_view             (ranged)   — distance bucket from the business
  * audience                  (snapshot) — audience definitions (scope/status)
  * campaign_audience_view    (ranged)   — campaign x audience criterion
  * ad_group_audience_view    (ranged)   — ad group x audience criterion
  * user_interest             (snapshot) — the interest taxonomy (3.5k nodes)
  * topic_view                (ranged)   — ad group x topic path

Everything goes through the frozen contract in `streams.framework`:

    Stream(name, table, mode, query, schema, merge_keys, days=30, defaults={})
    run_streams(streams)  ->  {name: rows}

`ranged` queries carry `WHERE segments.date DURING LAST_{days}_DAYS` and the
framework substitutes `{days}`, so `Stream(days=...)` really does move the
window. `snapshot` resources have no date segment: they are dimension tables,
MERGE-keyed on resource_name alone. The framework adds `customer_id` and
`last_seen_at`, and skips empty results without raising.

WHAT v23 DOES NOT HAVE (probed live 2026-11-28, every failure below is
UNRECOGNIZED_FIELD, not a permission problem)
-------------------------------------------------------------
In v23 the demographic *views* are stripped down: `age_range_view`,
`gender_view`, `location_view`, `campaign_audience_view`,
`ad_group_audience_view` and `topic_view` expose **`resource_name` only** as a
resource field. The dimension moved onto the attributed criterion resource, so
the brief's field names are all rejected and the working field is a different
one:

    brief field                                  -> v23 replacement used here
    age_range_view.age_range                     -> ad_group_criterion.age_range.type
    gender_view.gender                           -> ad_group_criterion.gender.type
    location_view.campaign_criterion             -> campaign_criterion.criterion_id
    campaign_audience_view.audience              -> campaign_criterion.criterion_id
    ad_group_audience_view.audience              -> ad_group_criterion.criterion_id
    topic_view.topic_constant                    -> ad_group_criterion.topic.path
    audience.type                                -> dropped (no such field; scope
                                                    + status + id are kept)

Only `audience.type` was dropped outright: `audience` has `id`, `name`,
`status`, `scope`, `description`, `dimensions` and no type column, and the
audience kind is already carried by `scope` (e.g. ASSET_GROUP).

COLUMN NAMING
-------------
The shipped convention applies: the view prefix and `metrics.`/`segments.`
prefixes are stripped, remaining dotted paths are flattened with `_`. Where a
stream selects more than one resource, the view's own key is kept fully
qualified (`age_range_view_resource_name`, not `resource_name`) because
`framework._resolve` prefers the shallowest key ending in `_resource_name` and
would otherwise pick up `campaign_resource_name` / `ad_group_resource_name`.
That ambiguity is exactly why the campaign_audience_view and
ad_group_audience_view tables are keyed on the fully qualified name.

`topic_path` is GAQL's repeated `path` field, so it is stored as STRING holding
the JSON array the API returns.

EMPTY IS FINE, NOT AN ERROR
---------------------------
`topic_view` returns 0 rows for this account (no topic targeting) and
`audience` returns a single asset-group persona. The framework keeps the table
and logs the empty result — a legitimately empty slice, not a failure.

PII: nothing here is user-level. Audiences, interests and geo buckets are
aggregate dimensions; no search terms, emails or click ids pass through.
"""
from __future__ import annotations

import os

from streams.framework import Stream

DATASET = os.environ.get("ADS_DATASET", "google_ads")

DAYS = 30

# Metric block reused by every ranged stream. All are legal on all five metric
# views here (verified live: geographic_view, location_view and distance_view
# accept cost_micros + conversions even though the brief listed fewer).
METRICS = ("metrics.impressions,\n       metrics.clicks,\n"
           "       metrics.cost_micros,\n       metrics.conversions")

METRIC_SCHEMA = [
    ("impressions", "INT64", "NULLABLE"),
    ("clicks", "INT64", "NULLABLE"),
    ("cost_micros", "INT64", "NULLABLE"),
    ("conversions", "FLOAT64", "NULLABLE"),
]


def _table(name: str) -> str:
    # `run_streams` prefixes the project itself, so `table` is dataset.table.
    return f"{DATASET}.{name}"


AGE_RANGE_VIEW = Stream(
    name="age_range_view",
    table=_table("age_range_view"),
    mode="ranged",
    # No age_range_view.age_range in v23: the view has resource_name only.
    query=f"""SELECT age_range_view.resource_name,
       ad_group_criterion.age_range.type,
       {METRICS},
       segments.date
FROM age_range_view
WHERE segments.date DURING LAST_{{days}}_DAYS""",
    schema=[
        ("age_range_view_resource_name", "STRING", "REQUIRED"),
        ("age_range_type", "STRING", "NULLABLE"),
        *METRIC_SCHEMA,
        ("date", "DATE", "REQUIRED"),
    ],
    merge_keys=("age_range_view_resource_name", "date"),
    days=DAYS,
)

GENDER_VIEW = Stream(
    name="gender_view",
    table=_table("gender_view"),
    mode="ranged",
    # No gender_view.gender in v23: the view has resource_name only.
    query=f"""SELECT gender_view.resource_name,
       ad_group_criterion.gender.type,
       {METRICS},
       segments.date
FROM gender_view
WHERE segments.date DURING LAST_{{days}}_DAYS""",
    schema=[
        ("gender_view_resource_name", "STRING", "REQUIRED"),
        ("gender_type", "STRING", "NULLABLE"),
        *METRIC_SCHEMA,
        ("date", "DATE", "REQUIRED"),
    ],
    merge_keys=("gender_view_resource_name", "date"),
    days=DAYS,
)

GEOGRAPHIC_VIEW = Stream(
    name="geographic_view",
    table=_table("geographic_view"),
    mode="ranged",
    query=f"""SELECT geographic_view.resource_name,
       geographic_view.country_criterion_id,
       geographic_view.location_type,
       {METRICS},
       segments.date
FROM geographic_view
WHERE segments.date DURING LAST_{{days}}_DAYS""",
    schema=[
        ("resource_name", "STRING", "REQUIRED"),
        ("country_criterion_id", "INT64", "NULLABLE"),
        ("location_type", "STRING", "NULLABLE"),
        *METRIC_SCHEMA,
        ("date", "DATE", "REQUIRED"),
    ],
    merge_keys=("resource_name", "date"),
    days=DAYS,
)

LOCATION_VIEW = Stream(
    name="location_view",
    table=_table("location_view"),
    mode="ranged",
    # No location_view.campaign_criterion in v23. criterion_id on the attributed
    # campaign_criterion is the geo target id ("geoTargetConstants/<id>").
    query=f"""SELECT location_view.resource_name,
       campaign.id,
       campaign_criterion.criterion_id,
       {METRICS},
       segments.date
FROM location_view
WHERE segments.date DURING LAST_{{days}}_DAYS""",
    schema=[
        ("location_view_resource_name", "STRING", "REQUIRED"),
        ("campaign_id", "STRING", "NULLABLE"),
        ("criterion_id", "INT64", "NULLABLE"),
        *METRIC_SCHEMA,
        ("date", "DATE", "REQUIRED"),
    ],
    merge_keys=("location_view_resource_name", "date"),
    days=DAYS,
)

DISTANCE_VIEW = Stream(
    name="distance_view",
    table=_table("distance_view"),
    mode="ranged",
    query=f"""SELECT distance_view.resource_name,
       distance_view.distance_bucket,
       {METRICS},
       segments.date
FROM distance_view
WHERE segments.date DURING LAST_{{days}}_DAYS""",
    schema=[
        ("resource_name", "STRING", "REQUIRED"),
        ("distance_bucket", "STRING", "NULLABLE"),
        *METRIC_SCHEMA,
        ("date", "DATE", "REQUIRED"),
    ],
    merge_keys=("resource_name", "date"),
    days=DAYS,
)

AUDIENCE = Stream(
    name="audience",
    table=_table("audience"),
    mode="snapshot",
    # No audience.type in v23; `scope` carries the audience kind.
    query="""SELECT audience.resource_name,
       audience.id,
       audience.name,
       audience.status,
       audience.scope,
       audience.description
FROM audience""",
    schema=[
        ("resource_name", "STRING", "REQUIRED"),
        ("audience_id", "STRING", "NULLABLE"),
        ("audience_name", "STRING", "NULLABLE"),
        ("audience_status", "STRING", "NULLABLE"),
        ("audience_scope", "STRING", "NULLABLE"),
        ("audience_description", "STRING", "NULLABLE"),
    ],
    merge_keys=("resource_name",),
    days=DAYS,
)

CAMPAIGN_AUDIENCE_VIEW = Stream(
    name="campaign_audience_view",
    table=_table("campaign_audience_view"),
    mode="ranged",
    # No campaign_audience_view.audience in v23; the audience criterion id comes
    # from the attributed campaign_criterion and also appears in resource_name.
    query=f"""SELECT campaign_audience_view.resource_name,
       campaign.id,
       campaign_criterion.criterion_id,
       {METRICS},
       segments.date
FROM campaign_audience_view
WHERE segments.date DURING LAST_{{days}}_DAYS""",
    schema=[
        ("campaign_audience_view_resource_name", "STRING", "REQUIRED"),
        ("campaign_id", "STRING", "NULLABLE"),
        ("criterion_id", "INT64", "NULLABLE"),
        *METRIC_SCHEMA,
        ("date", "DATE", "REQUIRED"),
    ],
    merge_keys=("campaign_audience_view_resource_name", "date"),
    days=DAYS,
)

AD_GROUP_AUDIENCE_VIEW = Stream(
    name="ad_group_audience_view",
    table=_table("ad_group_audience_view"),
    mode="ranged",
    # No ad_group_audience_view.audience in v23; criterion_id as above.
    query=f"""SELECT ad_group_audience_view.resource_name,
       ad_group.id,
       ad_group_criterion.criterion_id,
       {METRICS},
       segments.date
FROM ad_group_audience_view
WHERE segments.date DURING LAST_{{days}}_DAYS""",
    schema=[
        ("ad_group_audience_view_resource_name", "STRING", "REQUIRED"),
        ("ad_group_id", "STRING", "NULLABLE"),
        ("criterion_id", "INT64", "NULLABLE"),
        *METRIC_SCHEMA,
        ("date", "DATE", "REQUIRED"),
    ],
    merge_keys=("ad_group_audience_view_resource_name", "date"),
    days=DAYS,
)

USER_INTEREST = Stream(
    name="user_interest",
    table=_table("user_interest"),
    mode="snapshot",
    query="""SELECT user_interest.resource_name,
       user_interest.user_interest_id,
       user_interest.name,
       user_interest.user_interest_parent
FROM user_interest""",
    schema=[
        ("resource_name", "STRING", "REQUIRED"),
        ("user_interest_id", "INT64", "NULLABLE"),
        ("name", "STRING", "NULLABLE"),
        ("user_interest_parent", "STRING", "NULLABLE"),
    ],
    merge_keys=("resource_name",),
    days=DAYS,
)

TOPIC_VIEW = Stream(
    name="topic_view",
    table=_table("topic_view"),
    mode="ranged",
    # No topic_view.topic_constant in v23; topic path lives on the attributed
    # ad_group_criterion. `path` is repeated -> stored as a JSON array string.
    query=f"""SELECT topic_view.resource_name,
       ad_group_criterion.topic.path,
       {METRICS},
       segments.date
FROM topic_view
WHERE segments.date DURING LAST_{{days}}_DAYS""",
    schema=[
        ("resource_name", "STRING", "REQUIRED"),
        ("topic_path", "STRING", "NULLABLE"),
        *METRIC_SCHEMA,
        ("date", "DATE", "REQUIRED"),
    ],
    merge_keys=("resource_name", "date"),
    days=DAYS,
)

# The order run_streams() consumes them in. main.py splices this list in with
# the other stream modules; keep it a plain list of Stream.
STREAMS = [
    AGE_RANGE_VIEW,
    GENDER_VIEW,
    GEOGRAPHIC_VIEW,
    LOCATION_VIEW,
    DISTANCE_VIEW,
    AUDIENCE,
    CAMPAIGN_AUDIENCE_VIEW,
    AD_GROUP_AUDIENCE_VIEW,
    USER_INTEREST,
    TOPIC_VIEW,
]

__all__ = ["STREAMS"]
