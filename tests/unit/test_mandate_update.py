"""Mandate edit semantics: PATCH in place, re-sign, list newest-first.

Why this matters: the family dashboard changes limits one value at a time. If
every change created a new mandate, the family would accumulate orphans and the
audit trail could not answer "what is the limit right now". An edited mandate
must also be re-signed, otherwise the old signature no longer covers the payload
and every payment fails verification.
"""

from __future__ import annotations

import sys
from pathlib import Path

import pytest

sys.path[:0] = [str(Path(__file__).resolve().parents[2] / "backend")]

from guard.audit_log import GuardDatabase
from guard.firewall import GuardFirewall
from guard.models import CreateMandateRequest, UpdateMandateRequest


@pytest.fixture
def fw(tmp_path) -> GuardFirewall:
    """Minimal firewall: no FX feed, no merchant, no LLM — mandate CRUD only."""
    db = GuardDatabase(tmp_path / "audit_guard.db")
    return GuardFirewall(db=db, keys_dir=tmp_path / "keys")


def test_update_changes_only_the_given_field(fw: GuardFirewall) -> None:
    m = fw.create_mandate(CreateMandateRequest(daily_limit_gel=60, per_order_auto_limit_gel=40))
    updated = fw.update_mandate(m.mandate_id, UpdateMandateRequest(daily_limit_gel=100))
    assert updated.daily_limit_gel == 100
    # untouched fields must survive — this is the bug a naive merge would cause
    assert updated.per_order_auto_limit_gel == 40
    assert updated.max_orders_per_day == m.max_orders_per_day
    assert updated.categories_blocked == m.categories_blocked
    assert updated.merchants_allowed == m.merchants_allowed


def test_update_keeps_the_same_mandate_id(fw: GuardFirewall) -> None:
    m = fw.create_mandate(CreateMandateRequest())
    updated = fw.update_mandate(m.mandate_id, UpdateMandateRequest(daily_limit_gel=123))
    assert updated.mandate_id == m.mandate_id, "an edit must not mint a new mandate"
    assert fw.get_mandate(m.mandate_id).daily_limit_gel == 123


def test_update_resigns_and_verifies(fw: GuardFirewall) -> None:
    m = fw.create_mandate(CreateMandateRequest())
    updated = fw.update_mandate(m.mandate_id, UpdateMandateRequest(daily_limit_gel=99))
    assert updated.signature != m.signature, "payload changed, signature must change"
    ok, err = fw.verify_mandate(updated)
    assert ok, f"edited mandate must still verify: {err}"


def test_update_with_no_changes_is_a_noop(fw: GuardFirewall) -> None:
    m = fw.create_mandate(CreateMandateRequest(daily_limit_gel=60))
    same = fw.update_mandate(m.mandate_id, UpdateMandateRequest(daily_limit_gel=60))
    assert same.signature == m.signature


def test_update_unknown_mandate_raises(fw: GuardFirewall) -> None:
    with pytest.raises(KeyError):
        fw.update_mandate("ap2_doesnotexist", UpdateMandateRequest(daily_limit_gel=10))


def test_list_returns_newest_first(fw: GuardFirewall) -> None:
    first = fw.create_mandate(CreateMandateRequest(daily_limit_gel=50))
    # `replace`: one family has one budget per rail, so a second mandate for the
    # same pair is now the same mandate unless it is asked for on purpose.
    second = fw.create_mandate(CreateMandateRequest(daily_limit_gel=70, replace=True))
    listed = fw.list_mandates(limit=10)
    assert [m.mandate_id for m in listed][:2] == [second.mandate_id, first.mandate_id]


def test_update_is_audited(fw: GuardFirewall) -> None:
    m = fw.create_mandate(CreateMandateRequest())
    fw.update_mandate(m.mandate_id, UpdateMandateRequest(daily_limit_gel=111))
    rows = fw.db.list_audit_entries(limit=20)
    actions = [r["action"] for r in rows]
    assert "mandate_updated" in actions
