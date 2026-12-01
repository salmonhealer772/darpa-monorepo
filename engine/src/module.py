"""DARPA domain module — all high-level functions live here.

Pure functions, no I/O. Import this module wherever the business math is
needed (contribution_margin, revenue, variable cost, and future high-level helpers).

The contribution_margin model is **per-departure variable cost**, not a flat percentage:
running a tour costs a fixed per-tour block (guides, van, permits) plus a
per-guest component (winery fee, food, NPS royalty, ferry seat). A flat
``contribution_margin_pct`` is only correct at whatever headcount it was averaged over, so it
over/under-counts every other booking. A departure bigger than one ran tour
(``MAX_TOUR_SIZE`` = 8 guests, the cost sheet's cap) pays a block per boat. See
SDD §2.

The price and cost tables live in BigQuery ``darpa.dim_activity_contribution_margin``; they
are shown here as empty dicts so the functions below are importable and
unit-testable with no network. ``load_dim_rows`` fills them at runtime.

Function tags (for Ctrl+F in the engine doc): CONTRIBUTION_MARGIN, REVENUE, VARIABLE_COST,
MMM, OPTIMIZE.
"""

from typing import Dict, Iterable
import math

# ---------------------------------------------------------------------------
# Per-tour lookups — populated from darpa.dim_activity_contribution_margin at runtime.
#   price_*[tour]        = per-guest list price in dollars, keyed by activity_id.
#   price_model[tour]    = "per_person" | "flat" | "per_piece" | "unpriced".
#   fixed_cost[tour]     = variable cost per RAN TOUR, dollars (guides, van,
#                          permits, winery block, NPS base).
#   per_guest_cost[tour] = variable cost per GUEST, dollars (winery fee/guest,
#                          food, NPS royalty, ferry seat).
#   is_tour[tour]        = False for non-tour SKUs (gratuity, gear, fee, rental).
#   has_cost_source[tour]= False when the office cost sheet has no per-unit
#                          breakdown for this tour (cost is NULL, NOT guessed).
# ---------------------------------------------------------------------------
price_adult: Dict[str, float] = {}
price_child: Dict[str, float] = {}
price_senior: Dict[str, float] = {}
price_student: Dict[str, float] = {}
price_model: Dict[str, str] = {}
fixed_cost: Dict[str, float] = {}
per_guest_cost: Dict[str, float] = {}
is_tour: Dict[str, bool] = {}
has_cost_source: Dict[str, bool] = {}

# The four paying passenger buckets. Infants are $0, so there is no term.
GUEST_BUCKETS = ("adults", "children", "seniors", "students")

# Guests one ran tour can carry. The pricing calculator's per-unit cost assumes
# at most 8 (tracking matrix: "Average ran-tour size is capped at 8 — the
# cost-sheet max"), so a departure with more guests pays another block.
MAX_TOUR_SIZE = 8


class MissingCostSource(LookupError):
    """Raised when a tour has no per-unit cost structure.

    The correct behaviour is to fail loudly: silently treating revenue as
    contribution_margin (or applying an averaged percentage) is exactly the bug this model
    replaced. ``contributes_to_target`` lets callers skip these rows instead.
    """


def load_dim_rows(rows: Iterable[dict]) -> int:
    """Hydrate the lookup tables from ``darpa.dim_activity_contribution_margin`` rows.

    Args:
        rows: dicts with activity_id, price_model, price_adult, price_child,
            price_senior, price_student, fixed_cost, per_guest_cost, is_tour.

    Returns:
        Number of rows loaded.
    """
    n = 0
    for r in rows:
        tour = str(r["activity_id"])
        price_model[tour] = r.get("price_model") or "per_person"
        price_adult[tour] = r["price_adult"]
        price_child[tour] = r.get("price_child") or r["price_adult"]
        price_senior[tour] = r.get("price_senior") or r["price_adult"]
        price_student[tour] = r.get("price_student") or r["price_adult"]
        fixed_cost[tour] = r.get("fixed_cost")
        per_guest_cost[tour] = r.get("per_guest_cost")
        is_tour[tour] = bool(r.get("is_tour", True))
        has_cost_source[tour] = (
            r.get("fixed_cost") is not None and r.get("per_guest_cost") is not None
        )
        n += 1
    return n


