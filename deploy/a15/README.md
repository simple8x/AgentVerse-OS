# A15 standalone agentd (experimental)

This deployment target is a **non-root Debian 12 container**, not a Hub host.
It runs the existing `cloudos-agentd` binary without systemd, Docker or Incus.
It does not install the Hub and does not change the A15 Batch Runner test semantics.

## Companion A15 app.py artifact

The companion `AIOS_Solare_A15_V3.5_app.py` is supplied separately to the
operator; it is not part of this repository PR. It extends the existing A15
V3.4 Batch Runner and preserves `/health`, `/a15`, `/batch`,
`/batch/status`, and `/batch/report`.

- `GET /agentverse/preflight`: read-only host/container inspection.
- `POST /agentverse/install`: verifies a pre-staged executable against an
  independently configured SHA-256 pin, creates a private token file, and
  starts agentd with fixed arguments. It does **not** download or build a binary.
- `GET /agentverse/status`, `GET /agentverse/logs`: authenticated status/log tail.
- `POST /agentverse/stop`: authenticated stop with PID identity validation.

The lifecycle routes require both `AGENTVERSE_ADMIN_TOKEN` and a private/VPN
client source address. Set `AGENTVERSE_AGENTD_SHA256` to the independently
verified 64-character SHA-256 of the staged binary. The app itself is plain HTTP:
do not send its bearer token over the public Internet. Keep admin access behind
a private network/VPN or a trusted TLS-terminating proxy that restricts ingress.

The binary must be staged at `/home/container/agentverse/bin/cloudos-agentd`.
The install API accepts only private IPv4 or Tailscale CGNAT bind addresses;
it rejects public, wildcard, loopback and IPv6 binds. The token is stored under
`/home/container/agentverse/state/agentd.token` with mode 0600.

## Security boundary

- Do not expose agentd's HTTP port directly to the public Internet. The protocol
  is plain HTTP with a Bearer Token; it does not provide TLS.
- Do not use `--insecure`.
- The app starts only a fixed binary with fixed arguments. It is not a
  shell/command execution API.
- Do not place provider credentials in the supervisor environment. Configure
  Claude/Codex CLI authentication separately and deliberately.

## Host facts observed from the A15 preflight

The supplied preflight reported Debian 12, Python 3.13, x86_64, UID 999,
no systemd, Docker, Incus, Rust or Cargo. Memory and free space were sufficient
for the reported thresholds. This confirms the **container** environment only;
it says nothing about the Solare host or its network routing.

## Build / staging

Build `agentd/` for Linux x86_64 on a compatible Debian/glibc builder, or use
a project-produced and checksum-verified release artifact. No verified release
artifact was established during this work, so do not download an arbitrary
binary. Record the source commit and SHA-256 before staging it.

## Run / integration

The standalone agentd lifecycle layer does not complete Hub installation.
The current cloudd workspace deployment path uses Incus to install the binary,
token and systemd unit inside managed workspaces. A supported owner-server
registration/configuration path for an A15-hosted agent must still be wired and
tested before the Hub can manage it.

Before connecting:
1. Establish private routing between cloudd and A15.
2. Verify cloudd can reach the chosen private address on TCP 7200.
3. Configure the existing owner-server agent endpoint with the A15 address and token.
4. Run authenticated read-only health checks, then Claude and Codex marker E2E
   in the isolated `hub-e2e` project.
5. Verify session cleanup and restart recovery.

No live A15 deployment, agentd binary start, or Claude/Codex E2E is claimed.
