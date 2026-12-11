---
name: codex-batch-efficiency
description: Maximize output per model turn on turn-limited Codex relays via parallel tool calls, batched reads/patches, single-command locked verification, and incremental checkpoint commits.
---

# Codex Batch Efficiency & Checkpointing

1. **One model response = 1 round**, regardless of how many parallel tool calls it contains.
2. **Batch exploration**: inspect directory layout, `rg` matches, and target snippets in one shell command instead of reading one file per turn.
3. **Batch edits**: combine related multi-file changes in a single `apply_patch`.
4. **Single locked verify**: run typecheck + lint + tests together via `~/.pipeline/bin/verify-locked.sh ./scripts/verify.sh` at milestones, not after every micro-edit.
5. **Commit incrementally**: commit each completed sub-step on the worktree branch so relay handoffs or unexpected relay disconnects never lose progress.
6. **Obey `[round-guard]` immediately**: on soft-brake notice, stop new work, write `.pipeline/handoff/<task_id>.md`, commit, and reply `STATUS: RELAY | BRANCH: <branch> | HANDOFF: <path>`.
