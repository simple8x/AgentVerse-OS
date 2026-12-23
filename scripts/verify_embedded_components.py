#!/usr/bin/env python3
"""Create and verify release metadata for cloudd's embedded runtime binaries.

This detects accidental/stale artifact mixing. It is integrity metadata, not a
signature or independent attestation of the source/build environment.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
from pathlib import Path
import sys
from typing import Any

EXPECTED = {
    "cloudos-agentd": Path(".build/target/release/cloudos-agentd"),
    "cloudos-agentd-musl": Path(
        "agentd/target/x86_64-unknown-linux-musl/release/cloudos-agentd"
    ),
    "cloudos-agents": Path(".build/target/release/cloudos-agents"),
}
HEX = set("0123456789abcdef")


def sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def valid_elf64(path: Path) -> bool:
    with path.open("rb") as stream:
        header = stream.read(64)
    return (
        len(header) == 64
        and header[:4] == b"\x7fELF"
        and header[4] == 2
        and header[5] in (1, 2)
        and header[6] == 1
    )


def load_components_from_value(payload: Any) -> dict[str, dict[str, Any]]:
    if not isinstance(payload, list):
        raise ValueError("component manifest must be a JSON array")
    records: dict[str, dict[str, Any]] = {}
    for item in payload:
        if not isinstance(item, dict):
            raise ValueError("component manifest entries must be objects")
        name, digest, size = item.get("name"), item.get("sha256"), item.get("size")
        if name not in EXPECTED or name in records:
            raise ValueError(f"unknown or duplicate component name: {name!r}")
        if not isinstance(digest, str) or len(digest) != 64 or not set(digest) <= HEX:
            raise ValueError(f"invalid SHA-256 for component {name}")
        if isinstance(size, bool) or not isinstance(size, int) or size < 4:
            raise ValueError(f"invalid size for component {name}")
        records[name] = {"name": name, "sha256": digest, "size": size}
    if set(records) != set(EXPECTED):
        missing = sorted(set(EXPECTED) - set(records))
        raise ValueError(f"component manifest incomplete; missing: {', '.join(missing)}")
    return records


def load_components(path: Path) -> dict[str, dict[str, Any]]:
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, UnicodeError, json.JSONDecodeError) as exc:
        raise ValueError(f"cannot read component manifest {path}: {exc}") from exc
    return load_components_from_value(payload)


def write_sidecar(root: Path, binary: Path, component_manifest: Path, output: Path) -> None:
    components = load_components(component_manifest)
    for name, relative in EXPECTED.items():
        artifact = root / relative
        if not artifact.is_file():
            raise ValueError(f"required component {name} is missing: {artifact}")
        record = components[name]
        if not valid_elf64(artifact):
            raise ValueError(f"required component {name} is not a valid ELF64 binary")
        if artifact.stat().st_size != record["size"] or sha256(artifact) != record["sha256"]:
            raise ValueError(f"component {name} changed after cloudd embedding")
    payload = {
        "schema": 1,
        "cloudd_sha256": sha256(binary),
        "components": [components[name] for name in sorted(components)],
    }
    output.parent.mkdir(parents=True, exist_ok=True)
    temporary = output.with_name(output.name + f".tmp.{os.getpid()}")
    try:
        temporary.write_text(json.dumps(payload, indent=2) + "\n", encoding="utf-8")
        temporary.replace(output)
    finally:
        temporary.unlink(missing_ok=True)


def verify(root: Path, binary: Path, sidecar: Path) -> dict[str, Any]:
    try:
        payload = json.loads(sidecar.read_text(encoding="utf-8"))
    except (OSError, UnicodeError, json.JSONDecodeError) as exc:
        raise ValueError(f"cannot read release sidecar {sidecar}: {exc}") from exc
    if not isinstance(payload, dict) or payload.get("schema") != 1:
        raise ValueError("unsupported or malformed release sidecar schema")
    if not binary.is_file() or payload.get("cloudd_sha256") != sha256(binary):
        raise ValueError("sidecar does not match the current cloudd binary")
    components = payload.get("components")
    if not isinstance(components, list):
        raise ValueError("sidecar components must be an array")
    # Reuse the strict schema validator without trusting the sidecar's ordering.
    normalized = load_components_from_value(components)
    for name, relative in EXPECTED.items():
        artifact = root / relative
        if not artifact.is_file():
            raise ValueError(f"required component {name} is missing: {artifact}")
        record = normalized[name]
        if not valid_elf64(artifact):
            raise ValueError(f"required component {name} is not a valid ELF64 binary")
        if artifact.stat().st_size != record["size"] or sha256(artifact) != record["sha256"]:
            raise ValueError(f"component {name} missing or differs from embedded manifest")
    return payload




def main() -> int:
    parser = argparse.ArgumentParser()
    sub = parser.add_subparsers(dest="command", required=True)
    create = sub.add_parser("write-sidecar")
    create.add_argument("--root", type=Path, required=True)
    create.add_argument("--binary", type=Path, required=True)
    create.add_argument("--components", type=Path, required=True)
    create.add_argument("--output", type=Path, required=True)
    check = sub.add_parser("verify")
    check.add_argument("--root", type=Path, required=True)
    check.add_argument("--binary", type=Path, required=True)
    check.add_argument("--sidecar", type=Path, required=True)
    args = parser.parse_args()
    try:
        if args.command == "write-sidecar":
            write_sidecar(args.root, args.binary, args.components, args.output)
            print(f"Wrote embedded component sidecar: {args.output}")
        else:
            verify(args.root, args.binary, args.sidecar)
            print("Embedded component provenance metadata verified")
    except (OSError, ValueError) as exc:
        print(f"BLOCKED: {exc}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