# CONTRIBUTION_MARGIN
def contribution_margin(booking: dict, tour: str) -> float:
    """Return the contribution margin of one booking, in dollars.

    ``contribution_margin = revenue - (fixed_cost + per_guest_cost * guests)``

    Args:
        booking: One booking row from the clientco manifest. A dict whose keys are
            the passenger buckets — "adults", "children", "seniors", "students"
            — each an integer count.
        tour: The tour's activity_id, used to look up the price and cost tables.

    Returns:
        Contribution contribution_margin in dollars (float). Negative when a departure's
        fixed cost exceeds the revenue it took.

    Raises:
        MissingCostSource: if the tour has no per-unit cost structure.
    """
    return revenue(booking, tour) - variable_cost(booking, tour)


# VARIABLE_COST
def variable_cost(booking: dict, tour: str) -> float:
    """Return the variable cost of running one booking's departure, in dollars.

    ``fixed_cost * ran_tours + per_guest_cost * guests`` — the fixed block does
    NOT change with headcount, the per-guest part does, and a departure larger
    than one ran tour pays another block.

    Args:
        booking: One booking row (see ``contribution_margin``).
        tour: The tour's activity_id.

    Returns:
        Variable cost in dollars (float).

    Raises:
        MissingCostSource: if the tour has no per-unit cost structure.
    """
    if not has_cost_source.get(tour, False):
        raise MissingCostSource(
            f"no per-unit cost source for activity_id {tour!r} — "
            "cannot compute variable cost (do not substitute an average %)"
        )
    people = guests(booking)
    return (float(fixed_cost[tour]) * ran_tours(people)
            + float(per_guest_cost[tour]) * people)


def ran_tours(people: int) -> int:
    """How many ran tours a departure of ``people`` guests needs.

    Ceiling, not rounding: 8 guests fit one boat, 9 need two. A departure with
    no guests still costs one block if it ran, but a booking always has guests,
    so the floor is 1.
    """
    return max(1, math.ceil(int(people) / MAX_TOUR_SIZE))


# REVENUE
def revenue(booking: dict, tour: str) -> float:
    """Return the list-price revenue of one booking, in dollars.

    The standard case sums the passenger buckets at their per-bucket prices.
    The other price models are handled so a private flat-rate tour is never
    multiplied by headcount:

      * ``per_person`` — ``sum(price_bucket * count)`` (the default)
      * ``flat``       — the whole-group rate, once (private tours)
      * ``per_piece``  — price per rental piece, once per guest (gear SKUs)
      * ``unpriced``   — quote-based / gratuity / fee: raises ValueError

    Args:
        booking: One booking row. Its "adults", "children", "seniors",
            "students" keys are integer passenger counts.
        tour: The tour's activity_id, used to index the per-guest price tables.

    Returns:
        Revenue in dollars (float).
    """
    model = price_model.get(tour, "per_person")

    if model == "flat":
        return float(price_adult[tour])
    if model == "per_piece":
        return float(price_adult[tour]) * guests(booking)
    if model == "unpriced":
        raise ValueError(
            f"activity_id {tour!r} has no list price (quote-based / fee) — "
            "revenue cannot be reconstructed from the price API"
        )

    return (price_adult[tour]   * booking["adults"]
          + price_child[tour]   * booking["children"]
          + price_senior[tour]  * booking["seniors"]
          + price_student[tour] * booking["students"])


def guests(booking: dict) -> int:
    """Total paying guests on a booking (infants excluded — they are $0)."""
    return sum(int(booking.get(b) or 0) for b in GUEST_BUCKETS)


def contributes_to_target(tour: str) -> bool:
    """True when this activity_id may contribute to ``daily_contribution_margin``.

    Two ways to be excluded, and both matter:

      * ``is_tour`` is False — gratuity, shipping/lost-item fee, gear and
        rentals are not tour contribution_margin; letting them in inflates the MMM target.
      * no cost source — a tour whose per-unit cost is unknown contributes
        nothing rather than a guessed number (see DECISIONS-contribution_margin-model.md).
    """
    return bool(is_tour.get(tour, False)) and bool(has_cost_source.get(tour, False))


def close_contribution_margin(value_cents) -> float:
    """Contribution contribution_margin dollars from a Close won-deal ``value`` (in cents).

    Close stores the deal value in cents. Group / team-building programs are
    sold by quote and never pass through clientco, so they are additional contribution_margin on
    top of the clientco ledger — except deals tagged "Booked in clientco", which are
    already counted there and must be excluded to avoid double counting.
    """
    return float(value_cents or 0) / 100.0


