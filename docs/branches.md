# Working in parallel — branch & worktree policy

Three worktrees exist on this machine. This file says who owns what, so agents
don't collide.

| Worktree | Branch | Role |
|---|---|---|
| `~/git/1nabiji` | `master` | **release + deploy branch.** `scripts/deploy.sh` ships `origin/master`. |
| `~/git/1nabiji-dev` | `dev` | **frozen** — identical to `master`, no new commits. Kept as an integration point for collaborators who already push here. |
| `~/git/1nabiji-telegram` | `telegram` | superseded, reference only |
| `~/git/1nabiji-voice` | `voice` | superseded, reference only |

## The rule

**`origin/master` is the product and the deploy branch.** Feature work lands on
short-lived branches and merges into `master`.

`dev` is **frozen**: it points at the same commit as `master` and must not
receive new commits. It exists only so collaborators who already push to `dev`
are not broken — a push there should be treated as "rebase onto master" instead.

New work: branch from `origin/master`, in its own worktree, owning a disjoint
path set.

```bash
git -C ~/git/1nabiji fetch origin
git -C ~/git/1nabiji worktree add ../1nabiji-<topic> -b <topic> origin/master
cp ~/git/1nabiji-dev/.env ../1nabiji-<topic>/.env      # .env never travels
cd ../1nabiji-<topic> && uv sync
```

## File ownership (avoid overlaps)

| Path | Owner branch | Do not touch from |
|---|---|---|
| `app/voice/**` | `master` (providers.py) | voice branch is superseded |
| `app/channels/telegram/bot.py`, `router.py`, `__main__.py`, `static/` | `master` (upstream biometry) | — |
| `app/channels/telegram/{bridge,handlers,fsm,settings}.py` | `master` (shopping channel) | — |
| `backend/{guard,merchant,payment,agent,solana_rail}/` | upstream (`origin/master`) | feature branches read-only |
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
cd ~/git/1nabiji-dev && uv run pytest tests backend/guard/tests backend/merchant/tests backend/payment/tests -q
git fetch origin && git rebase origin/master   # keep the branch linear
```

## Deployment hazard: stale pre-split copies

The repo moved to `backend/` + `contracts/` + `client/` (option C). A server
that was first deployed **before** the split still has `guard/`, `merchant/`,
`payment/`, `agent/`, `solana_rail/`, `app/` at the repo root. With
`PYTHONPATH=backend:contracts`, Python resolves `import agent.clients` to the
**root** copy — so code changes land in `backend/agent/` and never take effect.

This is exactly how a security fix appeared to do nothing in production.

```bash
# one-time cleanup on any host deployed before the split
ssh a1 'cd ~/1nabiji && for d in guard merchant payment agent solana_rail app; do sudo rm -rf "$d"; done'

# verify which file Python actually imports, BEFORE restarting
ssh a1 'cd ~/1nabiji && PYTHONPATH=backend:contracts .venv/bin/python -c \
  "import agent.clients as c, guard.merchant_client as g; print(c.__file__); print(g.__file__)"'
# expected: .../1nabiji/backend/agent/clients.py  (not .../1nabiji/agent/...)

# deploy: sync only the split trees, never the repo root
rsync -az --exclude .venv --exclude __pycache__ --exclude .env --exclude '*.db' \
  backend/app backend/guard backend/merchant backend/payment backend/agent \
  backend/solana_rail contracts client tests \
  a1:~/1nabiji/
```
