"""Test bootstrap: make ``src/`` importable from the repo root.

The engine layout keeps modules flat under ``src/`` (``guardrails.py``,
``eval.py``, ``apply.py``) so ``import guardrails`` is what the engine does at
runtime. The tests match that instead of inventing a package layout.
"""

import sys
from pathlib import Path

SRC = Path(__file__).resolve().parent.parent / "src"
if str(SRC) not in sys.path:
    sys.path.insert(0, str(SRC))
