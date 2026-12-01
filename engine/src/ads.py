"""The ONLY file that touches ``google.ads.googleads.*`` (§6 layout rule).

``apply`` talks to this module through four calls — read state, snapshot all
budgets, ``validateOnly``, mutate — so the safety logic can be unit-tested
against a fake and the network code can be reviewed on its own.

Every mutation goes through ``validate_only=True`` first. The real mutate
never sets ``partial_failure``: a partial write on a budget change is worse
than a failure, because the engine would then believe a value it did not
achieve.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Dict, Mapping, Optional, Protocol

#: Bidding strategies on which a tROAS target exists at all. Recorded here so
#: the reason tROAS is not a universal knob lives next to the code (§9.7).
#: tROAS is only meaningful for ``TARGET_ROAS``; Smart / Maximize-conversions /
#: Maximize-clicks / Manual-CPC campaigns have no such field.
TROAS_CAPABLE_BIDDING_STRATEGIES = frozenset({"TARGET_ROAS"})

DEFAULT_LOGIN_CUSTOMER_ID = "REDACTED"


@dataclass(frozen=True)
class CampaignState:
    """The live state of one campaign, as read back from Google Ads.

    Attributes:
        campaign_id: The Google Ads campaign id, as a string.
        budget_usd: The campaign's current daily budget, in dollars.
        status: ``ENABLED`` / ``PAUSED`` / ``REMOVED``.
        bidding_strategy_type: The campaign's bidding strategy type, e.g.
            ``TARGET_ROAS``. Used only for the tROAS support check.
        budget_resource: The ``CampaignBudget`` resource name, needed for the
            budget mutation.
    """

    campaign_id: str
    budget_usd: float
    status: str
    bidding_strategy_type: str = ""
    budget_resource: str = ""


class AdsClient(Protocol):
    """The write surface ``apply`` is allowed to use.

    Any object with these methods works — ``GoogleAdsClient`` in production, a
    fake in tests. Keeping this small is what makes the guardrails provable.
    """

    def read_campaign_state(self, campaign_id: str) -> CampaignState:
        """Read one campaign's live budget and status."""

    def snapshot_budgets(self) -> Mapping[str, float]:
        """Return ``{campaign_id: daily_budget_usd}`` for every managed campaign."""

    def validate_only(self, campaign_id: str, meta: Mapping[str, object]) -> None:
        """Run the mutation as a ``validateOnly`` dry-run; raise on rejection."""

    def mutate(self, campaign_id: str, meta: Mapping[str, object]) -> None:
        """Perform the mutation for real."""


