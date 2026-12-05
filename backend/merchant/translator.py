from __future__ import annotations

import asyncio
import json
import logging
import os
import re
import time
from pathlib import Path
from urllib.parse import quote

import aiohttp

from merchant.models import LocalizedText

logger = logging.getLogger("zaricart.merchant.translator")

_KA_RE = re.compile(r"[\u10A0-\u10FF]")
_RU_RE = re.compile(r"[\u0400-\u04FF]")
_LETTER_RE = re.compile(r"[A-Za-z\u10A0-\u10FF\u0400-\u04FF]")

CLIENTS5_URL = "https://clients5.google.com/translate_a/t"
GTX_URL = "https://translate.googleapis.com/translate_a/single"


def _detect_lang(text: str) -> str:
    if _KA_RE.search(text):
        return "ka"
    if _RU_RE.search(text):
        return "ru"
    return "en"


def _chunk_texts(
    texts: list[str], *, max_items: int = 15, max_url_chars: int = 3200
) -> list[list[str]]:
    """Split texts into safe GET chunks without exceeding URL length limits."""
    chunks: list[list[str]] = []
    cur: list[str] = []
    cur_len = 0
    for txt in texts:
        enc_len = len(quote(txt, safe="")) + 4  # "&q="
        if cur and (len(cur) >= max_items or cur_len + enc_len > max_url_chars):
            chunks.append(cur)
            cur = []
            cur_len = 0
        cur.append(txt)
        cur_len += enc_len
    if cur:
        chunks.append(cur)
    return chunks


