"""The Oxide desktop panel, in Qt (PySide6)."""

from __future__ import annotations

import sys
from pathlib import Path

# The compositor starts this through a launcher, but a panel from another
# checkout may not set PYTHONPATH. The settings model lives beside this one.
_MODEL = Path(__file__).resolve().parents[2] / "oxide-settings"
if str(_MODEL) not in sys.path:
    sys.path.insert(0, str(_MODEL))

__version__ = "0.1.0"
