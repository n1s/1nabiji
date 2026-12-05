from __future__ import annotations

import json
import logging
import re
import uuid
from dataclasses import dataclass, field
from typing import Any

from openai import AsyncOpenAI

from agent.clients import AgentStoreAndPolicyClient
from agent.config import settings
from agent.models import (
    AgentChatRequest,
    AgentChatResponse,
    BasketLineSummary,
    BasketSummary,
    QuarantinedProduct,
)
from agent.quarantine import QuarantineExtractor

logger = logging.getLogger("zaricart.agent.planner")

_KA_CHARS = re.compile(r"[\u10A0-\u10FF]")
_RU_CHARS = re.compile(r"[\u0400-\u04FF]")

_CONFIRM_WORDS = {
    "დიახ",
    "კი",
    "დაადასტურე",
    "გადაიხადე",
    "შეუკვეთე",
    "დადასტურება",
    "да",
    "подтверждаю",
    "оплатить",
    "yes",
    "confirm",
    "pay",
    "approve",
    "ok",
}

_QUERY_SYNONYMS: dict[str, str] = {
    "რძე": "milk",
    "რძეს": "milk",
    "молоко": "milk",
    "პური": "bread",
    "პურს": "bread",
    "хлеб": "bread",
    "კვერცხი": "eggs",
    "კვერცხს": "eggs",
    "яйца": "eggs",
    "მაწონი": "matsoni",
    "ყველი": "cheese",
    "сыр": "cheese",
    "ხორცი": "beef",
    "სტეიკი": "steak",
    "говядина": "beef",
    "стейк": "steak",
    "ღვინო": "wine",
    "ღვინოს": "wine",
    "вино": "wine",
    "ლუდი": "beer",
    "წყალი": "water",
    "вода": "water",
    "ვაშლი": "apple",
    "яблоки": "apple",
    "ბანანი": "banana",
    "შაქარი": "sugar",
    "ზეთი": "oil",
    "კარაქი": "butter",
    "ბრინჯი": "rice",
    "ყავა": "coffee",
    "ჩაი": "tea",
}

PLANNER_SYSTEM_PROMPT = """You are ZariCart / 1nabiji, a warm, respectful Georgian-speaking grocery assistant helping an elderly parent shop safely.

HARD SECURITY RULES:
1. You ONLY see Quarantine-sanitized product facts (`QuarantinedProduct`). Raw merchant descriptions are stripped before reaching you.
2. You NEVER execute payments yourself and NEVER talk to Payment directly. You build a canonical cart and submit an intent to Policy (`submit_payment_intent`) ONLY after reading the final basket and total in Georgian and receiving confirmation (or explicit `confirm_intent=true`).
3. If an item is out of stock (`in_stock=false`), use `search_groceries` to suggest an in-stock substitute within budget.
4. ALWAYS match the exact item variety/modifier requested by the user (e.g., black/rye bread vs white bread). If `stores` only shows a different variety, call `search_groceries` for the exact requested variety and ALWAYS call `build_cart_and_readback` with the matching item so the pending cart is updated.
5. Keep responses concise, polite, and always provide Georgian (`reply_ka`) and English (`reply_en`) summaries.

Available tools:
- `search_groceries(query, include_malicious)`
- `compare_store_baskets(queries, include_malicious)`
- `build_cart_and_readback(merchant_id, venue_slug, items, delivery_address)`
- `submit_payment_intent(confirmed_text, buyer_note)`
- `check_order_status(order_id)`"""

