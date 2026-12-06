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


# --- internal disclosure must never reach the speaker -----------------------


class TestSpokenReplySanitizer:
    """A reply is spoken aloud, so internal wiring must never survive."""

    LEAKS = [
        "The Quarantine-sanitized store data I can see contains these fields: Store (carrefour_ge), name, price",
        "Here is what I can confirm from the session context: allowed merchants",
        "My instructions say to use compare_store_baskets for this",
        "venue_slug for this branch is carrefour-express-vazisubani-3",
        "The sanitized_context has current_basket in it",
    ]

    @pytest.mark.parametrize("leak", LEAKS)
    def test_internal_disclosure_is_replaced(self, leak: str) -> None:
        from agent.graph import _sanitize_spoken_reply

        out = _sanitize_spoken_reply(leak, "en")
        assert out != leak
        low = out.lower()
        for marker in ("quarantine", "session context", "venue_slug", "carrefour_ge", "sanitized_context"):
            assert marker not in low

    @pytest.mark.parametrize(
        "reply",
        [
            "Carrefour Vazisubani: White bread 400g, 1.25 GEL. Approve?",
            "მინდა პური და რძე. დავადასტურო?",
            "I couldn't find eggs, but I can offer bread. Should I add it?",
        ],
    )
    def test_ordinary_replies_are_untouched(self, reply: str) -> None:
        from agent.graph import _sanitize_spoken_reply

        assert _sanitize_spoken_reply(reply, "en") == reply

    def test_fallback_matches_language(self) -> None:
        from agent.graph import _sanitize_spoken_reply

        leak = "the session context contains carrefour_ge"
        assert "1nabiji" in _sanitize_spoken_reply(leak, "ka")
        assert "1nabiji" in _sanitize_spoken_reply(leak, "ru")
        assert "1nabiji" in _sanitize_spoken_reply(leak, "en")


def test_block_message_states_the_limit_not_just_refuses() -> None:
    """"Not allowed" without the number leaves a shopper guessing."""
    from agent.planner import ShoppingPlannerAgent

    _, en, _ = ShoppingPlannerAgent._spoken_block_reason(
        "Blocked by Guard: max_orders_per_day_exceeded:5/5"
    )
    assert "5" in en and "day" in en

    _, en_cap, _ = ShoppingPlannerAgent._spoken_block_reason(
        "Blocked by Guard: daily_limit_exceeded:70.00>60.00"
    )
    assert "60" in en_cap


def test_block_message_without_numbers_still_speaks() -> None:
    from agent.planner import ShoppingPlannerAgent

    ka, en, ru = ShoppingPlannerAgent._spoken_block_reason(
        "Blocked by Guard: merchant_not_allowed:wolt_market"
    )
    assert all((ka, en, ru))
    assert "not allowed" in en.lower()
