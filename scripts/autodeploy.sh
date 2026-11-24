#!/bin/bash
# Scheduled deploy on a legion host (run by systemd/legion-autodeploy.timer). Keep this file ASCII.
# Does nothing unless origin/main has moved; then runs deploy-remote.sh unattended.
# The whole body is one function so bash has parsed it before the deploy rewrites files in this checkout.
set -euo pipefail

main() {
  local repo="$HOME/legion/wire-legion" host branch here there tmp code
  host="$(hostname)"
  branch="$(git -C "$repo" rev-parse --abbrev-ref HEAD)"
  if [ "$branch" != "main" ]; then
    echo "[$host] checkout is on $branch (a deliberate branch deploy); skipping until it is back on main"
    return 0
  fi
  git -C "$repo" fetch -q origin main
  here="$(git -C "$repo" rev-parse HEAD)"
  there="$(git -C "$repo" rev-parse origin/main)"
  if [ "$here" = "$there" ]; then
    return 0
  fi
  if ! git -C "$repo" merge-base --is-ancestor "$here" "$there"; then
    echo "[$host] local main ${here:0:7} is not an ancestor of origin/main ${there:0:7}; not deploying" >&2
    return 2
  fi
  echo "[$host] origin/main moved: ${here:0:7} -> ${there:0:7}"
  # Run a copy: the deploy fast-forwards this checkout, deploy-remote.sh included.
  tmp="$(mktemp)"
  cp "$repo/scripts/deploy-remote.sh" "$tmp"
  code=0
  bash "$tmp" main 45 unattended || code=$?
  rm -f "$tmp"
  return "$code"
}

main "$@"
exit $?
