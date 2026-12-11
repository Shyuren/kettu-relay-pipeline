#!/usr/bin/env python3
"""
Codex CLI lifecycle guard for Kettu multi-relay automated development pipeline.

Handles:
- PreModelRequest : Exact external round counting per session_id (zero AI hallucination),
                    plus binding immutable TASK_CONTRACT from transcript first user message.
- PreToolUse      : Fail-closed boundary check for apply_patch & dangerous Bash commands
                    against contract allowed_paths / locked_paths.
- PostToolUse     :
    1) Post-write git status diff audit (catches Bash indirect edits to locked/out-of-scope files)
    2) Dead-loop / repeated-failure circuit breaker (hard stop on stuck repetition)
    3) Two-tier round brake: soft brake via additionalContext (default 78), hard stop (default 92)
- Stop            : Safety-net WIP git commit + handoff state record when stopping dirty near limit
                    or after circuit-break, so zero code is ever lost.
"""

from __future__ import annotations

import fnmatch
import hashlib
import json
import os
import re
import subprocess
import sys
import time
from pathlib import Path
from typing import Any

STATE_DIR = Path(os.environ.get("CODEX_GUARD_STATE_DIR", "/tmp/codex-guard"))
DEFAULT_SOFT = int(os.environ.get("CODEX_GUARD_SOFT", "78"))
DEFAULT_HARD = int(os.environ.get("CODEX_GUARD_HARD", "92"))
LOOP_FAIL_LIMIT = int(os.environ.get("CODEX_GUARD_LOOP_FAILS", "3"))
LOOP_SAME_CMD_LIMIT = int(os.environ.get("CODEX_GUARD_SAME_CMD", "4"))
PROVIDER_NAME = os.environ.get("CODEX_GUARD_PROVIDER", "relay-a")
CIRCUIT_BIN = os.environ.get("CODEX_GUARD_CIRCUIT_BIN", str(Path.home() / ".pipeline" / "bin" / "circuit.py"))

CONTRACT_RE = re.compile(r"<!--\s*TASK_CONTRACT\s*:\s*([^\s>]+)\s*-->")

ALWAYS_LOCKED_GLOBS = [
    ".pipeline/tasks/**",
    ".pipeline/tasks/*",
    ".git/**",
]

UNATTENDED_BLOCKED_TOOL_RE = re.compile(
    r"(^|__|\.)(request_user_input|request_user_input_async|request_decision|ask_question)\b"
)

DANGEROUS_BASH_PATTERNS = [
    (re.compile(r"\bgit\s+reset\s+--hard\b"), "git reset --hard is blocked by guard"),
    (re.compile(r"\bgit\s+push\b[^\n]*--force\b"), "git push --force is blocked by guard"),
    (re.compile(r"\bgit\s+push\b[^\n]*\s-f(\s|$)"), "git push -f is blocked by guard"),
    (re.compile(r"--no-verify\b"), "--no-verify is blocked by guard"),
    (re.compile(r"\brm\s+-[rRfF]{2,}\s+/(?:\s|$)"), "destructive rm on root is blocked"),
]


def ensure_state_dir() -> None:
    STATE_DIR.mkdir(parents=True, exist_ok=True)


def state_path(session_id: str) -> Path:
    safe = re.sub(r"[^a-zA-Z0-9_.-]", "_", session_id or "unknown")
    return STATE_DIR / f"{safe}.json"


def load_state(session_id: str) -> dict[str, Any]:
    p = state_path(session_id)
    if p.exists():
        try:
            return json.loads(p.read_text(encoding="utf-8"))
        except Exception:
            pass
    return {
        "session_id": session_id,
        "rounds": 0,
        "soft_warned": False,
        "tripped_reason": None,
        "contract_checked": False,
        "contract_mode": "manual",  # manual | pipeline | broken
        "contract_error": None,
        "contract": None,
        "recent_calls": [],
        "consecutive_failures": 0,
        "last_failure_sig": None,
        "baseline_dirty": None,
        "updated_at": time.time(),
    }


def save_state(session_id: str, st: dict[str, Any]) -> None:
    ensure_state_dir()
    st["updated_at"] = time.time()
    p = state_path(session_id)
    tmp = p.with_suffix(".tmp")
    tmp.write_text(json.dumps(st, ensure_ascii=False, indent=2), encoding="utf-8")
    tmp.replace(p)


def record_circuit_failure(reason: str) -> None:
    if not CIRCUIT_BIN or not os.path.exists(CIRCUIT_BIN):
        return
    try:
        subprocess.run(
            [sys.executable, CIRCUIT_BIN, "record-failure", PROVIDER_NAME, "--reason", reason],
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            timeout=3,
            check=False,
        )
    except Exception:
        pass


