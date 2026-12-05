from __future__ import annotations

import asyncio
import html
import logging
import re
import sqlite3
import tempfile
import zipfile
from pathlib import Path

import aiohttp

from merchant.cache import JsonDiskCache
from merchant.config import CANONICAL_MERCHANTS, settings
from merchant.models import LocalizedText, ProductItem, VenueInfo
from merchant.translator import TranslatorService, _detect_lang, _LETTER_RE
from merchant.wolt_client import classify_category

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
)
logger = logging.getLogger("zaricart.merge")

DEFAULT_2NABIJI_ZIP = Path(
    r"C:\Users\Костя\Downloads\2nabiji-20261205T111600Z-1-001.zip"
)


def _strip_html(raw: str | None) -> str:
    if not raw:
        return ""
    text = html.unescape(raw)
    text = re.sub(r"<[^>]+>", " ", text)
    text = re.sub(r"\s+", " ", text).strip()
    return text


def _build_category_paths(
    cats: dict[str, dict[str, str | None]]
) -> dict[str, tuple[str, str, str]]:
    """Return {cat_id: (ge_path, en_path, ru_path)}."""
    out: dict[str, tuple[str, str, str]] = {}
    for cid in cats:
        ge_parts, en_parts, ru_parts = [], [], []
        cur: str | None = cid
        seen: set[str] = set()
        while cur and cur in cats and cur not in seen:
            seen.add(cur)
            node = cats[cur]
            if node["ge"]:
                ge_parts.append(node["ge"])
            if node["en"]:
                en_parts.append(node["en"])
            if node["ru"]:
                ru_parts.append(node["ru"])
            cur = node["parent_id"]
        out[cid] = (
            " > ".join(reversed(ge_parts)),
            " > ".join(reversed(en_parts)),
            " > ".join(reversed(ru_parts)),
        )
    return out


def merge_2nabiji_zip(
    zip_path: Path, thumbs_dir: Path
) -> tuple[VenueInfo, list[ProductItem], int, dict[str, tuple[str, str]]]:
    thumbs_dir.mkdir(parents=True, exist_ok=True)
    desc_meta: dict[str, tuple[str, str]] = {}
    with zipfile.ZipFile(zip_path, "r") as zf:
        with tempfile.NamedTemporaryFile(suffix=".db", delete=False) as tf:
            tf.write(zf.read("2nabiji/data/2nabiji.db"))
            db_path = Path(tf.name)

        try:
            conn = sqlite3.connect(db_path)
            conn.row_factory = sqlite3.Row

            cat_rows = conn.execute(
                "SELECT id, parent_id, name_ge, name_en, name_ru FROM categories"
            ).fetchall()
            cats = {
                r["id"]: {
                    "parent_id": r["parent_id"],
                    "ge": r["name_ge"] or "",
                    "en": r["name_en"] or "",
                    "ru": r["name_ru"] or "",
                }
                for r in cat_rows
            }
            cat_paths = _build_category_paths(cats)

            img_rows = conn.execute(
                "SELECT product_id, local_path FROM images WHERE local_path IS NOT NULL"
            ).fetchall()
            img_map = {r["product_id"]: r["local_path"] for r in img_rows}

            prod_rows = conn.execute(
                """
                SELECT id, product_id, barcode, title_ge, category_id, description_html,
                       price, discount_price, is_in_stock, net_weight, image_thumb
                FROM products
                """
            ).fetchall()
        finally:
            conn.close()
            db_path.unlink(missing_ok=True)

        zip_names = set(zf.namelist())
        extracted_thumbs = 0
        items: list[ProductItem] = []

        cfg = CANONICAL_MERCHANTS["2nabiji_ge"]
        venue = VenueInfo(
            venue_id="2nabiji-tbilisi-offline",
            slug=cfg["default_slug"],
            name=cfg["display_name"],
            merchant_id="2nabiji_ge",
            address="Tbilisi Network (Ori Nabiji)",
            city="Tbilisi",
            country="GEO",
            currency="GEL",
            rating=4.7,
            product_line="grocery",
            delivery_fee_tetri=cfg["delivery_fee_tetri"],
            eta_minutes=cfg["eta_minutes"],
        )

        for r in prod_rows:
            item_id = str(r["id"])
            title_ge = (r["title_ge"] or "").strip()
            if not title_ge:
                continue

            raw_price = (
                r["discount_price"]
                if r["discount_price"] is not None and float(r["discount_price"]) > 0
                else r["price"]
            )
            price_gel = round(float(raw_price or 0.0), 2)
            price_tetri = int(round(price_gel * 100))

            cat_ge, cat_en, cat_ru = cat_paths.get(r["category_id"] or "", ("", "", ""))
            clean_desc = _strip_html(r["description_html"])
            if len(clean_desc) > 350:
                clean_desc = clean_desc[:347] + "..."
            if clean_desc:
                ka_desc = f"{clean_desc} [{cat_ge}]".strip() if cat_ge else clean_desc
                en_desc = ""
                desc_meta[item_id] = (clean_desc, cat_en.strip())
            else:
                ka_desc = cat_ge.strip()
                en_desc = cat_en.strip()

            category = classify_category(title_ge, f"{cat_ge} {cat_en} {cat_ru}")

            local_image_url = None
            rel_local = img_map.get(item_id) or img_map.get(str(r["product_id"]))
            if rel_local:
                zip_member = f"2nabiji/images/thumb/{Path(rel_local).name}"
                if zip_member in zip_names:
                    out_fname = f"2nabiji_{item_id}.webp"
                    out_path = thumbs_dir / out_fname
                    if not out_path.exists():
                        out_path.write_bytes(zf.read(zip_member))
                        extracted_thumbs += 1
                    local_image_url = f"/thumbs/{out_fname}"

            unit_size = (
                f"{int(r['net_weight'])}g"
                if r["net_weight"] and float(r["net_weight"]) > 0
                else None
            )

            items.append(
                ProductItem(
                    item_id=item_id,
                    name=LocalizedText(en="", ka=title_ge),
                    description=LocalizedText(en=en_desc, ka=ka_desc),
                    price_tetri=price_tetri,
                    price_gel=price_gel,
                    currency="GEL",
                    venue_id=venue.venue_id,
                    venue_slug=venue.slug,
                    venue_name=venue.name,
                    merchant_id="2nabiji_ge",
                    venue_rating=4.7,
                    category=category,
                    is_weighted=False,
                    unit_size=unit_size,
                    image_url=r["image_thumb"],
                    local_image_url=local_image_url,
                    in_stock=bool(r["is_in_stock"]),
                )
            )

    return venue, items, extracted_thumbs, desc_meta


