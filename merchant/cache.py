from __future__ import annotations

import asyncio
import json
import os
import re
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from merchant.models import ProductItem, VenueInfo


def _now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def _tokenize(text: str) -> set[str]:
    return {t for t in re.findall(r"[\w]+", (text or "").lower()) if len(t) >= 2}


# Multilingual Russian <-> English <-> Georgian grocery roots for offline & 2Nabiji search
GROCERY_SYNONYMS: list[tuple[str, ...]] = [
    ("лук", "onion", "ხახვ"),
    ("капуст", "cabbage", "კომბოსტ"),
    ("карто", "potato", "კარტოფილ"),
    ("помидор", "томат", "tomato", "პომიდორ"),
    ("огур", "cucumber", "კიტრ"),
    ("чеснок", "garlic", "ნიორ"),
    ("морков", "carrot", "სტაფილ"),
    ("баклажан", "eggplant", "ბადრიჯ"),
    ("перец", "pepper", "წიწაკ"),
    ("яблок", "apple", "ვაშლ"),
    ("банан", "banana", "ბანან"),
    ("лимон", "lemon", "ლიმონ"),
    ("апельсин", "orange", "ფორთოხ"),
    ("мандарин", "tangerine", "მანდარინ"),
    ("виноград", "grape", "ყურძენ"),
    ("гриб", "mushroom", "სოკო"),
    ("зелен", "кинз", "укроп", "петрушк", "herbs", "ქინძ", "კამა", "ოხრახუშ", "მწვანილ"),
    ("молок", "milk", "რძე", "რძის"),
    ("хлеб", "батон", "bread", "პურ", "ლავაშ", "lavash", "ბაგეტ", "baguette"),
    ("черн", "чёрн", "темн", "ржан", "бородин", "black", "dark", "rye", "brown", "შავ", "ჭვავ", "ცეხვილ", "ბოროდინ"),
    ("бел", "white", "თეთრ"),
    ("тост", "toast", "ტოსტ"),
    ("сыр", "cheese", "ყველ"),
    ("яйц", "яиц", "egg", "eggs", "კვერცხ"),
    ("масл", "сливоч", "butter", "oil", "კარაქ", "ზეთ"),
    ("оливк", "olive", "ზეითუნ"),
    ("сметан", "sour cream", "არაჟ"),
    ("творог", "cottage", "ხაჭო"),
    ("мацони", "кефир", "йогурт", "yogurt", "matsoni", "kefir", "მაწონ", "კეფირ", "იოგურტ"),
    ("кури", "курин", "филе", "chicken", "fillet", "ქათმ", "ქათამ", "ფილე"),
    ("мяс", "говяд", "свин", "meat", "beef", "pork", "steak", "ხორც", "სტეიკ"),
    ("рыб", "fish", "თევზ"),
    ("колбас", "сосис", "sausage", "ძეხვ", "სოსის"),
    ("рис", "rice", "ბრინჯ"),
    ("греч", "buckwheat", "წიწიბურ"),
    ("макарон", "паст", "спагет", "pasta", "მაკარონ", "სპაგეტ"),
    ("мук", "flour", "ფქვილ"),
    ("сахар", "sugar", "შაქარ"),
    ("сол", "salt", "მარილ"),
    ("вод", "water", "წყალ", "წყლი"),
    ("газир", "минерал", "sparkling", "carbonated", "mineral", "borjomi", "likani", "nabeghlavi", "გაზიან", "მინერალ", "ბორჯომ", "ლიკან", "ნაბეღლავ"),
    ("негазир", "still", "უგაზო"),
    ("сок", "juice", "წვენ"),
    ("чай", "чая", "tea", "ჩაი"),
    ("зелен", "green", "მწვან"),
    ("коф", "coffee", "ყავა"),
    ("вин", "wine", "ღვინ"),
    ("пив", "beer", "ლუდ"),
    ("чач", "chacha", "ჭაჭ"),
    ("водк", "vodka", "არაყ"),
    ("хачапур", "khachapuri", "ხაჭაპურ"),
    ("шоколад", "chocolate", "შოკოლად"),
]


def _term_matches(term: str, text: str) -> bool:
    """Match ASCII words on word boundaries (avoiding 'tea' in 'steak' or 'can' in 'cancer'); prefix match non-ASCII roots."""
    if not term or not text:
        return False
    if term.isascii():
        if " " in term:
            return term in text
        return bool(re.search(rf"\b{re.escape(term)}(?:s|es)?\b", text))
    return term in text