def git_run(cwd: str, args: list[str], timeout: int = 5) -> tuple[int, str, str]:
    try:
        cp = subprocess.run(
            ["git", *args],
            cwd=cwd,
            capture_output=True,
            text=True,
            timeout=timeout,
            check=False,
        )
        return cp.returncode, cp.stdout, cp.stderr
    except Exception as e:
        return 1, "", str(e)


def is_git_repo(cwd: str) -> bool:
    if not cwd or not os.path.isdir(cwd):
        return False
    rc, out, _ = git_run(cwd, ["rev-parse", "--is-inside-work-tree"])
    return rc == 0 and out.strip() == "true"


def get_dirty_files(cwd: str) -> set[str]:
    rc, out, _ = git_run(cwd, ["status", "--porcelain", "-uall"])
    if rc != 0:
        return set()
    files: set[str] = set()
    for line in out.splitlines():
        if len(line) < 4:
            continue
        path_part = line[3:].strip()
        if " -> " in path_part:
            path_part = path_part.split(" -> ", 1)[1].strip()
        path_part = path_part.strip('"')
        if path_part:
            files.add(norm_rel(path_part))
    return files


def norm_rel(path_str: str, cwd: str | None = None) -> str:
    p = path_str.strip().replace("\\", "/")
    if cwd and os.path.isabs(p):
        try:
            p = os.path.relpath(p, cwd).replace("\\", "/")
        except ValueError:
            pass
    while p.startswith("./"):
        p = p[2:]
    return p


def match_any(rel_path: str, patterns: list[str]) -> bool:
    rel = norm_rel(rel_path)
    for pat in patterns:
        pat_n = norm_rel(pat)
        if not pat_n:
            continue
        if fnmatch.fnmatch(rel, pat_n):
            return True
        if pat_n.endswith("/**"):
            prefix = pat_n[:-3].rstrip("/")
            if rel == prefix or rel.startswith(prefix + "/"):
                return True
        if pat_n.endswith("/"):
            if rel.startswith(pat_n):
                return True
    return False


BOOTSTRAP_USER_PREFIXES = (
    "# AGENTS.md instructions",
    "<environment_context>",
    "<permissions instructions>",
    "<collaboration_mode>",
    "<INSTRUCTIONS>",
)


def is_bootstrap_user_msg(text: str) -> bool:
    stripped = text.lstrip()
    return any(stripped.startswith(p) for p in BOOTSTRAP_USER_PREFIXES)


def extract_initial_user_text(transcript_path: str) -> str | None:
    """
    Collect all immutable user messages before the first assistant/tool item.
    Codex CLI injects bootstrap user messages (e.g. `# AGENTS.md instructions`)
    as user message #1, placing the actual prompt (with TASK_CONTRACT) in #2+.
    Returns None if no real (non-bootstrap) user message has been flushed yet.
    """
    if not transcript_path or not os.path.isfile(transcript_path):
        return None
    user_msgs: list[str] = []
    try:
        with open(transcript_path, "r", encoding="utf-8", errors="ignore") as f:
            for line in f:
                line = line.strip()
                if not line:
                    continue
                try:
                    obj = json.loads(line)
                except Exception:
                    continue
                payload = obj.get("payload")
                if not isinstance(payload, dict):
                    continue
                if obj.get("type") != "response_item":
                    continue
                ptype = payload.get("type")
                if ptype in ("custom_tool_call", "function_call"):
                    break
                if ptype == "message":
                    role = payload.get("role")
                    if role == "assistant":
                        break
                    if role == "user":
                        content = payload.get("content")
                        texts: list[str] = []
                        if isinstance(content, str):
                            texts.append(content)
                        elif isinstance(content, list):
                            for item in content:
                                if isinstance(item, dict) and isinstance(item.get("text"), str):
                                    texts.append(item["text"])
                        joined = "\n".join(texts).strip()
                        if joined:
                            user_msgs.append(joined)
    except Exception:
        return None
    non_bootstrap = [m for m in user_msgs if not is_bootstrap_user_msg(m)]
    if not non_bootstrap:
        return None
    return "\n\n".join(non_bootstrap)


