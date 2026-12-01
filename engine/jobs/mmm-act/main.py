"""mmm-act — entry point for the weekly engine job (step 2 is ``decide``).

Runs inside one container, once a week. The act job is four steps::

    builder -> decide -> apply -> eval

**This entry point runs the decide step** (``engine/src/decide.py``, step 2 of
four): load the latest model ``learn`` fitted -> scan candidate weekly totals
for the profit-maximising split -> clamp every move through the guardrails ->
write ``darpa.decisions`` (``status='approved'``) -> freeze any channel whose
fresh attribution drifted from the model. It never touches Google Ads; writing
the plan is ``apply``'s job.

All the logic lives in ``engine/src/decide.py`` — ``decide.main()`` owns the
argument parsing, the production wiring and the exit code. This file only
resolves the import path (the container copies ``src/`` next to ``main.py``; a
checkout keeps it under ``engine/src``) and forwards to it, the same shape
``mmm-learn`` uses for ``learn.main()``. One implementation, because a second
copy of the plan-writing path is a second thing to keep in sync with the
guardrails.

The other three steps keep their own, already-tested entry points
(``contribution_margin_builder.main``, ``apply.main``, ``eval.main``) and are
run by their own dispatches; this file deliberately holds no copy of their
logic.

Usage::

    python main.py                    # decide against the live tables
    python main.py --dry-run          # compute the plan, write nothing
    python main.py --as-of 2026-12-01 # reproducible run (decision ids, windows)

Environment/credentials are whatever the Cloud Run job already has (the
BigQuery default credentials and read access to the artifact bucket). Nothing
is read at import time, so ``import main`` works offline in the unit tests.
"""

from __future__ import annotations

import sys
from pathlib import Path

PROJECT_DEFAULT = "darpa-pipeline"
DATASET_DEFAULT = "darpa"

#: ``engine/src`` — the flat module layout the engine runs with (``import decide``).


def _src_dir() -> Path:
    """Locate ``engine/src`` in both layouts this file runs in.

    * repo layout: ``engine/jobs/mmm-act/main.py`` -> ``engine/src``;
    * container layout (the Dockerfile copies ``src/`` and ``main.py`` into
      ``/app``): ``/app/main.py`` -> ``/app/src``.

    Returns:
        The directory holding ``decide.py``. Falls back to the repo-relative
        guess so the error a caller sees names a real path.
    """
    here = Path(__file__).resolve()
    candidates = [
        here.parents[2] / "src",  # engine/jobs/mmm-act/main.py -> engine/src
        here.parent / "src",      # /app/main.py -> /app/src
        Path.cwd() / "src",       # `python -m` from the app dir
    ]
    for candidate in candidates:
        if (candidate / "decide.py").is_file():
            return candidate
    return candidates[0]


SRC_DIR = _src_dir()


def _engine():
    """Import the engine modules with ``src/`` on ``sys.path`` (lazy).

    The engine's own layout is flat — ``guardrails.py``, ``decide.py`` beside
    each other under ``src/`` — so ``import decide`` is the canonical form and
    is tried first; the package form (``from src import decide``) is the
    fallback. Importing one way only matters: a module imported under two names
    would be two module objects with two copies of their module-level state.

    Returns:
        ``(decide, bq)`` module pair.
    """
    for path in (str(SRC_DIR), str(SRC_DIR.parent)):
        if path not in sys.path:
            sys.path.insert(0, path)
    try:  # the engine layout (``/app/src`` on sys.path)
        import bq as bq_mod  # type: ignore[no-redef]
        import decide as decide_mod  # type: ignore[no-redef]
    except ImportError:  # imported as a package (``from src import decide``)
        from src import bq as bq_mod  # type: ignore[import-not-found,no-redef]
        from src import decide as decide_mod  # type: ignore[import-not-found,no-redef]
    return decide_mod, bq_mod


def build_parser():
    """The decide step's argument parser (owned by ``decide.build_parser``).

    Returns:
        An ``argparse.ArgumentParser`` — the one ``main()`` uses, so a caller
        can inspect the contract without running the step.
    """
    return _engine()[0].build_parser()


def build_model_source(bucket=None, *, decide_mod=None):
    """The production model source: GCS artifacts + ``darpa.model_artifacts``.

    Args:
        bucket: Artifact bucket override (``None`` = the module default).
        decide_mod: Injected ``decide`` module (tests).

    Returns:
        A ``decide.GcsModelSource``.
    """
    engine = decide_mod or _engine()[0]
    return engine.build_model_source(bucket=bucket)


def build_repository(project: str = PROJECT_DEFAULT, dataset: str = DATASET_DEFAULT, *, decide_mod=None):
    """The production repository: ``darpa.decisions`` + ``control_flags`` writes.

    Args:
        project: GCP project.
        dataset: BigQuery dataset.
        decide_mod: Injected ``decide`` module (tests).

    Returns:
        A ``decide.BigQueryDecideRepository``.
    """
    engine = decide_mod or _engine()[0]
    return engine.build_repository(project, dataset)


def run_decide(as_of, *, decide_fn=None, optimize=None, decide_mod=None, **kwargs):
    """Run the decide step, forwarding to ``decide.run``.

    Args:
        as_of: The run date (the decision ids and the window key off it).
        decide_fn: Injected ``decide.decide`` (tests).
        optimize: Injected allocator with ``module.optimize_budget``'s
            signature (tests).
        decide_mod: Injected ``decide`` module (tests).
        **kwargs: The rest of ``decide.run``'s keyword arguments —
            ``model_source``, ``repo``, ``candidates``, ``window_days``,
            ``attribution_window_days``, ``freeze_threshold``,
            ``min_change_usd``, ``updated_by``, ``dry_run``.

    Returns:
        A ``decide.DecideResult``.
    """
    engine = decide_mod or _engine()[0]
    return engine.run(as_of, decide_fn=decide_fn, optimize=optimize, **kwargs)


def summarize(result, window_days: int = 7):
    """Render a ``DecideResult`` as the JSON run record (Cloud Logging).

    Args:
        result: A ``decide.DecideResult``.
        window_days: Length of the optimisation window, so the per-channel
            *daily* budgets printed here agree with the window the plan covers.

    Returns:
        A JSON-safe dict.
    """
    return _engine()[0].summarize(result, window_days=window_days)


def main(
    argv=None,
    *,
    decide_fn=None,
    decide_mod=None,
    model_source=None,
    repo=None,
) -> int:
    """Run the decide step — ``decide.main()`` is the implementation.

    Args:
        argv: Argument list (defaults to ``sys.argv[1:]``).
        decide_fn: Injected ``decide.decide`` (tests).
        decide_mod: Injected ``decide`` module (tests).
        model_source: Injected model source (tests).
        repo: Injected repository (tests).

    Returns:
        Process exit code from the decide step: 0 on success, 1 when decide
        fails, 2 for an unparseable ``--as-of``.
    """
    engine = decide_mod or _engine()[0]
    return engine.main(
        argv,
        decide_fn=decide_fn,
        model_source=model_source,
        repo=repo,
    )


if __name__ == "__main__":  # pragma: no cover
    raise SystemExit(main())
