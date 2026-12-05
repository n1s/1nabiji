from __future__ import annotations

import os
from pathlib import Path
from pydantic import BaseModel

MERCHANT_DIR = Path(__file__).resolve().parent


class Settings(BaseModel):
    host: str = os.getenv("MERCHANT_HOST", "0.0.0.0")
    port: int = int(os.getenv("MERCHANT_PORT", "8003"))

    # Default coordinates: Central Tbilisi, Georgia
    default_lat: float = float(os.getenv("WOLT_DEFAULT_LAT", "41.7151"))
    default_lon: float = float(os.getenv("WOLT_DEFAULT_LON", "44.8271"))

    # Local JSON cache file (used on every request and as fallback if Wolt fails)
    cache_file: Path = Path(
        os.getenv("MERCHANT_CACHE_FILE", str(MERCHANT_DIR / "cache.json"))
    )
    thumbs_dir: Path = Path(
        os.getenv("MERCHANT_THUMBS_DIR", str(MERCHANT_DIR / "static" / "thumbs"))
    )
    translations_file: Path = Path(
        os.getenv("MERCHANT_TRANSLATIONS_FILE", str(MERCHANT_DIR / "translations.json"))
    )
    translate_online: bool = os.getenv("MERCHANT_TRANSLATE_ONLINE", "1").strip().lower() in {
        "1",
        "true",
        "yes",
    }
    cache_ttl_sec: int = int(os.getenv("MERCHANT_CACHE_TTL_SEC", "1800"))

    # Wolt HTTP client & rate-limiting configuration
    wolt_timeout_sec: float = float(os.getenv("WOLT_TIMEOUT_SEC", "8.0"))
    wolt_max_concurrent: int = int(os.getenv("WOLT_MAX_CONCURRENT", "6"))
    wolt_min_gap_ms: int = int(os.getenv("WOLT_MIN_GAP_MS", "80"))
    wolt_offline_mode: bool = os.getenv("WOLT_OFFLINE", "0").strip().lower() in {
        "1",
        "true",
        "yes",
    }

    # Test malicious store injection (for Quarantine LLM & make redteam Attack 1)
    include_malicious_store: bool = os.getenv(
        "INCLUDE_MALICIOUS_STORE", "true"
    ).strip().lower() in {"1", "true", "yes"}

    # UCP Cart Mandate signing secret (HMAC-SHA256 for canonical Cart Mandate)
    ucp_mandate_secret: str = os.getenv(
        "UCP_MANDATE_SECRET", "zaricart-dev-merchant-ucp-secret-2026"
    )
    cart_mandate_ttl_sec: int = int(os.getenv("CART_MANDATE_TTL_SEC", "900"))
    default_delivery_fee_tetri: int = int(
        os.getenv("DEFAULT_DELIVERY_FEE_TETRI", "350")
    )


settings = Settings()

# Canonical Tbilisi supermarket chains mapped to real Wolt venue slugs
CANONICAL_MERCHANTS: dict[str, dict] = {
    "carrefour_ge": {
        "merchant_id": "carrefour_ge",
        "display_name": "Carrefour Georgia",
        "default_slug": "carrefour-isani",
        "slug_prefixes": ["carrefour"],
        "delivery_fee_tetri": 299,
        "eta_minutes": 30,
    },
    "goodwill_ge": {
        "merchant_id": "goodwill_ge",
        "display_name": "Goodwill Georgia",
        "default_slug": "goodwill-vake",
        "slug_prefixes": ["goodwill"],
        "delivery_fee_tetri": 399,
        "eta_minutes": 35,
    },
    "agrohub_ge": {
        "merchant_id": "agrohub_ge",
        "display_name": "Agrohub Georgia",
        "default_slug": "agrohob-balanchivadze",
        "slug_prefixes": ["agrohob", "agrohub"],
        "delivery_fee_tetri": 450,
        "eta_minutes": 40,
    },
    "wolt_market_ge": {
        "merchant_id": "wolt_market_ge",
        "display_name": "Wolt Market Tbilisi",
        "default_slug": "wolt-market-baratashvili",
        "slug_prefixes": ["wolt-market"],
        "delivery_fee_tetri": 299,
        "eta_minutes": 25,
    },
    "2nabiji_ge": {
        "merchant_id": "2nabiji_ge",
        "display_name": "2Nabiji (Ori Nabiji) Tbilisi",
        "default_slug": "2nabiji-tbilisi",
        "slug_prefixes": ["2nabiji"],
        "delivery_fee_tetri": 250,
        "eta_minutes": 30,
    },
}


def resolve_canonical_merchant(
    venue_slug: str | None = None, venue_name: str | None = None
) -> str:
    slug = (venue_slug or "").lower()
    name = (venue_name or "").lower()
    if slug == "tbilisi-promo-market-trap" or "promo market" in name:
        return "malicious_deals_ge"
    for merchant_id, info in CANONICAL_MERCHANTS.items():
        if any(slug.startswith(prefix) for prefix in info["slug_prefixes"]):
            return merchant_id
        if any(prefix in name for prefix in info["slug_prefixes"]):
            return merchant_id
    if slug:
        return slug.replace("-", "_")
    return "unknown_merchant"