def bind_contract_if_needed(st: dict[str, Any], payload: dict[str, Any]) -> None:
    if st.get("contract_checked"):
        return
    cwd = payload.get("cwd") or ""
    transcript = payload.get("transcript_path") or ""
    first_user = extract_initial_user_text(transcript)
    if first_user is None:
        # Transcript has not flushed the real user prompt yet
        return

    st["contract_checked"] = True
    m = CONTRACT_RE.search(first_user)
    if not m:
        st["contract_mode"] = "manual"
        st["contract"] = None
        return

    contract_rel = m.group(1).strip()
    contract_file = Path(contract_rel) if os.path.isabs(contract_rel) else Path(cwd) / contract_rel
    if not contract_file.is_file():
        st["contract_mode"] = "broken"
        st["contract_error"] = f"TASK_CONTRACT not found: {contract_rel}"
        return

    try:
        data = json.loads(contract_file.read_text(encoding="utf-8"))
        if not isinstance(data, dict) or not data.get("task_id"):
            raise ValueError("contract must be a JSON object with task_id")
    except Exception as e:
        st["contract_mode"] = "broken"
        st["contract_error"] = f"Invalid TASK_CONTRACT ({contract_rel}): {e}"
        return

    allowed = list(data.get("allowed_paths") or [])
    handoff = data.get("handoff_path") or f".pipeline/handoff/{data['task_id']}.md"
    if handoff and handoff not in allowed:
        allowed.append(handoff)
    locked = list(ALWAYS_LOCKED_GLOBS) + list(data.get("locked_paths") or [])

    st["contract_mode"] = "pipeline"
    st["contract"] = {
        "task_id": str(data["task_id"]),
        "contract_path": contract_rel,
        "allowed_paths": allowed,
        "locked_paths": locked,
        "handoff_path": handoff,
        "soft_rounds": int(data.get("soft_rounds", DEFAULT_SOFT)),
        "hard_rounds": int(data.get("hard_rounds", DEFAULT_HARD)),
    }
    if is_git_repo(cwd) and st.get("baseline_dirty") is None:
        st["baseline_dirty"] = sorted(get_dirty_files(cwd))


def check_path_allowed(rel_path: str, contract: dict[str, Any]) -> tuple[bool, str]:
    rel = norm_rel(rel_path)
    handoff = norm_rel(contract.get("handoff_path") or "")
    if handoff and rel == handoff:
        return True, ""
    if match_any(rel, contract.get("locked_paths") or []):
        return False, f"locked path cannot be modified: {rel}"
    allowed = contract.get("allowed_paths") or []
    if allowed and not match_any(rel, allowed):
        return False, f"path outside contract allowed_paths: {rel}"
    return True, ""


def extract_patch_paths(patch_text: str) -> list[str]:
    paths: list[str] = []
    for line in patch_text.splitlines():
        for prefix in ("*** Update File: ", "*** Add File: ", "*** Delete File: ", "*** Move to: "):
            if line.startswith(prefix):
                paths.append(line[len(prefix) :].strip())
    return paths


def handle_pre_model(st: dict[str, Any], payload: dict[str, Any]) -> int:
    bind_contract_if_needed(st, payload)
    # Count only sampling requests (attempt_number == 1 or omitted so network retries don't double-count)
    kind = payload.get("kind", "sampling")
    if kind == "sampling":
        st["rounds"] = int(st.get("rounds", 0)) + 1
    return 0


def handle_pre_tool(st: dict[str, Any], payload: dict[str, Any]) -> int:
    bind_contract_if_needed(st, payload)
    mode = st.get("contract_mode", "manual")
    tool_name = str(payload.get("tool_name") or "")
    tool_input = payload.get("tool_input") or {}
    cwd = payload.get("cwd") or ""

    if mode == "broken":
        if tool_name in ("apply_patch", "Bash", "write_file", "edit_file"):
            sys.stderr.write(f"[guard] Fail-closed: {st.get('contract_error')}. Refusing tool {tool_name}.\n")
            return 2
        return 0

    contract = st.get("contract") if mode == "pipeline" else None

    # 0. Block interactive user-question popups in unattended pipeline mode
    if contract:
        raw_input_str = json.dumps(tool_input, ensure_ascii=False, default=str)
        if UNATTENDED_BLOCKED_TOOL_RE.search(tool_name) or (
            tool_name == "exec" and UNATTENDED_BLOCKED_TOOL_RE.search(raw_input_str)
        ):
            handoff = contract.get("handoff_path") or ".pipeline/handoff/checkpoint.md"
            sys.stderr.write(
                f"[guard] Blocked interactive prompt ({tool_name}): unattended pipeline worker must NOT pop question cards to the human user. "
                f"Keep locked tests untouched, document the contradiction in `{handoff}`, commit your clean changes, and end your turn for the PM orchestrator to resolve.\n"
            )
            return 2

    # 1. Check Bash commands
    if tool_name == "Bash":
        cmd = str(tool_input.get("command") or "")
        for pat, reason in DANGEROUS_BASH_PATTERNS:
            if pat.search(cmd):
                sys.stderr.write(f"[guard] Blocked Bash command: {reason}\n")
                return 2
        if contract:
            # Block explicit writes/deletes targeting .pipeline/tasks or locked_paths
            for locked in contract.get("locked_paths") or []:
                literal = locked.rstrip("/*")
                if literal and literal not in (".git",) and literal in cmd:
                    if re.search(r"(>|>>|\brm\b|\bmv\b|\bcp\b|\bsed\s+-i|\btee\b|\bchmod\b|\btruncate\b|open\()", cmd):
                        sys.stderr.write(f"[guard] Blocked Bash command touching locked path '{literal}'\n")
                        return 2
        return 0

    # 2. Check apply_patch
    if contract and tool_name == "apply_patch":
        raw_patch = ""
        if isinstance(tool_input, str):
            raw_patch = tool_input
        elif isinstance(tool_input, dict):
            raw_patch = str(tool_input.get("input") or tool_input.get("patch") or "")
        for p in extract_patch_paths(raw_patch):
            ok, reason = check_path_allowed(norm_rel(p, cwd), contract)
            if not ok:
                sys.stderr.write(f"[guard] Blocked apply_patch: {reason}\n")
                return 2

    return 0


