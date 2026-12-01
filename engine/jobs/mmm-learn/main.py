"""mmm-learn — entry point for the ``darpa-mmm-learn`` Cloud Run job.

Bi-weekly. Fits the MMM on ~3 years of spend-vs-margin, anchors it to
``clientco_booking_google_ads_attribution``, and persists the result (model +
trace + the ``latest`` pointer to GCS, one ``model_artifacts`` row per
channel). See ``engine/architecture/learn-SDD.md``.

All the logic lives in ``engine/src/learn.py`` — this file only resolves the
import path and turns the run's outcome into a process exit code, because a
fit that did not land must be a FAILED Cloud Run execution (``act`` reads the
``latest`` pointer and would otherwise keep optimising a stale model without
anyone noticing).

The image copies ``src/`` next to ``main.py`` (see the Dockerfile), so the
engine modules are imported flat, exactly as the tests do it.

    features -> build_model -> calibration -> fit -> GCS -> model_artifacts
"""

from __future__ import annotations

import logging
import os
import sys
from pathlib import Path

log = logging.getLogger("darpa.mmm-learn")

def _src_candidates() -> tuple[Path, ...]:
    """Both layouts the job can run in, without assuming one of them.

    * the container — ``/app/main.py`` next to ``/app/src`` (``here / "src"``);
    * a checkout — ``engine/jobs/mmm-learn/main.py`` beside ``engine/src``.

    The checkout candidates are resolved defensively: at ``/app/main.py`` the path
    has only two ancestors, so an unguarded ``parents[2]`` raises ``IndexError``
    **at import time** — which is how the container would die before ``engine_src``
    ever ran.
    """
    here = Path(__file__).resolve().parent
    candidates = [here / "src"]
    for depth in (1, 2):  # engine/jobs/mmm-learn -> jobs -> engine
        try:
            candidates.append(here.parents[depth] / "src")
        except IndexError:
            break  # shallow layout (the container): no such ancestor
    return tuple(candidates)


_SRC_CANDIDATES = _src_candidates()


def engine_src() -> Path:
    """Locate ``engine/src`` — the directory holding ``learn.py``.

    Returns:
        The first candidate that contains ``learn.py``.

    Raises:
        RuntimeError: no candidate holds the engine modules, i.e. the image was
            built wrong and the job would otherwise fail obscurely at its first
            import.
    """
    for candidate in _SRC_CANDIDATES:
        if (candidate / "learn.py").is_file():
            return candidate
    raise RuntimeError(
        "engine/src not found — looked in "
        + ", ".join(str(c) for c in _SRC_CANDIDATES)
    )


def main() -> int:
    """Run the learn job.

    Returns:
        ``0`` when the fit and both writes (GCS artifacts + ``model_artifacts``)
        succeeded, ``1`` otherwise. ``learn.main()`` logs the traceback and
        never raises, so a sampler failure surfaces as a non-zero exit code
        instead of a silently "successful" execution.
    """
    logging.basicConfig(
        level=os.environ.get("LOG_LEVEL", "INFO"),
        format="%(asctime)s %(levelname)s %(name)s %(message)s",
    )
    src = engine_src()
    if str(src) not in sys.path:
        sys.path.insert(0, str(src))

    import learn  # noqa: PLC0415 — after the path bootstrap, flat layout

    log.info("mmm-learn starting from %s", src)
    return learn.main()


if __name__ == "__main__":
    sys.exit(main())
