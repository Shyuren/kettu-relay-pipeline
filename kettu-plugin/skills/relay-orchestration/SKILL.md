---
name: relay-orchestration
description: Orchestrate multi-relay and official AI coding pools in Kettu with 80/20 routing, zero-probe passive circuit breaking, dynamic TASK_CONTRACT boundaries, auto-relay handoffs, and worktree GC.
---

# Multi-Relay Pipeline Orchestration

Use this skill when coordinating multi-step development across official subscriptions and third-party relays in Kettu.

## 1. Pool Priority & 80/20 Elastic Split
1. **Check live agent availability first**: call `list_agents` and inspect `~/.pipeline/providers.json` via `~/.pipeline/bin/circuit.py status`. Never send synthetic health probes to relays.
2. **High-quality intermittent burst relay (`relay-burst`, toggled on/off in Kettu Settings)**: when enabled (`ready` in `list_agents`) and healthy, treat it as top-tier primary (respecting its concurrency cap) for hardest modules, heavy refactors, high-value reviews, and design (saving official quota). Require incremental git commits per sub-step so sudden relay closure loses zero code.
3. **Official Subscription (~20–25% high-ROI work)**: medium/large requirement architecture & interface specs, core module diff final reviews, tough bug escalations, and optional coding acceleration when quota is abundant (relies on `autoSwitchAccountOnLimit` to spill cleanly to a matching relay). On quota limit, immediately route routine design/review to relays without blocking.
4. **Unlimited Relays + Fast/Pro Worker Pools (~75–80% throughput)**:
   - `relay-a` (turn-limited primary relay with `guard.py` 78/92 brake & auto-relay) + `relay-b` (long-horizon relay): primary feature implementation, refactors, bug fixes, and mutual acceptance tests / reviews.
   - `opencode-pool` (fast model for repo exploration, unit tests, docs, boilerplate; pro model for locked red-light acceptance tests, heterogeneous reviews of `relay-a` code, and fallback coding when `relay-a` is degraded).

## 2. Task Contracts & Dynamic Guard Binding
- For every implementation ticket, write `.pipeline/tasks/T-xx.json` (`task_id`, `allowed_paths`, `locked_paths`, `handoff_path`, `soft_rounds`, `hard_rounds`).
- Start the worker prompt's **very first line** with `<!--TASK_CONTRACT: .pipeline/tasks/T-xx.json-->` so `guard.py` binds immutably via `transcript_path`.
- Never schedule two concurrent tickets with overlapping `allowed_paths`. Use `after` for dependencies.

## 3. Relay & Immediate Cleanup
- When a turn-limited relay session returns `STATUS: RELAY | BRANCH: <B>` or stops at round 92: start a fresh session instructing it to run `git merge --no-edit <B>`, read `.pipeline/handoff/<T-xx>.md`, and continue. Once merged, immediately run `~/.pipeline/bin/cleanup-relay.sh <repo> <B>`. Cap at 4 legs per ticket.
- When discarding a degraded/broken branch: stop/archive the session and immediately run `~/.pipeline/bin/cleanup-relay.sh <repo> <B>`, then re-dispatch from clean main via `retry_of`.

## 4. Resource Guardrails (Small-VPS Host)
- On 2c3g hosts, keep at most 1 heavy build/coding session + 1 lightweight exploration/review session active at once.
- Wrap all build/typecheck/test commands with `~/.pipeline/bin/verify-locked.sh`.
- Run `~/.pipeline/bin/gc.sh --check-only` before dispatching; if disk fuse trips (`exit 10`), run `~/.pipeline/bin/gc.sh` first, and pause/alert user if still low.
