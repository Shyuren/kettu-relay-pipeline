#!/usr/bin/env bash
# Purely local disk GC + watermark fuse (ZERO network / API calls).
# Cleans orphan worktrees, merged temporary branches, and stale /tmp/codex-guard state.
set -euo pipefail

MIN_FREE_KB="${PIPELINE_MIN_FREE_KB:-3145728}"  # 3 GB
MAX_USE_PCT="${PIPELINE_MAX_USE_PCT:-85}"
ORPHAN_HOURS="${PIPELINE_ORPHAN_HOURS:-24}"
GUARD_STATE_DIR="${CODEX_GUARD_STATE_DIR:-/tmp/codex-guard}"
PROJECTS_ROOT="${PIPELINE_PROJECTS_ROOT:-$HOME/projects}"

check_disk() {
  local target="${1:-/}"
  local avail_kb use_pct
  read -r avail_kb use_pct < <(df -Pk "$target" | awk 'NR==2 {gsub(/%/,"",$5); print $4, $5}')
  echo "[gc] Disk ($target): avail=$((avail_kb / 1024))MB, used=${use_pct}%"
  if (( avail_kb < MIN_FREE_KB || use_pct > MAX_USE_PCT )); then
    return 1
  fi
  return 0
}

clean_repo() {
  local repo="$1"
  [[ -d "$repo/.git" ]] || return 0
  echo "[gc] Pruning repo: $repo"
  git -C "$repo" worktree prune --expire="${ORPHAN_HOURS}.hours.ago" 2>/dev/null || git -C "$repo" worktree prune 2>/dev/null || true

  # Delete local temporary kettu/relay branches already merged into HEAD
  local current_branch
  current_branch="$(git -C "$repo" rev-parse --abbrev-ref HEAD 2>/dev/null || echo "")"
  while IFS= read -r br; do
    br="${br#\* }"
    br="$(echo "$br" | xargs)"
    [[ -z "$br" || "$br" == "$current_branch" || "$br" == "main" || "$br" == "master" || "$br" == "dev" ]] && continue
    # Only delete if no active worktree checks it out
    if ! git -C "$repo" worktree list --porcelain | grep -q "^branch refs/heads/${br}$"; then
      echo "[gc] Deleting merged branch: $br"
      git -C "$repo" branch -d "$br" 2>/dev/null || true
    fi
  done < <(git -C "$repo" branch --merged 2>/dev/null || true)

  git -C "$repo" gc --auto --quiet 2>/dev/null || true
}

# 1. Clean stale guard state files (> 7 days)
if [[ -d "$GUARD_STATE_DIR" ]]; then
  find "$GUARD_STATE_DIR" -type f -name '*.json' -mtime +7 -delete 2>/dev/null || true
fi

# 2. Clean target repos (passed as args, or discovered under PROJECTS_ROOT)
if [[ $# -gt 0 && "${1:-}" != "--check-only" ]]; then
  for r in "$@"; do
    clean_repo "$r"
  done
elif [[ "${1:-}" != "--check-only" && -d "$PROJECTS_ROOT" ]]; then
  while IFS= read -r gitdir; do
    clean_repo "$(dirname "$gitdir")"
  done < <(find "$PROJECTS_ROOT" -maxdepth 3 -name .git -type d 2>/dev/null || true)
fi

# 3. Check disk watermark fuse
if ! check_disk "/"; then
  echo "[gc] DISK_FUSE_TRIPPED: Free space < $((MIN_FREE_KB / 1024))MB or usage > ${MAX_USE_PCT}%! Pause new dispatches and notify user." >&2
  exit 10
fi
exit 0
