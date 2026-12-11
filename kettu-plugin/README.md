# kettu-relay-pipeline (Kettu Plugin)

Provides the complete multi-Bot roles, skills, and commands for running a visual, fully automated multi-relay AI development pipeline in Kettu.

## Included
- **Roles**:
  - `pm-orchestrator` (`@pm` orchestrator coordinating specialized Bots via `handoff_to_bot`)
  - `relay-developer` (`@relay-a` primary coding & auto-relay worker with `guard.py` 78/92 brake)
  - `fast-reviewer` (`@reviewer` repo exploration, locked red-light acceptance tests, heterogeneous review, and fallback coding)
  - `official-architect` (`@oracle` high-ROI architecture, core diff final review, and tough bug escalation)
  - `cross-reviewer` (standalone anti-degradation code review checklist)
- **Skills**: `relay-orchestration`, `codex-batch-efficiency`
- **Commands**: `pipeline-setup-bots`, `pipeline-init`, `pipeline-status`

## Host Prerequisite
Codex CLI hooks (`guard.py` + `trusted_hash`) and the local `flock` mutex/GC scripts live outside Kettu plugins; install them on your host with `./install.sh` from the repository root.
