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


# --- test isolation ---------------------------------------------------------
# The access guard reads credentials from the environment. An operator .env in
# the repo would otherwise turn every TestClient call into a 401. Tests that
# exercise auth pass explicit args (tests/unit/test_security.py).
import os as _os

# Cleared per-test (an autouse fixture) rather than once here: importing
# app.main pulls in agent.config, whose load_dotenv() re-populates these from
# the operator's .env after this module has run.
_os.environ["ACCESS_GUARD"] = "off"

import pytest as _pytest


@_pytest.fixture(autouse=True)
def _disable_access_guard(monkeypatch):
    """Keep tests hermetic: no operator credentials, no rate-limit bleed."""
    for _var in ("BASIC_AUTH_USER", "FRONT_PASS", "BASIC_AUTH_PASS"):
        monkeypatch.delenv(_var, raising=False)
    monkeypatch.setenv("ACCESS_GUARD", "off")
    # The HITL biometric gate verifies a proof signed with this; a test secret
    # keeps the gate exercisable without an operator .env.
    monkeypatch.setenv("APPROVAL_PROOF_SECRET", "test-approval-proof-secret-0123456789")
    yield
