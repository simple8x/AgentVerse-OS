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


def _alive(pid: int) -> bool:
    try:
        os.kill(pid, 0)
        # Treat a zombie as stopped; kill(pid, 0) alone reports it as present.
        stat = Path(f"/proc/{pid}/stat").read_text(encoding="ascii")
        return stat.rsplit(")", 1)[-1].strip().split()[0] != "Z"
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    except (OSError, IndexError):
        return False


def _read_pid(path: Path, binary: Path) -> int | None:
    try:
        pid = int(path.read_text(encoding="ascii").strip())
        if pid <= 1 or not _alive(pid):
            return None
        # A stale PID file must never make stop() signal an unrelated process.
        argv0 = Path(f"/proc/{pid}/cmdline").read_bytes().split(bytes([0]), 1)[0].decode()
        return pid if Path(argv0).resolve() == binary else None
    except (OSError, ValueError):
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

    pid = _read_pid(pid_path, binary)
    if args.action == "status":
        print(json.dumps({"running": pid is not None, "pid": pid, "listen": f"{host}:{port}"}))
        return 0 if pid is not None else 1
    if args.action == "stop":
        if pid is None:
            pid_path.unlink(missing_ok=True)
            print("STOPPED")
            return 0
        os.kill(pid, signal.SIGTERM)
        deadline = time.monotonic() + 10
        while time.monotonic() < deadline and _alive(pid):
            time.sleep(0.1)
        if _alive(pid):
            os.kill(pid, signal.SIGKILL)
        pid_path.unlink(missing_ok=True)
        print("STOPPED")
        return 0
    if pid is not None:
        raise SystemExit(f"already running: pid {pid}")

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
    pid_path.write_text(str(proc.pid) + "\n", encoding="ascii")
    os.chmod(pid_path, 0o600)
    time.sleep(0.5)
    if not _alive(proc.pid):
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