# ---------------------------------------------------------------------------
# §6 ENGINE — the MMM and its budget optimizer.
#
# The optimizer only exists to answer one question: *given next week's budget,
# which Google Ads campaign should each dollar go to so that contribution
# contribution_margin is maximised?* Three constraints make that answer real instead of a
# prior-and-clamp artefact (the audit's finding):
#
#   1. Only channels we can actually WRITE are optimised. Meta is read into the
#      model — it explains variance, so leaving it out would let the model
#      credit Google Ads for Facebook's work — but v1 cannot write Meta, so it
#      is excluded from `budgets_to_optimize` (it stays a channel, a fixed $0
#      decision).
#   2. Every optimised channel is BOUNDED. With no bounds PyMC-Marketing puts
#      `[0, total_budget]` on each channel, so SLSQP happily drives one
#      campaign to the whole budget on the priors alone. The bound here is the
#      §9 per-campaign DAILY ceiling, re-baselined against measured spend.
#   3. The model has SEASONALITY. A kayak company's contribution_margin is a yearly sine;
#      without a seasonal term the MMM attributes the summer peak to whatever
#      ad spend happened to rise with it. `yearly_seasonality=N` adds N Fourier
#      modes to the model (a control, not a guess).
#
# `l_max` (adstock carry-over) is measured, not copied from an example — see
# LMAX_DAYS.
# ---------------------------------------------------------------------------

#: The Google Ads campaigns that are model channels: every ENABLED campaign
#: with spend rows in ``darpa.daily_google_ads`` (30 days to 2026-11-24). The
#: 9th ENABLED campaign (``19261221039``, VIDEO, $0 spend) has no spend rows,
#: so it has no variance, no identifiable effect, and cannot be a model
#: channel — it is out of the optimiser's scope by construction, not by
#: omission. (See DECISIONS-optimizer.md at /srv/nov23/darpa/dispatch-1/outputs.)
CAMPAIGN_IDS: tuple = (
    "12143548",     # Activities and Tours
    "806052465",    # Wine Tours
    "1001110748",   # clientco Tour Center
    "9222446295",   # clientco Winery Tour
    "21434214431",  # Website traffic-Search-clientco
    "21366937104",  # clientco_Website traffic-Performance
    "19760378769",  # clientco.com
    "51897508",     # Outdoor Ed
)

#: Channels the engine READS but cannot WRITE in v1. Never optimise these.
READ_ONLY_CHANNELS: tuple = ("meta",)

#: Fourier modes for the yearly seasonal control on the MMM. Two modes (a
#: fundamental + one harmonic) fit the clientco summer peak / winter trough
#: without letting the prior ring.
SEASONALITY_FOURIER_MODES = 2

#: Adstock carry-over length, in DAYS — measured, not assumed.
#:
#: Measured 2026-11-25 from the GA4 raw export (property REDACTED, the only
#: window that carries click-level data: 2026-11-17 .. 2026-11-25), for every
#: user with a gclid-tagged session, the gap to their first
#: ``begin_checkout``/``purchase`` event::
#:
#:     SELECT user_pseudo_id, MIN(event_timestamp) FROM events_*
#:     WHERE collected_traffic_source.gclid IS NOT NULL GROUP BY 1   -- click
#:     ... joined to the same user's first begin_checkout / purchase timestamp
#:
#: 300 users had a gclid session; 22 produced a click→conversion pair. Lag:
#: median 0.01 d (same session), p90 5.09 d, max 5.09 d. The window is
#: right-censored at 8 days (the export only starts 2026-11-17) and clientco
#: bookings carry no gclid yet (the attribution bridge in SDD §14 is not
#: built), so this is the measurable LOWER BOUND on booking lag.
#:
#: l_max = ceil(2 × p90) = 11, rounded up to two weeks = 14 days, so the
#: adstock kernel has room for the unmeasurable off-site tail. The old value
#: (8) came from a PyMC-Marketing example, not from this business. Recompute
#: from the same query as the raw export matures (14-month retention) or when
#: the gclid-on-booking bridge lands.
LMAX_DAYS = 14

#: SLSQP settings for the allocation. ``ftol`` is absolute, so it is loose
#: enough for a $-scale objective (1e-4) and ``maxiter`` is high enough that a
#: 9-dimensional bounded problem never stops on the iteration cap.
DEFAULT_MINIMIZE_KWARGS = {
    "method": "SLSQP",
    "options": {"ftol": 1e-4, "maxiter": 10_000},
}


