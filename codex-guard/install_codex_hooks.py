#!/usr/bin/env python3
"""
Idempotently install guard.py into a Codex CODEX_HOME/config.toml and trust all
registered hooks by querying `codex app-server` `hooks/list` for their exact
canonical keys and sha256 currentHash values.
"""

from __future__ import annotations

import argparse
import json
import os
import re
import shutil
import subprocess
import sys
from pathlib import Path

BEGIN_MARKER = "# >>> kettu-relay-pipeline guard hooks >>>"
END_MARKER = "# <<< kettu-relay-pipeline guard hooks <<<"


def build_hooks_block(guard_path: Path, provider: str, soft: int, hard: int) -> str:
    env_prefix = (
        f"CODEX_GUARD_PROVIDER={provider} "
        f"CODEX_GUARD_SOFT={soft} "
        f"CODEX_GUARD_HARD={hard}"
    )
    cmd = f"{env_prefix} python3 {guard_path}"
    return "\n".join([
        BEGIN_MARKER,
        "[hooks]",
        f'PreModelRequest = [ {{ hooks = [ {{ type = "command", command = "{cmd}", timeout = 10 }} ] }} ]',
        f'PreToolUse = [ {{ matcher = ".*", hooks = [ {{ type = "command", command = "{cmd}", timeout = 10 }} ] }} ]',
        f'PostToolUse = [ {{ matcher = ".*", hooks = [ {{ type = "command", command = "{cmd}", timeout = 10 }} ] }} ]',
        f'Stop = [ {{ hooks = [ {{ type = "command", command = "{cmd}", timeout = 15 }} ] }} ]',
        END_MARKER,
    ])


def strip_existing_block(text: str) -> str:
    pattern = re.compile(
        re.escape(BEGIN_MARKER) + r".*?" + re.escape(END_MARKER) + r"\n?",
        re.S,
    )
    cleaned = pattern.sub("", text)
    # Also strip any previously generated trust block
    trust_re = re.compile(
        r"# >>> kettu-relay-pipeline hook trust >>>.*?# <<< kettu-relay-pipeline hook trust <<<\n?",
        re.S,
    )
    return trust_re.sub("", cleaned).rstrip() + "\n"


def query_hooks_list(codex_home: Path) -> list[dict]:
    env = os.environ.copy()
    env["CODEX_HOME"] = str(codex_home)
    proc = subprocess.Popen(
        ["codex", "app-server"],
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        env=env,
    )
    try:
        def rpc(req_id: int, method: str, params: dict | None = None) -> dict:
            msg: dict = {"jsonrpc": "2.0", "id": req_id, "method": method}
            if params is not None:
                msg["params"] = params
            assert proc.stdin is not None and proc.stdout is not None
            proc.stdin.write(json.dumps(msg) + "\n")
            proc.stdin.flush()
            while True:
                line = proc.stdout.readline()
                if not line:
                    err = proc.stderr.read() if proc.stderr else ""
                    raise RuntimeError(f"codex app-server closed early: {err[:400]}")
                obj = json.loads(line)
                if obj.get("id") == req_id:
                    return obj

        rpc(1, "initialize", {"clientInfo": {"name": "kettu-relay-installer", "version": "1.0"}})
        res = rpc(2, "hooks/list", {})
        data = res.get("result", {}).get("data", [])
        if not data:
            return []
        return data[0].get("hooks", [])
    finally:
        proc.terminate()
        try:
            proc.wait(timeout=3)
        except Exception:
            proc.kill()


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--codex-home", default=str(Path.home() / ".codex"))
    ap.add_argument("--guard-src", required=True)
    ap.add_argument("--agents-md-src", default=None)
    ap.add_argument("--provider", default="relay-a")
    ap.add_argument("--soft", type=int, default=78)
    ap.add_argument("--hard", type=int, default=92)
    args = ap.parse_args()

    codex_home = Path(args.codex_home).expanduser().resolve()
    codex_home.mkdir(parents=True, exist_ok=True)
    hooks_dir = codex_home / "hooks"
    hooks_dir.mkdir(parents=True, exist_ok=True)

    guard_dst = hooks_dir / "guard.py"
    shutil.copy2(args.guard_src, guard_dst)
    guard_dst.chmod(0o755)

    if args.agents_md_src and os.path.isfile(args.agents_md_src):
        agents_dst = codex_home / "AGENTS.md"
        if not agents_dst.exists():
            shutil.copy2(args.agents_md_src, agents_dst)

    cfg = codex_home / "config.toml"
    existing = cfg.read_text(encoding="utf-8") if cfg.exists() else ""
    if cfg.exists():
        backup = cfg.with_suffix(".toml.bak-pre-guard")
        if not backup.exists():
            shutil.copy2(cfg, backup)

    base = strip_existing_block(existing)
    block = build_hooks_block(guard_dst, args.provider, args.soft, args.hard)
    cfg.write_text(base + "\n" + block + "\n", encoding="utf-8")

    # Query codex app-server for exact hook keys and hashes
    hooks = query_hooks_list(codex_home)
    mine = [h for h in hooks if str(guard_dst) in str(h.get("command", ""))]
    if not mine:
        print("ERROR: No guard hooks reported by codex app-server hooks/list", file=sys.stderr)
        return 1

    trust_lines = ["# >>> kettu-relay-pipeline hook trust >>>"]
    for h in mine:
        key = h["key"]
        chash = h["currentHash"]
        trust_lines.append(f'[hooks.state."{key}"]')
        trust_lines.append(f'trusted_hash = "{chash}"')
    trust_lines.append("# <<< kettu-relay-pipeline hook trust <<<")

    cfg.write_text(base + "\n" + block + "\n\n" + "\n".join(trust_lines) + "\n", encoding="utf-8")

    # Verify all hooks are now trusted
    verified = query_hooks_list(codex_home)
    verified_mine = [h for h in verified if str(guard_dst) in str(h.get("command", ""))]
    for h in verified_mine:
        print(f"  {h['eventName']:16s} trustStatus={h['trustStatus']} enabled={h['enabled']}")
        if h["trustStatus"] != "trusted" or not h["enabled"]:
            print(f"ERROR: Hook {h['eventName']} is not trusted/enabled!", file=sys.stderr)
            return 2
    return 0


if __name__ == "__main__":
    sys.exit(main())
