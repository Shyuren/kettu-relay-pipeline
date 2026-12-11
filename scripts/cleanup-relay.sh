#!/usr/bin/env bash
# Immediately remove a superseded relay leg or discarded worktree + branch.
# Usage: cleanup-relay.sh <repo-root> <branch-name>
set -euo pipefail

if [[ $# -ne 2 ]]; then
  echo "Usage: $0 <repo-root> <branch-name>" >&2
  exit 2
fi

REPO="$1"
BRANCH="$2"

case "$BRANCH" in
  main|master|dev|HEAD|"")
    echo "[cleanup-relay] Refusing to delete protected branch: $BRANCH" >&2
    exit 3
    ;;
esac

# Find any worktree currently checked out on BRANCH
WT_PATH="$(git -C "$REPO" worktree list --porcelain | awk -v b="refs/heads/$BRANCH" '
  /^worktree / { wt = substr($0, 10) }
  /^branch /   { if ($2 == b) print wt }
')"

if [[ -n "$WT_PATH" && "$WT_PATH" != "$REPO" ]]; then
  echo "[cleanup-relay] Removing worktree: $WT_PATH"
  git -C "$REPO" worktree remove --force "$WT_PATH" || true
fi

git -C "$REPO" worktree prune || true

if git -C "$REPO" show-ref --verify --quiet "refs/heads/$BRANCH"; then
  echo "[cleanup-relay] Deleting branch: $BRANCH"
  git -C "$REPO" branch -D "$BRANCH"
fi
