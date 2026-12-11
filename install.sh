#!/usr/bin/env bash
# One-click host installer for kettu-relay-pipeline.
# Installs:
#   1. ~/.pipeline/bin/{circuit.py, verify-locked.sh, gc.sh, cleanup-relay.sh}
#   2. ~/.pipeline/providers.json (zero-probe passive circuit breaker)
#   3. ~/.codex/hooks/guard.py + trusted_hash in ~/.codex/config.toml + ~/.codex/AGENTS.md
#   4. Daily local-only disk GC cron job (zero external network requests)
set -euo pipefail

REPO_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
PIPELINE_ROOT="${PIPELINE_ROOT:-$HOME/.pipeline}"
CODEX_HOME_TARGET="${CODEX_HOME_TARGET:-$HOME/.codex}"

echo "==> [1/4] Installing pipeline binaries to $PIPELINE_ROOT/bin"
mkdir -p "$PIPELINE_ROOT/bin"
install -m 0755 "$REPO_DIR/scripts/circuit.py" "$PIPELINE_ROOT/bin/circuit.py"
install -m 0755 "$REPO_DIR/scripts/verify-locked.sh" "$PIPELINE_ROOT/bin/verify-locked.sh"
install -m 0755 "$REPO_DIR/scripts/gc.sh" "$PIPELINE_ROOT/bin/gc.sh"
install -m 0755 "$REPO_DIR/scripts/cleanup-relay.sh" "$PIPELINE_ROOT/bin/cleanup-relay.sh"

echo "==> [2/4] Initializing passive circuit breaker store"
python3 "$PIPELINE_ROOT/bin/circuit.py" init

echo "==> [3/4] Installing Codex CLI guard.py hooks and verifying trusted_hash ($CODEX_HOME_TARGET)"
python3 "$REPO_DIR/codex-guard/install_codex_hooks.py" \
  --codex-home "$CODEX_HOME_TARGET" \
  --guard-src "$REPO_DIR/codex-guard/guard.py" \
  --agents-md-src "$REPO_DIR/codex-guard/AGENTS.md" \
  --provider "${PIPELINE_PRIMARY_PROVIDER:-relay-a}" \
  --soft 78 \
  --hard 92

echo "==> [4/4] Registering daily local-only GC cron job (zero API calls)"
CRON_LINE="30 4 * * * $PIPELINE_ROOT/bin/gc.sh >> $PIPELINE_ROOT/gc.log 2>&1 # kettu-relay-pipeline-gc"
EXISTING_CRON="$(crontab -l 2>/dev/null || true)"
if ! grep -Fq "kettu-relay-pipeline-gc" <<<"$EXISTING_CRON"; then
  {
    [[ -n "$EXISTING_CRON" ]] && printf "%s\n" "$EXISTING_CRON"
    printf "%s\n" "$CRON_LINE"
  } | crontab -
  echo "  Installed daily GC cron at 04:30"
else
  echo "  Daily GC cron already installed"
fi

echo "==> Done! Current circuit breaker status:"
python3 "$PIPELINE_ROOT/bin/circuit.py" status
