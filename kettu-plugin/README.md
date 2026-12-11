# kettu-relay-pipeline (Kettu Plugin)

Provides the roles, skills, and commands for running a fully automated multi-relay AI development pipeline under an Antigravity (`@pm`) orchestrator in Kettu.

## Included
- **Roles**: `pm-orchestrator` (`@pm` full automation rules), `cross-reviewer` (heterogeneous anti-degradation code reviewer)
- **Skills**: `relay-orchestration`, `codex-batch-efficiency`
- **Commands**: `pipeline-init`, `pipeline-status`

## Host Prerequisite
Codex CLI hooks (`guard.py` + `trusted_hash`) and the local `flock` mutex/GC scripts live outside Kettu plugins; install them on your host with `./install.sh` from the repository root.