def campaign_daily_ceiling() -> float:
    """The §9 per-campaign daily budget ceiling (USD), from the safety module.

    §9 derives it as ``1.5 × measured busiest single-campaign day`` =
    ``1.5 × $45.955797 = $68.93``. It is not repeated here: ``guardrails`` is
    the only place a ceiling number is created (§9.1), so the optimiser can
    never hold a stale copy of it.
    """
    try:  # flat layout: §6 puts src/ on sys.path
        from guardrails import DEFAULT_POLICY
    except ImportError:  # imported as a package (src.module)
        from .guardrails import DEFAULT_POLICY  # type: ignore[no-redef]

    return float(DEFAULT_POLICY.max_daily_budget_campaign)


def resolve_writable_channels(
    channel_columns,
    writable_channels=None,
) -> tuple:
    """The channels the optimiser may move money between.

    Defaults to the model's channels that are known Google Ads campaigns
    (:data:`CAMPAIGN_IDS`), so a channel the engine has never heard of is never
    silently optimised. An explicit ``writable_channels`` is honoured — that is
    how a caller (or a test) declares intent — but :data:`READ_ONLY_CHANNELS`
    are refused outright: the optimizer must not be able to fund a channel v1
    cannot write.

    Raises:
        ValueError: if a read-only channel is requested, or a channel is not a
            known campaign and the caller did not pass ``writable_channels``.
    """
    channels = [str(c) for c in channel_columns]

    if writable_channels is not None:
        writable = tuple(str(c) for c in writable_channels)
        unknown = [c for c in writable if c not in channels]
        if unknown:
            raise ValueError(
                f"writable_channels not in the model: {unknown} (model has {channels})"
            )
    else:
        unknown = [c for c in channels if c not in CAMPAIGN_IDS and c not in READ_ONLY_CHANNELS]
        if unknown:
            raise ValueError(
                f"channel(s) {unknown} are neither known campaigns nor read-only; "
                "pass writable_channels explicitly rather than letting the "
                "optimiser guess"
            )
        writable = tuple(c for c in channels if c in CAMPAIGN_IDS)

    forbidden = [c for c in writable if c in READ_ONLY_CHANNELS]
    if forbidden:
        raise ValueError(
            f"read-only channel(s) {forbidden} cannot be optimised — v1 cannot "
            "write them, so funding them would be a plan the apply step can "
            "never execute"
        )
    if not writable:
        raise ValueError("no writable channels to optimise")
    return writable


def writable_channel_mask(channel_columns, writable_channels=None):
    """Boolean ``xarray.DataArray`` over ``channel``: True = optimise.

    This is the mask PyMC-Marketing's ``budgets_to_optimize`` expects. Cells
    that are False are held at **$0** by the optimiser, which is exactly right
    for Meta: it is not a channel the apply step can write, so it must not be
    a channel the plan allocates.
    """
    import xarray as xr

    channels = [str(c) for c in channel_columns]
    writable = set(resolve_writable_channels(channels, writable_channels))
    return xr.DataArray(
        [c in writable for c in channels],
        dims=["channel"],
        coords={"channel": channels},
        name="budgets_to_optimize",
    )


def budget_bounds(
    channel_columns,
    writable_channels=None,
    campaign_daily_ceiling_usd=None,
):
    """Per-channel ``(low, high)`` bounds, in DAILY dollars.

    ``(0, §9 campaign ceiling)`` for every writable campaign and ``(0, 0)`` for
    a read-only channel. PyMC-Marketing reads ``budget_bounds`` as per-period
    levels (the same units as ``total_budget``), so a daily ceiling is the
    right unit here — the optimiser multiplies by the window length itself.

    Every channel in the model must appear in the dict: the library indexes it
    by channel coordinate and raises ``KeyError`` on a missing one.
    """
    channels = [str(c) for c in channel_columns]
    writable = set(resolve_writable_channels(channels, writable_channels))
    ceiling = (
        float(campaign_daily_ceiling_usd)
        if campaign_daily_ceiling_usd is not None
        else campaign_daily_ceiling()
    )
    if not ceiling > 0:
        raise ValueError(f"campaign daily ceiling must be positive, got {ceiling!r}")
    return {c: ((0.0, ceiling) if c in writable else (0.0, 0.0)) for c in channels}


