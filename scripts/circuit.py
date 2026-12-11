#!/usr/bin/env python3
"""
Zero-probe passive circuit breaker for multi-relay Kettu AI pipelines.

Manages ~/.pipeline/providers.json without sending any periodic health pings.
Transitions happen strictly on real task outcomes or explicit manual toggles.
"""

from __future__ import annotations

import argparse
import fcntl
import json
import os
import sys
import time
from pathlib import Path
from typing import Any

DEFAULT_PATH = Path(os.environ.get("PIPELINE_PROVIDERS_FILE", str(Path.home() / ".pipeline" / "providers.json")))
WINDOW_SEC = 3600
FAILURE_THRESHOLD = 2
BASE_COOLDOWN_SEC = 1800  # 30 minutes
MAX_COOLDOWN_SEC = 7200   # 120 minutes

DEFAULT_DATA: dict[str, Any] = {
    "version": 1,
    "policy": "zero_probe_passive_circuit_breaker",
    "providers": {
        "relay-a": {
            "agent": "codex",
            "model": "gpt-6.1-sol",
            "status": "healthy",
            "manual_disabled": False,
            "recent_failures": [],
            "cooldown_until": None,
            "backoff_level": 0,
            "last_event": None,
        },
        "official": {
            "agent": "codex~official",
            "model": "gpt-6.2-sol",
            "status": "healthy",
            "manual_disabled": False,
            "recent_failures": [],
            "cooldown_until": None,
            "backoff_level": 0,
            "last_event": None,
        },
        "opencode-pool": {
            "agent": "opencode",
            "model": "pro-reviewer-model",
            "fast_model": "fast-worker-model",
            "status": "healthy",
            "manual_disabled": False,
            "recent_failures": [],
            "cooldown_until": None,
            "backoff_level": 0,
            "last_event": None,
        },
        "relay-b": {
            "agent": "codex~relay-b",
            "model": "long-horizon-model",
            "status": "unconfigured",
            "manual_disabled": True,
            "recent_failures": [],
            "cooldown_until": None,
            "backoff_level": 0,
            "last_event": None,
        },
        "relay-burst": {
            "agent": "codex~relay-burst",
            "model": "high-quality-burst-model",
            "status": "unconfigured",
            "manual_disabled": True,
            "high_priority_when_ready": True,
            "max_concurrent": 2,
            "recent_failures": [],
            "cooldown_until": None,
            "backoff_level": 0,
            "last_event": None,
        },
    },
}


def with_store(path: Path, fn):
    path.parent.mkdir(parents=True, exist_ok=True)
    lock_path = path.with_suffix(".lock")
    with open(lock_path, "w", encoding="utf-8") as lf:
        fcntl.flock(lf.fileno(), fcntl.LOCK_EX)
        if path.exists():
            data = json.loads(path.read_text(encoding="utf-8"))
        else:
            data = json.loads(json.dumps(DEFAULT_DATA))
        res = fn(data)
        tmp = path.with_suffix(".tmp")
        tmp.write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        tmp.replace(path)
        return res


def effective_status(entry: dict[str, Any], now: float) -> str:
    if entry.get("status") == "unconfigured":
        return "unconfigured"
    if entry.get("manual_disabled"):
        return "manual_disabled"
    cd = entry.get("cooldown_until")
    if entry.get("status") == "degraded":
        if cd is not None and now >= float(cd):
            return "half_open"
        return "degraded"
    return str(entry.get("status", "healthy"))


def ensure_provider(data: dict[str, Any], name: str) -> dict[str, Any]:
    provs = data.setdefault("providers", {})
    if name not in provs:
        provs[name] = {
            "agent": name,
            "model": None,
            "status": "healthy",
            "manual_disabled": False,
            "recent_failures": [],
            "cooldown_until": None,
            "backoff_level": 0,
            "last_event": None,
        }
    return provs[name]


