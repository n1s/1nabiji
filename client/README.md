# client/ — static assets only

Nothing here may hold a secret or enforce a rule. This tree is safe to make
public and safe to serve from a CDN.

```
client/
├── ui/                 parent + family web pages
│   ├── chat.html       /chat  — parent shopping conversation
│   ├── approve.html    /approve — family HITL + mandates + audit
│   └── static/voice.js mic loop (Scribe WS + TTS stream)
└── mini-apps/
    └── telegram/index.html   Telegram WebApp: BiometricManager + card form
```

## Contract

- Backend serves these via `CLIENT_UI_DIR` (default `client/ui`) and
  `CLIENT_MINIAPP_DIR` (default `client/mini-apps/telegram`).
- Every network call goes to a documented backend route (`/agent/*`,
  `/api/*`, `/guard/*`, `/payment/*`). No business rules in JS.
- Secrets never appear here: no bot token, no ElevenLabs key, no card PAN.
  The Mini App collects a `BiometricManager` assertion; the **server** verifies
  it (`verify_telegram_init_data`).

## UI libraries — decision

See [`docs/ui-libs.md`](../docs/ui-libs.md). Short version: **no framework**.
Plain HTML + a small amount of vanilla JS, consistent with the PRD's
"minimal HTML/JS frontend (no heavy build tools)" constraint. If a Mini App ever
needs a form library, the first step is a Vite build outputting into
`client/mini-apps/<name>/`, not a framework in `ui/`.
