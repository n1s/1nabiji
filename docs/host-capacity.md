# Host capacity — can a1 run everything?

Measured 2026-12-06 on a1 (OCI, 2 vCPU, 951 MB RAM, 3 GB swap, 49 GB disk).

## Current usage

| Process | RSS | Notes |
|---|---|---|
| `1nabiji` (monolith, uvicorn 1 worker) | 110 MB | FastAPI + LangGraph + aiogram + httpx |
| `1nabiji-telegram` (bot + Mini App server) | 169 MB | second Python process, same venv; being merged into the monolith |
| `tailscaled` | 41 MB | |
| `caddy` | 26 MB | TLS + reverse proxy |
| OS + unattended-upgrades | ~250 MB | |
| **Total used** | **586 / 951 MB** | ~365 MB "available", 3 GB swap free |

Load average ~0.1 on 2 vCPU — CPU is idle.

## Verdict: yes for the demo, no for a real household

**Fits comfortably today.** Two Python processes, 336 MB combined, one of them
mostly imported modules (LangGraph + aiogram are heavy imports). Caddy handles
TLS and static files for free.

### What pushes it over

| Load | Cost | Fits? |
|---|---|---|
| Concurrent agent turns (LangGraph + Groq streaming) | ~20–40 MB each in flight | 5–8 concurrent, then swap |
| Local LLM (`LLM_PROFILE=local_qwen3`) | 8–20 GB | **never** on this box |
| Postgres instead of SQLite | +80–150 MB | yes, but pointless here |
| Solana RPC polling | small, but bursts | yes |
| Image thumbnails (14 MB of webp) served by Caddy | ~0 RAM | yes |
| Whisper STT locally | 1–2 GB | no (we use Groq/ElevenLabs APIs) |

### The real risks, not RAM

1. **Two Python processes duplicate imports.** `app.main` and
   `app.channels.telegram` both import FastAPI, aiogram, LangGraph. The bot is
   being merged into the monolith's own polling task (one process, one
   lifespan) to save ~150 MB. Do that before worrying about the CPU.
2. **No swap pressure today, but no headroom either.** 338 MB free with 3 GB
   swap. A memory leak in a long-lived process would page, not crash — slow but
   survivable. `MemoryMax=512M` on the monolith and `256M` on the bot turn a
   leak into a clean restart instead of an OOM kill of something random.
3. **Single worker = single core.** One slow request (an LLM call taking 4 s)
   blocks nothing else in async FastAPI, but CPU-bound work (hashing, image
   processing) would. Keep CPU work out of the request path.

## Recommendation

- **Now (demo):** keep as is. It works, it's measured, it's cheap.
- **Before the demo:** merge the Telegram bot into the monolith process
  (one `lifespan` task), saving ~150 MB and one systemd unit.
- **If it ever needs to be real:** 2 GB RAM minimum, or move the LLM out
  (already external: Groq) and keep the box as a thin edge. The architecture is
  already right for that — services are separate apps with health endpoints.
