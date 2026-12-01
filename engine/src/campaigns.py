"""The live Google Ads campaign scope — the single source of truth for the write path.

Read from the LIVE account (customer ``REDACTED``) on **2026-11-25** with::

    SELECT campaign.id, campaign.name, campaign.status, campaign.advertising_channel_type,
           campaign.bidding_strategy_type, campaign.bidding_strategy, campaign.campaign_budget,
           campaign_budget.id, campaign_budget.amount_micros,
           campaign_budget.reference_count, campaign_budget.explicitly_shared,
           campaign_budget.delivery_method
    FROM campaign WHERE campaign.status = 'ENABLED'

Result: **9 ENABLED campaigns**, 5 distinct bidding-strategy types (7 distinct
type+portfolio-strategy configurations), and **one shared budget** —
``13478857808`` ($25.00/day, ``explicitly_shared=true``, ``reference_count=2``) —
shared by ``12143548`` (ENABLED) and ``14541808`` (PAUSED).

The old doc said "8 in-scope campaigns"; that was the count of campaigns that had
spend *rows* in ``daily_google_ads`` over the last 30 days (the Video campaign has
$0 spend so it produces no rows). The account has 9 ENABLED campaigns, and the
Video campaign still needs a budget decision, so the scope is 9.

**Shared budget rule:** a campaign whose ``budget_id`` appears in
``SHARED_BUDGETS`` cannot be budget-set per campaign — a CampaignBudget update
changes the spend ceiling for every campaign attached to it. ``plan_budget_write``
refuses that write unless the caller explicitly opts into the shared-budget level,
and then the plan says which campaigns are affected.
"""
from __future__ import annotations

from dataclasses import dataclass

CUSTOMER_ID = "REDACTED"
SCOPE_READ_AT = "2026-11-25"
DAILY_BUDGET_COMPANY_MICROS = 100_000_000  # §9: $100/day company ceiling (USD micros)


@dataclass(frozen=True)
class Campaign:
    """One ENABLED Google Ads campaign."""

    campaign_id: str
    name: str
    channel: str
    bidding_strategy_type: str
    budget_id: str
    bidding_strategy_resource: str | None = None

    @property
    def budget_is_shared(self) -> bool:
        return self.budget_id in SHARED_BUDGETS


@dataclass(frozen=True)
class SharedBudget:
    """A campaign budget with ``reference_count > 1``."""

    budget_id: str
    name: str
    amount_micros: int
    reference_count: int
    campaign_ids: tuple[str, ...]
    explicitly_shared: bool = True


# --------------------------------------------------------------------------- #
# The 9 ENABLED campaigns (order = 30-day spend, descending).
# --------------------------------------------------------------------------- #
CAMPAIGNS: tuple[Campaign, ...] = (
    Campaign("12143548", "Activities and Tours", "SEARCH",
             "MAXIMIZE_CONVERSION_VALUE", "13478857808",
             "customers/REDACTED/biddingStrategies/11012437878"),
    Campaign("806052465", "Wine Tours", "SEARCH",
             "MAXIMIZE_CONVERSIONS", "1082394164"),
    Campaign("1001110748", "clientco Tour Center", "SMART",
             "TARGET_SPEND", "1285475212",
             "customers/REDACTED/biddingStrategies/6818536111"),
    Campaign("9222446295", "clientco Winery Tour", "SMART",
             "TARGET_SPEND", "6793467506",
             "customers/REDACTED/biddingStrategies/6827090954"),
    Campaign("21434214431", "Website traffic-Search-clientco", "SEARCH",
             "MAXIMIZE_CONVERSIONS", "13708438309"),
    Campaign("21366937104", "clientco_Website traffic-Performance", "PERFORMANCE_MAX",
             "MAXIMIZE_CONVERSION_VALUE", "13650343407"),
    Campaign("19760378769", "clientco.com", "SEARCH",
             "MAXIMIZE_CONVERSIONS", "12399110369"),
    Campaign("51897508", "Outdoor Ed", "SEARCH",
             "MANUAL_CPC", "242668"),
    Campaign("19261221039", "clientco Adventur...", "VIDEO",
             "MANUAL_CPV", "12128939465"),
)

