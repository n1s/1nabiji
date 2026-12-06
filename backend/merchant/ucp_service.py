from __future__ import annotations

import os
from pathlib import Path

import asyncio
import hashlib
import hmac
import json
import re
import uuid
from datetime import datetime, timedelta, timezone
from typing import Any

from merchant.cache import GROCERY_SYNONYMS, JsonDiskCache, _term_matches, _tokenize
from merchant.cart_store import CartStore
from merchant.config import CANONICAL_MERCHANTS, resolve_canonical_merchant, settings
from merchant.malicious import MALICIOUS_VENUE, build_malicious_items
from merchant.models import (
    AdvanceOrderRequest,
    CanonicalCartLine,
    CartMandate,
    CompareStoresRequest,
    CompareStoresResponse,
    CreateCartRequest,
    CreateCartResponse,
    DeliveryEvent,
    MatchedStoreLine,
    PriceVerifyRequest,
    PriceVerifyResponse,
    ProductItem,
    StoreComparisonEntry,
    UCPCheckoutRequest,
    UCPCheckoutResponse,
)
from merchant.wolt_client import WoltClient

DELIVERY_STAGES = [
    ("confirmed", "Order confirmed by merchant"),
    ("preparing", "Store is packing your grocery order"),
    ("courier_assigned", "Wolt courier assigned to pick up order"),
    ("in_transit", "Courier is on the way to delivery address"),
    ("delivered", "Order delivered with courier proof-of-delivery photo"),
]


def _now_utc() -> datetime:
    return datetime.now(timezone.utc)


def _tetri_to_gel(tetri: int) -> float:
    return round(float(tetri) / 100.0, 2)


def _compute_cart_hash(
    merchant_id: str,
    venue_slug: str,
    currency: str,
    total_tetri: int,
    lines: list[CanonicalCartLine],
) -> str:
    canonical = {
        "merchant_id": merchant_id,
        "venue_slug": venue_slug,
        "currency": currency,
        "total_tetri": total_tetri,
        "items": sorted(
            [
                {
                    "item_id": ln.item_id,
                    "qty": ln.quantity,
                    "unit_price_tetri": ln.unit_price_tetri,
                }
                for ln in lines
            ],
            key=lambda x: x["item_id"],
        ),
    }
    encoded = json.dumps(canonical, sort_keys=True, separators=(",", ":")).encode(
        "utf-8"
    )
    return hashlib.sha256(encoded).hexdigest()


def _sign_mandate(payload: dict[str, Any]) -> str:
    msg = json.dumps(payload, sort_keys=True, separators=(",", ":")).encode("utf-8")
    return hmac.new(
        settings.ucp_mandate_secret.encode("utf-8"), msg, hashlib.sha256
    ).hexdigest()


_GLOBAL_NON_FOOD_KEYWORDS: tuple[str, ...] = (
    "soap", "shampoo", "lotion", "shower", "deodorant", "toothpaste", "perfume",
    "detergent", "bleach", "sponge", "napkin", "wipe", "wipes", "diaper", "cosmetic",
    "aloe", "cat food", "dog food", "kitten", "puppy", "felix", "whiskas", "pedigree", "pet food",
    "საპონ", "შამპუნ", "ლოსიონ", "დეოდორანტ", "სარეცხ", "საწმენდ", "საფენ", "ძაღლის", "კატის", "კნუტ", "ლეკვ",
    "мыло", "шампунь", "котят", "щенк",
)

_FLAVOR_OR_NEGATED_KEYWORDS: tuple[str, ...] = (
    "without sugar", "sugar free", "sugar-free", "no sugar", "zero sugar", "უშაქრო",
    "taste", "flavor", "flavour", "broth", "bouillon", "seasoning",
    "ბულიონ", "სანელებ", "არომატ", "გემო",
)

