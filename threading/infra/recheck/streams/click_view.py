"""Google Ads `click_view` -> `google_ads.click_view`.

The Google Click ID (`gclid`) is the thread key: it is what a booking's landing
URL carries, so this table is the join between ad spend and revenue.

`click_view` only answers single-day queries (a range returns
EXPECTED_FILTER_ON_A_SINGLE_DAY), so mode="single_day" walks the last `days`
days itself. `ad_group_ad` is legitimately NULL for Performance Max clicks:
the column is kept, never dropped.
"""
try:  # imported as `streams.click_view`
    from .framework import Stream
except ImportError:  # imported as a top-level module
    from framework import Stream

CLICK_VIEW_QUERY = (
    "SELECT click_view.gclid, click_view.ad_group_ad, click_view.keyword, "
    "click_view.page_number, segments.date, segments.click_type "
    "FROM click_view WHERE segments.date = '{day}'"
)

STREAMS = [
    Stream(
        name="click_view",
        table="google_ads.click_view",
        mode="single_day",
        query=CLICK_VIEW_QUERY,
        schema=[
            ("gclid", "STRING", "REQUIRED"),
            ("ad_group_ad", "STRING", "NULLABLE"),
            ("keyword", "STRING", "NULLABLE"),
            ("page_number", "INT64", "NULLABLE"),
            ("date", "DATE", "REQUIRED"),
            ("click_type", "STRING", "NULLABLE"),
        ],
        merge_keys=["gclid", "date"],
        days=30,
    ),
]
