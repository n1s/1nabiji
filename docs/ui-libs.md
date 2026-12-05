# UI libraries — plan

## Constraint (from PRD §2.5, normative)

> Python 3.11+, FastAPI, SQLite, **minimal HTML/JS frontend (no heavy build
> tools)**.

So the default answer is "no framework". This document says what we do use, what
we would add if forced, and the exact trigger for each addition.

## What we use today

| Need | Choice | Why |
|---|---|---|
| Layout, forms, chat | **Plain HTML + CSS** (`client/ui/{index,family,login,chat,approve}.html` + `static/app.css`) | one file per screen, no build step, works in a phone browser and inside a Telegram WebApp |
| Chat behaviour | **Vanilla JS** (≈450 lines in `chat.html`) | fetch + DOM; no reactivity needed for a linear conversation |
| Voice | `client/ui/static/voice.js` (Scribe WS) + `/api/voice/tts/stream` | browser APIs only; no bundler |
| Shared API layer | `client/ui/static/api.js` | one place for endpoints; returns `{ok,status,data,error}` instead of throwing |
| Telegram Mini Apps | **Telegram WebApp JS** (`telegram-web-app.js`) + `BiometricManager` | required by the platform; ~10 KB from Telegram's CDN |
| Icons / status | Emoji + inline SVG | zero deps |
| Fonts | system stack | no webfont request on a 3G phone |

## What we would add, and only when

| Trigger | Addition | Cost |
|---|---|---|
| A Mini App grows past ~300 lines of form logic | **Vite** (build only) + `lit-html` (~3 KB) | one build step, output stays static |
| Real-time updates on `/approve` (audit live tail) | `EventSource` (SSE) — **no library** | backend endpoint only |
| Component reuse across 3+ screens | **Alpine.js** (~15 KB, CDN, no build) | attribute-based, no toolchain |
| Charts for spending history | `uPlot` (~40 KB) or server-rendered SVG | avoid Chart.js (200 KB+) |
| Typed payloads for Mini Apps | `openapi-typescript` (dev-only, generated) | replaces hand-written JSON |
| Full SPA with routing | **Preact + Vite** (~10 KB runtime) | last resort; needs a build pipeline and `client/` becomes a package |

Deliberately rejected: React/Vue/Next for these pages (bundle + build + hydration
for three screens), any CSS framework (Tailwind needs a build; a 200-line
stylesheet does the job), component libraries (MUI/Ant = theming work we don't
have time for).

## Telegram Mini App specifics

- Load `https://telegram.org/js/telegram-web-app.js` — the only external script.
- Call `Telegram.WebApp.ready()` and `expand()` on load.
- `BiometricManager` requires **Bot API 7.2+** and HTTPS. Locally that means
  `cf tunnels quick-start http://127.0.0.1:8000` and `WEBAPP_URL` set to the
  tunnel URL — the same mechanism the dev branch already automates.
- Card entry: the Mini App posts to the provider form / backend; the page never
  stores or echoes a PAN.
- Keep the payload small: Telegram inlines the WebApp in a webview with a
  slow cold start on older Android phones.

## Accessibility for the target user

The parent is elderly; this matters more than any library choice:

- Minimum 18 px body text, 48 px tap targets, high contrast.
- One primary action per screen; no hidden gestures.
- Voice is always optional, never required (PRD §12: voice is not auth).
- Georgian text must not be truncated — test with the longest product names.

## Decision log

| Date | Decision | Reason |
|---|---|---|
| 2026-12-05 | No UI framework in `client/ui` | PRD constraint; 3 screens; no build step keeps the demo deployable as static files |
| 2026-12-06 | Five screens now (chat, family, login, legacy chat, legacy approve) and still no framework | plain HTML has held up; a build step would have cost more than it saved |
| 2026-12-06 | Telegram Mini App rewritten as a payment approval sheet, CSS-only animation | no images, no JS animation library; theme adopted from `themeParams` |
| 2026-12-05 | Mini Apps stay hand-written HTML | one form each; revisit with Vite if a third appears |