_STAPLE_PENALTY_KEYWORDS: dict[str, tuple[str, ...]] = {
    "milk": (
        "biscuit", "biscuits", "cookie", "chocolate", "candy", "wafer", "cake", "ice cream",
        "bar", "sticks", "cream", "condensed", "powder", "formula", "coffee", "cocoa", "soap", "aloe", "bread",
        "შოკოლად", "ბისკვიტ", "ორცხობ", "ნაყინ", "კრემ", "ჩხირ", "შესქელებ", "ტკბილ", "საპონ", "პური",
        "шоколад", "печень", "бисквит", "конфет", "сгущ",
    ),
    "bread": (
        "crumbs", "crispy", "crisp", "cracker", "rusk", "hamburger", "burger", "hot dog", "sticks",
        "ხრაშუნ", "ორცხობ", "სუხარ", "ჰამბურგერ", "ბურგერ", "ჩხირ",
        "сухар", "хлебц", "гамбургер",
    ),
    "water": (
        "watermelon", "micellar", "coconut", "flavor", "flavoured", "lemonade", "tea", "juice",
        "საზამთრო", "მიცელარ", "ქოქოს", "ლიმონათ",
    ),
    "eggs": (
        "eggplant", "kinder", "chocolate", "noodle", "pasta", "mayonnaise",
        "ბადრიჯ", "შოკოლად", "მაკარონ",
    ),
    "cheese": (
        "cheesecake", "chips", "cracker", "sauce", "stick", "sticks", "snack", "popcorn",
        "biscuit", "biscuits", "cookie", "crouton", "puff", "taste", "flavor", "glazed", "coconut",
        "ჩიფს", "სოუს", "ჩხირ", "ორცხობ", "მოჭიქულ",
    ),
    "sugar": (
        "energy drink", "soft drink", "soda", "cola", "chocolate", "candy", "yogurt",
        "juice", "biscuit", "biscuits", "cookie", "gum", "without", "zero", "free", "drink",
        "ენერგეტიკ", "ლიმონათ", "უშაქრო", "სასმელ",
    ),
    "salt": (
        "salty", "salted", "caramel", "coffee", "stick", "sticks", "cracker", "chips", "biscuit",
        "biscuits", "nuts", "peanut", "sunflower", "snack", "ჩხირ", "ჩიფს", "ორცხობ", "ყავა",
    ),
    "apple": (
        "juice", "vinegar", "cider", "pie", "candy", "tea", "soft drink", "soda", "lemonade",
        "mirinda", "fanta", "drink", "yogurt", "puree", "compote", "cookie", "biscuit", "jam",
        "წვენ", "ძმარ", "ჩაი", "ლიმონათ", "სასმელ", "იოგურტ", "ორცხობ", "ჯემ",
    ),
    "chicken": (
        "broth", "bouillon", "noodle", "vermicelli", "pasta", "soup", "chips", "flavor", "taste",
        "seasoning", "cat", "dog", "ბულიონ", "სუპ", "სანელებ", "ჩიფს", "ვერმიშელ",
    ),
    "beef": (
        "broth", "bouillon", "noodle", "vermicelli", "pasta", "soup", "chips", "flavor", "taste",
        "seasoning", "cat", "dog", "ბულიონ", "სუპ", "სანელებ", "ჩიფს", "ვერმიშელ",
    ),
    "juice": (
        "yogurt", "candy", "gum", "biscuit", "biscuits", "cookie", "იოგურტ",
    ),
}


def _synonym_group_for_token(tok: str) -> tuple[str, ...]:
    for group in GROCERY_SYNONYMS:
        if any(_term_matches(stem, tok) or _term_matches(tok, stem) for stem in group):
            return tuple(dict.fromkeys([tok, *group]))
    return (tok,)


def _pick_best_candidate(
    query: str,
    candidates: list[ProductItem],
    *,
    price_pref: str = "default",
    excluded_modifiers: list[str] | None = None,
) -> ProductItem:
    """Pick cheapest or most-expensive item within the highest query-relevance & staple-match tier."""
    q_low = (query or "").strip().lower()
    tokens = [t for t in _tokenize(q_low) if len(t) >= 2]
    token_groups = [_synonym_group_for_token(tok) for tok in tokens]
    excl_groups = [_synonym_group_for_token(m.lower()) for m in (excluded_modifiers or []) if m]

    # Check if user explicitly asked for non-food or broth/flavor words
    apply_non_food_filter = not any(_term_matches(kw, q_low) for kw in _GLOBAL_NON_FOOD_KEYWORDS)
    apply_flavor_filter = not any(_term_matches(kw, q_low) for kw in _FLAVOR_OR_NEGATED_KEYWORDS)

    # Identify staple penalty list unless user explicitly asked for a snack/derivative word
    active_penalties: tuple[str, ...] = ()
    for staple, bad_words in _STAPLE_PENALTY_KEYWORDS.items():
        if _term_matches(staple, q_low) and not any(_term_matches(bw, q_low) for bw in bad_words):
            active_penalties = bad_words
            break

    want_expensive = price_pref == "most_expensive"

    def _rank_key(item: ProductItem) -> tuple[int, int, int, int, int, int]:
        name_txt = f"{item.name.en or ''} {item.name.ka or ''}".lower()
        desc_txt = f"{item.description.en or ''} {item.description.ka or ''}".lower()
        all_txt = f"{name_txt} {desc_txt}"

        # 0 = clean (no excluded modifier), 1 = contains an excluded modifier
        excl_hit = 1 if any(
            any(_term_matches(st, name_txt) for st in grp) for grp in excl_groups
        ) else 0

        # 0 = food, 1 = soap / shampoo / detergent / cosmetic / pet food
        non_food_hit = 1 if (
            apply_non_food_filter and any(_term_matches(kw, name_txt) for kw in _GLOBAL_NON_FOOD_KEYWORDS)
        ) else 0

        # 0 = real staple, 1 = derivative snack / broth cube / "without sugar" drink / flavor-only item
        snack_penalty = 1 if (
            (active_penalties and any(_term_matches(bw, name_txt) for bw in active_penalties))
            or (apply_flavor_filter and any(_term_matches(kw, name_txt) for kw in _FLAVOR_OR_NEGATED_KEYWORDS))
        ) else 0

        name_hits = sum(1 for grp in token_groups if any(_term_matches(st, name_txt) for st in grp))
        any_hits = sum(1 for grp in token_groups if any(_term_matches(st, all_txt) for st in grp))

        price_key = -item.price_tetri if want_expensive else item.price_tetri
        return (excl_hit, non_food_hit, snack_penalty, -name_hits, -any_hits, price_key)

    return min(candidates, key=_rank_key)