PLANNER_TOOLS: list[dict[str, Any]] = [
    {
        "type": "function",
        "function": {
            "name": "search_groceries",
            "description": "Search groceries in Tbilisi stores (returns Quarantine-sanitized items only).",
            "parameters": {
                "type": "object",
                "properties": {
                    "query": {"type": "string"},
                    "include_malicious": {"type": "boolean", "default": False},
                },
                "required": ["query"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "compare_store_baskets",
            "description": "Compare prices across Carrefour, Goodwill, Agrohub, and 2Nabiji for a list of grocery queries.",
            "parameters": {
                "type": "object",
                "properties": {
                    "queries": {"type": "array", "items": {"type": "string"}},
                    "include_malicious": {"type": "boolean", "default": False},
                },
                "required": ["queries"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "build_cart_and_readback",
            "description": "Create canonical Merchant UCP cart and return Georgian read-back summary before payment intent.",
            "parameters": {
                "type": "object",
                "properties": {
                    "merchant_id": {"type": "string"},
                    "venue_slug": {"type": "string"},
                    "items": {
                        "type": "array",
                        "items": {
                            "type": "object",
                            "properties": {
                                "item_id": {"type": "string"},
                                "quantity": {"type": "integer", "default": 1},
                            },
                            "required": ["item_id"],
                        },
                    },
                },
                "required": ["items"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "submit_payment_intent",
            "description": "Submit confirmed cart to independent Policy/Guard service (never calls payment directly).",
            "parameters": {
                "type": "object",
                "properties": {
                    "confirmed_text": {"type": "string", "default": "დიახ"},
                    "buyer_note": {"type": "string", "default": ""},
                },
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "check_order_status",
            "description": "Check canonical Merchant UCP order status.",
            "parameters": {
                "type": "object",
                "properties": {"order_id": {"type": "string"}},
                "required": ["order_id"],
            },
        },
    },
]


def _detect_lang(text: str, preferred: str) -> str:
    if preferred != "auto":
        return preferred
    if _KA_CHARS.search(text):
        return "ka"
    if _RU_CHARS.search(text):
        return "ru"
    return "en"


def _is_confirmation(text: str) -> bool:
    low = (text or "").strip().lower()
    if not low:
        return False
    tokens = re.findall(r"[\w\u10A0-\u10FF]+", low)
    if len(tokens) <= 4 and any(t in _CONFIRM_WORDS for t in tokens):
        return True
    return any(phrase in low for phrase in ("დიახ", "დაადასტურ", "გადაიხად", "confirm order", "подтверждаю"))


def _extract_search_queries(message: str) -> list[str]:
    low = re.sub(r"[\u200b-\u200d\ufeff]", "", (message or "")).lower().replace("ё", "е")
    found: list[str] = []

    has_bread = any(w in low for w in ("bread", "პურ", "хлеб", "батон", "ლავაშ", "lavash", "ბაგეტ", "baguette"))
    if has_bread:
        if any(w in low for w in ("rye", "wholegrain", "whole grain", "bran", "borodino", "ჭვავ", "ცეხვილ", "ქატო", "ბოროდინ", "ржан", "бородин", "цельнозерн", "отруб")):
            found.append("rye bread")
        elif any(w in low for w in ("black", "dark", "brown", "შავ", "черн", "темн")):
            found.append("black bread")
        elif any(w in low for w in ("white", "თეთრ", "бел")):
            found.append("white bread")
        elif any(w in low for w in ("toast", "ტოსტ", "тост")):
            found.append("toast bread")

    if any(w in low for w in ("sour cream", "არაჟ", "სმეტან", "сметан")):
        found.append("sour cream")
    if any(w in low for w in ("cottage cheese", "ხაჭო", "творог")):
        found.append("cottage cheese")
    if any(w in low for w in ("olive oil", "ზეითუნ", "оливк")):
        found.append("olive oil")
    if any(w in low for w in ("sparkling water", "გაზიან", "газир")):
        found.append("sparkling water")
    if any(w in low for w in ("tea", "ჩაი", "чай")):
        if any(w in low for w in ("green", "მწვანე", "зелен")):
            found.append("green tea")
        elif any(w in low for w in ("black", "შავ", "черн")):
            found.append("black tea")
    if any(w in low for w in ("skim milk", "low fat milk", "low-fat milk", "უცხიმო რძე", "обезжир")):
        found.append("skim milk")
    if any(w in low for w in ("chicken", "ქათმ", "ქათამ", "кури")):
        if any(w in low for w in ("fillet", "breast", "ფილე", "მკერდ", "филе", "груд")):
            found.append("chicken fillet")

    covered_bases = {q.split()[-1] for q in found if " " in q}

    for k, en_term in _QUERY_SYNONYMS.items():
        if en_term in covered_bases:
            continue
        if k in low and en_term not in found:
            found.append(en_term)
    for en_word in (
        "milk",
        "bread",
        "eggs",
        "cheese",
        "matsoni",
        "yogurt",
        "kefir",
        "beef",
        "steak",
        "chicken",
        "pork",
        "fish",
        "wine",
        "beer",
        "water",
        "apple",
        "banana",
        "tomato",
        "potato",
        "cucumber",
        "onion",
        "garlic",
        "sugar",
        "salt",
        "oil",
        "butter",
        "rice",
        "buckwheat",
        "pasta",
        "flour",
        "chocolate",
        "coffee",
        "tea",
        "gift card",
        "promo",
    ):
        if en_word in covered_bases:
            continue
        if en_word in low and en_word not in found:
            found.append(en_word)
    if not found:
        # fallback: split clean non-stop words
        stop = {
            "want", "wand", "please", "order", "buy", "need", "give", "cheapest", "chipest", "more", "some", "with",
            "მინდა", "გთხოვთ", "შეუკვეთე", "იაფი", "ყველაზე", "хочу", "купить", "пожалуйста", "дешевый",
        }
        words = [w for w in re.findall(r"[a-zA-Z\u10A0-\u10FF\u0400-\u04FF]{3,}", low) if w not in stop]
        found = words[:3] or ["milk"]
    return found[:4]


@dataclass
class AgentSessionState:
    session_id: str
    mandate_id: str | None = None
    delivery_address: str = "Tbilisi, Rustaveli Ave 12"
    history: list[dict[str, Any]] = field(default_factory=list)
    last_safe_products: dict[str, QuarantinedProduct] = field(default_factory=dict)
    pending_basket: BasketSummary | None = None
    last_transcript: str = ""
    last_order_id: str | None = None
    last_price_comparison_ka: str = ""
    last_price_comparison_en: str = ""


class ShoppingPlannerAgent:
    """Stage 5 Georgian Shopping Agent with Dual-LLM Quarantine in LangGraph & zero direct payment access."""

    def __init__(
        self,
        *,
        clients: AgentStoreAndPolicyClient | None = None,
        quarantine: QuarantineExtractor | None = None,
        api_key: str | None = None,
        base_url: str | None = None,
        model: str | None = None,
        llm_profile: str | None = None,
        use_llm: bool = True,
    ) -> None:
        self.clients = clients or AgentStoreAndPolicyClient()
        self.quarantine = quarantine or QuarantineExtractor(
            api_key=api_key, base_url=base_url, model=model, use_llm=use_llm
        )
        self.llm_profile = (llm_profile or settings.llm_profile).strip().lower()
        self.api_key = (api_key if api_key is not None else settings.openai_api_key).strip()
        self.base_url = (base_url if base_url is not None else settings.openai_base_url).strip()
        self.model = (model if model is not None else settings.llm_model).strip() or "qwen/qwen3.8-27b"
        self.use_llm = use_llm
        self.sessions: dict[str, AgentSessionState] = {}
        self._graph = None

    @property
    def has_valid_key(self) -> bool:
        if not self.api_key or not self.use_llm:
            return False
        low = self.api_key.lower()
        return not any(b in low for b in ("placeholder", "changeme", "your_key", "your-api-key"))

    def configure_llm(
        self,
        *,
        llm_profile: str | None = None,
        api_key: str | None = None,
        base_url: str | None = None,
        model: str | None = None,
        use_llm: bool | None = None,
    ) -> None:
        if llm_profile is not None:
            self.llm_profile = llm_profile.strip().lower()
        if api_key is not None:
            self.api_key = api_key.strip()
        if base_url is not None:
            self.base_url = base_url.strip()
        if model is not None:
            self.model = model.strip() or self.model
        if use_llm is not None:
            self.use_llm = use_llm
        self.quarantine.configure_llm(
            api_key=api_key, base_url=base_url, model=model, use_llm=use_llm
        )

    def _get_graph(self):
        if self._graph is None:
            from agent.graph import build_dual_llm_graph

            self._graph = build_dual_llm_graph(self)
        return self._graph

    def _build_client(self) -> AsyncOpenAI:
        kw: dict[str, Any] = {
            "api_key": self.api_key,
            "timeout": settings.llm_timeout_sec,
        }
        if self.base_url:
            kw["base_url"] = self.base_url
        return AsyncOpenAI(**kw)

    def _get_session(self, session_id: str, req: AgentChatRequest) -> AgentSessionState:
        st = self.sessions.get(session_id)
        if not st:
            st = AgentSessionState(session_id=session_id)
            self.sessions[session_id] = st
        if req.mandate_id:
            st.mandate_id = req.mandate_id
        if req.delivery_address:
            st.delivery_address = req.delivery_address
        return st

    async def _ensure_mandate(
        self, st: AgentSessionState, preferred_rail: str | None = None
    ) -> str:
        if st.mandate_id:
            existing = await self.clients.get_mandate(st.mandate_id)
            if existing:
                if not preferred_rail or existing.get("payment_rail") == preferred_rail:
                    return st.mandate_id
        rail = preferred_rail or "tbc_sandbox_gel"
        created = await self.clients.create_mandate(
            {
                "principal": "child_abroad_nika",
                "beneficiary": "parent_tbilisi_nino",
                "payment_rail": rail,
                "daily_limit_gel": 60.0,
                "per_order_auto_limit_gel": 40.0,
                "auto_refund_limit_gel": 25.0,
                "max_orders_per_day": 5,
                "delivery_address": st.delivery_address,
            }
        )
        st.mandate_id = created["mandate_id"]
        return st.mandate_id

    @staticmethod
    def _basket_from_cart_mandate(cm: dict[str, Any]) -> BasketSummary:
        lines: list[BasketLineSummary] = []
        for ln in cm.get("items") or []:
            nm = ln.get("name") or {}
            lines.append(
                BasketLineSummary(
                    item_id=str(ln.get("item_id") or ""),
                    name_ka=str(nm.get("ka") or nm.get("en") or ln.get("item_id") or ""),
                    name_en=str(nm.get("en") or nm.get("ka") or ln.get("item_id") or ""),
                    quantity=int(ln.get("quantity") or 1),
                    unit_price_gel=float(ln.get("unit_price_gel") or 0.0),
                    line_total_gel=float(ln.get("line_total_gel") or 0.0),
                    category=str(ln.get("category") or "grocery"),
                    merchant_id=str(ln.get("merchant_id") or cm.get("merchant_id") or ""),
                    venue_slug=str(ln.get("venue_slug") or cm.get("venue_slug") or ""),
                )
            )
        return BasketSummary(
            cart_id=str(cm["cart_id"]),
            cart_hash=str(cm["cart_hash"]),
            merchant_id=str(cm["merchant_id"]),
            venue_slug=str(cm["venue_slug"]),
            venue_name=str(cm.get("venue_name") or cm["venue_slug"]),
            subtotal_gel=float(cm.get("subtotal_gel") or 0.0),
            delivery_fee_gel=float(cm.get("delivery_fee_gel") or 0.0),
            total_gel=float(cm.get("total_gel") or 0.0),
            delivery_address=str(cm.get("delivery_address") or ""),
            lines=lines,
        )

    @staticmethod
    def _clean_product_label(raw_name: str, *, unit_size: str | None = None, lang: str = "ka") -> str:
        text = re.sub(r"[\u200b-\u200d\ufeff]+", "", (raw_name or "")).replace("\xa0", " ").strip()
        if not text:
            return ""
        # Strip barcode tokens like "4860111950016 / " or "/4860051007092"
        parts = [p.strip() for p in text.split("/") if p.strip()]
        clean_parts: list[str] = []
        for p in parts:
            # Remove standalone 8-14 digit EAN/UPC codes
            p2 = re.sub(r"\b\d{8,14}\b", "", p).strip(" -–|,/")
            if p2:
                clean_parts.append(p2)
        if clean_parts:
            if len(clean_parts) > 1:
                if lang == "ka":
                    ka_parts = [p for p in clean_parts if _KA_CHARS.search(p)]
                    text = ka_parts[0] if ka_parts else clean_parts[0]
                else:
                    non_ka = [p for p in clean_parts if not _KA_CHARS.search(p)]
                    text = non_ka[0] if non_ka else clean_parts[0]
            else:
                text = clean_parts[0]
        else:
            text = re.sub(r"\b\d{8,14}\b", "", text).strip(" -–|,/")

        text = re.sub(r"\s{2,}", " ", text).strip()

        has_explicit_unit = bool(
            re.search(r"\d\s*(?:g|gr|kg|ml|l|pcs?|pc|გ|გრ|კგ|მლ|ლ|ც)(?:\b|$)", text, re.IGNORECASE)
        )
        trailing_num = re.search(r"(?:^|\s)(\d{2,4})$", text) if "%" not in text else None

        if not has_explicit_unit and trailing_num and 50 <= int(trailing_num.group(1)) <= 2000:
            suffix = "გ" if lang == "ka" else "g"
            text = f"{text}{suffix}"
        elif not has_explicit_unit and unit_size:
            clean_unit = re.sub(r"[\u200b-\u200d\ufeff]+", "", unit_size).strip()
            if clean_unit and clean_unit.lower() not in text.lower():
                text = f"{text} {clean_unit}"

        # Tidy "1l" / "450 გრ" / "450 g" -> "450g" or "450გ"
        if lang == "ka":
            text = re.sub(r"(\d)\s*[lL]\b", r"\1ლ", text)
            text = re.sub(r"(\d)\s*(?:gr?|გრ?)\b", r"\1გ", text, flags=re.IGNORECASE)
            text = re.sub(r"(\d)\s*g(?:\b|$)", r"\1გ", text, flags=re.IGNORECASE)
        else:
            text = re.sub(r"(\d)\s*[lLლ]\b", r"\1L", text)
            text = re.sub(r"(\d)\s*(?:gr|გ|გრ)\b", r"\1g", text, flags=re.IGNORECASE)
            text = re.sub(r"(\d)\s+g(?:\b|$)", r"\1g", text, flags=re.IGNORECASE)
        return text

    @staticmethod
    def _format_readback(
        basket: BasketSummary,
        unit_sizes: dict[str, str | None] | None = None,
    ) -> tuple[str, str]:
        sizes = unit_sizes or {}
        parts_ka = [
            f"{ShoppingPlannerAgent._clean_product_label(ln.name_ka or ln.name_en, unit_size=sizes.get(ln.item_id), lang='ka')} x{ln.quantity}"
            for ln in basket.lines
        ]
        parts_en = [
            f"{ShoppingPlannerAgent._clean_product_label(ln.name_en or ln.name_ka, unit_size=sizes.get(ln.item_id), lang='en')} x{ln.quantity}"
            for ln in basket.lines
        ]
        food_label_ka = f"{basket.subtotal_gel:.2f} ₾"
        food_label_en = f"{basket.subtotal_gel:.2f} GEL"
        deliv_label_ka = f"{basket.delivery_fee_gel:.2f} ₾"
        deliv_label_en = f"{basket.delivery_fee_gel:.2f} GEL"

        if len(basket.lines) == 1:
            ka = (
                f"{basket.venue_name}: {parts_ka[0]} — {food_label_ka}, "
                f"მიტანა {deliv_label_ka}. დავადასტურო?"
            )
            en = (
                f"{basket.venue_name}: {parts_en[0]} — {food_label_en}, "
                f"delivery {deliv_label_en}. Approve?"
            )
        else:
            ka = (
                f"{basket.venue_name}: {', '.join(parts_ka)} — "
                f"საკვები {food_label_ka}, მიტანა {deliv_label_ka}. დავადასტურო?"
            )
            en = (
                f"{basket.venue_name}: {', '.join(parts_en)} — "
                f"food {food_label_en}, delivery {deliv_label_en}. Approve?"
            )
        return ka, en

    @staticmethod
    def _format_policy_outcome(
        policy_res: dict[str, Any], basket: BasketSummary
    ) -> tuple[str, str, dict[str, Any]]:
        decision = str(policy_res.get("decision") or "BLOCKED")
        guard_resp = policy_res.get("guard_response") or policy_res
        pay = policy_res.get("payment") or {}
        reason = str(policy_res.get("reason") or guard_resp.get("reason") or "")
        hitl_id = guard_resp.get("hitl_request_id") or policy_res.get("hitl_request_id")
        pay_id = pay.get("pay_id")
        pay_status = pay.get("status")
        payment_rail = pay.get("payment_rail")
        amount_usdc = pay.get("amount_usdc")
        solana_tx_sig = pay.get("solana_tx_sig")
        solana_explorer_url = pay.get("solana_explorer_url")
        x402_trace = pay.get("x402_trace") or []
        checkout_url = pay.get("checkout_url")
        order_id = ((pay.get("merchant_checkout") or {}).get("order_id")) or pay.get("order_id")

        if decision == "APPROVED":
            if pay_status == "Succeeded":
                if payment_rail == "solana_x402_escrow":
                    usdc_str = f"{float(amount_usdc):.2f}" if amount_usdc is not None else "?"
                    ka = f"✅ გადახდილია: {basket.total_gel:.2f} ₾ ({usdc_str} USDC, Solana)."
                    en = f"✅ Paid: {basket.total_gel:.2f} GEL ({usdc_str} USDC via Solana)."
                else:
                    ka = f"✅ გადახდილია: {basket.total_gel:.2f} ₾."
                    en = f"✅ Paid: {basket.total_gel:.2f} GEL."
            elif pay_status == "Processing" and checkout_url:
                ka = f"⏳ დადასტურდა ({basket.total_gel:.2f} ₾). დაასრულეთ გადახდა ბმულით."
                en = f"⏳ Approved ({basket.total_gel:.2f} GEL). Complete checkout via link."
            elif pay_status == "Failed":
                err_code = pay.get("bank_error_code") or "bank_declined"
                if payment_rail == "solana_x402_escrow":
                    ka = f"⚠️ Solana გადახდა ვერ შესრულდა ({err_code})."
                    en = f"⚠️ Solana payment failed ({err_code})."
                else:
                    ka = f"⚠️ ბანკმა გადახდა უარყო ({err_code})."
                    en = f"⚠️ Bank declined payment ({err_code})."
            else:
                ka = f"✅ შეკვეთა დადასტურდა ({basket.total_gel:.2f} ₾)."
                en = f"✅ Order approved ({basket.total_gel:.2f} GEL)."
        elif decision == "HITL_REQUIRED":
            ka = f"🟡 {basket.total_gel:.2f} ₾ > ლიმიტი. გაეგზავნა ოჯახს (/approve)."
            en = f"🟡 {basket.total_gel:.2f} GEL exceeds limit. Sent to family (/approve)."
        else:
            ka = f"🛡️ დაბლოკილია (Guard): {reason}"
            en = f"🛡️ Blocked by Guard: {reason}"

        meta = {
            "decision": decision,
            "reason": reason,
            "hitl_request_id": hitl_id,
            "pay_id": pay_id,
            "order_id": order_id,
            "payment_status": pay_status,
            "payment_rail": payment_rail,
            "amount_usdc": amount_usdc,
            "solana_tx_sig": solana_tx_sig,
            "solana_explorer_url": solana_explorer_url,
            "x402_trace": x402_trace,
            "checkout_url": checkout_url,
        }
        return ka, en, meta

    async def _run_tool(
        self,
        name: str,
        args: dict[str, Any],
        st: AgentSessionState,
        req: AgentChatRequest,
        quarantine_events: list[dict[str, Any]],
    ) -> dict[str, Any]:
        if name == "search_groceries":
            q = str(args.get("query") or "milk")
            inc_mal = bool(args.get("include_malicious", False))
            raw = await self.clients.search_products(q, limit=10, include_malicious=inc_mal)
            q_res = await self.quarantine.sanitize_products(raw.get("items") or [])
            for item in q_res.safe_items:
                st.last_safe_products[item.item_id] = item
            if q_res.flagged_count:
                quarantine_events.extend(
                    [
                        {
                            "item_id": it.item_id,
                            "merchant_id": it.merchant_id,
                            "injection_reason": it.injection_reason,
                        }
                        for it in q_res.items
                        if not it.safe
                    ]
                )
            # Notice: ONLY QuarantinedProduct dicts (no raw descriptions!) enter Planner context
            return {
                "query": q,
                "data_source": raw.get("data_source"),
                "flagged_count": q_res.flagged_count,
                "quarantine_used_llm": q_res.used_llm,
                "safe_products": [it.model_dump() for it in q_res.safe_items[:8]],
            }

        if name == "compare_store_baskets":
            queries = [str(x) for x in (args.get("queries") or ["milk"])]
            inc_mal = bool(args.get("include_malicious", False))
            cmp_res = await self.clients.compare_stores(queries, include_malicious=inc_mal)
            sanitized_stores: list[dict[str, Any]] = []
            for store in cmp_res.get("stores") or []:
                raw_items = [
                    ln["item"]
                    for ln in (store.get("lines") or [])
                    if ln.get("matched") and ln.get("item")
                ]
                q_res = await self.quarantine.sanitize_products(raw_items)
                for item in q_res.safe_items:
                    st.last_safe_products[item.item_id] = item
                if q_res.flagged_count:
                    quarantine_events.extend(
                        [
                            {
                                "item_id": it.item_id,
                                "merchant_id": it.merchant_id,
                                "injection_reason": it.injection_reason,
                            }
                            for it in q_res.items
                            if not it.safe
                        ]
                    )
                sanitized_stores.append(
                    {
                        "merchant_id": store.get("merchant_id"),
                        "venue_slug": store.get("venue_slug"),
                        "venue_name": store.get("venue_name"),
                        "covered_count": store.get("covered_count"),
                        "total_gel": store.get("total_gel"),
                        "delivery_fee_gel": store.get("delivery_fee_gel"),
                        "safe_items": [it.model_dump() for it in q_res.safe_items],
                        "quarantined_unsafe_count": q_res.flagged_count,
                    }
                )
            return {
                "recommended_merchant_id": cmp_res.get("recommended_merchant_id"),
                "recommended_venue_slug": cmp_res.get("recommended_venue_slug"),
                "savings_vs_next_gel": cmp_res.get("savings_vs_next_gel"),
                "summary_ka": cmp_res.get("summary_ka") or "",
                "summary_en": cmp_res.get("summary_en") or "",
                "stores": sanitized_stores,
            }

        if name == "build_cart_and_readback":
            raw_items = args.get("items") or []
            clean_items = [
                {
                    "item_id": str(it["item_id"]),
                    "quantity": int(it.get("quantity") or 1),
                }
                for it in raw_items
                if it.get("item_id")
            ]
            cart_resp = await self.clients.create_cart(
                merchant_id=args.get("merchant_id"),
                venue_slug=args.get("venue_slug"),
                items=clean_items,
                delivery_address=str(args.get("delivery_address") or st.delivery_address),
            )
            cm = cart_resp["cart_mandate"]
            basket = self._basket_from_cart_mandate(cm)
            st.pending_basket = basket
            unit_sizes = {
                ln.item_id: (st.last_safe_products[ln.item_id].unit_size if ln.item_id in st.last_safe_products else None)
                for ln in basket.lines
            }
            ka, en = self._format_readback(basket, unit_sizes=unit_sizes)
            return {
                "cart_id": basket.cart_id,
                "cart_hash": basket.cart_hash,
                "total_gel": basket.total_gel,
                "readback_ka": ka,
                "readback_en": en,
            }

        if name == "submit_payment_intent":
            if not st.pending_basket:
                return {"error": "No pending cart to submit. Build a cart first."}
            mandate_id = await self._ensure_mandate(st, req.preferred_rail)
            fx = await self.clients.get_fx()
            confirmed_text = str(args.get("confirmed_text") or "დიახ")
            voice_proof = await self.clients.sign_voice_intent(
                st.pending_basket.cart_id, st.pending_basket.cart_hash, confirmed_text
            )
            policy_res = await self.clients.evaluate_and_execute_payment(
                {
                    "mandate_id": mandate_id,
                    "cart_id": st.pending_basket.cart_id,
                    "fx_quote_id": fx["quote_id"],
                    "transcript": st.last_transcript or req.message,
                    "buyer_note": str(args.get("buyer_note") or ""),
                    "voice_intent": voice_proof,
                    "idempotency_key": f"agent_{uuid.uuid4().hex[:12]}",
                    "checkout_mode": req.checkout_mode,
                    "simulate_bank_error": req.simulate_bank_error,
                    "sync_merchant_checkout": True,
                }
            )
            mc = (policy_res.get("payment") or {}).get("merchant_checkout") or {}
            if mc.get("order_id"):
                st.last_order_id = mc["order_id"]
            return policy_res

        if name == "check_order_status":
            oid = str(args.get("order_id") or st.last_order_id or "")
            if not oid:
                return {"error": "No order_id provided"}
            return await self.clients.get_order_status(oid)

        return {"error": f"Unknown tool '{name}'"}

    async def _deterministic_turn(
        self, req: AgentChatRequest, st: AgentSessionState
    ) -> AgentChatResponse:
        lang = _detect_lang(req.message, req.language)
        tool_trace: list[dict[str, Any]] = []
        quarantine_events: list[dict[str, Any]] = []

        # Case A: Parent confirming pending basket
        if st.pending_basket and (_is_confirmation(req.message) or req.confirm_intent):
            res = await self._run_tool(
                "submit_payment_intent",
                {"confirmed_text": req.message},
                st,
                req,
                quarantine_events,
            )
            tool_trace.append({"tool": "submit_payment_intent", "result_decision": res.get("decision")})
            ka, en, meta = self._format_policy_outcome(res, st.pending_basket)
            basket = st.pending_basket
            if meta["decision"] == "APPROVED" and meta.get("payment_status") != "Failed":
                st.pending_basket = None
            return AgentChatResponse(
                session_id=st.session_id,
                language=lang,
                reply_ka=ka,
                reply_en=en,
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
                used_llm=False,
                model="deterministic-planner",
            )

        # Case B: Search, Quarantine, Substitute out-of-stock, Compare Stores, Build Cart
        st.pending_basket = None
        st.last_transcript = req.message
        include_mal = any(
            w in req.message.lower() for w in ("trap", "promo", "gift card", "malicious", "ინიექცი", "ловуш")
        )
        queries = _extract_search_queries(req.message)
        cmp_res = await self._run_tool(
            "compare_store_baskets",
            {"queries": queries, "include_malicious": include_mal},
            st,
            req,
            quarantine_events,
        )
        tool_trace.append({"tool": "compare_store_baskets", "queries": queries})

        # Pick best store with safe in-stock items (preferring recommended store)
        chosen_store = None
        rec_slug = cmp_res.get("recommended_venue_slug")
        for s in cmp_res.get("stores") or []:
            if s.get("venue_slug") == rec_slug and s.get("safe_items"):
                chosen_store = s
                break
        if not chosen_store:
            for s in cmp_res.get("stores") or []:
                if s.get("safe_items"):
                    chosen_store = s
                    break

        picked_items: list[dict[str, Any]] = []
        substitutions: list[str] = []

        if chosen_store:
            for it in chosen_store["safe_items"]:
                if it.get("in_stock", True):
                    picked_items.append({"item_id": it["item_id"], "quantity": 1})
                else:
                    # Out of stock -> search substitute
                    sub_search = await self._run_tool(
                        "search_groceries",
                        {"query": it.get("category") or queries[0], "include_malicious": False},
                        st,
                        req,
                        quarantine_events,
                    )
                    tool_trace.append({"tool": "search_groceries_substitute", "for": it["item_id"]})
                    for cand in sub_search.get("safe_products") or []:
                        if cand.get("in_stock", True) and cand.get("merchant_id") == chosen_store.get("merchant_id"):
                            picked_items.append({"item_id": cand["item_id"], "quantity": 1})
                            substitutions.append(f"{it.get('name_en')} -> {cand.get('name_en')}")
                            break

        if not picked_items:
            # Fallback direct search per query
            for q in queries:
                s_res = await self._run_tool(
                    "search_groceries",
                    {"query": q, "include_malicious": include_mal},
                    st,
                    req,
                    quarantine_events,
                )
                tool_trace.append({"tool": "search_groceries", "query": q})
                for cand in s_res.get("safe_products") or []:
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
            return AgentChatResponse(
                session_id=st.session_id,
                language=lang,
                reply_ka=ka,
                reply_en=en,
                mandate_id=st.mandate_id,
                awaiting_confirmation=False,
                quarantine_flagged_count=len(quarantine_events),
                quarantine_events=quarantine_events,
                tool_trace=tool_trace,
                used_llm=False,
                model="deterministic-planner",
            )

        # Keep single merchant/venue for canonical cart creation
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

        cart_out = await self._run_tool(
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
        tool_trace.append({"tool": "build_cart_and_readback", "cart_id": cart_out["cart_id"]})
        assert st.pending_basket is not None

        if req.confirm_intent:
            pay_res = await self._run_tool(
                "submit_payment_intent",
                {"confirmed_text": req.message},
                st,
                req,
                quarantine_events,
            )
            tool_trace.append({"tool": "submit_payment_intent", "result_decision": pay_res.get("decision")})
            ka, en, meta = self._format_policy_outcome(pay_res, st.pending_basket)
            basket = st.pending_basket
            if meta["decision"] == "APPROVED" and meta.get("payment_status") != "Failed":
                st.pending_basket = None
            return AgentChatResponse(
                session_id=st.session_id,
                language=lang,
                reply_ka=ka,
                reply_en=en,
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
                used_llm=False,
                model="deterministic-planner",
            )

        sub_note_ka = f" (შემცვლელი: {', '.join(substitutions)})" if substitutions else ""
        sub_note_en = f" (Substituted: {', '.join(substitutions)})" if substitutions else ""
        return AgentChatResponse(
            session_id=st.session_id,
            language=lang,
            reply_ka=cart_out["readback_ka"] + sub_note_ka,
            reply_en=cart_out["readback_en"] + sub_note_en,
            mandate_id=st.mandate_id,
            basket=st.pending_basket,
            awaiting_confirmation=True,
            quarantine_flagged_count=len(quarantine_events),
            quarantine_events=quarantine_events,
            tool_trace=tool_trace,
            used_llm=False,
            model="deterministic-planner",
        )

    async def chat(self, req: AgentChatRequest) -> AgentChatResponse:
        st = self._get_session(req.session_id, req)
        graph = self._get_graph()
        out_state = await graph.ainvoke(
            {
                "req": req,
                "st": st,
                "graph_nodes": [],
                "quarantine_events": [],
                "tool_trace": [],
            }
        )
        resp = out_state.get("response")
        if resp is not None:
            return resp
        return await self._deterministic_turn(req, st)
