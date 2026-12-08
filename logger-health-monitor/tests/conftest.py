"""Make the agent, dashboard and demo folders importable from the tests."""

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
for sub in ("agent", "dashboard", "demo"):
    sys.path.insert(0, str(ROOT / sub))