CAMPAIGN_IDS: tuple[str, ...] = tuple(c.campaign_id for c in CAMPAIGNS)
CAMPAIGN_COUNT: int = len(CAMPAIGNS)
CAMPAIGNS_BY_ID: dict[str, Campaign] = {c.campaign_id: c for c in CAMPAIGNS}

SHARED_BUDGETS: dict[str, SharedBudget] = {
    "13478857808": SharedBudget(
        budget_id="13478857808",
        name="Portfolio Maximize Conversions Value_1462048-300-1712511339541",
        amount_micros=25_000_000,  # $25.00/day
        reference_count=2,
        campaign_ids=("12143548", "14541808"),  # 14541808 = clientco, PAUSED
    ),
}


class SharedBudgetWriteError(RuntimeError):
    """A per-campaign budget write was attempted on a shared budget."""


@dataclass(frozen=True)
class BudgetTarget:
    """Where a budget write physically lands."""

    budget_id: str
    shared: bool
    affects_campaign_ids: tuple[str, ...]


@dataclass(frozen=True)
class BudgetWrite:
    """A validated budget mutation at the CampaignBudget level."""

    budget_id: str
    shared: bool
    affects_campaign_ids: tuple[str, ...]
    daily_amount_micros: int


def get_campaign(campaign_id: str) -> Campaign:
    """Return the campaign, or raise ``KeyError`` if it is out of scope."""
    try:
        return CAMPAIGNS_BY_ID[campaign_id]
    except KeyError as exc:
        raise KeyError(f"campaign {campaign_id} is not in the ENABLED scope "
                       f"({CAMPAIGN_COUNT} campaigns)") from exc


def budget_write_target(campaign_id: str) -> BudgetTarget:
    """Return the CampaignBudget a budget write for this campaign must target."""
    campaign = get_campaign(campaign_id)
    shared = SHARED_BUDGETS.get(campaign.budget_id)
    if shared is not None:
        return BudgetTarget(shared.budget_id, True, shared.campaign_ids)
    return BudgetTarget(campaign.budget_id, False, (campaign.campaign_id,))


def plan_budget_write(
    campaign_id: str,
    daily_amount_micros: int,
    *,
    allow_shared_budget: bool = False,
) -> BudgetWrite:
    """Validate a daily-budget change and return the write the apply step must make.

    Args:
        campaign_id: One of :data:`CAMPAIGN_IDS`.
        daily_amount_micros: New daily budget in micros of the account currency.
        allow_shared_budget: Must be True to change a shared budget, because the
            change applies to every campaign attached to it.

    Returns:
        The ``BudgetWrite`` to send to ``CampaignBudgetService``.

    Raises:
        SharedBudgetWriteError: the campaign's budget is shared and the caller did
            not opt into the account-wide effect.
        ValueError: the amount is not positive or exceeds the company ceiling.
    """
    if daily_amount_micros <= 0:
        raise ValueError("daily_amount_micros must be positive")
    if daily_amount_micros > DAILY_BUDGET_COMPANY_MICROS:
        raise ValueError("daily_amount_micros exceeds the company daily ceiling (§9)")

    target = budget_write_target(campaign_id)
    if target.shared and not allow_shared_budget:
        sb = SHARED_BUDGETS[target.budget_id]
        raise SharedBudgetWriteError(
            f"campaign {campaign_id} shares budget {target.budget_id} "
            f"(${sb.amount_micros / 1e6:.2f}/day, ref_count={sb.reference_count}) "
            f"with {', '.join(target.affects_campaign_ids)}; set it at the "
            f"shared-budget level (allow_shared_budget=True), never per campaign"
        )
    return BudgetWrite(target.budget_id, target.shared, target.affects_campaign_ids,
                       daily_amount_micros)
