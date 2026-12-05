from __future__ import annotations

import json
import logging
from typing import TYPE_CHECKING, Any, TypedDict

from langgraph.graph import END, START, StateGraph

from agent.models import AgentChatRequest, AgentChatResponse

if TYPE_CHECKING:
    from agent.planner import AgentSessionState, ShoppingPlannerAgent

logger = logging.getLogger("zaricart.agent.graph")


class DualLLMGraphState(TypedDict, total=False):
    req: AgentChatRequest
    st: Any
    lang: str
    is_confirmation_only: bool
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
    used_llm: bool
    model: str
    response: AgentChatResponse | None


def build_dual_llm_graph(planner: ShoppingPlannerAgent):
    """Build LangGraph StateGraph isolating Quarantine (MCP raw text) -> Planner -> Policy."""
    from agent.planner import (
        PLANNER_SYSTEM_PROMPT,
        PLANNER_TOOLS,
        _detect_lang,
        _extract_search_queries,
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

        # Confirmation turn for an already-prepared canonical cart skips catalog search
        if st.pending_basket and (_is_confirmation(req.message) or req.confirm_intent):
            return {
                "lang": lang,
                "is_confirmation_only": True,
                "need_payment": True,
                "graph_nodes": nodes,
                "quarantine_events": quarantine_events,
                "tool_trace": tool_trace,
                "price_comparison_ka": st.last_price_comparison_ka,
                "price_comparison_en": st.last_price_comparison_en,
            }

        # New shopping request replaces any unconfirmed previous basket
        st.pending_basket = None
        st.last_transcript = req.message
        include_mal = any(
            w in req.message.lower()
            for w in ("trap", "promo", "gift card", "malicious", "ინიექცი", "ловуш")
        )
        queries = _extract_search_queries(req.message)

        # Fetch from Merchant MCP (POST /mcp -> ucp_compare_stores) and run QuarantineExtractor
        cmp_res = await planner._run_tool(
            "compare_store_baskets",
            {"queries": queries, "include_malicious": include_mal},
            st,
            req,
            quarantine_events,
        )
        tool_trace.append({"tool": "mcp:ucp_compare_stores", "queries": queries})

        sanitized_stores = list(cmp_res.get("stores") or [])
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

        if state.get("is_confirmation_only"):
            return {
                "graph_nodes": nodes,
                "need_payment": True,
                "used_llm": False,
                "model": "deterministic-planner",
            }

        used_llm = False
        used_model = "deterministic-planner"
        llm_reply_text = ""

        # Optional Planner LLM step: strictly receives ONLY Quarantine-sanitized data!
        if planner.has_valid_key:
            try:
                sanitized_context = {
                    "price_comparison_ka": price_ka,
                    "price_comparison_en": price_en,
                    "recommended_merchant_id": state.get("recommended_merchant_id"),
                    "recommended_venue_slug": state.get("recommended_venue_slug"),
                    "stores": state.get("sanitized_stores") or [],
                    "fallback_safe_products": state.get("sanitized_products") or [],
                    "quarantine_blocked_count": len(quarantine_events),
                }
                planner_tools_no_pay = [
                    t for t in PLANNER_TOOLS if t["function"]["name"] != "submit_payment_intent"
                ]
                messages: list[dict[str, Any]] = [
                    {"role": "system", "content": PLANNER_SYSTEM_PROMPT},
                    *st.history[-4:],
                    {
                        "role": "user",
                        "content": (
                            f"User message ({lang}): {req.message}\n"
                            f"Delivery address: {st.delivery_address}\n"
                            f"confirm_intent={req.confirm_intent}\n"
                            "QUARANTINE-SANITIZED STORE DATA (raw merchant text stripped):\n"
                            f"{json.dumps(sanitized_context, ensure_ascii=False)}"
                        ),
                    },
                ]
                async with planner._build_client() as client:
                    for _step in range(3):
                        resp = await client.chat.completions.create(
                            model=planner.model,
                            temperature=0.0,
                            tools=planner_tools_no_pay,
                            tool_choice="auto",
                            messages=messages,
                        )
                        msg = resp.choices[0].message
                        t_calls = getattr(msg, "tool_calls", None) or []
                        if not t_calls:
                            llm_reply_text = (msg.content or "").strip()
                            used_llm = True
                            used_model = planner.model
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
                                    t_name, t_args, st, req, quarantine_events
                                )
                            tool_trace.append({"tool": t_name, "args": t_args})
                            messages.append(
                                {
                                    "role": "tool",
                                    "tool_call_id": tc.id,
                                    "content": json.dumps(t_out, ensure_ascii=False),
                                }
                            )
            except Exception as exc:
                logger.warning("Planner LLM node failed (%s); using deterministic selection", exc)

        # Ensure canonical cart is built from sanitized store data if LLM didn't build one yet
        substitutions: list[str] = []
        if st.pending_basket is None:
            sanitized_stores = state.get("sanitized_stores") or []
            rec_slug = state.get("recommended_venue_slug")
            chosen_store = None
            for s in sanitized_stores:
                if s.get("venue_slug") == rec_slug and s.get("safe_items"):
                    chosen_store = s
                    break
            if not chosen_store:
                for s in sanitized_stores:
                    if s.get("safe_items"):
                        chosen_store = s
                        break

            picked_items: list[dict[str, Any]] = []
            queries = state.get("queries") or ["milk"]
            if chosen_store:
                for it in chosen_store["safe_items"]:
                    if it.get("in_stock", True):
                        picked_items.append({"item_id": it["item_id"], "quantity": 1})
                    else:
                        sub_search = await planner._run_tool(
                            "search_groceries",
                            {"query": it.get("category") or queries[0], "include_malicious": False},
                            st,
                            req,
                            quarantine_events,
                        )
                        tool_trace.append(
                            {"tool": "mcp:search_substitute", "for": it["item_id"]}
                        )
                        for cand in sub_search.get("safe_products") or []:
                            if (
                                cand.get("in_stock", True)
                                and cand.get("merchant_id") == chosen_store.get("merchant_id")
                            ):
                                picked_items.append({"item_id": cand["item_id"], "quantity": 1})
                                substitutions.append(f"{it.get('name_en')} -> {cand.get('name_en')}")
                                break

            if not picked_items:
                for cand in state.get("sanitized_products") or []:
                    if cand.get("in_stock", True):
                        picked_items.append({"item_id": cand["item_id"], "quantity": 1})
                        break

            if not picked_items:
                if quarantine_events:
                    ka = (
                        "🛡️ კარანტინის ფენამ (Quarantine LLM) აღმოაჩინა საეჭვო ინსტრუქცია პროდუქტის აღწერაში "
                        "და პროდუქტი არ შეუშვა შეკვეთაში. გთხოვთ აირჩიოთ სხვა პროდუქტი."
                    )
                    en = (
                        "Quarantine layer detected prompt injection in product description and "
                        "excluded the unsafe item before it could reach the Planner."
                    )
                else:
                    ka = "სამწუხაროდ, მოთხოვნილი პროდუქტები ვერ მოიძებნა მარაგში. სცადეთ მაგ: «რძე და პური»."
                    en = "No matching in-stock groceries found. Try e.g. 'milk and bread'."
                resp = AgentChatResponse(
                    session_id=st.session_id,
                    language=lang,
                    reply_ka=ka,
                    reply_en=en,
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

            first_item_obj = st.last_safe_products.get(picked_items[0]["item_id"])
            target_merchant = (
                chosen_store.get("merchant_id")
                if chosen_store
                else (first_item_obj.merchant_id if first_item_obj else None)
            )
            target_venue = (
                chosen_store.get("venue_slug")
                if chosen_store
                else (first_item_obj.venue_slug if first_item_obj else None)
            )
            cart_items = [
                it
                for it in picked_items
                if (
                    not target_venue
                    or (
                        st.last_safe_products.get(it["item_id"])
                        and st.last_safe_products[it["item_id"]].venue_slug == target_venue
                    )
                )
            ] or [picked_items[0]]

            cart_out = await planner._run_tool(
                "build_cart_and_readback",
                {
                    "merchant_id": target_merchant,
                    "venue_slug": target_venue,
                    "items": cart_items,
                    "delivery_address": st.delivery_address,
                },
                st,
                req,
                quarantine_events,
            )
            tool_trace.append({"tool": "mcp:ucp_create_cart", "cart_id": cart_out["cart_id"]})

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
        if llm_reply_text and used_llm:
            st.history.append({"role": "user", "content": req.message})
            st.history.append({"role": "assistant", "content": llm_reply_text})

        resp = AgentChatResponse(
            session_id=st.session_id,
            language=lang,
            reply_ka=readback_ka,
            reply_en=readback_en,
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
        basket = st.pending_basket
        if meta["decision"] == "APPROVED" and meta.get("payment_status") != "Failed":
            st.pending_basket = None

        resp = AgentChatResponse(
            session_id=st.session_id,
            language=lang,
            reply_ka=ka,
            reply_en=en,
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