class GoogleAdsClient:
    """``AdsClient`` backed by the Google Ads API (v26, ``google-ads`` 34.x).

    The library is imported lazily inside the methods so this module can be
    imported — and the rest of the codebase tested — without the dependency.

    Args:
        customer_id: The Google Ads customer id to act on.
        config_path: Path to the ``google-ads.yaml`` used by
            ``GoogleAdsClient.load_from_storage``. In Cloud Run this is
            materialised from Secret Manager at start-up.
        api_version: Optional API version override.
    """

    def __init__(
        self,
        customer_id: str = DEFAULT_LOGIN_CUSTOMER_ID,
        config_path: str = "/secrets/google-ads.yaml",
        api_version: Optional[str] = None,
    ) -> None:
        self.customer_id = customer_id
        self.config_path = config_path
        self.api_version = api_version
        self._client = None

    # -- plumbing -----------------------------------------------------------
    def _ga(self):
        """Return a cached ``GoogleAdsClient`` instance.

        Returns:
            The google-ads client object.

        Raises:
            ImportError: If ``google-ads`` is not installed.
        """
        if self._client is None:
            from google.ads.googleads.client import GoogleAdsClient  # lazy

            self._client = GoogleAdsClient.load_from_storage(self.config_path)
            if self.api_version:
                self._client.set_properties(api_version=self.api_version)
        return self._client

    def _service(self, name: str):
        """Return a Google Ads service stub by name.

        Args:
            name: Service accessor name, e.g. ``google_ads_service``.

        Returns:
            The service stub.
        """
        return getattr(self._ga(), name)

    # -- reads --------------------------------------------------------------
    def read_campaign_state(self, campaign_id: str) -> CampaignState:
        """Read one campaign's live budget, status and bidding strategy.

        Args:
            campaign_id: The campaign id.

        Returns:
            A ``CampaignState``.

        Raises:
            LookupError: If the campaign is not visible to this customer.
        """
        query = f"""
            SELECT campaign.id, campaign.status, campaign.bidding_strategy_type,
                   campaign_budget.amount_micros, campaign_budget.resource_name
            FROM campaign
            WHERE campaign.id = {int(campaign_id)}
            LIMIT 1
        """
        service = self._service("google_ads_service")
        rows = list(service.search(customer_id=self.customer_id, query=query))
        if not rows:
            raise LookupError(f"campaign {campaign_id} not found on {self.customer_id}")
        row = rows[0]
        return CampaignState(
            campaign_id=str(row.campaign.id),
            budget_usd=row.campaign_budget.amount_micros / 1_000_000,
            status=row.campaign.status.name,
            bidding_strategy_type=row.campaign.bidding_strategy_type.name,
            budget_resource=row.campaign_budget.resource_name,
        )

    def snapshot_budgets(self) -> Mapping[str, float]:
        """Return every non-removed campaign's daily budget in dollars.

        Returns:
            ``{campaign_id: budget_usd}``.
        """
        query = """
            SELECT campaign.id, campaign.status, campaign_budget.amount_micros
            FROM campaign
            WHERE campaign.status != 'REMOVED'
        """
        service = self._service("google_ads_service")
        out: Dict[str, float] = {}
        for row in service.search(customer_id=self.customer_id, query=query):
            out[str(row.campaign.id)] = row.campaign_budget.amount_micros / 1_000_000
        return out

    # -- writes -------------------------------------------------------------
    def _build_operations(self, campaign_id: str, meta: Mapping[str, object]):
        """Build the service/operation pair for a mutation.

        Args:
            campaign_id: The campaign id.
            meta: ``{"field": "budget_usd"|"status", "new_budget_usd": float,
                "new_status": str}``.

        Returns:
            ``(service, request)`` ready to send, with nothing mutated yet.

        Raises:
            ValueError: If the field is not one v1 may write.
        """
        client = self._ga()
        field = str(meta["field"])
        customer_id = self.customer_id

        if field == "budget_usd":
            state = self.read_campaign_state(campaign_id)
            operation = client.get_type("CampaignBudgetOperation")
            budget = operation.update
            budget.resource_name = state.budget_resource
            budget.amount_micros = int(round(float(meta["new_budget_usd"]) * 1_000_000))
            client.copy_from(
                operation.update_mask,
                protobuf_helpers_field_mask(client, ["amount_micros"]),
            )
            request = client.get_type("MutateCampaignBudgetsRequest")
            request.customer_id = customer_id
            request.operations = [operation]
            return client.get_service("CampaignBudgetService"), request

        if field == "status":
            operation = client.get_type("CampaignOperation")
            campaign = operation.update
            campaign.resource_name = client.get_service("CampaignService").campaign_path(
                customer_id, int(campaign_id)
            )
            enum = client.enums.CampaignStatusEnum
            campaign.status = getattr(enum, str(meta["new_status"]))
            client.copy_from(operation.update_mask, protobuf_helpers_field_mask(client, ["status"]))
            request = client.get_type("MutateCampaignsRequest")
            request.customer_id = customer_id
            request.operations = [operation]
            return client.get_service("CampaignService"), request

        raise ValueError(f"refusing to write field {field!r} (v1 writes budget and status only)")

    def validate_only(self, campaign_id: str, meta: Mapping[str, object]) -> None:
        """Run the mutation with ``validate_only=True`` and discard the result.

        Args:
            campaign_id: The campaign id.
            meta: The mutation description.

        Raises:
            Exception: Whatever the API raises for an invalid operation.
        """
        service, request = self._build_operations(campaign_id, meta)
        request.validate_only = True
        service.mutate(request=request)

    def mutate(self, campaign_id: str, meta: Mapping[str, object]) -> None:
        """Perform the mutation for real.

        Args:
            campaign_id: The campaign id.
            meta: The mutation description.
        """
        service, request = self._build_operations(campaign_id, meta)
        service.mutate(request=request)


def protobuf_helpers_field_mask(client, fields):
    """Build a ``FieldMask`` for the given field names.

    Args:
        client: The google-ads client (used for ``get_type``).
        fields: The field names to include in the update mask.

    Returns:
        A ``FieldMask`` protobuf populated with ``paths``.
    """
    mask = client.get_type("FieldMask")
    for name in fields:
        mask.paths.append(name)
    return mask
