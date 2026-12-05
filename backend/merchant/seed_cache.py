from __future__ import annotations

import asyncio
import logging

from merchant.cache import JsonDiskCache
from merchant.config import CANONICAL_MERCHANTS, settings
from merchant.wolt_client import WoltClient

logging.basicConfig(level=logging.INFO)
logger = logging.getLogger("zaricart.seed_cache")

SEED_QUERIES = [
    # English grocery essentials
    "milk",
    "bread",
    "eggs",
    "cheese",
    "butter",
    "apples",
    "water",
    "tomato",
    "chicken",
    "wine",
    # Georgian grocery essentials
    "რძე",
    "პური",
    "კვერცხი",
    "ყველი",
    "კარაქი",
    "წყალი",
    "ვაშლი",
]


async def seed() -> None:
    cache = JsonDiskCache(settings.cache_file, settings.cache_ttl_sec)
    wolt = WoltClient(cache)

    logger.info("Seeding Wolt venues in Tbilisi...")
    for vq in ["Carrefour", "Goodwill", "Agrohub"]:
        res = await wolt.search_venues(vq, limit=10)
        logger.info("Venues '%s': source=%s count=%d", vq, res.data_source, res.count)

    logger.info("Seeding Tbilisi product queries into %s...", settings.cache_file)
    for q in SEED_QUERIES:
        res = await wolt.search_products(q, limit=25, include_malicious=False)
        logger.info("Query '%s': source=%s count=%d", q, res.data_source, res.count)

    for m_id, cfg in CANONICAL_MERCHANTS.items():
        slug = cfg["default_slug"]
        for q in ["milk", "bread", "რძე", "პური"]:
            res = await wolt.get_venue_menu(slug, query=q, limit=15)
            logger.info(
                "Venue '%s' (%s) query='%s': source=%s count=%d",
                m_id,
                slug,
                q,
                res.data_source,
                res.count,
            )

    stats = await cache.stats()
    logger.info("Cache seed complete: %s", stats)


if __name__ == "__main__":
    asyncio.run(seed())
