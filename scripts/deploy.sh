#!/usr/bin/env bash
# Deploy to a1 (dev.heybatumi.com). No Docker, no build step.
#
# Lesson encoded here: an ad-hoc rsync with a hand-typed path list silently
# skipped backend/guard/ twice, which made two fixes appear not to work. This
# script syncs the whole tree minus runtime data, then VERIFIES the server is
# running the code we just sent.
set -euo pipefail

HOST="${DEPLOY_HOST:-ubuntu@100.99.72.13}"
DEST="${DEPLOY_DEST:-~/1nabiji}"
ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"

echo "==> syncing $ROOT -> $HOST:$DEST"
rsync -az --delete \
  --exclude '.git' --exclude '.venv' --exclude '__pycache__' --exclude '*.pyc' \
  --exclude '.env' --exclude '*.db' --exclude '*.db-*' \
  --exclude 'merchant/cache.json' --exclude 'merchant/translations.json' \
  --exclude 'merchant/static/thumbs' --exclude 'keys' --exclude 'keys_*' \
  --exclude 'solana_rail/state.json' \
  "$ROOT"/ "$HOST:$DEST"/

echo "==> removing stale pre-split copies (they shadow backend/ and contracts/)"
ssh "$HOST" "cd $DEST && for d in guard merchant payment agent solana_rail app app_contracts; do [ -d \"\$d\" ] && rm -rf \"\$d\"; done; true"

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
