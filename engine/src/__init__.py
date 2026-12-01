"""DARPA engine — offline, unit-testable decision and write path.

Layout rule (§6): only ``ads.py`` imports ``google.ads.googleads``; only
``bq.py`` imports ``google.cloud.bigquery``. Everything else — including all of
``guardrails.py`` and all of ``eval.py`` — is pure and testable with no
credentials. ``apply.py`` is shadow-by-default (§10): it calls Google Ads only
through ``ads.py``, and only when a named human and the promotion gate allow it.
"""