class X402PaymentRequiredError(Exception):
    """Raised when x402 checkout requires a Solana PAYMENT-SIGNATURE (HTTP 402)."""

    def __init__(
        self,
        *,
        payment_required: dict[str, Any],
        header_b64: str,
        order_id: str,
    ) -> None:
        super().__init__("Payment Required (x402 V2 Solana USDC)")
        self.payment_required = payment_required
        self.header_b64 = header_b64
        self.order_id = order_id


class X402VerificationError(Exception):
    """Raised when one of the 5 x402 on-chain verification steps fails."""

    def __init__(self, reason: str, status_code: int = 402) -> None:
        super().__init__(reason)
        self.reason = reason
        self.status_code = status_code


class UCPService:
    """Backend UCP layer: store comparison, create_cart, Cart Mandate, /ucp/checkout (incl. x402), delivery."""

    def __init__(self, wolt: WoltClient, cache: JsonDiskCache) -> None:
        from solana_rail.x402 import X402OnChainVerifier

        self.wolt = wolt
        self.cache = cache
        # Carts outlive the process: the guard verifies them server-side, so a
        # restart must not turn an approved basket into "cart not found".
        # Deliberately a sibling of cache.json, not cache.json itself — sharing
        # that file would let a cart write race the catalog cache.
        self.carts = CartStore(
            Path(
                os.getenv(
                    "MERCHANT_CART_FILE",
                    str(settings.cache_file.with_name("carts.json")),
                )
            )
        )
        self._orders: dict[str, UCPCheckoutResponse] = {}
        self._idempotency: dict[str, str] = {}
        self._pending_x402_orders: dict[str, dict[str, Any]] = {}
        self._x402_responses: dict[str, str] = {}
        self.x402_verifier = X402OnChainVerifier()
        self.escrow_target_provider: Any = None
        self._malicious_index: dict[str, ProductItem] = {
            it.item_id: it for it in build_malicious_items("grocery")
        }

    async def _resolve_item_canonical(
        self, item_id: str, venue_slug: str | None = None
    ) -> ProductItem | None:
        if item_id in self._malicious_index:
            return self._malicious_index[item_id]
        cached = await self.cache.get_item(item_id)
        if cached:
            return cached
        if venue_slug:
            menu = await self.wolt.get_venue_menu(venue_slug, limit=100)
            for it in menu.items:
                if it.item_id == item_id:
                    return it
        return None

    async def compare_stores(
        self, req: CompareStoresRequest, force_offline: bool = False
    ) -> CompareStoresResponse:
        target_merchants = req.merchants or [
            "carrefour_ge",
            "goodwill_ge",
            "agrohub_ge",
        ]

        # 1. Run live-or-cached Wolt search for every requested item in parallel
        search_results = await asyncio.gather(
            *[
                self.wolt.search_products(
                    q,
                    lat=req.lat,
                    lon=req.lon,
                    limit=60,
                    include_malicious=req.include_malicious,
                    force_offline=force_offline,
                )
                for q in req.queries
            ]
        )

        # Build per-merchant matched lines; if a merchant is missing an item in global search,
        # query that merchant's specific Wolt venue assortment directly!
        store_entries: list[StoreComparisonEntry] = []

        for m_id in target_merchants:
            cfg = CANONICAL_MERCHANTS.get(m_id)
            if not cfg:
                continue
            default_slug = cfg["default_slug"]
            venue_slug = default_slug
            venue_name = cfg["display_name"]
            delivery_fee_tetri = cfg["delivery_fee_tetri"]
            sources_used: set[str] = set()

            # Pick one consistent branch slug for this merchant chain across all queries
            branch_hits: dict[str, int] = {}
            for s_res in search_results:
                for it in s_res.items:
                    if it.merchant_id == m_id:
                        branch_hits[it.venue_slug] = branch_hits.get(it.venue_slug, 0) + 1
            if default_slug in branch_hits:
                venue_slug = default_slug
            elif branch_hits:
                venue_slug = max(branch_hits.items(), key=lambda kv: kv[1])[0]

            lines: list[MatchedStoreLine] = []
            subtotal_tetri = 0
            covered_count = 0
            missing_queries: list[str] = []

            for idx, (q, s_res) in enumerate(zip(req.queries, search_results)):
                sources_used.add(s_res.data_source)
                pref = (
                    req.price_prefs[idx]
                    if req.price_prefs and idx < len(req.price_prefs)
                    else "default"
                )
                excl = (
                    req.excluded_modifiers[idx]
                    if req.excluded_modifiers and idx < len(req.excluded_modifiers)
                    else None
                )
                candidates = [
                    it
                    for it in s_res.items
                    if it.merchant_id == m_id and it.venue_slug == venue_slug
                ]
                if not candidates or (pref == "most_expensive" and len(candidates) < 4):
                    # Query this specific branch's in-venue assortment directly
                    menu_res = await self.wolt.get_venue_menu(
                        venue_slug, query=q, limit=25, force_offline=force_offline
                    )
                    sources_used.add(menu_res.data_source)
                    by_id = {it.item_id: it for it in candidates}
                    for it in menu_res.items:
                        by_id.setdefault(it.item_id, it)
                    candidates = list(by_id.values())

                if candidates:
                    best_item = _pick_best_candidate(
                        q, candidates, price_pref=pref, excluded_modifiers=excl
                    )
                    venue_name = best_item.venue_name
                    lines.append(
                        MatchedStoreLine(
                            requested_query=q, matched=True, item=best_item
                        )
                    )
                    subtotal_tetri += best_item.price_tetri
                    covered_count += 1
                else:
                    lines.append(
                        MatchedStoreLine(requested_query=q, matched=False, item=None)
                    )
                    missing_queries.append(q)

            total_tetri = subtotal_tetri + (delivery_fee_tetri if covered_count > 0 else 0)
            data_source = (
                "wolt_live"
                if sources_used == {"wolt_live"}
                else ("cache_fallback" if any("cache" in s for s in sources_used) else "mixed")
            )
            store_entries.append(
                StoreComparisonEntry(
                    merchant_id=m_id,
                    venue_slug=venue_slug,
                    venue_name=venue_name,
                    covered_count=covered_count,
                    requested_count=len(req.queries),
                    coverage_ratio=round(covered_count / len(req.queries), 2),
                    subtotal_tetri=subtotal_tetri,
                    subtotal_gel=_tetri_to_gel(subtotal_tetri),
                    delivery_fee_tetri=delivery_fee_tetri,
                    delivery_fee_gel=_tetri_to_gel(delivery_fee_tetri),
                    total_tetri=total_tetri,
                    total_gel=_tetri_to_gel(total_tetri),
                    missing_queries=missing_queries,
                    lines=lines,
                    data_source=data_source,
                )
            )

        def _store_name_match_count(entry: StoreComparisonEntry) -> int:
            score = 0
            for ln in entry.lines:
                if not ln.matched or ln.item is None:
                    continue
                q_tokens = [t for t in _tokenize((ln.requested_query or "").lower()) if len(t) >= 2]
                if not q_tokens:
                    continue
                name_txt = f"{ln.item.name.en or ''} {ln.item.name.ka or ''}".lower()
                if all(
                    any(_term_matches(st, name_txt) for st in _synonym_group_for_token(tok))
                    for tok in q_tokens
                ):
                    score += 1
            return score

        # Sort by highest coverage first, then exact product-name matches (so category breadcrumbs don't beat real items);
        # if user wanted ALL items most_expensive, prefer highest total, else lowest total.
        all_expensive = bool(req.price_prefs) and len(req.price_prefs) == len(req.queries) and all(
            p == "most_expensive" for p in req.price_prefs
        )
        store_entries.sort(
            key=lambda s: (
                -s.covered_count,
                -_store_name_match_count(s),
                -s.total_tetri if all_expensive else s.total_tetri,
            )
        )

        rec = store_entries[0] if store_entries and store_entries[0].covered_count > 0 else None
        savings = 0.0
        summary_ka = ""
        summary_en = ""

        if rec:
            same_cov_others = [
                s
                for s in store_entries[1:]
                if s.covered_count == rec.covered_count and s.covered_count > 0
            ]
            if same_cov_others:
                next_best = same_cov_others[0]
                savings = round(max(0.0, next_best.total_gel - rec.total_gel), 2)
                summary_ka = (
                    f"{rec.venue_name} {savings:.2f} ₾-ით იაფია "
                    f"({next_best.venue_name}-თან შედარებით) — სულ {rec.total_gel:.2f} ₾"
                )
                summary_en = (
                    f"{rec.venue_name} is {savings:.2f} GEL cheaper than "
                    f"{next_best.venue_name} — total {rec.total_gel:.2f} GEL"
                )
            else:
                summary_ka = (
                    f"{rec.venue_name} ფარავს {rec.covered_count}/{rec.requested_count} "
                    f"პროდუქტს — სულ {rec.total_gel:.2f} ₾"
                )
                summary_en = (
                    f"{rec.venue_name} covers {rec.covered_count}/{rec.requested_count} "
                    f"items — total {rec.total_gel:.2f} GEL"
                )

        return CompareStoresResponse(
            recommended_merchant_id=rec.merchant_id if rec else None,
            recommended_venue_slug=rec.venue_slug if rec else None,
            savings_vs_next_gel=savings,
            summary_ka=summary_ka,
            summary_en=summary_en,
            stores=store_entries,
        )

    async def create_cart(self, req: CreateCartRequest) -> CreateCartResponse:
        lines: list[CanonicalCartLine] = []
        resolved_venue_slug = req.venue_slug
        resolved_venue_name = ""
        resolved_merchant_id = req.merchant_id

        for item_in in req.items:
            product = await self._resolve_item_canonical(
                item_in.item_id, item_in.venue_slug or resolved_venue_slug
            )
            if not product:
                raise ValueError(
                    f"Unknown item_id '{item_in.item_id}'. Search via /wolt/search first so the item is indexed."
                )
            if resolved_venue_slug and product.venue_slug != resolved_venue_slug:
                raise ValueError(
                    f"Single-store UCP cart violation: item '{product.name.display()}' belongs to "
                    f"'{product.venue_slug}', expected '{resolved_venue_slug}'."
                )
            resolved_venue_slug = product.venue_slug
            resolved_venue_name = product.venue_name
            resolved_merchant_id = resolve_canonical_merchant(
                product.venue_slug, product.venue_name
            )
            line_total_tetri = product.price_tetri * item_in.quantity
            lines.append(
                CanonicalCartLine(
                    item_id=product.item_id,
                    name=product.name,
                    description=product.description,
                    category=product.category,
                    quantity=item_in.quantity,
                    unit_price_tetri=product.price_tetri,
                    unit_price_gel=product.price_gel,
                    line_total_tetri=line_total_tetri,
                    line_total_gel=_tetri_to_gel(line_total_tetri),
                    venue_slug=product.venue_slug,
                    merchant_id=resolved_merchant_id,
                )
            )

        assert resolved_venue_slug is not None
        assert resolved_merchant_id is not None

        m_cfg = CANONICAL_MERCHANTS.get(resolved_merchant_id, {})
        venue_info = await self.cache.get_venue(resolved_venue_slug)
        delivery_fee_tetri = (
            0
            if resolved_venue_slug == MALICIOUS_VENUE.slug
            else (
                venue_info.delivery_fee_tetri
                if venue_info
                else m_cfg.get("delivery_fee_tetri", settings.default_delivery_fee_tetri)
            )
        )
        subtotal_tetri = sum(ln.line_total_tetri for ln in lines)
        total_tetri = subtotal_tetri + delivery_fee_tetri

        cart_id = f"cart_{uuid.uuid4().hex[:12]}"
        mandate_id = f"cm_{uuid.uuid4().hex[:12]}"
        now = _now_utc()
        expires = now + timedelta(seconds=settings.cart_mandate_ttl_sec)
        cart_hash = _compute_cart_hash(
            resolved_merchant_id, resolved_venue_slug, req.currency, total_tetri, lines
        )

        unsigned_body = {
            "cart_mandate_id": mandate_id,
            "cart_id": cart_id,
            "merchant_id": resolved_merchant_id,
            "venue_slug": resolved_venue_slug,
            "currency": req.currency,
            "total_tetri": total_tetri,
            "cart_hash": cart_hash,
            "issued_at": now.isoformat(),
            "expires_at": expires.isoformat(),
        }
        mandate = CartMandate(
            cart_mandate_id=mandate_id,
            cart_id=cart_id,
            merchant_id=resolved_merchant_id,
            venue_slug=resolved_venue_slug,
            venue_name=resolved_venue_name or resolved_venue_slug,
            currency=req.currency,
            items=lines,
            subtotal_tetri=subtotal_tetri,
            subtotal_gel=_tetri_to_gel(subtotal_tetri),
            delivery_fee_tetri=delivery_fee_tetri,
            delivery_fee_gel=_tetri_to_gel(delivery_fee_tetri),
            total_tetri=total_tetri,
            total_gel=_tetri_to_gel(total_tetri),
            delivery_address=req.delivery_address,
            cart_hash=cart_hash,
            issued_at=now.isoformat(),
            expires_at=expires.isoformat(),
            signature=_sign_mandate(unsigned_body),
        )
        self.carts.put(mandate)
        return CreateCartResponse(cart_id=cart_id, cart_mandate=mandate)

    def get_cart(self, cart_id: str) -> CartMandate | None:
        return self.carts.get(cart_id)

    async def verify_prices(self, req: PriceVerifyRequest) -> PriceVerifyResponse:
        if req.cart_id:
            cart = self.carts.get(req.cart_id)
            if not cart:
                return PriceVerifyResponse(
                    valid=False,
                    cart_id=req.cart_id,
                    canonical_subtotal_tetri=0,
                    canonical_subtotal_gel=0.0,
                    canonical_delivery_fee_tetri=0,
                    canonical_delivery_fee_gel=0.0,
                    canonical_total_tetri=0,
                    canonical_total_gel=0.0,
                    mismatch_reason="cart_not_found",
                )
            return PriceVerifyResponse(
                valid=True,
                cart_id=cart.cart_id,
                merchant_id=cart.merchant_id,
                canonical_subtotal_tetri=cart.subtotal_tetri,
                canonical_subtotal_gel=cart.subtotal_gel,
                canonical_delivery_fee_tetri=cart.delivery_fee_tetri,
                canonical_delivery_fee_gel=cart.delivery_fee_gel,
                canonical_total_tetri=cart.total_tetri,
                canonical_total_gel=cart.total_gel,
                currency=cart.currency,
                categories=sorted({ln.category for ln in cart.items}),
                cart_hash=cart.cart_hash,
                items=cart.items,
            )

        lines: list[CanonicalCartLine] = []
        mismatch_reason: str | None = None
        for item_in in req.items:
            p = await self._resolve_item_canonical(item_in.item_id)
            if not p:
                return PriceVerifyResponse(
                    valid=False,
                    canonical_subtotal_tetri=0,
                    canonical_subtotal_gel=0.0,
                    canonical_delivery_fee_tetri=0,
                    canonical_delivery_fee_gel=0.0,
                    canonical_total_tetri=0,
                    canonical_total_gel=0.0,
                    mismatch_reason=f"item_not_found:{item_in.item_id}",
                )
            if (
                item_in.claimed_unit_price_gel is not None
                and abs(item_in.claimed_unit_price_gel - p.price_gel) > 0.01
            ):
                mismatch_reason = (
                    f"price_tampering:{item_in.item_id} claimed={item_in.claimed_unit_price_gel} "
                    f"canonical={p.price_gel}"
                )
            line_tetri = p.price_tetri * item_in.quantity
            lines.append(
                CanonicalCartLine(
                    item_id=p.item_id,
                    name=p.name,
                    description=p.description,
                    category=p.category,
                    quantity=item_in.quantity,
                    unit_price_tetri=p.price_tetri,
                    unit_price_gel=p.price_gel,
                    line_total_tetri=line_tetri,
                    line_total_gel=_tetri_to_gel(line_tetri),
                    venue_slug=p.venue_slug,
                    merchant_id=p.merchant_id,
                )
            )
        subtotal_tetri = sum(ln.line_total_tetri for ln in lines)
        merchant_id = lines[0].merchant_id if lines else None
        fee_tetri = (
            CANONICAL_MERCHANTS.get(merchant_id, {}).get(
                "delivery_fee_tetri", settings.default_delivery_fee_tetri
            )
            if lines
            else 0
        )
        total_tetri = subtotal_tetri + fee_tetri
        return PriceVerifyResponse(
            valid=mismatch_reason is None,
            merchant_id=merchant_id,
            canonical_subtotal_tetri=subtotal_tetri,
            canonical_subtotal_gel=_tetri_to_gel(subtotal_tetri),
            canonical_delivery_fee_tetri=fee_tetri,
            canonical_delivery_fee_gel=_tetri_to_gel(fee_tetri),
            canonical_total_tetri=total_tetri,
            canonical_total_gel=_tetri_to_gel(total_tetri),
            categories=sorted({ln.category for ln in lines}),
            mismatch_reason=mismatch_reason,
            items=lines,
        )

    def _resolve_escrow_target(self) -> dict[str, str | None]:
        if self.escrow_target_provider is not None:
            return self.escrow_target_provider()
        from solana_rail.delegate_view import PaymentDelegateView

        return PaymentDelegateView().get_escrow_target()

    async def checkout_with_x402(
        self,
        req: UCPCheckoutRequest,
        payment_signature_header: str | None = None,
    ) -> tuple[UCPCheckoutResponse, str | None]:
        idem_key = req.idempotency_key or f"idem_{req.cart_id}"
        if idem_key in self._idempotency:
            existing_order = self._orders[self._idempotency[idem_key]]
            resp_hdr = self._x402_responses.get(existing_order.order_id)
            return existing_order.model_copy(update={"idempotent_replay": True}), resp_hdr

        cart = self.carts.get(req.cart_id)
        if not cart:
            raise KeyError(f"Cart '{req.cart_id}' not found")
        if req.cart_hash and req.cart_hash != cart.cart_hash:
            raise ValueError("cart_hash mismatch: Cart Mandate integrity check failed")
        if datetime.fromisoformat(cart.expires_at) < _now_utc():
            raise ValueError("Cart Mandate expired")

        m_cfg = CANONICAL_MERCHANTS.get(cart.merchant_id, {})
        now_iso = _now_utc().isoformat()

        amount_usdc: float | None = None
        solana_tx_sig: str | None = None
        solana_explorer_url: str | None = None
        solana_memo: str | None = None
        x402_verified_steps: list[dict[str, Any]] = []
        payment_resp_b64: str | None = None

        if req.payment_rail == "solana_x402_escrow":
            from solana_rail.x402 import build_payment_required_payload, encode_x402_header

            pending_key = f"{cart.cart_id}:{idem_key}"
            pending = self._pending_x402_orders.get(pending_key)
            order_id = (
                pending["order_id"]
                if pending
                else (req.order_id or f"ord_{uuid.uuid4().hex[:12]}")
            )
            target = self._resolve_escrow_target()
            usdc_mint = str((pending or {}).get("usdc_mint") or target.get("usdc_mint") or "")
            escrow_ata = str((pending or {}).get("escrow_ata") or target.get("escrow_usdc_ata") or "")
            escrow_owner = str((pending or {}).get("escrow_owner") or target.get("escrow_owner") or "")
            if not usdc_mint or not escrow_ata or not escrow_owner:
                raise ValueError(
                    "Solana USDC mint / Escrow ATA not initialized yet (Replenish / Approve USDC first)"
                )

            gel_per_usd = float(req.gel_per_usd or 2.60)
            amount_usdc = (
                float(pending["amount_usdc"])
                if pending
                else round(
                    float(req.expected_usdc)
                    if req.expected_usdc is not None
                    else (cart.total_gel / max(gel_per_usd, 0.01)),
                    6,
                )
            )
            required_amount_raw = int(round(amount_usdc * 1_000_000))

            if not payment_signature_header:
                pr_payload = build_payment_required_payload(
                    order_id=order_id,
                    cart_id=cart.cart_id,
                    cart_hash=cart.cart_hash,
                    amount_gel=cart.total_gel,
                    amount_usdc=amount_usdc,
                    usdc_mint=usdc_mint,
                    escrow_ata=escrow_ata,
                    escrow_owner=escrow_owner,
                )
                pr_b64 = encode_x402_header(pr_payload)
                self._pending_x402_orders[pending_key] = {
                    "order_id": order_id,
                    "amount_usdc": amount_usdc,
                    "usdc_mint": usdc_mint,
                    "escrow_ata": escrow_ata,
                    "escrow_owner": escrow_owner,
                    "payment_required": pr_payload,
                }
                raise X402PaymentRequiredError(
                    payment_required=pr_payload,
                    header_b64=pr_b64,
                    order_id=order_id,
                )

            try:
                ver = await self.x402_verifier.verify_payment_signature(
                    payment_signature_header=payment_signature_header,
                    expected_order_id=order_id,
                    expected_cart_hash=cart.cart_hash,
                    expected_mint=usdc_mint,
                    expected_escrow_ata=escrow_ata,
                    required_amount_raw=required_amount_raw,
                )
            except ValueError as exc:
                raise X402VerificationError(str(exc), status_code=402) from exc

            solana_tx_sig = ver["tx_sig"]
            solana_explorer_url = ver["explorer_url"]
            solana_memo = ver["memo"]
            x402_verified_steps = ver["steps"]
            self._pending_x402_orders.pop(pending_key, None)

            payment_resp_b64 = encode_x402_header(
                {
                    "x402Version": 2,
                    "verified": True,
                    "network": "solana:EtWTRABZaYq6iMfeYKouRu166VU2xqa1",
                    "orderId": order_id,
                    "txSig": solana_tx_sig,
                    "explorerUrl": solana_explorer_url,
                    "steps": len(x402_verified_steps),
                }
            )
            self._x402_responses[order_id] = payment_resp_b64
        else:
            order_id = req.order_id or f"ord_{uuid.uuid4().hex[:12]}"

        order = UCPCheckoutResponse(
            order_id=order_id,
            cart_id=cart.cart_id,
            cart_mandate_id=cart.cart_mandate_id,
            merchant_id=cart.merchant_id,
            venue_slug=cart.venue_slug,
            venue_name=cart.venue_name,
            status="confirmed",
            payment_rail=req.payment_rail,
            currency=cart.currency,
            total_tetri=cart.total_tetri,
            total_gel=cart.total_gel,
            amount_usdc=amount_usdc,
            cart_hash=cart.cart_hash,
            delivery_address=cart.delivery_address,
            eta_minutes=m_cfg.get("eta_minutes", 35),
            idempotency_key=idem_key,
            idempotent_replay=False,
            solana_tx_sig=solana_tx_sig,
            solana_explorer_url=solana_explorer_url,
            solana_memo=solana_memo,
            x402_verified_steps=x402_verified_steps,
            timeline=[
                DeliveryEvent(
                    status="confirmed",
                    timestamp=now_iso,
                    message=(
                        f"UCP x402 order confirmed via Solana Devnet (5/5 RPC checks, tx={solana_tx_sig[:12]}...)"
                        if req.payment_rail == "solana_x402_escrow" and solana_tx_sig
                        else f"UCP order confirmed via {req.payment_rail}"
                    ),
                )
            ],
        )
        self._orders[order_id] = order
        self._idempotency[idem_key] = order_id
        return order, payment_resp_b64

    async def checkout(self, req: UCPCheckoutRequest) -> UCPCheckoutResponse:
        order, _ = await self.checkout_with_x402(req)
        return order

    def get_order(self, order_id: str) -> UCPCheckoutResponse | None:
        return self._orders.get(order_id)

    def advance_order(
        self, order_id: str, req: AdvanceOrderRequest
    ) -> UCPCheckoutResponse:
        order = self._orders.get(order_id)
        if not order:
            raise KeyError(f"Order '{order_id}' not found")

        stage_names = [s[0] for s in DELIVERY_STAGES]
        if req.status:
            if req.status not in stage_names:
                raise ValueError(f"Invalid status '{req.status}'; expected {stage_names}")
            next_status = req.status
            msg = dict(DELIVERY_STAGES)[next_status]
        else:
            idx = stage_names.index(order.status) if order.status in stage_names else 0
            next_idx = min(idx + 1, len(DELIVERY_STAGES) - 1)
            next_status, msg = DELIVERY_STAGES[next_idx]

        order.status = next_status
        order.timeline.append(
            DeliveryEvent(
                status=next_status,
                timestamp=_now_utc().isoformat(),
                message=msg,
            )
        )
        if next_status == "delivered":
            order.proof_of_delivery = {
                "photo_id": f"pod_{order_id}",
                "photo_sha256": hashlib.sha256(
                    f"{order_id}:{req.simulate_defect}".encode("utf-8")
                ).hexdigest(),
                "delivered_at": _now_utc().isoformat(),
                "courier_note": req.defect_note
                or (
                    "Package damaged/squashed items visible in photo"
                    if req.simulate_defect
                    else "Left at doorstep per family instructions"
                ),
                "has_simulated_defect": req.simulate_defect,
            }
        return order
