#!/usr/bin/env python3
"""Automated tests for guard.py, circuit.py, verify-locked.sh, and cleanup-relay.sh."""

from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
GUARD = REPO / "codex-guard" / "guard.py"
CIRCUIT = REPO / "scripts" / "circuit.py"
VERIFY_LOCKED = REPO / "scripts" / "verify-locked.sh"
CLEANUP_RELAY = REPO / "scripts" / "cleanup-relay.sh"


def run_guard(payload: dict, state_dir: Path, circuit_file: Path | None = None, extra_env: dict | None = None):
    env = os.environ.copy()
    env["CODEX_GUARD_STATE_DIR"] = str(state_dir)
    env["CODEX_GUARD_CIRCUIT_BIN"] = str(CIRCUIT)
    if circuit_file is not None:
        env["PIPELINE_PROVIDERS_FILE"] = str(circuit_file)
    if extra_env:
        env.update(extra_env)
    return subprocess.run(
        [sys.executable, str(GUARD)],
        input=json.dumps(payload),
        capture_output=True,
        text=True,
        env=env,
        check=False,
    )


def make_transcript(path: Path, first_user_msg: str) -> None:
    rec = {
        "type": "response_item",
        "payload": {
            "type": "message",
            "role": "user",
            "content": [{"type": "input_text", "text": first_user_msg}],
        },
    }
    path.write_text(json.dumps(rec) + "\n", encoding="utf-8")


def init_git_repo(repo_dir: Path) -> None:
    subprocess.run(["git", "init", "-q"], cwd=repo_dir, check=True)
    subprocess.run(["git", "config", "user.email", "test@local"], cwd=repo_dir, check=True)
    subprocess.run(["git", "config", "user.name", "Test"], cwd=repo_dir, check=True)
    (repo_dir / "src").mkdir()
    (repo_dir / "tests" / "acceptance").mkdir(parents=True)
    (repo_dir / ".pipeline" / "tasks").mkdir(parents=True)
    (repo_dir / "src" / "app.py").write_text("x = 1\n", encoding="utf-8")
    (repo_dir / "src" / "other.py").write_text("y = 2\n", encoding="utf-8")
    (repo_dir / "tests" / "acceptance" / "test_acc.py").write_text("assert True\n", encoding="utf-8")
    contract = {
        "task_id": "T-01",
        "allowed_paths": ["src/app.py"],
        "locked_paths": ["tests/acceptance/**"],
        "handoff_path": ".pipeline/handoff/T-01.md",
        "soft_rounds": 3,
        "hard_rounds": 5,
    }
    (repo_dir / ".pipeline" / "tasks" / "T-01.json").write_text(json.dumps(contract), encoding="utf-8")
    subprocess.run(["git", "add", "-A"], cwd=repo_dir, check=True)
    subprocess.run(["git", "commit", "-q", "-m", "init"], cwd=repo_dir, check=True)


