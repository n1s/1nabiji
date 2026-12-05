#!/usr/bin/env bash
# Deploy to a1 (dev.heybatumi.com). No Docker, no build step.
#
# SOURCE OF TRUTH: `origin/master` is the deploy branch. This script does NOT
# ship whatever happens to be in your working tree — it exports the exact
# origin/master commit, so "what is live" and "what is on master" cannot drift.
#
# Lesson encoded here: an ad-hoc rsync with a hand-typed path list silently
# skipped backend/guard/ twice, which made two fixes appear not to work. The
# deploy therefore VERIFIES that the server imports the split layout before it
# reports success.
#
#   ./scripts/deploy.sh              # deploy origin/master
#   ./scripts/deploy.sh --from-worktree   # deploy uncommitted work (dev only)
set -euo pipefail

FROM_WORKTREE=0
[ "${1:-}" = "--from-worktree" ] && FROM_WORKTREE=1

HOST="${DEPLOY_HOST:-ubuntu@100.99.72.13}"
DEST="${DEPLOY_DEST:-~/1nabiji}"
ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"

if [ "$FROM_WORKTREE" -eq 1 ]; then
  echo "==> deploying WORKING TREE (not master) — for iteration only"
  SRC="$ROOT"
else
  git fetch origin master --quiet
  SRC="$(mktemp -d)"
  echo "==> exporting origin/master ($(git rev-parse --short origin/master))"
  git archive origin/master | tar -x -C "$SRC"
fi

echo "==> syncing $SRC -> $HOST:$DEST"
rsync -az --delete \
  --exclude '.git' --exclude '.venv' --exclude '__pycache__' --exclude '*.pyc' \
  --exclude '.env' --exclude '*.db' --exclude '*.db-*' \
  --exclude 'merchant/cache.json' --exclude 'merchant/translations.json' \
  --exclude 'merchant/static/thumbs' --exclude 'keys' --exclude 'keys_*' \
  --exclude 'solana_rail/state.json' \
  "$SRC"/ "$HOST:$DEST"/

echo "==> removing stale pre-split copies (they shadow backend/ and contracts/)"
ssh "$HOST" "cd $DEST && for d in guard merchant payment agent solana_rail app app_contracts; do [ -d \"\$d\" ] && rm -rf \"\$d\"; done; true"

echo "==> syncing dependencies (a merged pyproject.toml needs its packages)"
ssh "$HOST" "cd $DEST && ~/.local/bin/uv sync --no-dev 2>&1 | tail -3 || uv sync --no-dev 2>&1 | tail -3"

echo "==> verifying Python resolves the split tree"
ssh "$HOST" "cd $DEST && PYTHONPATH=backend:contracts .venv/bin/python - <<'PY'
import agent.clients, guard.main, app.main, app_contracts
for m in (agent.clients, guard.main, app.main):
    assert '/backend/' in m.__file__, f'stale import: {m.__file__}'
assert '/contracts/' in app_contracts.__file__, f'stale contracts: {app_contracts.__file__}'
print('imports OK:', agent.clients.__file__)
PY"

echo "==> restarting services"
ssh "$HOST" "sudo systemctl restart 1nabiji 1nabiji-telegram && sleep 12 && \
  systemctl is-active 1nabiji 1nabiji-telegram"

echo "==> smoke test"
curl -sf -o /dev/null https://dev.heybatumi.com/health && echo "health OK"

echo "==> live commit (must match what we shipped)"
ssh "$HOST" "cd $DEST && git rev-parse --short HEAD 2>/dev/null || echo '  (not a git checkout — content-only deploy)'"