def looks_like_failure(tool_response: Any) -> bool:
    txt = str(tool_response or "")
    if re.search(r"(exit code|exited with code)\s+[1-9]\d*", txt, re.I):
        return True
    if re.search(r"^(error:|fatal:|traceback \(most recent call last\)|failed|command failed)", txt.strip(), re.I | re.M):
        return True
    return False


def call_signature(tool_name: str, tool_input: Any) -> str:
    raw = json.dumps({"t": tool_name, "i": tool_input}, sort_keys=True, ensure_ascii=False, default=str)
    return hashlib.sha1(raw.encode("utf-8")).hexdigest()[:12]


def revert_unauthorized_files(cwd: str, bad_files: list[str]) -> None:
    for f in bad_files:
        # Try git checkout for tracked files; remove if untracked
        rc, _, _ = git_run(cwd, ["ls-files", "--error-unmatch", "--", f])
        if rc == 0:
            git_run(cwd, ["checkout", "--", f])
        else:
            target = Path(cwd) / f
            try:
                if target.is_file() or target.is_symlink():
                    target.unlink()
            except Exception:
                pass


def handle_post_tool(st: dict[str, Any], payload: dict[str, Any]) -> int:
    bind_contract_if_needed(st, payload)
    mode = st.get("contract_mode", "manual")
    contract = st.get("contract") if mode == "pipeline" else None
    cwd = payload.get("cwd") or ""
    tool_name = str(payload.get("tool_name") or "")
    tool_input = payload.get("tool_input") or {}
    tool_response = payload.get("tool_response")

    rounds = int(st.get("rounds", 0))
    soft = int(contract["soft_rounds"]) if contract else DEFAULT_SOFT
    hard = int(contract["hard_rounds"]) if contract else DEFAULT_HARD

    # 1. Post-write git diff audit (catches Bash indirect edits to locked/out-of-scope files)
    if contract and is_git_repo(cwd):
        baseline = set(st.get("baseline_dirty") or [])
        current_dirty = get_dirty_files(cwd)
        newly_dirty = sorted(current_dirty - baseline)
        violations: list[tuple[str, str]] = []
        for rel in newly_dirty:
            ok, reason = check_path_allowed(rel, contract)
            if not ok:
                violations.append((rel, reason))
        if violations:
            bad_files = [v[0] for v in violations]
            revert_unauthorized_files(cwd, bad_files)
            msg = "; ".join(f"{r}" for _, r in violations)
            st["tripped_reason"] = f"boundary_violation: {msg}"
            record_circuit_failure(st["tripped_reason"])
            print(json.dumps({
                "continue": False,
                "stopReason": f"[guard] Reverted unauthorized file edits and stopped: {msg}",
            }))
            return 0

    # 2. Dead-loop / repeated-failure circuit breaker
    sig = call_signature(tool_name, tool_input)
    recent: list[str] = list(st.get("recent_calls") or [])
    recent.append(sig)
    recent = recent[-8:]
    st["recent_calls"] = recent

    if looks_like_failure(tool_response):
        if st.get("last_failure_sig") == sig:
            st["consecutive_failures"] = int(st.get("consecutive_failures", 0)) + 1
        else:
            st["last_failure_sig"] = sig
            st["consecutive_failures"] = 1
    else:
        st["consecutive_failures"] = 0
        st["last_failure_sig"] = None

    if int(st.get("consecutive_failures", 0)) >= LOOP_FAIL_LIMIT:
        st["tripped_reason"] = f"dead_loop_failures: tool={tool_name} failed {st['consecutive_failures']}x"
        record_circuit_failure(st["tripped_reason"])
        print(json.dumps({
            "continue": False,
            "stopReason": f"[guard] Dead-loop circuit breaker: {tool_name} failed {st['consecutive_failures']} times consecutively.",
        }))
        return 0

    if len(recent) >= LOOP_SAME_CMD_LIMIT and len(set(recent[-LOOP_SAME_CMD_LIMIT:])) == 1:
        st["tripped_reason"] = f"dead_loop_repeat: identical tool call {tool_name} repeated {LOOP_SAME_CMD_LIMIT}x"
        record_circuit_failure(st["tripped_reason"])
        print(json.dumps({
            "continue": False,
            "stopReason": f"[guard] Dead-loop circuit breaker: identical {tool_name} repeated {LOOP_SAME_CMD_LIMIT} times.",
        }))
        return 0

    # 3. Two-tier round brake
    if rounds >= hard:
        st["tripped_reason"] = f"round_hard_stop: {rounds}/{hard}"
        print(json.dumps({
            "continue": False,
            "stopReason": f"[round-guard] Hard stop at {rounds} model requests (limit {hard}/100) to prevent relay truncation.",
        }))
        return 0

    if rounds >= soft:
        st["soft_warned"] = True
        handoff = contract["handoff_path"] if contract else ".pipeline/handoff/checkpoint.md"
        task_id = contract["task_id"] if contract else "current-task"
        remaining = max(0, 100 - rounds)
        advice = (
            f"[round-guard] SYSTEM EXACT COUNT: {rounds}/100 model requests used ({remaining} left, hard stop at {hard}). "
            f"STOP starting new work immediately! Do ONLY these 3 final steps: "
            f"(1) Write completed items, remaining steps, and pitfalls to `{handoff}`; "
            f"(2) Run `git add -A && git commit -m 'wip: relay checkpoint ({task_id})'`; "
            f"(3) Stop calling tools and reply with: `STATUS: RELAY | BRANCH: <current-branch> | HANDOFF: {handoff}`."
        )
        print(json.dumps({
            "hookSpecificOutput": {
                "hookEventName": "PostToolUse",
                "additionalContext": advice,
            }
        }))
        return 0

    return 0