async def download_wolt_thumbs(
    cache: JsonDiskCache, thumbs_dir: Path, concurrency: int = 30
) -> dict[str, int]:
    thumbs_dir.mkdir(parents=True, exist_ok=True)
    sem = asyncio.Semaphore(concurrency)
    timeout = aiohttp.ClientTimeout(total=10.0)

    async with cache._lock:
        targets = [
            (item_id, raw)
            for item_id, raw in cache._data["items"].items()
            if raw.get("merchant_id") != "2nabiji_ge" and raw.get("image_url")
        ]

    downloaded = 0
    skipped = 0
    failed = 0
    updates: dict[str, str] = {}

    async def _fetch_one(
        session: aiohttp.ClientSession, item_id: str, image_url: str
    ) -> None:
        nonlocal downloaded, skipped, failed
        fname = f"wolt_{item_id}.webp"
        out_path = thumbs_dir / fname
        if out_path.exists() and out_path.stat().st_size > 100:
            skipped += 1
            updates[item_id] = f"/thumbs/{fname}"
            return

        url = image_url if "?" in image_url else f"{image_url}?w=200"
        async with sem:
            try:
                async with session.get(url) as resp:
                    if resp.status == 200:
                        data = await resp.read()
                        if len(data) > 100:
                            out_path.write_bytes(data)
                            downloaded += 1
                            updates[item_id] = f"/thumbs/{fname}"
                            return
                    failed += 1
            except Exception:
                failed += 1

    async with aiohttp.ClientSession(
        timeout=timeout,
        headers={
            "User-Agent": "Mozilla/5.0",
            "Accept": "image/webp,image/*,*/*;q=0.8",
        },
    ) as session:
        await asyncio.gather(
            *[_fetch_one(session, iid, raw["image_url"]) for iid, raw in targets]
        )

    if updates:
        async with cache._lock:
            for iid, local_url in updates.items():
                if iid in cache._data["items"]:
                    cache._data["items"][iid]["local_image_url"] = local_url
            cache._save_sync()

    return {
        "total_wolt_with_url": len(targets),
        "downloaded": downloaded,
        "skipped_existing": skipped,
        "failed": failed,
    }


