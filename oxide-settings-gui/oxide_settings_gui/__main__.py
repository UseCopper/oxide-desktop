from __future__ import annotations

import sys
from pathlib import Path

# The model is a sibling project, not an installed package in a checkout. Make
# the from-source run work without asking anybody to install anything first.
try:
    import oxide_settings  # noqa: F401
except ModuleNotFoundError:
    sibling = Path(__file__).resolve().parents[2] / "oxide-settings"
    if sibling.is_dir():
        sys.path.insert(0, str(sibling))

from .app import main

raise SystemExit(main())
