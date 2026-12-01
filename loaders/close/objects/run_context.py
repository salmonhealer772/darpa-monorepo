"""The per-run state an object module's row builder may read.

Kept in its own module (imported by ``objects/__init__.py`` *before* the object
modules) so a builder can do ``from objects.run_context import current_context``
without an import cycle.

Why a context at all: the fleet contract for an object module is
``build(payloads, ingested_at)`` — uniform, so ``main.py`` can loop over every
table without knowing which object it is looking at. The opportunity row is the
one object that needs something fetched earlier (its lead), so the run binds the
lead index here once the lead pull is done. Every other module ignores it.

It is one process per run, so this is run state, not hidden global mutable state
across runs: ``bind()`` is called once by ``main.py`` and ``current()`` returns an
empty context (all lookups NULL) if it never was.
"""
from __future__ import annotations

from dataclasses import dataclass, field


@dataclass
class Context:
    """What the pull already knows when an object module builds its rows."""

    leads_by_id: dict = field(default_factory=dict)


_CURRENT = Context()


def bind(context: Context) -> Context:
    """Install the context for this run and return it."""
    global _CURRENT
    _CURRENT = context
    return _CURRENT


def current() -> Context:
    """The context bound by this run (empty if nothing was bound)."""
    return _CURRENT


def reset() -> None:
    """Drop the bound context (tests, and any embedding re-use)."""
    global _CURRENT
    _CURRENT = Context()
