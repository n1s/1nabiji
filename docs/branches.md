# Working in parallel — branch & worktree policy

Three worktrees exist on this machine. This file says who owns what, so agents
don't collide.

| Worktree | Branch | Base | Owns | Status |
|---|---|---|---|---|
| `~/git/1nabiji` | `master` | — | frozen scaffold | do not commit here |
| `~/git/1nabiji-dev` | `telegram-shopping` | `origin/dev` | **integration point**: voice providers, telegram shopping channel | active |
| `~/git/1nabiji-telegram` | `telegram` | `master` | original telegram channel (pre-dev) | superseded, keep for reference |
| `~/git/1nabiji-voice` | `voice` | `master` | original voice layer (pre-dev) | superseded, keep for reference |

## The rule

**`origin/dev` is the product. Everything reconciles onto it.** `master` is a
stale scaffold and must not receive feature work.

New work: branch from `origin/dev`, in its own worktree, owning a disjoint path
set.

```bash
git -C ~/git/1nabiji fetch origin
git -C ~/git/1nabiji worktree add ../1nabiji-<topic> -b <topic> origin/dev
cp ~/git/1nabiji-dev/.env ../1nabiji-<topic>/.env      # .env never travels
cd ../1nabiji-<topic> && uv sync
```

## File ownership (avoid overlaps)

| Path | Owner branch | Do not touch from |
|---|---|---|
| `app/voice/**` | `telegram-shopping` (providers.py) | voice branch is superseded |
| `app/channels/telegram/bot.py`, `router.py`, `__main__.py`, `static/` | `telegram-shopping` (dev's biometry) | — |
| `app/channels/telegram/{bridge,handlers,fsm,settings}.py` | `telegram-shopping` (shopping channel) | — |
| `merchant/`, `guard/`, `payment/`, `agent/`, `solana_rail/` | `origin/dev` upstream | feature branches read-only |
| `app/main.py` | integration branch only | — |

If two branches must touch one file, the second one rebases on the first after
it merges — never hand-merge long-lived duplicates.

## Porting from the superseded branches

The pre-dev branches contain material worth keeping; port it **file by file**,
never by merging the branches:

| From | File | Into | Why |
|---|---|---|---|
| `voice` | `app/voice/README.md` §Live-verified | `app/voice/README.md` | real protocol facts: `/realtime` WS path, `input_audio_chunk` wire format, realtime-STT-exempt-from-abuse-gate finding |
| `voice` | `app/voice/VOICE.md` | `app/voice/VOICE.md` | voice PRD (constraints + AC) |
| `voice` | `app/ui/static/voice.js` | `app/ui/static/` | mic loop: committed transcripts, auto-resume, degrade-to-text |
| `telegram` | `app/channels/telegram/{bridge,handlers,fsm,settings}.py` + `TELEGRAM.md` | same paths on `telegram-shopping` | shopping conversation channel; must be rewritten as an adapter over `agent_main.agent_chat` |

## Known environment state

- `.env` in `~/git/1nabiji-dev` comes from `/home/n1/Downloads/env` plus the
  voice block. It is gitignored; each worktree needs its own copy.
- `ELEVENLABS_API_KEY` is set, but **TTS still returns 401
  `detected_unusual_activity`** from this machine (VPN/datacenter IP abuse gate).
  Realtime STT WebSocket is exempt and works. Fix: non-VPN egress, paid plan,
  or ask ElevenLabs support to clear the flag. See `app/voice/README.md`.
- `OPENAI_API_KEY` (Groq) is configured, so `VOICE_STT_PROVIDER=auto` resolves
  to `groq_whisper` for STT and `elevenlabs` for TTS.

## Before merging to `dev`

```bash
cd ~/git/1nabiji-dev && uv run pytest tests merchant/tests guard/tests payment/tests -q
git fetch origin && git rebase origin/dev      # keep the branch linear
```
