"""What the agent says out loud to a blocked shopper.

The UI hands `reply_*` straight to TTS, so a Guard's machine reason becomes
gibberish in the shopper's ear. Each actionable block needs a spoken sentence
that also offers a way out.
"""

from __future__ import annotations

import pytest

def test_block_reason_is_spoken_not_machine_jargon() -> None:
    """A blocked payment must not be read aloud as `max_orders_per_day_exceeded:5/5`.

    The UI passes reply_* straight to TTS, so a machine reason becomes gibberish
    in the shopper's ear. Each actionable rule needs a spoken sentence.
    """
    from agent.planner import ShoppingPlannerAgent

    cases = [
        "Blocked by Guard: max_orders_per_day_exceeded:5/5",
        "max_orders_per_day_exceeded:2/2",
        "Blocked by Guard: daily_limit_exceeded:70.00>60.00",
        "Blocked by Guard: merchant_not_allowed:wolt_market",
    ]
    for reason in cases:
        spoken = ShoppingPlannerAgent._spoken_block_reason(reason)
        assert spoken is not None, reason
        ka, en, ru = spoken
        for text in (ka, en, ru):
            assert text and "exceeded" not in text and ":" not in text
        # The shopper can get out of the trap, not just be told no.
        assert "cancel" in en.lower() or "another" in en.lower()


def test_unknown_block_reason_does_not_crash() -> None:
    from agent.planner import ShoppingPlannerAgent

    assert ShoppingPlannerAgent._spoken_block_reason("something_unmapped:x") is None
    assert ShoppingPlannerAgent._spoken_block_reason("") is None
