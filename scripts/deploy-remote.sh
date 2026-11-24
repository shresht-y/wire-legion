#!/bin/bash
# Runs on a legion host (fed over stdin by scripts/deploy.ps1). Keep this file ASCII: Windows PowerShell 5.1 pipes ASCII.
# Also run by scripts/autodeploy.sh on the host's schedule.
# Usage: bash -s -- <ref> <wait-minutes> [unattended]
#   unattended: if loops are still running after the wait, resume (when it wasn't paused before) instead of
#   leaving the legion paused for the owner; the next scheduled run tries again.
set -euo pipefail
export PATH="$HOME/.local/bin:$PATH" LEGION_CONFIG="$HOME/wire-legion-config" HERDR_SESSION=legion
REF="${1:-main}"
WAIT_MIN="${2:-45}"
MODE="${3:-}"
repo="$HOME/legion/wire-legion"
host="$(hostname)"

active() {
  legion status --json | jq '[.tasks[] | select(.state=="starting" or .state=="running" or .state=="usage_wait")] | length'
}

if [ -n "$(git -C "$repo" status --porcelain)" ]; then
  echo "[$host] $repo has local changes; hosts only run pushed code. Not deploying." >&2
  exit 2
fi

was_paused="$(legion status --json | jq -r .paused)"
legion pause >/dev/null

# Loops stop at their next iteration boundary; never pull under a running iteration.
waited=0
n="$(active)"
while [ "$n" -gt 0 ]; do
  if [ "$waited" -ge "$WAIT_MIN" ]; then
    if [ "$MODE" = "unattended" ] && [ "$was_paused" = "false" ]; then
      legion resume >/dev/null
      echo "[$host] $n loop(s) still running after $WAIT_MIN min. Resumed, not deployed; will retry." >&2
    else
      echo "[$host] $n loop(s) still running after $WAIT_MIN min. Left paused, not deployed." >&2
    fi
    exit 3
  fi
  echo "[$host] waiting for $n loop(s) to reach an iteration boundary..."
  sleep 60
  waited=$((waited + 1))
  n="$(active)"
done

before="$(git -C "$repo" rev-parse --short HEAD)"
deps_before="$(sha256sum "$repo/pyproject.toml")"
git -C "$repo" fetch -q origin
git -C "$repo" checkout -q "$REF"
git -C "$repo" merge -q --ff-only "origin/$REF"
after="$(git -C "$repo" rev-parse --short HEAD)"

if [ "$(sha256sum "$repo/pyproject.toml")" != "$deps_before" ]; then
  echo "[$host] pyproject.toml changed: reinstalling"
  uv tool install -q --reinstall --editable "$repo"
fi

legion doctor >/dev/null || { echo "[$host] legion doctor failed after deploy; left paused." >&2; exit 4; }

if [ "$was_paused" = "false" ]; then
  legion resume >/dev/null
  state="resumed"
else
  state="left paused (it was paused before the deploy)"
fi
echo "[$host] deployed $REF: $before -> $after; $state"
