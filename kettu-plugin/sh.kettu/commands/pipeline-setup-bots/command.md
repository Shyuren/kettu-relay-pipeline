# Set Up the 4-Bot Multi-Relay Pipeline Team

Guide the user through creating the 4 specialized Kettu Bots (one confirmation card at a time) using this plugin's roles:
1. `@pm` (`pm-orchestrator`, Antigravity, `maxConcurrent: 2`, `computer` `full` grant)
2. `@relay-a` (`relay-developer`, primary turn-limited Codex relay, `maxConcurrent: 2`, `computer` `full` grant)
3. `@reviewer` (`fast-reviewer`, OpenCode fast/pro pool, `maxConcurrent: 2`, `computer` `full` grant)
4. `@oracle` (`official-architect`, official Codex subscription, `maxConcurrent: 2`, `computer` `full` grant)

Important: Worker Bots require `maxConcurrent: 2` (1 slot for the incoming `handoff_to_bot` session + 1 slot for its spawned project worktree session) to allow 1 active project task per Bot without deadlocking.
