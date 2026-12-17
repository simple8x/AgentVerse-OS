#!/usr/bin/env python3
"""Unprivileged, fixed-command supervisor for cloudos-agentd on A15.

This is deliberately not an HTTP endpoint and never accepts shell commands.
"""
from __future__ import annotations

import argparse
import ipaddress
import json
import os
from pathlib import Path
import secrets
import signal
import subprocess
import sys
import time


def _private_bind(value: str) -> tuple[str, int]:
    try:
        host, raw_port = value.rsplit(":", 1)
        addr = ipaddress.ip_address(host.strip("[]"))
        port = int(raw_port)
    except (ValueError, TypeError) as exc:
        raise ValueError("listen must be an IP:port pair") from exc
    # IPv4 only: cloudd's current addr:port client formats IPv4 endpoints.
    # RFC1918 and Tailscale's CGNAT range are acceptable.
    if addr.version != 4:
        raise ValueError("only IPv4 private interface addresses are supported")
    allowed = tuple(ipaddress.ip_network(n) for n in (
        "10.0.0.0/8", "172.16.0.0/12", "192.168.0.0/16",
        "100.64.0.0/10",  # Tailscale CGNAT
    ))
    if addr.is_unspecified or addr.is_loopback or addr.is_multicast:
        raise ValueError("listen must be a private non-loopback interface address")
    if not any(addr in network for network in allowed):
        raise ValueError("only RFC1918 or Tailscale CGNAT bind addresses are allowed")
    if not 1 <= port <= 65535:
        raise ValueError("port must be in 1..65535")
    return str(addr), port


def _paths(state_dir: Path) -> tuple[Path, Path, Path]:
    state_dir.mkdir(mode=0o700, parents=True, exist_ok=True)
    os.chmod(state_dir, 0o700)
    return state_dir / "agentd.token", state_dir / "agentd.pid", state_dir / "agentd.log"


def _token(path: Path) -> None:
    if not path.exists():
        fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        with os.fdopen(fd, "w", encoding="utf-8") as stream:
            stream.write(secrets.token_urlsafe(48) + "\n")
    os.chmod(path, 0o600)
    if not path.is_file() or not path.read_text(encoding="utf-8").strip():
        raise RuntimeError("token file is missing or empty")


def _proc_identity(pid: int) -> tuple[str, int] | None:
    """Return process state and kernel start ticks to detect PID reuse."""
    try:
        raw = Path(f"/proc/{pid}/stat").read_text(encoding="ascii")
        # comm is parenthesized and may contain spaces or parentheses.
        fields = raw[raw.rfind(")") + 1:].strip().split()
        return fields[0], int(fields[19])  # state (3), starttime (22)
    except (OSError, ValueError, IndexError):
        return None


def _alive(pid: int) -> bool:
    identity = _proc_identity(pid)
    return identity is not None and identity[0] != "Z"


def _read_pid(path: Path, binary: Path) -> tuple[int, int] | None:
    try:
        record = json.loads(path.read_text(encoding="utf-8"))
        pid = int(record["pid"])
        start_ticks = int(record["start_ticks"])
        if pid <= 1:
            return None
        identity = _proc_identity(pid)
        if identity is None or identity[0] == "Z" or identity[1] != start_ticks:
            return None
        executable = Path(f"/proc/{pid}/exe").resolve(strict=True)
        return (pid, start_ticks) if executable == binary else None
    except (OSError, ValueError, TypeError, KeyError, json.JSONDecodeError):
        return None
def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("action", choices=("start", "status", "stop"))
    parser.add_argument("--binary", required=True, type=Path)
    parser.add_argument("--state-dir", required=True, type=Path)
    parser.add_argument("--listen", required=True)
    args = parser.parse_args()

    host, port = _private_bind(args.listen)
    binary = args.binary.resolve(strict=True)
    if not binary.is_file() or not os.access(binary, os.X_OK):
        raise SystemExit("binary must be an executable regular file")
    token_path, pid_path, log_path = _paths(args.state_dir.resolve())

    identity = _read_pid(pid_path, binary)
    if args.action == "status":
        print(json.dumps({"running": identity is not None,
                          "pid": identity[0] if identity else None,
                          "listen": f"{host}:{port}"}))
        return 0 if identity is not None else 1
    if args.action == "stop":
        if identity is None:
            pid_path.unlink(missing_ok=True)
            print("STOPPED")
            return 0
        pid, start_ticks = identity
        current = _proc_identity(pid)
        if current is not None and current[0] != "Z" and current[1] == start_ticks:
            os.kill(pid, signal.SIGTERM)
        deadline = time.monotonic() + 10
        while time.monotonic() < deadline:
            current = _proc_identity(pid)
            if current is None or current[0] == "Z" or current[1] != start_ticks:
                break
            time.sleep(0.1)
        current = _proc_identity(pid)
        if current is not None and current[0] != "Z" and current[1] == start_ticks:
            os.kill(pid, signal.SIGKILL)
        pid_path.unlink(missing_ok=True)
        print("STOPPED")
        return 0
    if identity is not None:
        raise SystemExit(f"already running: pid {identity[0]}")

    _token(token_path)
    with log_path.open("ab", buffering=0) as log:
        proc = subprocess.Popen(
            [str(binary), "--listen", f"{host}:{port}", "--token-file", str(token_path),
             "--data", str(args.state_dir.resolve() / "data")],
            stdin=subprocess.DEVNULL, stdout=log, stderr=subprocess.STDOUT,
            close_fds=True, start_new_session=True,
            env={"PATH": os.environ.get("PATH", "/usr/bin:/bin"),
                 "HOME": str(args.state_dir.resolve()), "RUST_LOG": "info"},
        )
    start_identity = _proc_identity(proc.pid)
    deadline = time.monotonic() + 0.5
    while start_identity is None and time.monotonic() < deadline:
        time.sleep(0.02)
        start_identity = _proc_identity(proc.pid)
    if start_identity is None or start_identity[0] == "Z":
        raise SystemExit(f"agentd exited during startup; inspect {log_path}")
    temporary_pid = pid_path.with_suffix(".pid.tmp")
    temporary_pid.write_text(json.dumps({"pid": proc.pid, "start_ticks": start_identity[1]}) + "\n",
                             encoding="utf-8")
    os.chmod(temporary_pid, 0o600)
    os.replace(temporary_pid, pid_path)
    time.sleep(0.1)
    if not _alive(proc.pid) or _proc_identity(proc.pid) != start_identity:
        pid_path.unlink(missing_ok=True)
        raise SystemExit(f"agentd exited during startup; inspect {log_path}")
    print(json.dumps({"started": True, "pid": proc.pid, "listen": f"{host}:{port}",
                      "token_file": str(token_path), "log": str(log_path)}))
    return 0


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except (OSError, ValueError, RuntimeError) as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        raise SystemExit(2)
