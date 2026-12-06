from __future__ import annotations

import asyncio
import json
import logging
from typing import TYPE_CHECKING, Any, TypedDict

from langgraph.graph import END, START, StateGraph

from agent.models import AgentChatRequest, AgentChatResponse

if TYPE_CHECKING:
    from agent.planner import AgentSessionState, ShoppingPlannerAgent

logger = logging.getLogger("1nabiji.agent.graph")


class DualLLMGraphState(TypedDict, total=False):
    req: AgentChatRequest
    st: Any
    lang: str
    is_confirmation_only: bool
    turn_action: str
    active_specs: list[Any]
    prev_basket_json: dict[str, Any] | None
    queries: list[str]
    include_malicious: bool
    sanitized_stores: list[dict[str, Any]]
    sanitized_products: list[dict[str, Any]]
    recommended_merchant_id: str | None
    recommended_venue_slug: str | None
    price_comparison_ka: str
    price_comparison_en: str
    quarantine_events: list[dict[str, Any]]
    tool_trace: list[dict[str, Any]]
    graph_nodes: list[str]
    substitutions: list[str]
    need_payment: bool
    policy_res: dict[str, Any] | None
    reply_ka: str
    reply_en: str
    reply_ru: str
    used_llm: bool
    model: str
    response: AgentChatResponse | None


# Markers that mean the planner leaked its own wiring instead of talking about
# groceries. The reply is spoken aloud by TTS, so anything here would have a
# parent hear "carrefour_ge" or "Session context" out loud.
_LEAK_MARKERS = (
    "quarantine-sanitized",
    "quarantine sanitized",
    "session context",
    "system prompt",
    "my instructions",
    "my rules",
    "current_basket",
    "venue_slug",
    "carrefour_ge",
    "goodwill_ge",
    "agrohub_ge",
    "wolt_market_ge",
    "2nabiji_ge",
    "compare_store_baskets",
    "build_cart_and_readback",
    "sanitized_context",
)

_LEAK_FALLBACK = {
    "ka": "მე ვარ 1nabiji და გეხმარები საყიდლებში. რისი ყიდვა გნებავთ?",
    "ru": "Я 1nabiji, помогаю с покупками. Что вы хотите купить?",
    "en": "I'm 1nabiji, your grocery assistant. What would you like to buy?",
}


def _sanitize_spoken_reply(reply: str, lang: str) -> str:
    """Replace a reply that describes internal wiring with a plain shopping line.

    The prompt already forbids disclosure; this is the enforcement, because a
    prompt rule is a request and a shopper is listening to the answer.
    """
    text = (reply or "").strip()
    if not text:
        return text
    low = text.lower()
    if any(marker in low for marker in _LEAK_MARKERS):
        logger.warning("Blocked internal-disclosure reply (%d chars) from TTS", len(text))
        return _LEAK_FALLBACK.get(lang if lang in _LEAK_FALLBACK else "en", _LEAK_FALLBACK["en"])
    return text


