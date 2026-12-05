from __future__ import annotations

import logging
import time
import uuid
from datetime import datetime, timedelta, timezone

import aiohttp

from guard.audit_log import GuardDatabase
from guard.config import settings
from guard.models import FXQuote

logger = logging.getLogger("zaricart.guard.fx")


class NBGFeedService:
    """Official National Bank of Georgia (NBG) GEL/USD feed with 5-min TTL."""

    def __init__(self, db: GuardDatabase) -> None:
        self.db = db
        self._cached_quote: FXQuote | None = None
        self._cached_ts: float = 0.0

    async def get_quote(self, ttl_sec: int | None = None) -> FXQuote:
        ttl = ttl_sec or settings.fx_quote_ttl_sec
        now_m = time.monotonic()
        if self._cached_quote and (now_m - self._cached_ts) < ttl:
            return self._cached_quote

        now_dt = datetime.now(timezone.utc)
        exp_dt = now_dt + timedelta(seconds=ttl)
        quote_id = f"fx_{uuid.uuid4().hex[:10]}"

        try:
            async with aiohttp.ClientSession(
                timeout=aiohttp.ClientTimeout(total=5.0)
            ) as session:
                async with session.get(settings.nbg_fx_url) as resp:
                    if resp.status == 200:
                        data = await resp.json()
                        # Format: [{"date": ..., "currencies": [{"code":"USD","quantity":1,"rate":2.5902,...}]}]
                        if isinstance(data, list) and data:
                            for cur in data[0].get("currencies", []):
                                if cur.get("code") == "USD":
                                    qty = float(cur.get("quantity") or 1)
                                    rate = float(cur.get("rate"))
                                    gel_per_usd = round(rate / qty, 4)
                                    usdc_per_gel = round(1.0 / gel_per_usd, 6)
                                    quote = FXQuote(
                                        quote_id=quote_id,
                                        gel_per_usd=gel_per_usd,
                                        usdc_per_gel=usdc_per_gel,
                                        source="nbg_live",
                                        stale=False,
                                        fetched_at=now_dt.isoformat(),
                                        expires_at=exp_dt.isoformat(),
                                    )
                                    self._cached_quote = quote
                                    self._cached_ts = now_m
                                    self.db.save_fx_quote(quote.model_dump())
                                    return quote
        except Exception as exc:
            logger.warning("NBG FX fetch failed (%s), using cached/fallback rate", exc)

        # Fallback: last cached quote (marked stale if expired) or configured fallback
        if self._cached_quote:
            stale_q = self._cached_quote.model_copy(
                update={
                    "quote_id": quote_id,
                    "stale": True,
                    "fetched_at": now_dt.isoformat(),
                    "expires_at": exp_dt.isoformat(),
                }
            )
            self.db.save_fx_quote(stale_q.model_dump())
            return stale_q

        rate = settings.fx_fallback_gel_per_usd
        fallback_q = FXQuote(
            quote_id=quote_id,
            gel_per_usd=rate,
            usdc_per_gel=round(1.0 / rate, 6),
            source="nbg_fallback",
            stale=True,
            fetched_at=now_dt.isoformat(),
            expires_at=exp_dt.isoformat(),
        )
        self._cached_quote = fallback_q
        self._cached_ts = now_m
        self.db.save_fx_quote(fallback_q.model_dump())
        return fallback_q

    async def validate_or_get(
        self,
        *,
        quote_id: str | None = None,
        claimed_gel_per_usd: float | None = None,
        max_ttl_sec: int = 300,
    ) -> tuple[bool, FXQuote | None, str | None]:
        """Verify provided FX quote hasn't expired and claimed rate matches NBG."""
        live_quote = await self.get_quote(ttl_sec=max_ttl_sec)

        if quote_id:
            stored = self.db.get_fx_quote(quote_id)
            if not stored:
                return False, live_quote, f"unknown_fx_quote:{quote_id}"
            exp = datetime.fromisoformat(stored["expires_at"])
            if exp < datetime.now(timezone.utc):
                return False, live_quote, f"expired_fx_quote:{quote_id}"
            target_quote = FXQuote(**stored)
        else:
            target_quote = live_quote

        if claimed_gel_per_usd is not None:
            diff_ratio = abs(claimed_gel_per_usd - target_quote.gel_per_usd) / max(
                target_quote.gel_per_usd, 0.01
            )
            if diff_ratio > 0.015:
                return (
                    False,
                    target_quote,
                    f"fx_rate_tampering:claimed={claimed_gel_per_usd},canonical={target_quote.gel_per_usd}",
                )

        return True, target_quote, None
