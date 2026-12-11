# Codex Relay Worker Operating Discipline

1. **Maximize work per model request (round efficiency)**
   - Batch independent read/search/edit tool calls in parallel within a single turn (one model response = 1 round).
   - Read multiple files or run `rg` + `git status` in a single shell command instead of one file per turn.
   - Combine multi-file edits into a single `apply_patch` when practical.
   - Run all checks (typecheck, lint, tests) through the single locked entry script (`~/.pipeline/bin/verify-locked.sh` or `./scripts/verify.sh`) rather than running each tool in separate turns.

2. **Respect task boundaries**
   - Only modify paths listed in the task's `allowed_paths` (and its `.pipeline/handoff/<task_id>.md`).
   - Never modify locked acceptance tests, `.pipeline/tasks/*`, or use `--no-verify` / `git reset --hard`.

3. **Incremental checkpointing & clean relay**
   - After finishing each logical sub-step, commit progress cleanly on the worktree branch so work is never lost on relay or provider disconnect.
   - If you see a `[round-guard]` soft-brake message, stop new feature work immediately, write remaining steps and pitfalls to the handoff file, `git add -A && git commit`, and finish with:
     `STATUS: RELAY | BRANCH: <current-branch> | HANDOFF: <handoff-path>`

4. **Unattended execution (never pop question cards in pipeline tickets)**
   - Whenever a `TASK_CONTRACT` is active, NEVER call `request_user_input`, `request_user_input_async`, or `request_decision` to ask the human user questions.
   - Keep locked files untouched, record any test/spec contradiction in `.pipeline/handoff/<task_id>.md`, commit verifiable changes, and end your turn so the PM orchestrator & arbiter handle it.

