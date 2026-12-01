"""Make the loader directory importable from tests/ (the loader is a flat set of
modules: main.py, close_client.py, close_fields.py, close_bq.py, objects/)."""
import os
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)
