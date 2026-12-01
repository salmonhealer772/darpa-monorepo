"""features.py — build the MMM training arrays X (spend/channel/day) and y (margin/day).

X: pandas DataFrame, index = date (YYYY-MM-DD), columns = 8 campaign IDs + "meta".
y: pandas Series,  index = date, values = contribution_margin summed per day.

Reads darpa.daily_google_ads (spend/campaign/day), darpa.daily_meta (spend/day),
darpa.daily_contribution_margin (contribution_margin/day). Joins X and y on date and keeps
only dates present in both (no gaps, no NaNs).
"""
from __future__ import annotations

import os

import pandas as pd
from google.cloud import bigquery

PROJECT = os.environ.get("BQ_PROJECT", "darpa-pipeline")
DATASET = os.environ.get("BQ_DATASET", "darpa")

# 8 writable Google Ads campaigns + "meta" (read-only channel). Must match
# module.CAMPAIGN_IDS + module.READ_ONLY_CHANNELS — they are the model channels.
CHANNELS: tuple[str, ...] = (
    "12143548",     # Activities and Tours
    "806052465",    # Wine Tours
    "1001110748",   # clientco Tour Center
    "9222446295",   # clientco Winery Tour
    "21434214431",  # Website traffic-Search-clientco
    "21366937104",  # clientco_Website traffic-Performance (PMax)
    "19760378769",  # clientco.com
    "51897508",     # Outdoor Ed
    "meta",         # read-only
)


def build_features(client: bigquery.Client | None = None) -> tuple[pd.DataFrame, pd.Series]:
    """Return (X, y) aligned on date. X has columns == CHANNELS, y is contribution_margin."""
    client = client or bigquery.Client(project=PROJECT)

    # X — Google Ads spend per campaign per day, pivoted wide.
    ids = ", ".join(repr(c) for c in CHANNELS[:-1])
    ads = client.query(
        f"SELECT date, campaign_id, SUM(spend) AS spend "
        f"FROM `{PROJECT}.{DATASET}.daily_google_ads` "
        f"WHERE campaign_id IN ({ids}) GROUP BY date, campaign_id"
    ).to_dataframe()
    X = ads.pivot_table(index="date", columns="campaign_id", values="spend", aggfunc="sum")

    # meta — account-level spend per day.
    meta = client.query(
        f"SELECT date, SUM(spend) AS meta FROM `{PROJECT}.{DATASET}.daily_meta` GROUP BY date"
    ).to_dataframe().set_index("date")

    # y — contribution margin per day.
    y = client.query(
        f"SELECT date, SUM(contribution_margin) AS contribution_margin "
        f"FROM `{PROJECT}.{DATASET}.daily_contribution_margin` "
        f"WHERE booking_created_at_source != 'derived_min_ingested_at' "
        f"GROUP BY date"
    ).to_dataframe().set_index("date")["contribution_margin"]

    # Fill any missing channel/day with 0 spend, keep the channel order, align on date.
    X = X.reindex(columns=list(CHANNELS)).fillna(0.0).sort_index()
    X["meta"] = meta["meta"].reindex(X.index).fillna(0.0)
    common = X.index.intersection(y.index)
    return X.loc[common], y.loc[common]