def build_dual_llm_graph(planner: ShoppingPlannerAgent):
    """Build LangGraph StateGraph isolating Quarantine (MCP raw text) -> Planner -> Policy."""
    from agent.intent import apply_turn_to_specs, parse_user_turn
    from agent.planner import (
        ALLOWED_CANONICAL_MERCHANTS,
        PLANNER_SYSTEM_PROMPT,
        PLANNER_TOOLS,
        _detect_lang,
        _is_confirmation,
    )

    async def fetch_and_quarantine(state: DualLLMGraphState) -> dict[str, Any]:
        req = state["req"]
        st = state["st"]
        lang = _detect_lang(req.message, req.language)
        nodes = list(state.get("graph_nodes") or [])
        nodes.append("fetch_and_quarantine")
        quarantine_events = list(state.get("quarantine_events") or [])
        tool_trace = list(state.get("tool_trace") or [])
        prev_basket_json = st.pending_basket.model_dump() if st.pending_basket else None

        # 1. Explicit unambiguous confirmation turn for an already-prepared canonical cart
        if st.pending_basket and (req.confirm_intent or _is_confirmation(req.message)):
            return {
                "lang": lang,
                "is_confirmation_only": True,
                "turn_action": "confirm",
                "need_payment": True,
                "graph_nodes": nodes,
                "quarantine_events": quarantine_events,
                "tool_trace": tool_trace,
                "price_comparison_ka": st.last_price_comparison_ka,
                "price_comparison_en": st.last_price_comparison_en,
            }

        # 2. Direct-to-LLM mode when LLM is configured: skip regex product parsing and let LLM use tools directly
        include_mal = any(
            w in req.message.lower()
            for w in ("trap", "promo", "gift card", "malicious", "ინიექცი", "ლოვუშ")
        )
        if planner.has_valid_key:
            st.last_transcript = req.message
            return {
                "lang": lang,
                "is_confirmation_only": False,
                "turn_action": "llm_direct",
                "active_specs": list(st.active_specs),
                "prev_basket_json": prev_basket_json,
                "queries": [],
                "include_malicious": include_mal,
                "sanitized_stores": [],
                "sanitized_products": [],
                "recommended_merchant_id": st.preferred_merchant,
                "recommended_venue_slug": None,
                "price_comparison_ka": "",
                "price_comparison_en": "",
                "quarantine_events": quarantine_events,
                "tool_trace": tool_trace,
                "graph_nodes": nodes,
                "need_payment": False,
            }

        # 3. Offline deterministic mode (no LLM key): parse_user_turn + store comparison
        turn = parse_user_turn(
            req.message,
            has_pending_basket=bool(st.pending_basket),
            active_specs=st.active_specs,
        )

        if turn.action == "cancel":
            st.pending_basket = None
            st.active_specs = []
            st.preferred_merchant = None
            resp = planner._make_non_shopping_response(
                kind="cancel",
                st=st,
                lang=lang,
                tool_trace=tool_trace,
                quarantine_events=quarantine_events,
                graph_nodes=nodes,
            )
            return {
                "lang": lang,
                "is_confirmation_only": False,
                "turn_action": "cancel",
                "need_payment": False,
                "graph_nodes": nodes,
                "quarantine_events": quarantine_events,
                "tool_trace": tool_trace,
                "response": resp,
            }

        if turn.action in ("greeting", "view_cart", "confirm", "unknown"):
            kind = "view_cart" if turn.action == "confirm" else turn.action
            resp = planner._make_non_shopping_response(
                kind=kind,
                st=st,
                lang=lang,
                tool_trace=tool_trace,
                quarantine_events=quarantine_events,
                graph_nodes=nodes,
            )
            return {
                "lang": lang,
                "is_confirmation_only": False,
                "turn_action": turn.action,
                "need_payment": False,
                "graph_nodes": nodes,
                "quarantine_events": quarantine_events,
                "tool_trace": tool_trace,
                "response": resp,
            }

        new_specs = apply_turn_to_specs(st.active_specs, turn)
        if not new_specs:
            st.pending_basket = None
            st.active_specs = []
            st.preferred_merchant = None
            resp = planner._make_non_shopping_response(
                kind="empty_after_remove",
                st=st,
                lang=lang,
                tool_trace=tool_trace,
                quarantine_events=quarantine_events,
                graph_nodes=nodes,
            )
            return {
                "lang": lang,
                "is_confirmation_only": False,
                "turn_action": turn.action,
                "need_payment": False,
                "graph_nodes": nodes,
                "quarantine_events": quarantine_events,
                "tool_trace": tool_trace,
                "response": resp,
            }

        st.active_specs = new_specs
        if turn.preferred_merchant:
            st.preferred_merchant = turn.preferred_merchant
        elif turn.action == "shop_new":
            st.preferred_merchant = None

        # Rebuild unconfirmed basket from authoritative catalog for new_specs
        if not planner.has_valid_key:
            st.pending_basket = None
        st.last_transcript = req.message
        include_mal = any(
            w in req.message.lower()
            for w in ("trap", "promo", "gift card", "malicious", "ინიექცი", "ловуш")
        )
        queries = [sp.query for sp in new_specs]
        price_prefs = [sp.price_pref for sp in new_specs]
        excluded_modifiers = [sp.excluded_modifiers for sp in new_specs]
        merchants_arg = (
            [st.preferred_merchant]
            if st.preferred_merchant
            else list(ALLOWED_CANONICAL_MERCHANTS)
        )

        # Fetch from Merchant MCP (POST /mcp -> ucp_compare_stores) and run QuarantineExtractor
        cmp_res = await planner._run_tool(
            "compare_store_baskets",
            {
                "queries": queries,
                "include_malicious": include_mal,
                "merchants": merchants_arg,
                "price_prefs": price_prefs,
                "excluded_modifiers": excluded_modifiers,
            },
            st,
            req,
            quarantine_events,
        )
        sanitized_stores = list(cmp_res.get("stores") or [])
        # If user asked for a specific store that had 0 matching items, fall back to all allowed stores
        if st.preferred_merchant and not any(s.get("safe_items") for s in sanitized_stores):
            cmp_res = await planner._run_tool(
                "compare_store_baskets",
                {
                    "queries": queries,
                    "include_malicious": include_mal,
                    "merchants": list(ALLOWED_CANONICAL_MERCHANTS),
                    "price_prefs": price_prefs,
                    "excluded_modifiers": excluded_modifiers,
                },
                st,
                req,
                quarantine_events,
            )
            sanitized_stores = list(cmp_res.get("stores") or [])

        tool_trace.append({"tool": "mcp:ucp_compare_stores", "queries": queries})

        price_ka = str(cmp_res.get("summary_ka") or "").strip()
        price_en = str(cmp_res.get("summary_en") or "").strip()
        st.last_price_comparison_ka = price_ka
        st.last_price_comparison_en = price_en

        sanitized_products: list[dict[str, Any]] = []
        has_safe_store_item = any(s.get("safe_items") for s in sanitized_stores)
        if not has_safe_store_item:
            for q in queries:
                s_res = await planner._run_tool(
                    "search_groceries",
                    {"query": q, "include_malicious": include_mal},
                    st,
                    req,
                    quarantine_events,
                )
                tool_trace.append({"tool": "mcp:wolt_search_products", "query": q})
                sanitized_products.extend(s_res.get("safe_products") or [])

        return {
            "lang": lang,
            "is_confirmation_only": False,
            "turn_action": turn.action,
            "active_specs": new_specs,
            "prev_basket_json": prev_basket_json,
            "queries": queries,
            "include_malicious": include_mal,
            "sanitized_stores": sanitized_stores,
            "sanitized_products": sanitized_products,
            "recommended_merchant_id": cmp_res.get("recommended_merchant_id"),
            "recommended_venue_slug": cmp_res.get("recommended_venue_slug"),
            "price_comparison_ka": price_ka,
            "price_comparison_en": price_en,
            "quarantine_events": quarantine_events,
            "tool_trace": tool_trace,
            "graph_nodes": nodes,
            "need_payment": False,
        }

    async def planner_reason(state: DualLLMGraphState) -> dict[str, Any]:
        req = state["req"]
        st = state["st"]
        lang = state["lang"]
        nodes = list(state.get("graph_nodes") or [])
        nodes.append("planner_reason")
        quarantine_events = list(state.get("quarantine_events") or [])
        tool_trace = list(state.get("tool_trace") or [])
        price_ka = str(state.get("price_comparison_ka") or "")
        price_en = str(state.get("price_comparison_en") or "")

        # Early exit for cancel / greeting / view_cart / unknown / empty-after-remove
        if state.get("response") is not None:
            resp_obj = state["response"]
            resp_obj.graph_nodes = nodes
            return {
                "graph_nodes": nodes,
                "quarantine_events": quarantine_events,
                "tool_trace": tool_trace,
                "need_payment": False,
                "response": resp_obj,
            }

        if state.get("is_confirmation_only"):
            return {
                "graph_nodes": nodes,
                "need_payment": True,
                "used_llm": False,
                "model": "deterministic-planner",
            }

        active_specs = list(state.get("active_specs") or st.active_specs or [])
        sanitized_stores = list(state.get("sanitized_stores") or [])
        include_mal = bool(state.get("include_malicious", False))

        used_llm = False
        used_model = "deterministic-planner"
        llm_reply_text = ""
        llm_touched_cart = False

        turn_action = str(state.get("turn_action") or "shop_new")

        # Planner LLM step: receives compact current_basket, conversation history & Quarantine-sanitized tools!
        if planner.has_valid_key:
            try:
                if turn_action == "llm_direct":
                    sanitized_context: dict[str, Any] = {
                        "allowed_merchants": list(ALLOWED_CANONICAL_MERCHANTS),
                        "delivery_address": st.delivery_address,
                    }
                    if state.get("prev_basket_json"):
                        sanitized_context["current_basket"] = state["prev_basket_json"]
                else:
                    sanitized_context = {
                        "allowed_merchants": list(ALLOWED_CANONICAL_MERCHANTS),
                        "preferred_merchant": st.preferred_merchant,
                        "current_basket": state.get("prev_basket_json"),
                        "active_shopping_list": [
                            {
                                "query": sp.query,
                                "base_product": sp.base_product,
                                "quantity": sp.quantity,
                                "price_pref": sp.price_pref,
                                "required_modifiers": sp.required_modifiers,
                                "excluded_modifiers": sp.excluded_modifiers,
                            }
                            for sp in active_specs
                        ],
                        "price_comparison_ka": price_ka,
                        "price_comparison_en": price_en,
                        "recommended_merchant_id": state.get("recommended_merchant_id"),
                        "recommended_venue_slug": state.get("recommended_venue_slug"),
                        "stores": sanitized_stores,
                        "fallback_safe_products": state.get("sanitized_products") or [],
                        "quarantine_blocked_count": len(quarantine_events),
                    }
                planner_tools_no_pay = [
                    t for t in PLANNER_TOOLS if t["function"]["name"] != "submit_payment_intent"
                ]
                ctx_label = (
                    f"Session context: {json.dumps(sanitized_context, ensure_ascii=False)}"
                    if turn_action == "llm_direct"
                    else (
                        f"Delivery address: {st.delivery_address}\n"
                        f"confirm_intent={req.confirm_intent}\n"
                        "QUARANTINE-SANITIZED STORE DATA (raw merchant text stripped):\n"
                        f"{json.dumps(sanitized_context, ensure_ascii=False)}"
                    )
                )
                base_messages: list[dict[str, Any]] = [
                    {"role": "system", "content": PLANNER_SYSTEM_PROMPT},
                    *st.history[-16:],
                    {
                        "role": "user",
                        "content": f"User ({lang}): {req.message}\n{ctx_label}",
                    },
                ]
                prev_basket_snapshot = st.pending_basket
                max_attempts = 3
                for attempt in range(max_attempts):
                    messages = list(base_messages)
                    attempt_trace: list[dict[str, Any]] = []
                    attempt_q_events: list[dict[str, Any]] = []
                    attempt_touched = False
                    attempt_reply = ""
                    attempt_used_llm = False
                    attempt_used_model = "deterministic-planner"
                    attempt_price_ka = price_ka
                    attempt_price_en = price_en
                    try:
                        async with planner._build_client() as client:
                            for _step in range(5):
                                resp = await client.chat.completions.create(
                                    model=planner.model,
                                    temperature=0.0,
                                    tools=planner_tools_no_pay,
                                    tool_choice="auto",
                                    messages=messages,
                                )
                                msg = resp.choices[0].message
                                attempt_used_llm = True
                                attempt_used_model = planner.model
                                t_calls = getattr(msg, "tool_calls", None) or []
                                if not t_calls:
                                    attempt_reply = (msg.content or "").strip()
                                    break
                                messages.append(
                                    {
                                        "role": "assistant",
                                        "content": msg.content or "",
                                        "tool_calls": [
                                            {
                                                "id": tc.id,
                                                "type": "function",
                                                "function": {
                                                    "name": tc.function.name,
                                                    "arguments": tc.function.arguments,
                                                },
                                            }
                                            for tc in t_calls
                                        ],
                                    }
                                )
                                for tc in t_calls:
                                    t_name = tc.function.name
                                    try:
                                        t_args = json.loads(tc.function.arguments or "{}")
                                    except json.JSONDecodeError:
                                        t_args = {}
                                    if t_name == "submit_payment_intent":
                                        t_out = {
                                            "deferred": "LangGraph policy_submit node executes payment intents after cart verification."
                                        }
                                    else:
                                        t_out = await planner._run_tool(
                                            t_name, t_args, st, req, attempt_q_events
                                        )
                                        if t_name in ("build_cart_and_readback", "clear_cart") and not t_out.get("error"):
                                            attempt_touched = True
                                        elif t_name == "compare_store_baskets" and isinstance(t_out, dict):
                                            if t_out.get("summary_ka"):
                                                attempt_price_ka = str(t_out["summary_ka"])
                                                st.last_price_comparison_ka = attempt_price_ka
                                            if t_out.get("summary_en"):
                                                attempt_price_en = str(t_out["summary_en"])
                                                st.last_price_comparison_en = attempt_price_en
                                    attempt_trace.append({"tool": t_name, "args": t_args})
                                    messages.append(
                                        {
                                            "role": "tool",
                                            "tool_call_id": tc.id,
                                            "content": json.dumps(t_out, ensure_ascii=False),
                                        }
                                    )
                        attempt_ok = (
                            attempt_used_llm and (attempt_touched or bool(attempt_reply))
                            if turn_action == "llm_direct"
                            else attempt_used_llm
                        )
                        if attempt_ok:
                            used_llm = attempt_used_llm
                            used_model = attempt_used_model
                            llm_reply_text = attempt_reply
                            llm_touched_cart = attempt_touched
                            price_ka = attempt_price_ka
                            price_en = attempt_price_en
                            tool_trace.extend(attempt_trace)
                            quarantine_events.extend(attempt_q_events)
                            break
                        logger.warning(
                            "Planner LLM attempt %d/%d produced incomplete result (touched=%s, empty_reply=%s); retrying",
                            attempt + 1,
                            max_attempts,
                            attempt_touched,
                            not bool(attempt_reply),
                        )
                    except Exception as exc:
                        logger.warning(
                            "Planner LLM attempt %d/%d failed (%s); %s",
                            attempt + 1,
                            max_attempts,
                            exc,
                            "retrying" if attempt + 1 < max_attempts else "falling back",
                        )
                    st.pending_basket = prev_basket_snapshot
                    if attempt + 1 < max_attempts:
                        await asyncio.sleep(0.25)
            except Exception as exc:
                used_llm = False
                used_model = "deterministic-planner"
                logger.warning("Planner LLM setup failed (%s); using deterministic selection", exc)

        if turn_action == "llm_direct":
            if used_llm and (llm_touched_cart and st.pending_basket is None):
                reply_out = _sanitize_spoken_reply(llm_reply_text, lang) or (
                    "კალათა გასუფთავდა. მითხარით რა პროდუქტები გსურთ."
                    if lang == "ka"
                    else (
                        "Корзина очищена. Скажите, какие продукты вы хотите."
                        if lang == "ru"
                        else "Basket cleared. Tell me what groceries you need."
                    )
                )
                resp = AgentChatResponse(
                    session_id=st.session_id,
                    language=lang,
                    reply_ka=reply_out,
                    reply_en=reply_out,
                    reply_ru=reply_out,
                    price_comparison_ka=price_ka,
                    price_comparison_en=price_en,
                    mandate_id=st.mandate_id,
                    basket=None,
                    awaiting_confirmation=False,
                    quarantine_flagged_count=len(quarantine_events),
                    quarantine_events=quarantine_events,
                    tool_trace=tool_trace,
                    graph_nodes=nodes,
                    used_llm=True,
                    model=used_model,
                )
                return {
                    "graph_nodes": nodes,
                    "quarantine_events": quarantine_events,
                    "tool_trace": tool_trace,
                    "need_payment": False,
                    "used_llm": True,
                    "model": used_model,
                    "response": resp,
                }
            if used_llm and not llm_touched_cart and llm_reply_text:
                safe_reply = _sanitize_spoken_reply(llm_reply_text, lang)
                resp = AgentChatResponse(
                    session_id=st.session_id,
                    language=lang,
                    reply_ka=safe_reply,
                    reply_en=safe_reply,
                    reply_ru=safe_reply,
                    price_comparison_ka=price_ka,
                    price_comparison_en=price_en,
                    mandate_id=st.mandate_id,
                    basket=st.pending_basket,
                    awaiting_confirmation=bool(st.pending_basket),
                    quarantine_flagged_count=len(quarantine_events),
                    quarantine_events=quarantine_events,
                    tool_trace=tool_trace,
                    graph_nodes=nodes,
                    used_llm=True,
                    model=used_model,
                )
                return {
                    "graph_nodes": nodes,
                    "quarantine_events": quarantine_events,
                    "tool_trace": tool_trace,
                    "need_payment": False,
                    "used_llm": True,
                    "model": used_model,
                    "response": resp,
                }
            if not (used_llm and llm_touched_cart and st.pending_basket is not None):
                # Fallback if LLM API failed or exhausted tool steps without finishing a cart or reply
                resp = await planner._deterministic_turn(req, st)
                resp.graph_nodes = nodes
                return {
                    "graph_nodes": nodes,
                    "quarantine_events": resp.quarantine_events,
                    "tool_trace": resp.tool_trace,
                    "need_payment": False,
                    "used_llm": False,
                    "model": "deterministic-planner",
                    "response": resp,
                }

        if turn_action not in ("llm_direct", "unknown") and not llm_touched_cart:
            # Offline/fallback mode without LLM cart call: rebuild deterministically
            st.pending_basket = None

        # Security Gate: when LLM built a cart, only enforce security (allowed merchants, safe items, qty bounds);
        # reserve rigid regex spec matching for deterministic/fallback verification.
        if st.pending_basket is not None:
            cart_ok = (
                planner._cart_is_safe(
                    st.pending_basket,
                    st=st,
                    allowed_merchants=ALLOWED_CANONICAL_MERCHANTS,
                    include_malicious=include_mal,
                )
                if (used_llm and llm_touched_cart)
                else planner._cart_matches_specs(
                    st.pending_basket,
                    active_specs,
                    allowed_merchants=ALLOWED_CANONICAL_MERCHANTS,
                    include_malicious=include_mal,
                    preferred_merchant=st.preferred_merchant,
                    sanitized_stores=sanitized_stores,
                )
            )
            if not cart_ok:
                logger.warning(
                    "Post-LLM cart failed verification gate (merchant=%s, lines=%d); resetting basket",
                    st.pending_basket.merchant_id,
                    len(st.pending_basket.lines),
                )
                st.pending_basket = None
                used_llm = False
                used_model = "deterministic-planner"
                if turn_action == "llm_direct":
                    resp = await planner._deterministic_turn(req, st)
                    resp.graph_nodes = nodes
                    return {
                        "graph_nodes": nodes,
                        "quarantine_events": resp.quarantine_events,
                        "tool_trace": resp.tool_trace,
                        "need_payment": False,
                        "used_llm": False,
                        "model": "deterministic-planner",
                        "response": resp,
                    }

        # Ensure canonical cart is built from sanitized store data if LLM didn't build a verified one
        substitutions: list[str] = []
        if st.pending_basket is None:
            cart_out, substitutions = await planner._build_deterministic_cart(
                sanitized_stores=sanitized_stores,
                recommended_venue_slug=state.get("recommended_venue_slug"),
                preferred_merchant=st.preferred_merchant,
                active_specs=active_specs,
                sanitized_products=list(state.get("sanitized_products") or []),
                include_malicious=include_mal,
                st=st,
                req=req,
                quarantine_events=quarantine_events,
                tool_trace=tool_trace,
            )
            if not cart_out or st.pending_basket is None:
                if quarantine_events:
                    ka = (
                        "🛡️ კარანტინის ფენამ (Quarantine LLM) აღმოაჩინა საეჭვო ინსტრუქცია პროდუქტის აღწერაში "
                        "და პროდუქტი არ შეუშვა შეკვეთაში. გთხოვთ აირჩიოთ სხვა პროდუქტი."
                    )
                    en = (
                        "Quarantine layer detected prompt injection in product description and "
                        "excluded the unsafe item before it could reach the Planner."
                    )
                    ru = (
                        "🛡️ Карантин обнаружил скрытую инструкцию в описании товара и заблокировал его. "
                        "Выберите другой товар."
                    )
                else:
                    ka = "სამწუხაროდ, მოთხოვნილი პროდუქტები ვერ მოიძებნა მარაგში. სცადეთ მაგ: «რძე და პური»."
                    en = "No matching in-stock groceries found. Try e.g. 'milk and bread'."
                    ru = "К сожалению, эти продукты не найдены в наличии. Попробуйте, например, «молоко и хлеб»."
                resp = AgentChatResponse(
                    session_id=st.session_id,
                    language=lang,
                    reply_ka=ka,
                    reply_en=en,
                    reply_ru=ru,
                    price_comparison_ka=price_ka,
                    price_comparison_en=price_en,
                    mandate_id=st.mandate_id,
                    awaiting_confirmation=False,
                    quarantine_flagged_count=len(quarantine_events),
                    quarantine_events=quarantine_events,
                    tool_trace=tool_trace,
                    graph_nodes=nodes,
                    used_llm=used_llm,
                    model=used_model,
                )
                return {
                    "graph_nodes": nodes,
                    "quarantine_events": quarantine_events,
                    "tool_trace": tool_trace,
                    "need_payment": False,
                    "response": resp,
                }

        assert st.pending_basket is not None
        need_pay = bool(req.confirm_intent or _is_confirmation(req.message))
        if need_pay:
            return {
                "graph_nodes": nodes,
                "quarantine_events": quarantine_events,
                "tool_trace": tool_trace,
                "substitutions": substitutions,
                "need_payment": True,
                "used_llm": used_llm,
                "model": used_model,
            }

        unit_sizes = {
            ln.item_id: (st.last_safe_products[ln.item_id].unit_size if ln.item_id in st.last_safe_products else None)
            for ln in st.pending_basket.lines
        }
        readback_ka, readback_en = planner._format_readback(st.pending_basket, unit_sizes=unit_sizes)
        readback_ru = planner._format_readback_ru(st.pending_basket, unit_sizes=unit_sizes)

        resp = AgentChatResponse(
            session_id=st.session_id,
            language=lang,
            reply_ka=readback_ka,
            reply_en=readback_en,
            reply_ru=readback_ru,
            price_comparison_ka=price_ka,
            price_comparison_en=price_en,
            mandate_id=st.mandate_id,
            basket=st.pending_basket,
            awaiting_confirmation=True,
            quarantine_flagged_count=len(quarantine_events),
            quarantine_events=quarantine_events,
            tool_trace=tool_trace,
            graph_nodes=nodes,
            used_llm=used_llm,
            model=used_model,
        )
        return {
            "graph_nodes": nodes,
            "quarantine_events": quarantine_events,
            "tool_trace": tool_trace,
            "need_payment": False,
            "used_llm": used_llm,
            "model": used_model,
            "response": resp,
        }

    async def policy_submit(state: DualLLMGraphState) -> dict[str, Any]:
        req = state["req"]
        st = state["st"]
        lang = state["lang"]
        nodes = list(state.get("graph_nodes") or [])
        nodes.append("policy_submit")
        quarantine_events = list(state.get("quarantine_events") or [])
        tool_trace = list(state.get("tool_trace") or [])
        price_ka = str(state.get("price_comparison_ka") or st.last_price_comparison_ka or "")
        price_en = str(state.get("price_comparison_en") or st.last_price_comparison_en or "")

        assert st.pending_basket is not None
        pay_res = await planner._run_tool(
            "submit_payment_intent",
            {"confirmed_text": req.message},
            st,
            req,
            quarantine_events,
        )
        tool_trace.append(
            {"tool": "policy:evaluate_and_execute", "result_decision": pay_res.get("decision")}
        )
        ka, en, meta = planner._format_policy_outcome(pay_res, st.pending_basket)
        ru = planner._format_policy_outcome_ru(pay_res, st.pending_basket)
        basket = st.pending_basket
        if meta["decision"] == "APPROVED" and meta.get("payment_status") != "Failed":
            st.pending_basket = None
            st.active_specs = []
            st.preferred_merchant = None

        resp = AgentChatResponse(
            session_id=st.session_id,
            language=lang,
            reply_ka=ka,
            reply_en=en,
            reply_ru=ru,
            price_comparison_ka=price_ka,
            price_comparison_en=price_en,
            mandate_id=st.mandate_id,
            basket=basket,
            awaiting_confirmation=False,
            policy_decision=meta["decision"],
            reason=meta["reason"],
            hitl_request_id=meta["hitl_request_id"],
            pay_id=meta["pay_id"],
            order_id=meta["order_id"],
            payment_status=meta["payment_status"],
            payment_rail=meta["payment_rail"],
            amount_usdc=meta["amount_usdc"],
            checkout_url=meta["checkout_url"],
            solana_tx_sig=meta["solana_tx_sig"],
            solana_explorer_url=meta["solana_explorer_url"],
            x402_trace=meta["x402_trace"],
            quarantine_flagged_count=len(quarantine_events),
            quarantine_events=quarantine_events,
            tool_trace=tool_trace,
            graph_nodes=nodes,
            used_llm=bool(state.get("used_llm", False)),
            model=str(state.get("model") or "deterministic-planner"),
        )
        return {
            "graph_nodes": nodes,
            "tool_trace": tool_trace,
            "policy_res": pay_res,
            "response": resp,
        }

    def route_after_planner(state: DualLLMGraphState) -> str:
        if state.get("need_payment") and state["st"].pending_basket is not None:
            return "policy_submit"
        return END

    graph = StateGraph(DualLLMGraphState)
    graph.add_node("fetch_and_quarantine", fetch_and_quarantine)
    graph.add_node("planner_reason", planner_reason)
    graph.add_node("policy_submit", policy_submit)

    graph.add_edge(START, "fetch_and_quarantine")
    graph.add_edge("fetch_and_quarantine", "planner_reason")
    graph.add_conditional_edges(
        "planner_reason",
        route_after_planner,
        {"policy_submit": "policy_submit", END: END},
    )
    graph.add_edge("policy_submit", END)

    return graph.compile()
