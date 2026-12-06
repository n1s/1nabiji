"""Cart mandates that survive a process restart.

Why this exists: the merchant kept carts in a plain dict (`UCPService._carts`).
The guard verifies every cart server-side, so a restart between "here is your
basket" and "yes, pay" made the order fail with

    Merchant cart 'cart_…' not found

which is unrecoverable for the parent: the basket they just agreed to is gone,
and the agent's only honest answer is "start again". A deploy, an OOM kill, or
a `systemctl restart` is enough to trigger it — during one demo window this
happened five times in three minutes.

The store is a small JSON document next to `cache.json`. It is deliberately
not a database: the payload is one record per live basket, writes are atomic
(tmp + `os.replace`), and the whole file is a few kilobytes. Expired mandates
are pruned on every write so the file cannot grow without bound.
"""

from __future__ import annotations

import json
import os
import threading
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from merchant.models import CartMandate


def _now() -> datetime:
    return datetime.now(timezone.utc)


class CartStore:
    """Append/read `CartMandate` records, keyed by `cart_id`, persisted to disk.

    Reads are served from memory; the file is the durability boundary. That
    keeps `get_cart()` off the I/O path during Guard verification, which calls
    it on every payment.
    """

    def __init__(self, path: Path) -> None:
        self.path = path
        self._lock = threading.Lock()
        self._carts: dict[str, CartMandate] = {}
        self._load()

    # -- persistence -------------------------------------------------------- #
    def _load(self) -> None:
        if not self.path.exists():
            return
        try:
            raw = self.path.read_text(encoding="utf-8")
            data = json.loads(raw) if raw.strip() else {}
        except (OSError, json.JSONDecodeError):
            # A corrupt cart file must not stop the merchant from booting: the
            # worst case is that an in-flight basket is lost, which is exactly
            # what this module exists to make rare — not to make fatal.
            return
        carts = data.get("carts") or {}
        if not isinstance(carts, dict):
            return
        now = _now()
        for cart_id, payload in carts.items():
            try:
                mandate = CartMandate.model_validate(payload)
            except Exception:  # noqa: BLE001 - a bad record is skipped, not fatal
                continue
            if self._is_expired(mandate, now):
                continue
            self._carts[cart_id] = mandate

    def _save_locked(self) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        payload = json.dumps(
            {
                "schema_version": 1,
                "updated_at": _now().isoformat(),
                "carts": {cid: m.model_dump() for cid, m in self._carts.items()},
            },
            ensure_ascii=False,
            indent=2,
        )
        tmp = self.path.with_name(f"{self.path.stem}.{os.getpid()}.tmp")
        tmp.write_text(payload, encoding="utf-8")
        for attempt in range(5):
            try:
                os.replace(tmp, self.path)
                return
            except PermissionError:
                if attempt == 4:
                    raise
                time.sleep(0.05 * (attempt + 1))

    @staticmethod
    def _is_expired(mandate: CartMandate, now: datetime | None = None) -> bool:
        try:
            expires = datetime.fromisoformat(mandate.expires_at)
        except (TypeError, ValueError):
            return True
        if expires.tzinfo is None:
            expires = expires.replace(tzinfo=timezone.utc)
        return expires <= (now or _now())

    # -- public API --------------------------------------------------------- #
    def put(self, mandate: CartMandate) -> None:
        with self._lock:
            self._carts[mandate.cart_id] = mandate
            self._prune_locked()
            self._save_locked()

    def get(self, cart_id: str) -> CartMandate | None:
        """Return a live mandate, or None when unknown *or* expired.

        Expiry is checked on read so a stale cart cannot be paid for even if the
        process never restarted to prune it.
        """
        mandate = self._carts.get(cart_id)
        if mandate is None:
            return None
        if self._is_expired(mandate):
            with self._lock:
                self._carts.pop(cart_id, None)
                self._save_locked()
            return None
        return mandate

    def _prune_locked(self) -> None:
        now = _now()
        stale = [cid for cid, m in self._carts.items() if self._is_expired(m, now)]
        for cid in stale:
            self._carts.pop(cid, None)

    def __len__(self) -> int:
        return len(self._carts)

    def __contains__(self, cart_id: object) -> bool:
        return isinstance(cart_id, str) and self.get(cart_id) is not None
