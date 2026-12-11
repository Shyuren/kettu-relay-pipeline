# Pipeline Health & Resource Status

Report current multi-relay pipeline status without sending any probes to external relays:
1. Run `~/.pipeline/bin/circuit.py status`
2. Call `list_agents` to show live enabled/disabled agents (including mobile toggles like your intermittent burst relay)
3. Run `~/.pipeline/bin/gc.sh --check-only` and `free -m`
4. List active git worktrees if inside a git repository
