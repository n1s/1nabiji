"""Repo-split import paths.

The code lives in three trees: `backend/` (services + facades), `contracts/`
(the shared pydantic models) and `client/` (static assets). Python needs all
three on `sys.path`, so tests and scripts import `app.*`, `app_contracts.*`,
`guard`, `merchant`, `payment`, `agent`, `solana_rail` without a package install.
"""

from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent

for path in (ROOT / "backend", ROOT / "contracts"):
    entry = str(path)
    if entry not in sys.path:
        sys.path.insert(0, entry)
