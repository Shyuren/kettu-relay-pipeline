# kettu-relay-pipeline

Multi-Bot, multi-relay + official subscription automated AI development pipeline for [Kettu](https://kettu.sh), orchestrated by an Antigravity (`@pm`) Bot coordinating specialized developer, reviewer, and official architect Bots.

## Architecture Highlights
- **Visual 4-Bot Team (Sidebar Task Visibility + Per-Pool Guardrails)**:
  - **`@pm` (`pm-orchestrator`)**: Antigravity orchestrator decomposing requirements, authoring task contracts, dispatching via `handoff_to_bot`, and auto-merging verified branches.
  - **`@relay-a` (`relay-developer`)**: Primary turn-limited Codex relay with transparent auto-relay & `guard.py` 78/92 brake.
  - **`@reviewer` (`fast-reviewer`)**: Unlimited OpenCode fast/pro pool for exploration, locked red-light acceptance tests, heterogeneous review, and cooldown fallback.
  - **`@oracle` (`official-architect`)**: High-ROI official Codex subscription (~20–25% workload: architecture, core diff sign-off, tough bug escalations).
  - *Tip*: Give each worker Bot `maxConcurrent: 2` (1 slot for the incoming `handoff_to_bot` session + 1 slot for its spawned project worktree session) so each Bot runs 1 active project task without deadlocking.
- **80/20 Elastic Model Split**: Unlimited relays (`relay-a`, `relay-b`, and high-quality intermittent `relay-burst`) + OpenCode/fast worker pools handle ~75–80% of implementation, exploration, tests, and cross-review; your official Codex subscription focuses on ~20–25% high-ROI architecture, core diff reviews, and tough bugs, spilling cleanly to relays whenever quota limits hit.
- **Zero-Hallucination Codex Hook Guard (`codex-guard/guard.py`)**:
  - `PreModelRequest` external exact round counter per `session_id` + immutable `TASK_CONTRACT` binding from transcript first user message (fail-closed in pipeline mode, non-intrusive in manual chats).
  - `PostToolUse` two-tier brake (soft brake at 78 → clean handoff + auto-relay; hard stop at 92), dead-loop circuit breaker, and post-write `git status` audit catching Bash indirect edits to locked files.
  - `PreToolUse` hard blocking of out-of-scope `apply_patch` and destructive git commands (`--no-verify`, `reset --hard`, `push --force`).
  - `Stop` safety-net auto-commit so zero progress is lost on relay handoff or sudden relay disconnect.
- **Zero-Probe Passive Circuit Breaker (`scripts/circuit.py`)**: Never sends periodic heartbeat/canary probes to relays; trips strictly on real task outcomes and recovers via real low-risk half-open tickets.
- **Small-VPS OOM & Disk Safety**: Global `flock` mutex verification wrapper (`scripts/verify-locked.sh`), shared build caches, immediate relay worktree/branch cleanup (`scripts/cleanup-relay.sh`), and purely local disk GC + 3 GB watermark fuse (`scripts/gc.sh`).
- **Kettu Marketplace Plugin (`kettu-plugin/`)**: Standard Agent Plugins 1.0.0 + `sh.kettu` package containing `@pm` and cross-reviewer roles, orchestration/batching skills, and pipeline commands.

## Quick Start

1. Install the Kettu plugin from the Kettu Marketplace (`kettu-relay-pipeline`), or locally from `./kettu-plugin`.
2. Install the host-side Codex guard hooks, `flock` verification wrapper, passive circuit breaker, and local GC cron:

```bash
git clone https://github.com/Shyuren/kettu-relay-pipeline.git
cd kettu-relay-pipeline
chmod +x install.sh
./install.sh
```

3. Map your own Kettu agent IDs & model names in `~/.pipeline/providers.json` and your `@pm` Bot's `ROLE.md`.

## Running Tests

```bash
python3 -m unittest discover -s tests -v
```