def build_mmm(
    *,
    date_column: str = "date",
    target_column: str = "contribution_margin",
    channel_columns=None,
    l_max: int = LMAX_DAYS,
    yearly_seasonality: int = SEASONALITY_FOURIER_MODES,
    adstock=None,
    saturation=None,
    **kwargs,
):
    """Construct the MMM with this business's adstock, seasonality and scope.

    Centralised so the training job (``learn.py``) and the tests cannot drift:
    a model built here always has (a) the 8 writable campaigns + Meta as
    channels, (b) ``yearly_seasonality`` Fourier modes — without it the model
    credits the summer peak to ads — and (c) adstock truncated at the measured
    :data:`LMAX_DAYS`.

    Args:
        date_column: Date column name in the training frame.
        target_column: Target column name — ``"contribution_margin"`` (contribution margin).
        channel_columns: Override the channel list; defaults to
            ``[*CAMPAIGN_IDS, *READ_ONLY_CHANNELS]``.
        l_max: Adstock carry-over length in days (default: measured).
        yearly_seasonality: Fourier modes for the yearly control (0/None
            disables it — do not, unless you are reproducing the audit bug).
        adstock: Override the adstock transform.
        saturation: Override the saturation transform.

    Returns:
        An unfitted ``pymc_marketing.mmm.mmm.MMM``.
    """
    from pymc_marketing.mmm import GeometricAdstock, LogisticSaturation
    from pymc_marketing.mmm.mmm import MMM

    channels = (
        [str(c) for c in channel_columns]
        if channel_columns is not None
        else [*CAMPAIGN_IDS, *READ_ONLY_CHANNELS]
    )
    if int(l_max) <= 0:
        raise ValueError(f"l_max must be positive, got {l_max!r}")

    return MMM(
        date_column=date_column,
        channel_columns=channels,
        target_column=target_column,
        adstock=adstock if adstock is not None else GeometricAdstock(l_max=int(l_max)),
        saturation=saturation if saturation is not None else LogisticSaturation(),
        yearly_seasonality=yearly_seasonality,
        **kwargs,
    )


# OPTIMIZE
def optimize_budget(
    model,
    total_budget: float,
    start_date,
    end_date,
    *,
    writable_channels=None,
    campaign_daily_ceiling_usd=None,
    minimize_kwargs=None,
):
    """Allocate ``total_budget`` across the writable campaigns for one window.

    This is the §6 decision step, with the three audit fixes baked in: Meta is
    excluded from ``budgets_to_optimize``, every campaign is bounded by the §9
    daily ceiling, and the optimizer is given an explicit SLSQP configuration.

    Budget units: ``total_budget`` is the **total for the window** (e.g. next
    week's budget). PyMC-Marketing ≥1.5 takes ``total_budget`` **per period**
    and distributes it uniformly over the window, so it is divided by
    ``num_periods`` before the call and the returned plan is multiplied back to
    window totals. Passing a weekly number straight through — what §6 used to
    do — over-allocates by the window length.

    Args:
        model: A fitted ``pymc_marketing.mmm.mmm.MMM`` (``.channel_columns``
            must exist).
        total_budget: Total dollars for the whole window.
        start_date: First date of the window (inclusive).
        end_date: Last date of the window (inclusive).
        writable_channels: Override the optimisable channels. Defaults to the
            model's known campaigns; read-only channels are always refused.
        campaign_daily_ceiling_usd: Override the §9 per-campaign daily ceiling.
            Defaults to :func:`campaign_daily_ceiling`.
        minimize_kwargs: Override :data:`DEFAULT_MINIMIZE_KWARGS`.

    Returns:
        ``(budgets, result)``: ``budgets`` is an ``xarray.DataArray`` over
        ``channel`` holding **window-total** dollars per channel (read-only
        channels are 0), and ``result`` is PyMC-Marketing's
        ``BudgetOptimizationResult`` (``.budgets`` there is per-period).

    Raises:
        ValueError: no writable channels, a read-only channel requested, or a
            budget the bounds cannot hold (a plan the guardrails would reject
            should fail here, not after it is written).
        pymc_marketing.mmm.budget_optimizer.MinimizeException: SLSQP did not
            converge. Fail loudly — a half-converged plan is not a plan.
    """
    if not total_budget > 0:
        raise ValueError(f"total_budget must be positive, got {total_budget!r}")

    channels = [str(c) for c in model.channel_columns]
    writable = resolve_writable_channels(channels, writable_channels)

    mask = writable_channel_mask(channels, writable)
    bounds = budget_bounds(channels, writable, campaign_daily_ceiling_usd)
    minimize = dict(DEFAULT_MINIMIZE_KWARGS if minimize_kwargs is None else minimize_kwargs)

    optimizer = model.budget_optimizer(
        start_date=start_date,
        end_date=end_date,
        budgets_to_optimize=mask,
    )
    num_periods = int(optimizer.num_periods)
    if num_periods <= 0:
        raise ValueError(f"optimisation window has no periods: {num_periods}")

    per_period_budget = float(total_budget) / num_periods
    max_allocatable = sum(high for _, high in bounds.values())
    if per_period_budget > max_allocatable + 1e-9:
        raise ValueError(
            f"{total_budget:.2f} over {num_periods} periods is "
            f"{per_period_budget:.2f}/period, above the sum of the per-channel "
            f"ceilings ({max_allocatable:.2f}/period): the bounds make the "
            "budget infeasible, so no plan can satisfy both"
        )

    result = optimizer.allocate_budget(
        total_budget=per_period_budget,
        budget_bounds=bounds,
        minimize_kwargs=minimize,
    )

    budgets = result.budgets * num_periods
    budgets.attrs.update(
        {
            "units": "USD per channel over the optimisation window",
            "total_budget": float(total_budget),
            "num_periods": num_periods,
            "per_period_budget": per_period_budget,
            "writable_channels": writable,
            "campaign_daily_ceiling": bounds[writable[0]][1],
            "minimize_kwargs": minimize,
        }
    )
    return budgets, result


