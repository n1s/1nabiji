#!/usr/bin/env bash
# One-shot installer for the pull-deploy agent on a1 (run from a
# Tailscale-connected machine). Installs scripts/pull_deploy.sh as a systemd
# service + timer (every minute) and makes ~/1nabiji a real git clone so
# `git fetch origin master` works there.
#
#   ./scripts/install_pull_deploy.sh
set -euo pipefail

HOST="${DEPLOY_HOST:-ubuntu@100.99.72.13}"
DEST="${DEPLOY_DEST:-/home/ubuntu/1nabiji}"
REPO_URL="https://github.com/n1s/1nabiji.git"

echo "==> making $DEST a git clone of $REPO_URL (content stays; .git added)"
ssh "$HOST" "cd $DEST && if [ -d .git ]; then echo 'already a git checkout'; else git init -q && git remote add origin $REPO_URL && git fetch origin master --quiet && git reset --soft origin/master >/dev/null; fi"

echo "==> installing pull_deploy.sh"
scp "$(dirname "${BASH_SOURCE[0]}")/pull_deploy.sh" "$HOST:$DEST/scripts/pull_deploy.sh"
ssh "$HOST" "chmod +x $DEST/scripts/pull_deploy.sh"

echo "==> installing systemd service + timer"
ssh "$HOST" "sudo tee /etc/systemd/system/1nabiji-pull-deploy.service >/dev/null <<'UNIT'
[Unit]
Description=1nabiji pull-deploy (deploy origin/master when tip changes)
After=network-online.target

[Service]
Type=oneshot
User=ubuntu
ExecStart=$DEST/scripts/pull_deploy.sh
UNIT
sudo tee /etc/systemd/system/1nabiji-pull-deploy.timer >/dev/null <<'UNIT'
[Unit]
Description=Run 1nabiji pull-deploy every minute

[Timer]
OnCalendar=*-*-* *:*:00
Persistent=true

[Install]
WantedBy=timers.target
UNIT
sudo systemctl daemon-reload && sudo systemctl enable --now 1nabiji-pull-deploy.timer"

echo "==> first run (deploys current origin/master if state is empty)"
ssh "$HOST" "sudo systemctl start 1nabiji-pull-deploy.service && cat $DEST/.deploy-state/last-deploy.log | tail -5"

echo "==> verify"
ssh "$HOST" "systemctl list-timers 1nabiji-pull-deploy.timer --no-pager | head -4"
echo "done."