def _expand_query_terms(query: str) -> list[str]:
    q_low = (query or "").strip().lower()
    if not q_low:
        return []
    terms = [q_low]
    for tok in _tokenize(q_low):
        if tok not in terms:
            terms.append(tok)
    for group in GROCERY_SYNONYMS:
        if any(_term_matches(stem, q_low) for stem in group):
            for stem in group:
                if stem not in terms:
                    terms.append(stem)
    return terms


class JsonDiskCache:
    """Persistent JSON cache for every Wolt API call + normalized item/venue index.

    Guarantees atomic writes to `cache.json` and instant local fallback whenever
    Wolt returns 429, times out, or network/Wi-Fi drops during the demo.
    """

    def __init__(self, path: Path, default_ttl_sec: int = 1800) -> None:
        self.path = path
        self.default_ttl_sec = default_ttl_sec
        self._lock = asyncio.Lock()
        self._last_mtime_ns: int = 0
        self._data: dict[str, Any] = {
            "schema_version": 1,
            "updated_at": _now_iso(),
            "requests": {},
            "venues": {},
            "items": {},
        }
        self._load()

    def _load(self) -> None:
        if not self.path.exists():
            self.path.parent.mkdir(parents=True, exist_ok=True)
            self._save_sync()
            return
        try:
            st = self.path.stat()
            raw = self.path.read_text(encoding="utf-8")
            loaded = json.loads(raw) if raw.strip() else {}
            if isinstance(loaded, dict):
                self._data["requests"] = loaded.get("requests", {})
                self._data["venues"] = loaded.get("venues", {})
                self._data["items"] = loaded.get("items", {})
                self._data["updated_at"] = loaded.get("updated_at", _now_iso())
                self._last_mtime_ns = st.st_mtime_ns
        except Exception:
            # Never crash on corrupted cache; start clean and re-populate
            self._save_sync()

    def _reload_if_disk_newer(self) -> None:
        if not self.path.exists():
            return
        try:
            st = self.path.stat()
            if st.st_mtime_ns > self._last_mtime_ns:
                raw = self.path.read_text(encoding="utf-8")
                loaded = json.loads(raw) if raw.strip() else {}
                if isinstance(loaded, dict):
                    # Merge disk updates with in-memory data instead of losing either
                    disk_reqs = loaded.get("requests", {})
                    disk_venues = loaded.get("venues", {})
                    disk_items = loaded.get("items", {})
                    self._data["requests"] = {**disk_reqs, **self._data["requests"]}
                    self._data["venues"] = {**disk_venues, **self._data["venues"]}
                    self._data["items"] = {**disk_items, **self._data["items"]}
                    self._last_mtime_ns = st.st_mtime_ns
        except Exception:
            pass

    def _save_sync(self) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self._data["updated_at"] = _now_iso()
        payload = json.dumps(self._data, ensure_ascii=False, indent=2)
        tmp_path = self.path.with_name(
            f"{self.path.stem}.{os.getpid()}.{id(payload)}.tmp"
        )
        try:
            tmp_path.write_text(payload, encoding="utf-8")
            for attempt in range(5):
                try:
                    os.replace(tmp_path, self.path)
                    self._last_mtime_ns = self.path.stat().st_mtime_ns
                    return
                except PermissionError:
                    if attempt == 4:
                        raise
                    time.sleep(0.05 * (attempt + 1))
        finally:
            if tmp_path.exists():
                try:
                    tmp_path.unlink()
                except OSError:
                    pass

    async def get_exact(
        self, key: str, allow_stale: bool = False
    ) -> dict[str, Any] | None:
        async with self._lock:
            self._reload_if_disk_newer()
            entry = self._data["requests"].get(key)
            if not entry:
                return None
            age = time.time() - float(entry.get("stored_at_ts", 0))
            ttl = float(entry.get("ttl_sec", self.default_ttl_sec))
            is_stale = age > ttl
            if is_stale and not allow_stale:
                return None
            return {**entry, "is_stale": is_stale, "age_sec": round(age, 2)}

    async def put_exact(
        self,
        key: str,
        endpoint: str,
        params: dict[str, Any],
        payload: Any,
        ttl_sec: int | None = None,
    ) -> None:
        async with self._lock:
            self._reload_if_disk_newer()
            self._data["requests"][key] = {
                "endpoint": endpoint,
                "params": params,
                "stored_at": _now_iso(),
                "stored_at_ts": time.time(),
                "ttl_sec": ttl_sec if ttl_sec is not None else self.default_ttl_sec,
                "payload": payload,
            }
            self._save_sync()

    async def upsert_items_and_venues(
        self, items: list[ProductItem], venues: list[VenueInfo] | None = None
    ) -> None:
        async with self._lock:
            self._reload_if_disk_newer()
            for item in items:
                if item.venue_slug == "tbilisi-promo-market-trap":
                    continue
                self._data["items"][item.item_id] = item.model_dump()
            for v in venues or []:
                if v.slug == "tbilisi-promo-market-trap":
                    continue
                self._data["venues"][v.slug] = v.model_dump()
            self._save_sync()

    @staticmethod
    def _attach_thumb(item: ProductItem) -> ProductItem:
        if item.local_image_url:
            return item
        from merchant.config import settings

        prefix = "2nabiji" if item.merchant_id == "2nabiji_ge" else "wolt"
        fname = f"{prefix}_{item.item_id}.webp"
        if (settings.thumbs_dir / fname).exists():
            return item.model_copy(update={"local_image_url": f"/thumbs/{fname}"})
        return item

    async def get_item(self, item_id: str) -> ProductItem | None:
        async with self._lock:
            self._reload_if_disk_newer()
            raw = self._data["items"].get(item_id)
            return self._attach_thumb(ProductItem(**raw)) if raw else None

    async def get_venue(self, venue_slug: str) -> VenueInfo | None:
        async with self._lock:
            self._reload_if_disk_newer()
            raw = self._data["venues"].get(venue_slug)
            return VenueInfo(**raw) if raw else None

    @staticmethod
    def _text_pair(val: Any) -> str:
        if isinstance(val, dict):
            return f"{val.get('en', '')} {val.get('ka', '')}".strip()
        return str(val or "").strip()

    async def search_items_local(
        self,
        query: str,
        venue_slug: str | None = None,
        merchant_id: str | None = None,
        limit: int = 25,
    ) -> list[ProductItem]:
        async with self._lock:
            self._reload_if_disk_newer()
            q_low = (query or "").strip().lower()
            terms = _expand_query_terms(q_low)
            scored: list[tuple[float, ProductItem]] = []
            for raw in self._data["items"].values():
                if venue_slug and raw.get("venue_slug") != venue_slug:
                    continue
                if merchant_id and raw.get("merchant_id") != merchant_id:
                    continue
                name = self._text_pair(raw.get("name")).lower()
                desc = self._text_pair(raw.get("description")).lower()
                cat = (raw.get("category") or "").lower()
                haystack = f"{name} {desc} {cat}"
                score = 0.0
                if q_low and _term_matches(q_low, name):
                    score += 8.0
                elif q_low and _term_matches(q_low, haystack):
                    score += 4.0
                for term in terms:
                    if _term_matches(term, name):
                        score += 5.0
                    elif _term_matches(term, haystack):
                        score += 1.5
                if not q_low:
                    score = 1.0
                if score > 0:
                    scored.append((score, self._attach_thumb(ProductItem(**raw))))
            scored.sort(key=lambda pair: (-pair[0], pair[1].price_tetri))
            return [item for _, item in scored[:limit]]

    async def search_venues_local(
        self, query: str = "", limit: int = 20
    ) -> list[VenueInfo]:
        async with self._lock:
            self._reload_if_disk_newer()
            q_low = (query or "").strip().lower()
            out: list[VenueInfo] = []
            for raw in self._data["venues"].values():
                hay = f"{raw.get('name', '')} {raw.get('slug', '')} {raw.get('merchant_id', '')}".lower()
                if not q_low or q_low in hay:
                    out.append(VenueInfo(**raw))
            return out[:limit]

    async def stats(self) -> dict[str, Any]:
        from merchant.config import settings

        async with self._lock:
            self._reload_if_disk_newer()
            thumbs_count = (
                sum(1 for _ in settings.thumbs_dir.glob("*.webp"))
                if settings.thumbs_dir.exists()
                else 0
            )
            by_merchant: dict[str, int] = {}
            for raw in self._data["items"].values():
                m = raw.get("merchant_id") or "unknown"
                by_merchant[m] = by_merchant.get(m, 0) + 1
            top_merchants = dict(
                sorted(by_merchant.items(), key=lambda kv: -kv[1])[:8]
            )
            return {
                "cache_file": str(self.path),
                "exists": self.path.exists(),
                "updated_at": self._data.get("updated_at"),
                "cached_requests": len(self._data["requests"]),
                "cached_items": len(self._data["items"]),
                "cached_venues": len(self._data["venues"]),
                "thumbs_count": thumbs_count,
                "top_merchants": top_merchants,
            }