class TranslatorService:
    """Bidirectional ka <-> en translator with independent multi-q GET & JSON cache."""

    def __init__(self, path: Path, *, online_enabled: bool = True) -> None:
        self.path = path
        self.online_enabled = online_enabled
        self._lock = asyncio.Lock()
        self._rate_lock = asyncio.Lock()
        self._next_req_at = 0.0
        self._last_mtime_ns: int = 0
        self._map: dict[str, str] = {}
        self._load()

    def _load(self) -> None:
        if not self.path.exists():
            return
        try:
            st = self.path.stat()
            raw = self.path.read_text(encoding="utf-8")
            loaded = json.loads(raw) if raw.strip() else {}
            if isinstance(loaded, dict):
                self._map = {str(k): str(v) for k, v in loaded.items()}
                self._last_mtime_ns = st.st_mtime_ns
        except Exception:
            self._map = {}

    def _reload_if_disk_newer(self) -> None:
        if not self.path.exists():
            return
        try:
            st = self.path.stat()
            if st.st_mtime_ns > self._last_mtime_ns:
                raw = self.path.read_text(encoding="utf-8")
                loaded = json.loads(raw) if raw.strip() else {}
                if isinstance(loaded, dict):
                    self._map = {
                        **{str(k): str(v) for k, v in loaded.items()},
                        **self._map,
                    }
                    self._last_mtime_ns = st.st_mtime_ns
        except Exception:
            pass

    def _save_sync(self) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        payload = json.dumps(self._map, ensure_ascii=False, indent=2)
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

    @staticmethod
    def _key(src: str, tgt: str, text: str) -> str:
        return f"{src}->{tgt}::{text}"

    def get_cached(self, text: str, src: str, tgt: str) -> str | None:
        return self._map.get(self._key(src, tgt, text))

    async def _pace(self, gap_sec: float = 0.12) -> None:
        async with self._rate_lock:
            now = time.monotonic()
            if self._next_req_at > now:
                await asyncio.sleep(self._next_req_at - now)
            self._next_req_at = time.monotonic() + gap_sec

    async def _fetch_one(
        self, session: aiohttp.ClientSession, text: str, src: str, tgt: str
    ) -> str | None:
        res = await self._fetch_group(session, [text], src, tgt)
        return res[0] if res else None

    async def _fetch_group(
        self,
        session: aiohttp.ClientSession,
        texts: list[str],
        src: str,
        tgt: str,
    ) -> list[str] | None:
        """Translate a group of independent strings via multi-q GET (exact 1:1 array)."""
        params: list[tuple[str, str]] = [
            ("client", "dict-chrome-ex"),
            ("sl", src),
            ("tl", tgt),
        ] + [("q", t) for t in texts]

        for attempt in range(4):
            await self._pace(0.12 if attempt == 0 else 1.5 * attempt)
            try:
                async with session.get(CLIENTS5_URL, params=params) as resp:
                    if resp.status == 429 or resp.status >= 500:
                        if attempt < 3:
                            await asyncio.sleep(3.0 * (attempt + 1))
                            continue
                        break
                    if resp.status != 200:
                        break
                    data = await resp.json(content_type=None)
                    if isinstance(data, list) and len(data) == len(texts):
                        parsed = [
                            str(item[0] if isinstance(item, list) else item).strip()
                            for item in data
                        ]
                        return parsed
                    break
            except Exception:
                if attempt < 3:
                    await asyncio.sleep(0.5 * (attempt + 1))

        # Fallback: single GTX request if only 1 string
        if len(texts) == 1:
            try:
                async with session.get(
                    GTX_URL,
                    params={
                        "client": "gtx",
                        "sl": src,
                        "tl": tgt,
                        "dt": "t",
                        "q": texts[0],
                    },
                ) as resp:
                    if resp.status == 200:
                        data = await resp.json(content_type=None)
                        if isinstance(data, list) and data and isinstance(data[0], list):
                            tr = "".join(
                                str(part[0])
                                for part in data[0]
                                if isinstance(part, list) and part and part[0]
                            ).strip()
                            return [tr] if tr else None
            except Exception:
                return None
        return None

    async def translate_many(
        self,
        tasks: list[tuple[str, str, str]],
        *,
        concurrency: int = 2,
        allow_network: bool = True,
    ) -> dict[tuple[str, str, str], str]:
        """Translate unique (src, tgt, text) entries using cached JSON + safe multi-q GET."""
        results: dict[tuple[str, str, str], str] = {}
        pending: list[tuple[str, str, str]] = []

        async with self._lock:
            self._reload_if_disk_newer()
            for src, tgt, raw_text in tasks:
                text = (raw_text or "").strip()
                if not text or not _LETTER_RE.search(text):
                    results[(src, tgt, raw_text)] = text
                    continue
                k = self._key(src, tgt, text)
                if k in self._map and self._map[k]:
                    results[(src, tgt, raw_text)] = self._map[k]
                else:
                    pending.append((src, tgt, text))

        unique_pending = list(dict.fromkeys(pending))
        if not unique_pending or not (allow_network and self.online_enabled):
            return results

        # Group by (src, tgt) -> URL-safe chunks of independent q= params
        by_pair: dict[tuple[str, str], list[str]] = {}
        for src, tgt, text in unique_pending:
            by_pair.setdefault((src, tgt), []).append(text)

        work_chunks: list[tuple[str, str, list[str]]] = []
        for (src, tgt), texts in by_pair.items():
            for ch in _chunk_texts(texts, max_items=15, max_url_chars=3200):
                work_chunks.append((src, tgt, ch))

        sem = asyncio.Semaphore(min(concurrency, 3))
        timeout = aiohttp.ClientTimeout(total=10.0)
        new_entries: dict[str, str] = {}
        done_strings = 0

        async with aiohttp.ClientSession(
            timeout=timeout,
            headers={"User-Agent": "Mozilla/5.0"},
        ) as session:

            async def _worker(src: str, tgt: str, chunk: list[str]) -> None:
                nonlocal done_strings
                async with sem:
                    if len(chunk) == 1:
                        tr_one = await self._fetch_one(session, chunk[0], src, tgt)
                        tr_list = [tr_one] if tr_one else None
                    else:
                        tr_list = await self._fetch_group(session, chunk, src, tgt)
                        # If a group failed or mismatched length, fall back 1-by-1
                        if tr_list is None:
                            tr_list = []
                            for single in chunk:
                                tr_s = await self._fetch_one(session, single, src, tgt)
                                tr_list.append(tr_s or "")

                if tr_list and len(tr_list) == len(chunk):
                    for orig_txt, tr_txt in zip(chunk, tr_list):
                        if tr_txt:
                            k = self._key(src, tgt, orig_txt)
                            new_entries[k] = tr_txt
                            results[(src, tgt, orig_txt)] = tr_txt

                done_strings += len(chunk)
                if len(new_entries) >= 150:
                    snapshot = dict(new_entries)
                    new_entries.clear()
                    async with self._lock:
                        self._reload_if_disk_newer()
                        self._map.update(snapshot)
                        self._save_sync()
                    logger.info(
                        "Translated %d / %d unique strings (saved total=%d)...",
                        done_strings,
                        len(unique_pending),
                        len(self._map),
                    )

            await asyncio.gather(
                *[_worker(src, tgt, ch) for src, tgt, ch in work_chunks]
            )

        if new_entries:
            async with self._lock:
                self._reload_if_disk_newer()
                self._map.update(new_entries)
                self._save_sync()

        return results

    async def localize_items_fields(
        self,
        raw_pairs: list[tuple[str, str]],
        *,
        allow_network: bool = True,
        concurrency: int = 2,
    ) -> list[tuple[LocalizedText, LocalizedText]]:
        """Return [(LocalizedText(name), LocalizedText(description)), ...] with ka & en populated."""
        tasks: list[tuple[str, str, str]] = []
        classified: list[tuple[str, str, str, str]] = []

        for raw_name, raw_desc in raw_pairs:
            n = (raw_name or "").strip()
            d = (raw_desc or "").strip()
            n_lang = _detect_lang(n) if n else ""
            d_lang = _detect_lang(d) if d else ""
            classified.append((n, n_lang, d, d_lang))

            if n and _LETTER_RE.search(n):
                if n_lang == "ka":
                    tasks.append(("ka", "en", n))
                elif n_lang == "ru":
                    tasks.append(("ru", "en", n))
                    tasks.append(("ru", "ka", n))
                else:
                    tasks.append(("en", "ka", n))

            if d and _LETTER_RE.search(d):
                if d_lang == "ka":
                    tasks.append(("ka", "en", d))
                elif d_lang == "ru":
                    tasks.append(("ru", "en", d))
                    tasks.append(("ru", "ka", d))
                else:
                    tasks.append(("en", "ka", d))

        translated = await self.translate_many(
            tasks, concurrency=concurrency, allow_network=allow_network
        )

        out: list[tuple[LocalizedText, LocalizedText]] = []
        for n, n_lang, d, d_lang in classified:
            if not n:
                loc_name = LocalizedText(en="", ka="")
            elif not _LETTER_RE.search(n):
                loc_name = LocalizedText(en=n, ka=n)
            elif n_lang == "ka":
                loc_name = LocalizedText(
                    en=translated.get(("ka", "en", n), ""), ka=n
                )
            elif n_lang == "ru":
                loc_name = LocalizedText(
                    en=translated.get(("ru", "en", n), ""),
                    ka=translated.get(("ru", "ka", n), ""),
                )
            else:
                loc_name = LocalizedText(
                    en=n, ka=translated.get(("en", "ka", n), "")
                )

            if not d:
                loc_desc = LocalizedText(en="", ka="")
            elif not _LETTER_RE.search(d):
                loc_desc = LocalizedText(en=d, ka=d)
            elif d_lang == "ka":
                loc_desc = LocalizedText(
                    en=translated.get(("ka", "en", d), ""), ka=d
                )
            elif d_lang == "ru":
                loc_desc = LocalizedText(
                    en=translated.get(("ru", "en", d), ""),
                    ka=translated.get(("ru", "ka", d), ""),
                )
            else:
                loc_desc = LocalizedText(
                    en=d, ka=translated.get(("en", "ka", d), "")
                )

            out.append((loc_name, loc_desc))
        return out
