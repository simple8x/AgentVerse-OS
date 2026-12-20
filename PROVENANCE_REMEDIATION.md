# Embedded component provenance remediation

## Changes

- `cloudd/build.rs` now fails the cloudd build if any required embedded runtime component is absent, empty/truncated, or not an ELF binary. It writes the exact component names, SHA-256 digests, and byte sizes for the inputs copied into Cargo's `OUT_DIR`.
- `cloudd/Cargo.toml` declares the build-script dependencies.
- `scripts/verify_embedded_components.py` validates the component manifest, writes an atomic sidecar bound to the resulting cloudd SHA-256, and verifies all component artifacts before packaging.
- `scripts/release.sh` pins each crate to its expected per-crate `CARGO_TARGET_DIR`, requires the sidecar for both normal and `--no-build` packaging, and adds source commit/tree state and component hashes to the release manifest.
- `scripts/tests/test_verify_embedded_components.py` covers valid metadata and missing, modified, incomplete, duplicate, malformed/non-ELF input cases.

## Verification performed in this environment

- `bash -n scripts/release.sh`: PASS.
- `python3 -m py_compile` for verifier and tests: PASS.
- `python3 -m unittest discover -s scripts/tests -v`: 7 tests PASS.
- End-to-end `release.sh --no-build` with temporary fixture artifacts: PASS; generated package and stable channel metadata.
- No production files, services, containers, or Instabox runtime were changed.

## Not verified

- Rust compilation/build: not run; this environment has no `cargo`, `rustc`, or `rustfmt`.
- A real release using genuine `cloudos-agentd`, musl `cloudos-agentd`, and `cloudos-agents` artifacts: not run.
- Instabox staging install, runtime behavior, rollback, and live binary provenance: not run.

## Security boundary

The hashes and sidecar detect accidental stale/mixed artifacts and bind metadata to a particular cloudd binary. They are **not** a digital signature, trusted timestamp, reproducible-build proof, or independent attestation. An actor able to replace the binary and its sidecar can replace both. Do not claim independently verified provenance until a trusted signing/attestation mechanism is added and verified.