# ---------------------------------------------------------------------------
# §6 CALIBRATION — the direct-attribution anchor and the blind-channel check.
#
# Both functions are consumed by ``learn.py`` only (the act job never
# calibrates). They are added here, next to ``build_mmm``, so the anchor and
# the diagnostic are unit-testable with no BigQuery and no MCMC — the MMM is
# constructed with ``build_mmm()`` and stood in for by a two-method stub in the
# tests.
# ---------------------------------------------------------------------------

#: Systematic (does NOT shrink with sample size) log-scale uncertainty of a
#: click-attributed booking's profit-per-dollar. Click-based attribution
#: over-credits by a selection bias (the whole booking is credited to the click
#: even when the guest would have booked anyway) while gclid loss under-counts;
#: ``ln(2)``–``ln(3)`` is the published over-credit band, and 0.5 is the
#: conservative floor for the *net* direction. The first fit's bias probe
#: (``learn.py``) measures that direction; this is the knob it turns.
SYSTEMATIC_SIGMA = 0.5

#: Per-booking sampling error (log scale), which shrinks as ``1/sqrt(n)``. One
#: attributed booking's profit-per-dollar is uncertain to roughly ±100% because
#: margins run from ~$50 to ~$500, so one booking → 1.0 and it decays with the
#: booking count.
SAMPLING_SIGMA = 1.0

#: Fewer than this many distinct non-zero spend values and a channel has no
#: variance to learn a response curve from — the diagnostic flags it.
MIN_DISTINCT_SPEND_VALUES = 5

#: Two-sided credible level for the "does the interval span zero" test.
CREDIBLE_LEVEL = 0.95