def main() -> int:
    ap = argparse.ArgumentParser(description="Passive circuit breaker CLI for Kettu multi-relay pipeline")
    ap.add_argument("--file", default=str(DEFAULT_PATH))
    sub = ap.add_subparsers(dest="cmd", required=True)

    sub.add_parser("init")
    sub.add_parser("status")

    p_fail = sub.add_parser("record-failure")
    p_fail.add_argument("provider")
    p_fail.add_argument("--reason", default="task_failure")
    p_fail.add_argument("--immediate-cooldown-sec", type=int, default=0)

    p_ok = sub.add_parser("record-success")
    p_ok.add_argument("provider")
    p_ok.add_argument("--note", default="task_passed")

    p_man = sub.add_parser("set-manual")
    p_man.add_argument("provider")
    p_man.add_argument("state", choices=["on", "off"])

    p_can = sub.add_parser("can-dispatch")
    p_can.add_argument("provider")

    args = ap.parse_args()
    path = Path(args.file)
    now = time.time()

    if args.cmd == "init":
        with_store(path, lambda d: None)
        print(f"Initialized {path}")
        return 0

    if args.cmd == "status":
        def show(d):
            out = {}
            for k, v in d.get("providers", {}).items():
                eff = effective_status(v, now)
                rem = max(0, int((v.get("cooldown_until") or 0) - now)) if eff == "degraded" else 0
                out[k] = {
                    "agent": v.get("agent"),
                    "effective_status": eff,
                    "cooldown_remaining_sec": rem,
                    "recent_failures_1h": len([t for t in v.get("recent_failures", []) if now - t <= WINDOW_SEC]),
                    "last_event": v.get("last_event"),
                }
            return out
        res = with_store(path, show)
        print(json.dumps(res, ensure_ascii=False, indent=2))
        return 0

    if args.cmd == "record-failure":
        def rec_fail(d):
            e = ensure_provider(d, args.provider)
            if e.get("status") == "unconfigured":
                e["status"] = "healthy"
            recent = [t for t in e.get("recent_failures", []) if now - float(t) <= WINDOW_SEC]
            recent.append(now)
            e["recent_failures"] = recent
            e["last_event"] = {"type": "failure", "at": int(now), "reason": args.reason}

            eff = effective_status(e, now)
            if args.immediate_cooldown_sec > 0:
                e["status"] = "degraded"
                e["cooldown_until"] = now + args.immediate_cooldown_sec
                e["backoff_level"] = min(3, int(e.get("backoff_level", 0)) + 1)
            elif eff == "half_open" or len(recent) >= FAILURE_THRESHOLD:
                lvl = min(3, int(e.get("backoff_level", 0)) + 1)
                cd = min(MAX_COOLDOWN_SEC, BASE_COOLDOWN_SEC * (2 ** (lvl - 1)))
                e["status"] = "degraded"
                e["backoff_level"] = lvl
                e["cooldown_until"] = now + cd
            return effective_status(e, now)

        st = with_store(path, rec_fail)
        print(f"{args.provider}: {st}")
        return 0

    if args.cmd == "record-success":
        def rec_ok(d):
            e = ensure_provider(d, args.provider)
            e["status"] = "healthy"
            e["manual_disabled"] = False
            e["recent_failures"] = []
            e["cooldown_until"] = None
            e["backoff_level"] = 0
            e["last_event"] = {"type": "success", "at": int(now), "note": args.note}
            return "healthy"

        st = with_store(path, rec_ok)
        print(f"{args.provider}: {st}")
        return 0

    if args.cmd == "set-manual":
        def set_m(d):
            e = ensure_provider(d, args.provider)
            if args.state == "on":
                e["manual_disabled"] = False
                if e.get("status") == "unconfigured":
                    e["status"] = "healthy"
            else:
                e["manual_disabled"] = True
            e["last_event"] = {"type": f"manual_{args.state}", "at": int(now)}
            return effective_status(e, now)

        st = with_store(path, set_m)
        print(f"{args.provider}: {st}")
        return 0

    if args.cmd == "can-dispatch":
        def check(d):
            e = ensure_provider(d, args.provider)
            return effective_status(e, now)

        st = with_store(path, check)
        print(st)
        return 0 if st in ("healthy", "half_open") else 1

    return 0


if __name__ == "__main__":
    sys.exit(main())