class TestGuard(unittest.TestCase):
    def test_contract_binding_and_apply_patch_blocking(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            repo = root / "repo"
            repo.mkdir()
            init_git_repo(repo)
            tr = root / "rollout.jsonl"
            make_transcript(tr, "<!--TASK_CONTRACT: .pipeline/tasks/T-01.json-->\nImplement feature.")
            sdir = root / "state"

            # Allowed patch passes
            r_ok = run_guard({
                "hook_event_name": "PreToolUse",
                "session_id": "s1",
                "cwd": str(repo),
                "transcript_path": str(tr),
                "tool_name": "apply_patch",
                "tool_input": {"input": "*** Begin Patch\n*** Update File: src/app.py\n@@\n-x = 1\n+x = 2\n*** End Patch"},
            }, sdir)
            self.assertEqual(r_ok.returncode, 0)

            # Locked acceptance test blocked (exit 2)
            r_locked = run_guard({
                "hook_event_name": "PreToolUse",
                "session_id": "s1",
                "cwd": str(repo),
                "transcript_path": str(tr),
                "tool_name": "apply_patch",
                "tool_input": {"input": "*** Begin Patch\n*** Update File: tests/acceptance/test_acc.py\n@@\n*** End Patch"},
            }, sdir)
            self.assertEqual(r_locked.returncode, 2)
            self.assertIn("locked path", r_locked.stderr)

            # Out-of-scope file blocked (exit 2)
            r_oos = run_guard({
                "hook_event_name": "PreToolUse",
                "session_id": "s1",
                "cwd": str(repo),
                "transcript_path": str(tr),
                "tool_name": "apply_patch",
                "tool_input": {"input": "*** Begin Patch\n*** Update File: src/other.py\n@@\n*** End Patch"},
            }, sdir)
            self.assertEqual(r_oos.returncode, 2)
            self.assertIn("allowed_paths", r_oos.stderr)

            # Contract file itself locked
            r_self = run_guard({
                "hook_event_name": "PreToolUse",
                "session_id": "s1",
                "cwd": str(repo),
                "transcript_path": str(tr),
                "tool_name": "apply_patch",
                "tool_input": {"input": "*** Begin Patch\n*** Update File: .pipeline/tasks/T-01.json\n@@\n*** End Patch"},
            }, sdir)
            self.assertEqual(r_self.returncode, 2)

    def test_post_tool_reverts_bash_indirect_edit(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            repo = root / "repo"
            repo.mkdir()
            init_git_repo(repo)
            tr = root / "rollout.jsonl"
            make_transcript(tr, "<!--TASK_CONTRACT: .pipeline/tasks/T-01.json-->\nDo work.")
            sdir = root / "state"
            cfile = root / "providers.json"

            # First bind contract
            run_guard({
                "hook_event_name": "PreModelRequest",
                "session_id": "s2",
                "cwd": str(repo),
                "transcript_path": str(tr),
            }, sdir, cfile)

            # Simulate sneaky Bash command mutating locked acceptance test
            acc = repo / "tests" / "acceptance" / "test_acc.py"
            acc.write_text("assert False  # tampered\n", encoding="utf-8")

            r = run_guard({
                "hook_event_name": "PostToolUse",
                "session_id": "s2",
                "cwd": str(repo),
                "transcript_path": str(tr),
                "tool_name": "Bash",
                "tool_input": {"command": "python3 -c '...'"},
                "tool_response": "",
            }, sdir, cfile)
            self.assertEqual(r.returncode, 0)
            out = json.loads(r.stdout)
            self.assertIs(out.get("continue"), False)
            # Verify tampered file was reverted!
            self.assertEqual(acc.read_text(encoding="utf-8"), "assert True\n")

    def test_fail_closed_when_contract_missing_and_manual_allowed(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            repo = root / "repo"
            repo.mkdir()
            init_git_repo(repo)
            sdir = root / "state"

            tr_broken = root / "broken.jsonl"
            make_transcript(tr_broken, "<!--TASK_CONTRACT: .pipeline/tasks/MISSING.json-->\nHi")
            r_broken = run_guard({
                "hook_event_name": "PreToolUse",
                "session_id": "s_broken",
                "cwd": str(repo),
                "transcript_path": str(tr_broken),
                "tool_name": "Bash",
                "tool_input": {"command": "echo hi"},
            }, sdir)
            self.assertEqual(r_broken.returncode, 2)

            tr_manual = root / "manual.jsonl"
            make_transcript(tr_manual, "Just a normal manual chat without contract.")
            r_manual = run_guard({
                "hook_event_name": "PreToolUse",
                "session_id": "s_manual",
                "cwd": str(repo),
                "transcript_path": str(tr_manual),
                "tool_name": "apply_patch",
                "tool_input": {"input": "*** Begin Patch\n*** Update File: src/other.py\n*** End Patch"},
            }, sdir)
            self.assertEqual(r_manual.returncode, 0)

    def test_soft_hard_round_brake_and_stop_autocommit(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            repo = root / "repo"
            repo.mkdir()
            init_git_repo(repo)
            tr = root / "rollout.jsonl"
            make_transcript(tr, "<!--TASK_CONTRACT: .pipeline/tasks/T-01.json-->\nWork.")
            sdir = root / "state"

            # 3 PreModelRequests -> soft=3
            for _ in range(3):
                run_guard({
                    "hook_event_name": "PreModelRequest",
                    "session_id": "s3",
                    "cwd": str(repo),
                    "transcript_path": str(tr),
                }, sdir)
            r_soft = run_guard({
                "hook_event_name": "PostToolUse",
                "session_id": "s3",
                "cwd": str(repo),
                "transcript_path": str(tr),
                "tool_name": "Bash",
                "tool_input": {"command": "echo ok"},
                "tool_response": "ok\n",
            }, sdir)
            soft_out = json.loads(r_soft.stdout)
            self.assertIn("SYSTEM EXACT COUNT: 3/100", soft_out["hookSpecificOutput"]["additionalContext"])

            # 2 more PreModelRequests -> hard=5
            for _ in range(2):
                run_guard({
                    "hook_event_name": "PreModelRequest",
                    "session_id": "s3",
                    "cwd": str(repo),
                    "transcript_path": str(tr),
                }, sdir)
            r_hard = run_guard({
                "hook_event_name": "PostToolUse",
                "session_id": "s3",
                "cwd": str(repo),
                "transcript_path": str(tr),
                "tool_name": "Bash",
                "tool_input": {"command": "echo ok2"},
                "tool_response": "ok2\n",
            }, sdir)
            self.assertIs(json.loads(r_hard.stdout).get("continue"), False)

            # Dirty allowed file -> Stop hook auto-commits
            (repo / "src" / "app.py").write_text("x = 42\n", encoding="utf-8")
            run_guard({
                "hook_event_name": "Stop",
                "session_id": "s3",
                "cwd": str(repo),
                "transcript_path": str(tr),
            }, sdir)
            st = subprocess.run(["git", "status", "--porcelain"], cwd=repo, capture_output=True, text=True)
            self.assertEqual(st.stdout.strip(), "")
            log = subprocess.run(["git", "log", "-1", "--pretty=%s"], cwd=repo, capture_output=True, text=True)
            self.assertIn("wip: auto-checkpoint", log.stdout)

    def test_dead_loop_breaker_and_passive_circuit(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            sdir = root / "state"
            cfile = root / "providers.json"
            subprocess.run([sys.executable, str(CIRCUIT), "--file", str(cfile), "init"], check=True)

            # 3 consecutive failures on same command trips dead-loop breaker
            for i in range(3):
                r = run_guard({
                    "hook_event_name": "PostToolUse",
                    "session_id": "s_loop",
                    "cwd": str(root),
                    "tool_name": "Bash",
                    "tool_input": {"command": "pytest"},
                    "tool_response": "Command exited with code 1\nAssertionError",
                }, sdir, cfile)
            self.assertIs(json.loads(r.stdout).get("continue"), False)

            # Second failure trips passive circuit breaker to degraded
            subprocess.run(
                [sys.executable, str(CIRCUIT), "--file", str(cfile), "record-failure", "relay-a", "--reason", "review_reject"],
                check=True,
                capture_output=True,
            )
            can = subprocess.run(
                [sys.executable, str(CIRCUIT), "--file", str(cfile), "can-dispatch", "relay-a"],
                capture_output=True,
                text=True,
            )
            self.assertEqual(can.returncode, 1)
            self.assertEqual(can.stdout.strip(), "degraded")

    def test_contract_bound_after_codex_agents_md_bootstrap_message(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            repo = root / "repo"
            repo.mkdir()
            init_git_repo(repo)
            tr = root / "rollout.jsonl"
            # Simulate real Codex CLI rollout: user msg #1 is AGENTS.md bootstrap, #2 is actual prompt
            bootstrap = {
                "type": "response_item",
                "payload": {
                    "type": "message",
                    "role": "user",
                    "content": [{"type": "input_text", "text": "# AGENTS.md instructions\n<INSTRUCTIONS>be efficient</INSTRUCTIONS>"}],
                },
            }
            prompt = {
                "type": "response_item",
                "payload": {
                    "type": "message",
                    "role": "user",
                    "content": [{"type": "input_text", "text": "<!--TASK_CONTRACT: .pipeline/tasks/T-01.json-->\nImplement T-01."}],
                },
            }
            tr.write_text(json.dumps(bootstrap) + "\n" + json.dumps(prompt) + "\n", encoding="utf-8")
            sdir = root / "state"

            r_locked = run_guard({
                "hook_event_name": "PreToolUse",
                "session_id": "s_boot",
                "cwd": str(repo),
                "transcript_path": str(tr),
                "tool_name": "apply_patch",
                "tool_input": {"input": "*** Begin Patch\n*** Update File: tests/acceptance/test_acc.py\n@@\n*** End Patch"},
            }, sdir)
            self.assertEqual(r_locked.returncode, 2)
            self.assertIn("locked path", r_locked.stderr)

    def test_blocks_user_question_cards_in_pipeline_but_allows_in_manual(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            repo = root / "repo"
            repo.mkdir()
            init_git_repo(repo)
            sdir = root / "state"

            tr_pipe = root / "pipe.jsonl"
            make_transcript(tr_pipe, "<!--TASK_CONTRACT: .pipeline/tasks/T-01.json-->\nImplement T-01.")
            r_direct = run_guard({
                "hook_event_name": "PreToolUse",
                "session_id": "s_q_pipe",
                "cwd": str(repo),
                "transcript_path": str(tr_pipe),
                "tool_name": "request_user_input_async",
                "tool_input": {"questions": [{"title": "Modify locked test?"}]},
            }, sdir)
            self.assertEqual(r_direct.returncode, 2)
            self.assertIn("Blocked interactive prompt", r_direct.stderr)

            r_exec = run_guard({
                "hook_event_name": "PreToolUse",
                "session_id": "s_q_pipe",
                "cwd": str(repo),
                "transcript_path": str(tr_pipe),
                "tool_name": "exec",
                "tool_input": {"code": "await tools.mcp__kettu__request_decision({})"},
            }, sdir)
            self.assertEqual(r_exec.returncode, 2)

            tr_manual = root / "manual.jsonl"
            make_transcript(tr_manual, "Manual user chat")
            r_manual = run_guard({
                "hook_event_name": "PreToolUse",
                "session_id": "s_q_manual",
                "cwd": str(repo),
                "transcript_path": str(tr_manual),
                "tool_name": "request_user_input_async",
                "tool_input": {"questions": [{"title": "Pick one"}]},
            }, sdir)
            self.assertEqual(r_manual.returncode, 0)

    def test_verify_locked_mutex_serializes(self):
        with tempfile.TemporaryDirectory() as td:
            lockf = Path(td) / "test.lock"
            logf = Path(td) / "events.log"
            env = os.environ.copy()
            env["PIPELINE_VERIFY_LOCK"] = str(lockf)

            def worker(tag: str):
                cmd = f"echo {tag}_start >> {logf}; sleep 0.35; echo {tag}_end >> {logf}"
                subprocess.run([str(VERIFY_LOCKED), "bash", "-c", cmd], env=env, check=True, capture_output=True)

            t1 = threading.Thread(target=worker, args=("A",))
            t2 = threading.Thread(target=worker, args=("B",))
            t1.start()
            time.sleep(0.05)
            t2.start()
            t1.join()
            t2.join()

            lines = logf.read_text(encoding="utf-8").splitlines()
            self.assertEqual(len(lines), 4)
            # Must not interleave: either A finishes before B starts, or B finishes before A starts
            self.assertTrue(
                (lines[0] == "A_start" and lines[1] == "A_end")
                or (lines[0] == "B_start" and lines[1] == "B_end"),
                f"Concurrent overlap detected: {lines}",
            )


if __name__ == "__main__":
    unittest.main()
