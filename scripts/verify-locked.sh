#!/usr/bin/env bash
# Global mutex wrapper for heavy build/typecheck/test commands on 2c3g hosts.
# Ensures at most ONE heavy verification process runs across all worktrees at a time.
set -euo pipefail

LOCK_FILE="${PIPELINE_VERIFY_LOCK:-/tmp/pipeline-verify.lock}"
LOCK_TIMEOUT="${PIPELINE_VERIFY_TIMEOUT:-600}"

if [[ $# -eq 0 ]]; then
  echo "Usage: $0 <command> [args...]" >&2
  exit 2
fi

# Conservative memory & concurrency caps for 2c3g hosts (override via env on bigger boxes)
export NODE_OPTIONS="${NODE_OPTIONS:---max-old-space-size=1024}"
export CARGO_BUILD_JOBS="${CARGO_BUILD_JOBS:-1}"
export GOMAXPROCS="${GOMAXPROCS:-1}"
export PYTEST_ADDOPTS="${PYTEST_ADDOPTS:--n 0}"
export CI="${CI:-true}"

# Shared build caches to avoid duplicating gigabytes across worktrees
CACHE_ROOT="${XDG_CACHE_HOME:-$HOME/.cache}"
mkdir -p "$CACHE_ROOT/pipeline-cargo-target" "$CACHE_ROOT/pipeline-go-build"
export CARGO_TARGET_DIR="${CARGO_TARGET_DIR:-$CACHE_ROOT/pipeline-cargo-target}"
export GOCACHE="${GOCACHE:-$CACHE_ROOT/pipeline-go-build}"

exec 9>"$LOCK_FILE"
if ! flock -w "$LOCK_TIMEOUT" 9; then
  echo "[verify-locked] Timed out waiting ${LOCK_TIMEOUT}s for verification lock ($LOCK_FILE)" >&2
  exit 124
fi

echo "[verify-locked] Acquired lock ($LOCK_FILE), running: $*" >&2
"$@"