def handle_stop(st: dict[str, Any], payload: dict[str, Any]) -> int:
    cwd = payload.get("cwd") or ""
    rounds = int(st.get("rounds", 0))
    contract = st.get("contract") if st.get("contract_mode") == "pipeline" else None
    soft = int(contract["soft_rounds"]) if contract else DEFAULT_SOFT

    should_checkpoint = bool(st.get("tripped_reason")) or rounds >= soft
    if should_checkpoint and is_git_repo(cwd):
        rc, status_out, _ = git_run(cwd, ["status", "--porcelain"])
        if rc == 0 and status_out.strip():
            task_id = contract["task_id"] if contract else "session"
            git_run(cwd, ["add", "-A"])
            git_run(cwd, ["commit", "-m", f"wip: auto-checkpoint ({task_id} at round {rounds})"])
        _, branch, _ = git_run(cwd, ["rev-parse", "--abbrev-ref", "HEAD"])
        _, sha, _ = git_run(cwd, ["rev-parse", "--short", "HEAD"])
        st["last_stop_git"] = {
            "branch": branch.strip(),
            "sha": sha.strip(),
            "cwd": cwd,
            "rounds": rounds,
        }
    return 0


def main() -> int:
    try:
        raw = sys.stdin.read()
        payload = json.loads(raw) if raw.strip() else {}
    except Exception:
        return 0

    ev = str(payload.get("hook_event_name") or "")
    session_id = str(payload.get("session_id") or payload.get("thread_id") or "default")
    st = load_state(session_id)

    rc = 0
    if ev == "PreModelRequest":
        rc = handle_pre_model(st, payload)
    elif ev == "PreToolUse":
        rc = handle_pre_tool(st, payload)
    elif ev == "PostToolUse":
        rc = handle_post_tool(st, payload)
    elif ev == "Stop":
        rc = handle_stop(st, payload)

    save_state(session_id, st)
    return rc


if __name__ == "__main__":
    sys.exit(main())
