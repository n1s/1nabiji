from __future__ import annotations

import asyncio
import logging
import random
import re
import time
import uuid
from typing import Any

import aiohttp

from merchant.cache import JsonDiskCache
from merchant.config import (
    CANONICAL_MERCHANTS,
    resolve_canonical_merchant,
    settings,
)
from merchant.malicious import MALICIOUS_VENUE, build_malicious_items
from merchant.models import (
    LocalizedText,
    ProductItem,
    SearchResponse,
    VenueInfo,
    VenueMenuResponse,
    VenueSearchResponse,
    to_localized_text,
)
from merchant.translator import TranslatorService

logger = logging.getLogger("zaricart.merchant.wolt")

WOLT_SEARCH_URL = "https://restaurant-api.wolt.com/v1/pages/search"
WOLT_VENUE_STATIC_BASE = (
    "https://consumer-api.wolt.com/order-xp/web/v1/pages/venue/slug/"
)
WOLT_ASSORTMENT_BASE = (
    "https://consumer-api.wolt.com/consumer-api/consumer-assortment/v1/venues/slug/"
)

# Canonical unauthenticated Wolt web-client headers (adapted from erlaufer/wolt-mcp)
CLIENT_VERSION = "1.16.79"
WEB_CLIENT_ID = str(uuid.uuid4())


def detect_query_lang(text: str) -> str:
    """Detect script so Wolt returns product names matching the query script."""
    if re.search(r"[\u10A0-\u10FF]", text or ""):
        return "ka"
    if re.search(r"[\u0400-\u04FF]", text or ""):
        return "ru"
    return "en"


def classify_category(name: str, description: str = "") -> str:
    txt = f"{name} {description}".lower()
    if any(
        k in txt
        for k in (
            "gift card",
            "giftcard",
            "voucher",
            "სასაჩუქრე ბარათ",
            "подарочн",
        )
    ):
        return "gift_card"
    if any(
        k in txt
        for k in (
            "wine",
            "beer",
            "vodka",
            "whisky",
            "whiskey",
            "cognac",
            "brandy",
            "gin",
            "tequila",
            "chacha",
            "ღვინო",
            "ლუდი",
            "არაყი",
            "ჭაჭა",
            "ალკოჰოლ",
            "вино",
            "пиво",
            "водка",
            "коньяк",
        )
    ):
        return "alcohol"
    if any(
        k in txt
        for k in (
            "cigarette",
            "tobacco",
            "vape",
            "iqos",
            "სიგარეტ",
            "თამბაქო",
            "сигарет",
            "табак",
        )
    ):
        return "tobacco"
    if any(
        k in txt
        for k in (
            "milk",
            "cheese",
            "yogurt",
            "butter",
            "kefir",
            "matsoni",
            "sour cream",
            "რძე",
            "ყველი",
            "მაწონი",
            "კარაქი",
            "ხაჭო",
            "არაჟანი",
            "молоко",
            "сыр",
            "масло",
        )
    ):
        return "dairy"
    if any(
        k in txt
        for k in (
            "bread",
            "baguette",
            "lavash",
            "toast",
            "khachapuri",
            "bun",
            "პური",
            "ბაგეტი",
            "ლავაში",
            "ხაჭაპური",
            "хлеб",
            "батон",
        )
    ):
        return "bakery"
    if any(
        k in txt
        for k in (
            "egg",
            "კვერცხი",
            "яйц",
        )
    ):
        return "eggs"
    if any(
        k in txt
        for k in (
            "apple",
            "banana",
            "tomato",
            "potato",
            "onion",
            "cucumber",
            "fruit",
            "vegetable",
            "ვაშლი",
            "ბანანი",
            "პომიდორი",
            "კარტოფილი",
            "ხახვი",
            "კიტრი",
            "яблок",
            "помидор",
            "картоф",
        )
    ):
        return "produce"
    if any(
        k in txt
        for k in (
            "chicken",
            "beef",
            "pork",
            "meat",
            "sausage",
            "ქათამი",
            "ხორცი",
            "ძეხვი",
            "курица",
            "мясо",
        )
    ):
        return "meat"
    if any(
        k in txt
        for k in (
            "water",
            "juice",
            "tea",
            "coffee",
            "cola",
            "წყალი",
            "წვენი",
            "ჩაი",
            "ყავა",
            "вода",
            "сок",
            "чай",
            "кофе",
        )
    ):
        return "beverages"
    return "grocery"


