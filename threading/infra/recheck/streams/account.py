"""Account-level Google Ads resources -> `google_ads.*` (snapshot streams).

`customer` (account details), `customer_client` (which client accounts this
manager sees), `customer_user_access` (who can log in) and `conversion_action`
(what counts as a conversion). All four are small snapshots: no date segment.
"""
try:  # imported as `streams.account`
    from .framework import Stream
except ImportError:  # imported as a top-level module
    from framework import Stream

STREAMS = [
    Stream(
        name="customer",
        table="google_ads.customer",
        mode="snapshot",
        query=(
            "SELECT customer.descriptive_name, customer.id, customer.currency_code, "
            "customer.time_zone, customer.auto_tagging_enabled, "
            "customer.tracking_url_template, customer.test_account FROM customer"
        ),
        schema=[
            ("descriptive_name", "STRING", "NULLABLE"),
            ("id", "INT64", "REQUIRED"),
            ("currency_code", "STRING", "NULLABLE"),
            ("time_zone", "STRING", "NULLABLE"),
            ("auto_tagging_enabled", "BOOL", "NULLABLE"),
            ("tracking_url_template", "STRING", "NULLABLE"),
            ("test_account", "BOOL", "NULLABLE"),
        ],
        merge_keys=["id"],
    ),
    Stream(
        name="customer_client",
        table="google_ads.customer_client",
        mode="snapshot",
        query=(
            "SELECT customer_client.descriptive_name, customer_client.id, "
            "customer_client.client_customer, customer_client.currency_code, "
            "customer_client.time_zone FROM customer_client"
        ),
        schema=[
            ("descriptive_name", "STRING", "NULLABLE"),
            ("id", "INT64", "REQUIRED"),
            ("client_customer", "STRING", "NULLABLE"),
            ("currency_code", "STRING", "NULLABLE"),
            ("time_zone", "STRING", "NULLABLE"),
        ],
        merge_keys=["id"],
    ),
    Stream(
        name="customer_user_access",
        table="google_ads.customer_user_access",
        mode="snapshot",
        query=(
            "SELECT customer_user_access.email_address, "
            "customer_user_access.access_role, "
            "customer_user_access.access_creation_date_time "
            "FROM customer_user_access"
        ),
        schema=[
            ("email_address", "STRING", "REQUIRED"),
            ("access_role", "STRING", "NULLABLE"),
            ("access_creation_date_time", "STRING", "NULLABLE"),
        ],
        merge_keys=["email_address"],
    ),
    Stream(
        name="conversion_action",
        table="google_ads.conversion_action",
        mode="snapshot",
        query=(
            "SELECT conversion_action.resource_name, conversion_action.name, "
            "conversion_action.type, conversion_action.status, "
            "conversion_action.category, conversion_action.counting_type "
            "FROM conversion_action"
        ),
        schema=[
            ("resource_name", "STRING", "REQUIRED"),
            ("name", "STRING", "NULLABLE"),
            ("type", "STRING", "NULLABLE"),
            ("status", "STRING", "NULLABLE"),
            ("category", "STRING", "NULLABLE"),
            ("counting_type", "STRING", "NULLABLE"),
        ],
        merge_keys=["resource_name"],
    ),
]