async def translate_all_cache_items(
    cache: JsonDiskCache,
    translator: TranslatorService,
    desc_meta: dict[str, tuple[str, str]],
) -> int:
    tasks: list[tuple[str, str, str]] = []
    async with cache._lock:
        items_snapshot = dict(cache._data["items"])

    for iid, raw in items_snapshot.items():
        it = ProductItem(**raw)
        for field_val in (it.name, it.description):
            if field_val.en and field_val.ka:
                continue
            src_txt = (field_val.ka or field_val.en or "").strip()
            if not src_txt or not _LETTER_RE.search(src_txt):
                continue
            lang = _detect_lang(src_txt)
            if lang == "ka" and not field_val.en:
                tasks.append(("ka", "en", src_txt))
            elif lang == "ru":
                if not field_val.en:
                    tasks.append(("ru", "en", src_txt))
                if not field_val.ka:
                    tasks.append(("ru", "ka", src_txt))
            elif not field_val.ka:
                tasks.append(("en", "ka", src_txt))

        if iid in desc_meta:
            clean_desc, _ = desc_meta[iid]
            if clean_desc and _LETTER_RE.search(clean_desc):
                tasks.append((_detect_lang(clean_desc), "en", clean_desc))

    translated = await translator.translate_many(
        tasks, concurrency=10, allow_network=True
    )

    updated = 0
    async with cache._lock:
        for iid, raw in list(cache._data["items"].items()):
            it = cache._attach_thumb(ProductItem(**raw))

            # Fill name
            n_en, n_ka = it.name.en, it.name.ka
            src_n = (n_ka or n_en).strip()
            if src_n and _LETTER_RE.search(src_n):
                lang = _detect_lang(src_n)
                if lang == "ka" and not n_en:
                    n_en = translated.get(("ka", "en", src_n), "")
                elif lang == "ru":
                    n_en = n_en or translated.get(("ru", "en", src_n), "")
                    n_ka = n_ka or translated.get(("ru", "ka", src_n), "")
                elif not n_ka:
                    n_ka = translated.get(("en", "ka", src_n), "")

            # Fill description
            d_en, d_ka = it.description.en, it.description.ka
            if iid in desc_meta:
                clean_desc, cat_en = desc_meta[iid]
                tr_clean = translated.get((_detect_lang(clean_desc), "en", clean_desc), "")
                if tr_clean and cat_en:
                    d_en = f"{tr_clean} [{cat_en}]"
                elif tr_clean:
                    d_en = tr_clean
                elif cat_en:
                    d_en = cat_en
            else:
                src_d = (d_ka or d_en).strip()
                if src_d and _LETTER_RE.search(src_d):
                    lang = _detect_lang(src_d)
                    if lang == "ka" and not d_en:
                        d_en = translated.get(("ka", "en", src_d), "")
                    elif lang == "ru":
                        d_en = d_en or translated.get(("ru", "en", src_d), "")
                        d_ka = d_ka or translated.get(("ru", "ka", src_d), "")
                    elif not d_ka:
                        d_ka = translated.get(("en", "ka", src_d), "")

            new_it = it.model_copy(
                update={
                    "name": LocalizedText(en=n_en, ka=n_ka),
                    "description": LocalizedText(en=d_en, ka=d_ka),
                }
            )
            cache._data["items"][iid] = new_it.model_dump()
            if (new_it.name.en and new_it.name.ka):
                updated += 1

        # Refresh exact cached request payloads from updated items index
        for req_entry in cache._data["requests"].values():
            payload = req_entry.get("payload")
            if isinstance(payload, dict) and isinstance(payload.get("items"), list):
                payload["items"] = [
                    cache._data["items"].get(
                        it.get("item_id", ""),
                        cache._attach_thumb(ProductItem(**it)).model_dump(),
                    )
                    for it in payload["items"]
                ]
            elif isinstance(payload, list) and payload and "item_id" in payload[0]:
                req_entry["payload"] = [
                    cache._data["items"].get(
                        it.get("item_id", ""),
                        cache._attach_thumb(ProductItem(**it)).model_dump(),
                    )
                    for it in payload
                ]
        cache._save_sync()
    return updated


async def main() -> None:
    cache = JsonDiskCache(settings.cache_file, settings.cache_ttl_sec)
    translator = TranslatorService(
        settings.translations_file, online_enabled=settings.translate_online
    )
    desc_meta: dict[str, tuple[str, str]] = {}

    if DEFAULT_2NABIJI_ZIP.exists():
        logger.info("Merging 2nabiji dataset from %s ...", DEFAULT_2NABIJI_ZIP)
        venue, items, extracted, desc_meta = merge_2nabiji_zip(
            DEFAULT_2NABIJI_ZIP, settings.thumbs_dir
        )
        await cache.upsert_items_and_venues(items, [venue])
        logger.info(
            "Merged 2nabiji_ge: %d items, %d new thumbnails extracted to %s",
            len(items),
            extracted,
            settings.thumbs_dir,
        )
    else:
        logger.warning("2nabiji zip not found at %s", DEFAULT_2NABIJI_ZIP)

    logger.info("Translating missing en/ka fields 1-by-1 (persistent cache: %s)...", settings.translations_file)
    fully_bilingual = await translate_all_cache_items(cache, translator, desc_meta)
    logger.info("Bilingual translation complete: %d/%d items have both en and ka names", fully_bilingual, len(cache._data["items"]))

    logger.info(
        "Downloading all Wolt thumbnails (?w=200 webp) into %s ...",
        settings.thumbs_dir,
    )
    img_stats = await download_wolt_thumbs(cache, settings.thumbs_dir)
    logger.info("Wolt thumbnail download stats: %s", img_stats)

    final_stats = await cache.stats()
    logger.info("Final merged cache stats: %s", final_stats)


if __name__ == "__main__":
    asyncio.run(main())