def add_attribution_calibration(
    mmm,
    X,
    attributed,
    *,
    date_column: str | None = None,
    systematic_sigma: float = SYSTEMATIC_SIGMA,
    sampling_sigma: float = SAMPLING_SIGMA,
):
    """Anchor the MMM to the direct attribution table (§6).

    Builds one row per channel that has attributed bookings::

        channel           campaign_id
        cost_per_target   SUM(contribution_margin) / SUM(spend)   (profit per $1)
        sigma             sqrt(systematic**2 + (sampling / sqrt(n))**2)

    and hands it to PyMC-Marketing's native calibration::

        mmm.add_cost_per_target_calibration(
            data=X, calibration_data=df, target_per_cost=True)

    ``target_per_cost=True`` because ``cost_per_target`` here is the
    outcome-per-cost direction (profit per dollar, ROAS-like), not
    cost-per-outcome. The library attaches an observed ``Normal`` likelihood to
    its implied ratio: a soft pull toward the measured number, ``sigma`` wide.

    Channels with **zero** attributed bookings are omitted — the model infers
    them from the aggregate spend→margin data alone (that is the whole point of
    grading the prior by sample size).

    The spend denominator covers the **same window as the attribution
    evidence** when ``attributed`` carries a ``date`` column (the attribution
    table spans ~2 years while the model fits ~3, so a full-history denominator
    would understate profit-per-dollar by the ratio of the two windows). Without
    a ``date`` column the whole of ``X`` is used.

    The frame handed to the library is nevertheless the **whole** of ``X``, not
    the window slice: pymc-marketing >= 1.5 refuses a spend frame whose ``date``
    coordinates are not exactly the model's (``Spend data coordinates for dim
    'date' do not match model coords``), so a slice cannot be used there. The
    two sides stay comparable because the library's implied ratio
    (``mean(contribution) / mean(spend)``) is taken over one and the same frame
    on both axes, while the target is likewise one and the same window on both
    axes — the assumption being linked is that profit-per-dollar is reasonably
    stable between the 2-year evidence window and the 3-year fit window.

    Args:
        mmm: A **built** ``pymc_marketing`` MMM (``build_model`` already
            called) — the calibration adds a likelihood term to its graph.
        X: Spend frame, one row per day, one column per channel, in MONEY
            units. The date may be the index or a column.
        attributed: DataFrame of attributed bookings joined to margin — at
            least ``campaign_id``, ``booking_number`` and
            ``contribution_margin``, plus ``date`` when the window should be
            aligned.
        date_column: Name of the date column (default: the model's).
        systematic_sigma: Override :data:`SYSTEMATIC_SIGMA`.
        sampling_sigma: Override :data:`SAMPLING_SIGMA`.

    Returns:
        The calibration ``DataFrame`` (``channel``, ``cost_per_target``,
        ``sigma``) actually passed to the library — empty when no channel has
        attributed bookings, in which case the model is left uncalibrated.

    Raises:
        ValueError: missing required column; a channel with attributed profit
            but no spend (profit-per-dollar undefined); or no overlap between
            the attribution window and ``X``.
    """
    import math

    import pandas as pd

    date_column = date_column or getattr(mmm, "date_column", None) or "date"

    # -- channel scope: the model's channels, in model order -----------------
    model_channels = getattr(mmm, "channel_columns", None)
    if model_channels is None:
        model_channels = [c for c in X.columns if c != date_column]
    channels = [str(c) for c in model_channels]

    # -- the spend frame, with an explicit date column ----------------------
    def spend_frame(frame) -> pd.DataFrame:
        """Return ``frame`` with a datetime ``date`` column (index materialised)."""
        out = frame.copy()
        if date_column not in out.columns:
            out = out.reset_index()
            if date_column not in out.columns:
                # the index was unnamed: rename whatever reset_index produced
                out = out.rename(columns={out.columns[0]: date_column})
        out[date_column] = pd.to_datetime(out[date_column])
        return out.sort_values(date_column).reset_index(drop=True)

    spend = spend_frame(X)
    missing = [c for c in channels if c not in spend.columns]
    if missing:
        raise ValueError(f"X is missing model channel columns: {missing}")

    for required in ("campaign_id", "contribution_margin"):
        if required not in attributed.columns:
            raise ValueError(
                f"attributed is missing the {required!r} column — it must be the "
                "attribution table joined to daily_contribution_margin"
            )

    att = attributed.copy()
    att["campaign_id"] = att["campaign_id"].astype(str)
    # Attribution rows for a campaign the model does not carry (a retired
    # campaign) cannot be calibrated — their ratio has no channel coordinate.
    # Dropped, not fatal: the fit should survive a campaign going away.
    att = att[att["campaign_id"].isin(channels)]

    # -- align the spend denominator to the attribution window --------------
    if date_column in att.columns:
        att_dates = pd.to_datetime(att[date_column])
        lo, hi = att_dates.min(), att_dates.max()
        in_window = spend[(spend[date_column] >= lo) & (spend[date_column] <= hi)]
        if not pd.isna(lo) and in_window.empty:
            raise ValueError(
                f"attribution window {lo.date()}..{hi.date()} does not overlap "
                "the spend frame — cannot compute profit-per-dollar"
            )
        spend_for_ratio = in_window if not in_window.empty else spend
    else:
        spend_for_ratio = spend

    rows = []
    for channel in channels:
        bookings = att[att["campaign_id"] == channel]
        n = int(len(bookings))
        if n == 0:
            continue  # no direct evidence: omitted, the model infers it
        profit = float(bookings["contribution_margin"].astype(float).sum())
        channel_spend = float(spend_for_ratio[channel].astype(float).sum())
        if not channel_spend > 0:
            raise ValueError(
                f"channel {channel!r} has {n} attributed bookings but zero spend "
                "over the attribution window — profit-per-dollar is undefined"
            )
        sigma = math.sqrt(systematic_sigma**2 + (sampling_sigma / math.sqrt(n)) ** 2)
        rows.append(
            {
                "channel": channel,
                "cost_per_target": profit / channel_spend,
                "sigma": float(sigma),
            }
        )

    calibration = pd.DataFrame(rows, columns=["channel", "cost_per_target", "sigma"])
    if calibration.empty:
        return calibration  # nothing to anchor: leave the model uncalibrated

    mmm.add_cost_per_target_calibration(
        data=spend,
        calibration_data=calibration,
        target_per_cost=True,
    )
    return calibration


