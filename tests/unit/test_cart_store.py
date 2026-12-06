"""A cart must survive the process that created it.

The guard verifies carts server-side against the merchant, so a restart between
"here is your basket" and "yes, pay" used to fail the order with
`Merchant cart 'cart_…' not found` — the parent's approved basket silently gone.
During one demo window the service restarted five times in three minutes, so
this was not hypothetical.
"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

from merchant.cart_store import CartStore
from merchant.models import CartMandate


def _mandate(cart_id: str = "cart_live", *, expires_in_min: int = 10) -> CartMandate:
    now = datetime.now(timezone.utc)
    return CartMandate(
        cart_mandate_id=f"cm_{cart_id}",
        cart_id=cart_id,
        merchant_id="2nabiji_ge",
        venue_slug="2nabiji-tbilisi",
        venue_name="2Nabiji (Ori Nabiji) Tbilisi",
        items=[],
        subtotal_tetri=110,
        subtotal_gel=1.10,
        delivery_fee_tetri=250,
        delivery_fee_gel=2.50,
        total_tetri=360,
        total_gel=3.60,
        delivery_address="Tbilisi, Rustaveli Ave 12",
        cart_hash="deadbeef",
        issued_at=now.isoformat(),
        expires_at=(now + timedelta(minutes=expires_in_min)).isoformat(),
        signature="sig",
    )


@pytest.fixture()
def store_path(tmp_path: Path) -> Path:
    return tmp_path / "carts.json"


def test_cart_survives_a_restart(store_path: Path) -> None:
    """The whole point: a new process, same cart."""
    first = CartStore(store_path)
    first.put(_mandate("cart_survives"))

    restarted = CartStore(store_path)

    found = restarted.get("cart_survives")
    assert found is not None, "cart lost across restart — the guard would block the order"
    assert found.cart_hash == "deadbeef"
    assert found.total_gel == 3.60


def test_expired_cart_is_not_served(store_path: Path) -> None:
    """A mandate past `expires_at` must not be payable, restart or not."""
    store = CartStore(store_path)
    store.put(_mandate("cart_stale", expires_in_min=-1))

    assert store.get("cart_stale") is None
    assert CartStore(store_path).get("cart_stale") is None


def test_expired_carts_are_pruned_from_disk(store_path: Path) -> None:
    """The file must not grow forever with dead baskets."""
    store = CartStore(store_path)
    store.put(_mandate("cart_old", expires_in_min=-5))
    store.put(_mandate("cart_fresh"))

    assert len(CartStore(store_path)) == 1
    assert "cart_old" not in store
    assert "cart_fresh" in store


def test_unknown_cart_is_none(store_path: Path) -> None:
    assert CartStore(store_path).get("cart_never_existed") is None


def test_corrupt_file_does_not_stop_the_merchant(store_path: Path) -> None:
    """A bad cart file costs an in-flight basket, never the whole service."""
    store_path.write_text("{not json", encoding="utf-8")

    store = CartStore(store_path)  # must not raise

    assert store.get("anything") is None
    store.put(_mandate("cart_after_corruption"))
    assert CartStore(store_path).get("cart_after_corruption") is not None