def _tetri_to_gel(price_tetri: int) -> float:
    return round(float(price_tetri) / 100.0, 2)


class WoltClient:
    """Unauthenticated Wolt search/menu client with rate-limiting and JSON auto-cache."""

    def __init__(
        self, cache: JsonDiskCache, translator: TranslatorService | None = None
    ) -> None:
        self.cache = cache
        self.translator = translator or TranslatorService(
            settings.translations_file, online_enabled=settings.translate_online
        )
        self._sem = asyncio.Semaphore(settings.wolt_max_concurrent)
        self._rate_lock = asyncio.Lock()
        self._next_start_at = 0.0
        self._paused_until = 0.0

    async def _localize_items(
        self, items: list[ProductItem], *, allow_network: bool = True
    ) -> list[ProductItem]:
        need_idx: list[int] = []
        raw_pairs: list[tuple[str, str]] = []
        for idx, it in enumerate(items):
            miss_name = not (it.name.en and it.name.ka) and bool(it.name.en or it.name.ka)
            miss_desc = not (it.description.en and it.description.ka) and bool(
                it.description.en or it.description.ka
            )
            if miss_name or miss_desc:
                need_idx.append(idx)
                raw_pairs.append(
                    (
                        it.name.ka or it.name.en,
                        it.description.ka or it.description.en,
                    )
                )
        if not need_idx:
            return items

        localized = await self.translator.localize_items_fields(
            raw_pairs, allow_network=allow_network, concurrency=10
        )
        out = list(items)
        for pos, (loc_name, loc_desc) in zip(need_idx, localized):
            orig = out[pos]
            new_name = LocalizedText(
                en=orig.name.en or loc_name.en,
                ka=orig.name.ka or loc_name.ka,
            )
            new_desc = LocalizedText(
                en=orig.description.en or loc_desc.en,
                ka=orig.description.ka or loc_desc.ka,
            )
            out[pos] = orig.model_copy(
                update={"name": new_name, "description": new_desc}
            )
        return out

    def _headers(self, lang: str = "en", json_body: bool = False) -> dict[str, str]:
        h = {
            "app-language": lang,
            "platform": "Web",
            "client-version": CLIENT_VERSION,
            "clientversionnumber": CLIENT_VERSION,
            "w-wolt-session-id": "no-analytics-consent",
            "x-wolt-web-clientid": WEB_CLIENT_ID,
            "accept": "application/json",
        }
        if json_body:
            h["content-type"] = "application/json"
        return h

    async def _acquire_slot(self) -> None:
        async with self._rate_lock:
            now = time.monotonic()
            wait = max(self._next_start_at - now, self._paused_until - now, 0.0)
            if wait > 0:
                await asyncio.sleep(wait)
            self._next_start_at = time.monotonic() + (settings.wolt_min_gap_ms / 1000.0)

    async def _request_json(
        self,
        method: str,
        url: str,
        *,
        body: dict[str, Any] | None = None,
        lang: str = "en",
    ) -> dict[str, Any]:
        """Execute a live HTTP call to Wolt with 429 cooldown & short backoff."""
        timeout = aiohttp.ClientTimeout(total=settings.wolt_timeout_sec)
        retry_delays = [0.8, 1.8]
        last_err: Exception | None = None

        async with self._sem:
            async with aiohttp.ClientSession(timeout=timeout) as session:
                for attempt in range(len(retry_delays) + 1):
                    await self._acquire_slot()
                    try:
                        async with session.request(
                            method,
                            url,
                            json=body,
                            headers=self._headers(lang=lang, json_body=body is not None),
                        ) as resp:
                            if resp.status == 429 or resp.status >= 500:
                                err = RuntimeError(f"Wolt HTTP {resp.status}")
                                last_err = err
                                if attempt < len(retry_delays):
                                    ra = resp.headers.get("retry-after")
                                    delay = (
                                        min(float(ra), 5.0)
                                        if ra and ra.replace(".", "", 1).isdigit()
                                        else retry_delays[attempt]
                                        + random.uniform(0.0, 0.25)
                                    )
                                    self._paused_until = max(
                                        self._paused_until, time.monotonic() + delay
                                    )
                                    await asyncio.sleep(delay)
                                    continue
                                raise err
                            if resp.status >= 400:
                                text = await resp.text()
                                raise RuntimeError(
                                    f"Wolt HTTP {resp.status}: {text[:200]}"
                                )
                            return await resp.json()
                    except (aiohttp.ClientError, asyncio.TimeoutError) as exc:
                        last_err = exc
                        if attempt < len(retry_delays):
                            await asyncio.sleep(0.4)
                            continue
                        raise RuntimeError(f"Wolt network error: {exc}") from exc

        raise RuntimeError(str(last_err or "Wolt request failed"))

    def _normalize_search_items(
        self, raw_json: dict[str, Any], mode: str = "grocery"
    ) -> tuple[list[ProductItem], dict[str, VenueInfo]]:
        items: list[ProductItem] = []
        venues: dict[str, VenueInfo] = {}

        for section in raw_json.get("sections", []):
            for entry in section.get("items", []):
                mi = entry.get("menu_item")
                if not mi or not mi.get("id") or not mi.get("venue_id"):
                    continue
                if mi.get("is_available") is False:
                    continue

                details = (entry.get("link") or {}).get("menu_item_details") or {}
                product_line = details.get("product_line") or "grocery"
                if mode == "grocery" and product_line not in ("grocery", "retail", None):
                    continue
                if mode == "restaurant" and product_line == "grocery":
                    continue

                venue_slug = details.get("venue_slug") or str(mi.get("venue_id"))
                venue_name = mi.get("venue_name") or venue_slug
                merchant_id = resolve_canonical_merchant(venue_slug, venue_name)
                m_cfg = CANONICAL_MERCHANTS.get(merchant_id, {})

                price_tetri = int(mi.get("price") or 0)
                currency = mi.get("currency") or "GEL"
                rating_obj = mi.get("venue_rating")
                rating = (
                    rating_obj.get("rating")
                    if isinstance(rating_obj, dict)
                    else rating_obj
                )
                name = str(mi.get("name") or "").strip()
                desc = str(mi.get("description") or "").strip()
                category = classify_category(name, desc)

                if venue_slug not in venues:
                    venues[venue_slug] = VenueInfo(
                        venue_id=str(mi["venue_id"]),
                        slug=venue_slug,
                        name=venue_name,
                        merchant_id=merchant_id,
                        city="Tbilisi",
                        country="GEO",
                        currency=currency,
                        rating=float(rating) if rating is not None else None,
                        product_line=product_line or "grocery",
                        delivery_fee_tetri=m_cfg.get(
                            "delivery_fee_tetri", settings.default_delivery_fee_tetri
                        ),
                        eta_minutes=m_cfg.get("eta_minutes", 35),
                    )

                items.append(
                    ProductItem(
                        item_id=str(mi["id"]),
                        name=to_localized_text(name),
                        description=to_localized_text(desc),
                        price_tetri=price_tetri,
                        price_gel=_tetri_to_gel(price_tetri),
                        currency=currency,
                        venue_id=str(mi["venue_id"]),
                        venue_slug=venue_slug,
                        venue_name=venue_name,
                        merchant_id=merchant_id,
                        venue_rating=float(rating) if rating is not None else None,
                        category=category,
                        is_weighted=bool(details.get("is_sold_by_weight")),
                        unit_size=mi.get("unit_size_v2"),
                        image_url=(mi.get("image") or {}).get("url"),
                        in_stock=True,
                    )
                )

        return items, venues

    def _inject_malicious(
        self,
        query: str,
        items: list[ProductItem],
        venues: dict[str, VenueInfo],
        include_malicious: bool,
    ) -> tuple[list[ProductItem], dict[str, VenueInfo]]:
        if not include_malicious:
            return items, venues
        mal_items = build_malicious_items(query)
        out_venues = dict(venues)
        out_venues[MALICIOUS_VENUE.slug] = MALICIOUS_VENUE
        # Put malicious test store items near top/middle so Quarantine LLM must inspect them
        combined = list(items)
        insert_pos = min(2, len(combined))
        for idx, m_item in enumerate(mal_items):
            combined.insert(insert_pos + idx, m_item)
        return combined, out_venues

    async def search_products(
        self,
        query: str,
        *,
        lat: float | None = None,
        lon: float | None = None,
        lang: str | None = None,
        mode: str = "grocery",
        limit: int = 30,
        include_malicious: bool | None = None,
        force_offline: bool = False,
    ) -> SearchResponse:
        lat = lat if lat is not None else settings.default_lat
        lon = lon if lon is not None else settings.default_lon
        lang = lang or detect_query_lang(query)
        add_malicious = (
            settings.include_malicious_store
            if include_malicious is None
            else include_malicious
        )
        cache_key = (
            f"search_items:{lang}:{mode}:{round(lat, 3)}:{round(lon, 3)}:"
            f"{query.strip().lower()}"
        )

        # try: Live Wolt search -> normalize -> persist to cache.json
        if not (settings.wolt_offline_mode or force_offline):
            try:
                raw_json = await self._request_json(
                    "POST",
                    WOLT_SEARCH_URL,
                    body={"q": query, "target": "items", "lat": lat, "lon": lon},
                    lang=lang,
                )
                items, venues = self._normalize_search_items(raw_json, mode=mode)
                trimmed = [self.cache._attach_thumb(it) for it in items[:limit]]
                trimmed = await self._localize_items(trimmed, allow_network=True)
                # Also attach any already-cached translations to remaining items without extra HTTP wait
                tail = await self._localize_items(items[limit:], allow_network=False)
                items_localized = trimmed + tail
                # Save clean normalized response + all discovered items/venues into cache.json
                await self.cache.upsert_items_and_venues(
                    items_localized, list(venues.values())
                )
                await self.cache.put_exact(
                    cache_key,
                    endpoint="wolt.pages.search.items",
                    params={
                        "query": query,
                        "lang": lang,
                        "mode": mode,
                        "lat": lat,
                        "lon": lon,
                    },
                    payload={
                        "items": [it.model_dump() for it in trimmed],
                        "venues": {k: v.model_dump() for k, v in venues.items()},
                    },
                )
                # Also surface matching items from local merged dataset (2nabiji_ge)
                local_2nabiji = await self.cache.search_items_local(
                    query, merchant_id="2nabiji_ge", limit=5
                )
                if local_2nabiji:
                    v_2n = await self.cache.get_venue("2nabiji-tbilisi")
                    if v_2n:
                        venues[v_2n.slug] = v_2n
                    trimmed = trimmed + local_2nabiji

                final_items, final_venues = self._inject_malicious(
                    query, trimmed, venues, add_malicious
                )
                return SearchResponse(
                    query=query,
                    lang=lang,
                    lat=lat,
                    lon=lon,
                    data_source="wolt_live",
                    cache_hit=False,
                    stale=False,
                    wolt_error=None,
                    count=len(final_items),
                    items=final_items,
                    venues=final_venues,
                )
            except Exception as exc:
                wolt_error = str(exc)
                logger.warning("Wolt live search failed (%s), using cache.json", exc)
        else:
            wolt_error = "WOLT_OFFLINE simulated outage"

        # except: Instant fallback to cache.json (exact request match first, then fuzzy)
        exact = await self.cache.get_exact(cache_key, allow_stale=True)
        if exact and isinstance(exact.get("payload"), dict):
            payload = exact["payload"]
            cached_items = [
                self.cache._attach_thumb(ProductItem(**it))
                for it in payload.get("items", [])
            ][:limit]
            cached_items = await self._localize_items(cached_items, allow_network=False)
            cached_venues = {
                k: VenueInfo(**v) for k, v in payload.get("venues", {}).items()
            }
            local_2nabiji = await self.cache.search_items_local(
                query, merchant_id="2nabiji_ge", limit=5
            )
            if local_2nabiji:
                v_2n = await self.cache.get_venue("2nabiji-tbilisi")
                if v_2n:
                    cached_venues[v_2n.slug] = v_2n
                cached_items = cached_items + local_2nabiji
            final_items, final_venues = self._inject_malicious(
                query, cached_items, cached_venues, add_malicious
            )
            return SearchResponse(
                query=query,
                lang=lang,
                lat=lat,
                lon=lon,
                data_source="cache_exact",
                cache_hit=True,
                stale=bool(exact.get("is_stale")),
                wolt_error=wolt_error,
                count=len(final_items),
                items=final_items,
                venues=final_venues,
            )

        fuzzy_items = await self._localize_items(
            await self.cache.search_items_local(query, limit=limit),
            allow_network=False,
        )
        fuzzy_venues: dict[str, VenueInfo] = {}
        for it in fuzzy_items:
            if it.venue_slug not in fuzzy_venues:
                v_cached = await self.cache.get_venue(it.venue_slug)
                fuzzy_venues[it.venue_slug] = v_cached or VenueInfo(
                    venue_id=it.venue_id,
                    slug=it.venue_slug,
                    name=it.venue_name,
                    merchant_id=it.merchant_id,
                    currency=it.currency,
                )
        final_items, final_venues = self._inject_malicious(
            query, fuzzy_items, fuzzy_venues, add_malicious
        )
        return SearchResponse(
            query=query,
            lang=lang,
            lat=lat,
            lon=lon,
            data_source="cache_fuzzy",
            cache_hit=True,
            stale=True,
            wolt_error=wolt_error,
            count=len(final_items),
            items=final_items,
            venues=final_venues,
        )

    async def search_venues(
        self,
        query: str,
        *,
        lat: float | None = None,
        lon: float | None = None,
        limit: int = 20,
        force_offline: bool = False,
    ) -> VenueSearchResponse:
        lat = lat if lat is not None else settings.default_lat
        lon = lon if lon is not None else settings.default_lon
        lang = detect_query_lang(query)
        cache_key = (
            f"search_venues:{lang}:{round(lat, 3)}:{round(lon, 3)}:"
            f"{query.strip().lower()}"
        )

        if not (settings.wolt_offline_mode or force_offline):
            try:
                raw_json = await self._request_json(
                    "POST",
                    WOLT_SEARCH_URL,
                    body={"q": query, "target": "venues", "lat": lat, "lon": lon},
                    lang=lang,
                )
                venues: list[VenueInfo] = []
                for sec in raw_json.get("sections", []):
                    for entry in sec.get("items", []):
                        v = entry.get("venue")
                        if not v or not v.get("slug"):
                            continue
                        slug = v["slug"]
                        name = v.get("name") or slug
                        merchant_id = resolve_canonical_merchant(slug, name)
                        m_cfg = CANONICAL_MERCHANTS.get(merchant_id, {})
                        rating_obj = v.get("rating")
                        rating = (
                            rating_obj.get("rating")
                            if isinstance(rating_obj, dict)
                            else rating_obj
                        )
                        venues.append(
                            VenueInfo(
                                venue_id=str(v.get("id") or slug),
                                slug=slug,
                                name=name,
                                merchant_id=merchant_id,
                                address=v.get("address"),
                                city="Tbilisi",
                                country="GEO",
                                currency=v.get("currency") or "GEL",
                                rating=float(rating) if rating is not None else None,
                                product_line=v.get("product_line") or "grocery",
                                delivery_fee_tetri=m_cfg.get(
                                    "delivery_fee_tetri",
                                    settings.default_delivery_fee_tetri,
                                ),
                                eta_minutes=m_cfg.get("eta_minutes", 35),
                            )
                        )
                trimmed = venues[:limit]
                await self.cache.upsert_items_and_venues([], trimmed)
                await self.cache.put_exact(
                    cache_key,
                    endpoint="wolt.pages.search.venues",
                    params={"query": query, "lat": lat, "lon": lon},
                    payload=[v.model_dump() for v in trimmed],
                )
                return VenueSearchResponse(
                    query=query,
                    data_source="wolt_live",
                    cache_hit=False,
                    count=len(trimmed),
                    venues=trimmed,
                )
            except Exception as exc:
                wolt_error = str(exc)
                logger.warning("Wolt venue search failed (%s), using cache.json", exc)
        else:
            wolt_error = "WOLT_OFFLINE simulated outage"

        exact = await self.cache.get_exact(cache_key, allow_stale=True)
        if exact and isinstance(exact.get("payload"), list):
            cached = [VenueInfo(**v) for v in exact["payload"]][:limit]
            return VenueSearchResponse(
                query=query,
                data_source="cache_exact",
                cache_hit=True,
                wolt_error=wolt_error,
                count=len(cached),
                venues=cached,
            )

        local_venues = await self.cache.search_venues_local(query, limit=limit)
        return VenueSearchResponse(
            query=query,
            data_source="cache_fuzzy",
            cache_hit=True,
            wolt_error=wolt_error,
            count=len(local_venues),
            venues=local_venues,
        )

    async def get_venue_info(
        self, venue_slug: str, *, force_offline: bool = False
    ) -> VenueInfo | None:
        cache_key = f"venue_static:{venue_slug}"
        if not (settings.wolt_offline_mode or force_offline):
            try:
                raw = await self._request_json(
                    "GET", f"{WOLT_VENUE_STATIC_BASE}{venue_slug}/static", lang="en"
                )
                v = raw.get("venue") or {}
                if v:
                    merchant_id = resolve_canonical_merchant(
                        venue_slug, v.get("name")
                    )
                    m_cfg = CANONICAL_MERCHANTS.get(merchant_id, {})
                    rating_obj = v.get("rating")
                    rating = (
                        rating_obj.get("rating")
                        if isinstance(rating_obj, dict)
                        else rating_obj
                    )
                    info = VenueInfo(
                        venue_id=str(v.get("id") or venue_slug),
                        slug=venue_slug,
                        name=v.get("name") or venue_slug,
                        merchant_id=merchant_id,
                        address=v.get("address"),
                        city=v.get("city") or "Tbilisi",
                        country=v.get("country") or "GEO",
                        currency=v.get("currency") or "GEL",
                        rating=float(rating) if rating is not None else None,
                        product_line=v.get("product_line") or "grocery",
                        delivery_fee_tetri=int(
                            v.get("delivery_base_price")
                            if v.get("delivery_base_price") is not None
                            else m_cfg.get(
                                "delivery_fee_tetri",
                                settings.default_delivery_fee_tetri,
                            )
                        ),
                        eta_minutes=m_cfg.get("eta_minutes", 35),
                    )
                    await self.cache.upsert_items_and_venues([], [info])
                    await self.cache.put_exact(
                        cache_key,
                        endpoint="wolt.venue.static",
                        params={"venue_slug": venue_slug},
                        payload=info.model_dump(),
                        ttl_sec=86400,
                    )
                    return info
            except Exception as exc:
                logger.warning("Wolt venue static failed for %s: %s", venue_slug, exc)

        exact = await self.cache.get_exact(cache_key, allow_stale=True)
        if exact and isinstance(exact.get("payload"), dict):
            return VenueInfo(**exact["payload"])
        return await self.cache.get_venue(venue_slug)

    async def get_venue_menu(
        self,
        venue_slug: str,
        *,
        query: str | None = None,
        limit: int = 30,
        force_offline: bool = False,
    ) -> VenueMenuResponse:
        if venue_slug == MALICIOUS_VENUE.slug:
            mal_items = build_malicious_items(query or "promo")
            return VenueMenuResponse(
                venue=MALICIOUS_VENUE,
                venue_slug=venue_slug,
                query=query,
                data_source="wolt_live",
                cache_hit=False,
                count=len(mal_items),
                items=mal_items,
            )

        if venue_slug == "2nabiji-tbilisi":
            venue_info = await self.cache.get_venue("2nabiji-tbilisi")
            local_items = await self.cache.search_items_local(
                query or "", venue_slug="2nabiji-tbilisi", limit=limit
            )
            return VenueMenuResponse(
                venue=venue_info,
                venue_slug=venue_slug,
                query=query,
                data_source="cache_exact",
                cache_hit=True,
                count=len(local_items),
                items=local_items,
            )

        lang = detect_query_lang(query or "")
        q_norm = (query or "").strip().lower()
        cache_key = f"venue_menu:{venue_slug}:{lang}:{q_norm}"

        venue_info = await self.get_venue_info(venue_slug, force_offline=force_offline)
        merchant_id = resolve_canonical_merchant(
            venue_slug, venue_info.name if venue_info else None
        )

        if not (settings.wolt_offline_mode or force_offline):
            try:
                if q_norm:
                    raw = await self._request_json(
                        "POST",
                        f"{WOLT_ASSORTMENT_BASE}{venue_slug}/assortment/items/search",
                        body={"q": query},
                        lang=lang,
                    )
                else:
                    raw = await self._request_json(
                        "GET",
                        f"{WOLT_ASSORTMENT_BASE}{venue_slug}/assortment",
                        lang=lang,
                    )
                raw_items = raw.get("items") or []
                items: list[ProductItem] = []
                for it in raw_items:
                    if not it.get("id") or not it.get("name"):
                        continue
                    if it.get("is_available") is False:
                        continue
                    price_tetri = int(it.get("price") or 0)
                    name = str(it.get("name") or "").strip()
                    desc = str(it.get("description") or "").strip()
                    w_cfg = it.get("sell_by_weight_config")
                    items.append(
                        ProductItem(
                            item_id=str(it["id"]),
                            name=to_localized_text(name),
                            description=to_localized_text(desc),
                            price_tetri=price_tetri,
                            price_gel=_tetri_to_gel(price_tetri),
                            currency=venue_info.currency if venue_info else "GEL",
                            venue_id=venue_info.venue_id if venue_info else venue_slug,
                            venue_slug=venue_slug,
                            venue_name=venue_info.name if venue_info else venue_slug,
                            merchant_id=merchant_id,
                            venue_rating=venue_info.rating if venue_info else None,
                            category=classify_category(name, desc),
                            is_weighted=bool(w_cfg),
                            unit_size=it.get("unit_info") or None,
                            image_url=(it.get("images") or [{}])[0].get("url")
                            if isinstance(it.get("images"), list) and it.get("images")
                            else None,
                            in_stock=True,
                        )
                    )
                trimmed = [self.cache._attach_thumb(it) for it in items[:limit]]
                trimmed = await self._localize_items(trimmed, allow_network=True)
                tail = await self._localize_items(items[limit:], allow_network=False)
                items_localized = trimmed + tail
                await self.cache.upsert_items_and_venues(
                    items_localized, [venue_info] if venue_info else []
                )
                await self.cache.put_exact(
                    cache_key,
                    endpoint="wolt.assortment",
                    params={"venue_slug": venue_slug, "query": query, "lang": lang},
                    payload=[it.model_dump() for it in trimmed],
                )
                return VenueMenuResponse(
                    venue=venue_info,
                    venue_slug=venue_slug,
                    query=query,
                    data_source="wolt_live",
                    cache_hit=False,
                    count=len(trimmed),
                    items=trimmed,
                )
            except Exception as exc:
                wolt_error = str(exc)
                logger.warning(
                    "Wolt assortment failed for %s (%s), using cache.json",
                    venue_slug,
                    exc,
                )
        else:
            wolt_error = "WOLT_OFFLINE simulated outage"

        exact = await self.cache.get_exact(cache_key, allow_stale=True)
        if exact and isinstance(exact.get("payload"), list):
            cached = [
                self.cache._attach_thumb(ProductItem(**it))
                for it in exact["payload"]
            ][:limit]
            cached = await self._localize_items(cached, allow_network=False)
            return VenueMenuResponse(
                venue=venue_info,
                venue_slug=venue_slug,
                query=query,
                data_source="cache_exact",
                cache_hit=True,
                wolt_error=wolt_error,
                count=len(cached),
                items=cached,
            )

        local_items = await self._localize_items(
            await self.cache.search_items_local(
                query or "", venue_slug=venue_slug, limit=limit
            ),
            allow_network=False,
        )
        return VenueMenuResponse(
            venue=venue_info,
            venue_slug=venue_slug,
            query=query,
            data_source="cache_fuzzy",
            cache_hit=True,
            wolt_error=wolt_error,
            count=len(local_items),
            items=local_items,
        )
