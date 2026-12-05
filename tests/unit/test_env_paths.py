"""Regression tests ensuring backend modules resolve the repo-root .env."""

from __future__ import annotations

import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]


def test_backend_configs_resolve_repo_root_not_backend_subdir() -> None:
    sys.path[:0] = [str(REPO_ROOT / "backend"), str(REPO_ROOT / "contracts")]
    from agent import config as agent_cfg
    from guard import config as guard_cfg
    from payment import config as payment_cfg
    from solana_rail import config as solana_cfg

    for mod in (agent_cfg, guard_cfg, payment_cfg, solana_cfg):
        assert mod.ROOT_DIR == REPO_ROOT, f"{mod.__name__}.ROOT_DIR={mod.ROOT_DIR} != {REPO_ROOT}"
