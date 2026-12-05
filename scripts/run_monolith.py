from __future__ import annotations

import argparse
import sys
from pathlib import Path

import uvicorn

ROOT_DIR = Path(__file__).resolve().parent.parent
# Repo split: `backend/` holds services + facades, `contracts/` the shared models.
for _p in (ROOT_DIR / "backend", ROOT_DIR / "contracts", ROOT_DIR):
    if str(_p) not in sys.path:
        sys.path.insert(0, str(_p))


def main() -> None:
    parser = argparse.ArgumentParser(description="Run ZariCart / 1nabiji Modular Monolith")
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=8000)
    parser.add_argument("--reload", action="store_true")
    args = parser.parse_args()

    uvicorn.run("app.main:app", host=args.host, port=args.port, reload=args.reload)


if __name__ == "__main__":
    main()