def diagnose_channel_identifiability(
    mmm,
    X,
    *,
    min_distinct_nonzero: int = MIN_DISTINCT_SPEND_VALUES,
    credible_level: float = CREDIBLE_LEVEL,
):
    """The channels whose coefficient the data cannot identify (§6).

    A channel is **unidentifiable** when either:

      * its spend has fewer than ``min_distinct_nonzero`` distinct non-zero
        values — no variance, so no response curve to learn (Outdoor Ed / CTB
        spend in one or two lumps), or
      * its coefficient's credible interval spans zero — "this ad does
        something" and "this ad does nothing" fit equally well.

    ``act`` treats a flagged channel as read-only (tracked, never optimised)
    rather than letting a nonsense coefficient move money.

    Args:
        mmm: The fitted MMM whose ``saturation_beta`` posterior is inspected.
            An unfitted model (no ``idata``) is allowed: only the spend-variance
            test runs.
        X: Spend frame, one row per day, one column per channel.
        min_distinct_nonzero: Override :data:`MIN_DISTINCT_SPEND_VALUES`.
        credible_level: Override :data:`CREDIBLE_LEVEL`.

    Returns:
        ``set`` of channel names that are unidentifiable (empty when every
        channel is identified).

    Raises:
        ValueError: if a model *is* fitted but carries no ``saturation_beta``
            posterior — the diagnostic would otherwise silently pass every
            channel.
    """
    model_channels = getattr(mmm, "channel_columns", None)
    if model_channels is None:
        model_channels = [c for c in X.columns if c not in ("date", "dt", "day")]
    channels = [str(c) for c in model_channels]

    spend = X
    date_cols = {c for c in ("date", getattr(mmm, "date_column", None)) if c} & set(spend.columns)
    if date_cols:
        spend = spend.drop(columns=sorted(date_cols))

    low, high = _posterior_credible_bounds(mmm, "saturation_beta", credible_level)
    missing = [c for c in channels if c not in spend.columns]
    if missing:
        raise ValueError(f"X is missing channel columns: {missing}")

    unidentifiable: set[str] = set()
    for channel in channels:
        values = [float(v) for v in spend[channel].tolist()]
        distinct_nonzero = len({v for v in values if v != 0.0})
        if distinct_nonzero < min_distinct_nonzero:
            unidentifiable.add(channel)
            continue
        if low is not None and channel in low and low[channel] <= 0.0 <= high[channel]:
            unidentifiable.add(channel)
    return unidentifiable


def _posterior_credible_bounds(mmm, variable: str, level: float):
    """Per-channel ``(low, high)`` credible bounds of ``variable``, or ``(None, None)``.

    Returns ``(None, None)`` when the model has not been fitted — the caller
    then runs the spend-variance test alone. A *fitted* model that lacks the
    variable is an error, not a silent pass.
    """
    idata = getattr(mmm, "idata", None)
    if idata is None:
        return None, None

    posterior = getattr(idata, "posterior", None)
    if posterior is None or variable not in posterior:
        raise ValueError(
            f"fitted model has no {variable!r} posterior — cannot read a "
            f"credible interval (found: {sorted(posterior.data_vars) if posterior is not None else []})"
        )

    draws = posterior[variable]
    tail = (1.0 - float(level)) / 2.0
    dims = [d for d in draws.dims if d != "channel"]
    quantiles = draws.quantile([tail, 1.0 - tail], dim=dims).values
    channels = [str(c) for c in draws.coords["channel"].values]
    low = {c: float(quantiles[0][i]) for i, c in enumerate(channels)}
    high = {c: float(quantiles[1][i]) for i, c in enumerate(channels)}
    return low, high
