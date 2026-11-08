"""Entry point that makes the repository's `oxide_settings` model importable."""

from __future__ import annotations

import sys
from pathlib import Path

_ROOT = Path(__file__).resolve().parents[2]
_MODEL = _ROOT / "oxide-settings"
if str(_MODEL) not in sys.path:
    sys.path.insert(0, str(_MODEL))

from .app import main  # noqa: E402

raise SystemExit(main(sys.argv))
