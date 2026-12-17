# A15 standalone agentd (experimental)

This deployment target is a **non-root Debian 12 container**, not a Hub host.
It runs the existing `cloudos-agentd` binary without systemd, Docker or Incus.
It does not install the Hub and does not change the A15 Batch Runner.

## Security boundary

- Do not expose agentd's HTTP port directly to the public Internet. The protocol is plain HTTP with a Bearer token; it does not provide TLS.
- Bind only to a private interface reachable from cloudd over a trusted private network (for example, a VPN/overlay). Never use `0.0.0.0`, `::`, or a public interface.
- Do not use `--insecure`. Keep the token file mode 0600 and outside any web-served directory.
- The supervisor below accepts only a fixed agentd binary and fixed arguments. It is not a shell/command execution API.
- Do not place provider credentials in the supervisor environment. Configure Claude/Codex CLI authentication separately and deliberately.

## Host facts observed from the A15 preflight

The supplied preflight reported Debian 12, Python 3.13, x86_64, UID 999,
no systemd, Docker, Incus, Rust or Cargo. Memory and free space were sufficient
for the reported thresholds. This confirms the **container** environment only;
it says nothing about the Solare host or its network routing.

## Build

Build `agentd/` for Linux x86_64 on a compatible Debian/glibc builder, or use
a project-produced and checksum-verified release artifact. This repository
snapshot has no verified release artifact, so do not download an arbitrary
binary. Record the source commit and SHA-256 of the binary before deployment.

## Run

Place the reviewed binary at a private path, for example
`/home/container/agentverse/bin/cloudos-agentd`. Then invoke:

```sh
python3 deploy/a15/agentd_supervisor.py start \
  --binary /home/container/agentverse/bin/cloudos-agentd \
  --state-dir /home/container/agentverse/state \
  --listen <PRIVATE_INTERFACE_IP>:7200
```

The first start creates a random token at `<state-dir>/agentd.token` with
mode 0600. Store it securely and configure cloudd with the same token through
its supported owner-server/remote-agent configuration. The supervisor refuses
wildcard and non-private bind addresses. It does not open firewall ports.

Use `status` and `stop` with the same binary/state-dir/listen arguments.
The supervisor writes logs to `agentd.log` and a PID file to the state dir.
A container restart will stop the process unless the platform restarts the
supervisor. Persistence/restart policy must be verified with Solare separately.

## Integration status / blockers

This is only the non-privileged process lifecycle layer. The current cloudd
workspace deployment path uses Incus to install the binary, token and systemd
unit inside managed workspaces. Its owner-server client can address an
arbitrary `addr:port`, but a supported registration/configuration path for an
A15-hosted agent must be wired and tested before the Hub can manage it.

Before connecting:
1. Establish private routing between cloudd and A15.
2. Verify cloudd can reach the chosen private address on TCP 7200.
3. Configure the existing owner-server agent endpoint with the A15 address and token.
4. Run authenticated read-only health checks, then Claude and Codex marker E2E
   in the isolated `hub-e2e` project.
5. Verify session cleanup and restart recovery.

No live deployment or E2E is claimed by this change.
