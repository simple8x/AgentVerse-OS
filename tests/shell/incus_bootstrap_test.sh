#!/usr/bin/env bash
# Regression test: bootstrap must complete before the Coder agent starts.
set -Eeuo pipefail

TESTS_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO="$(cd "$TESTS_DIR/../.." && pwd)"
SOURCE="$REPO/templates/incus/main.tf"
WORK="$(mktemp -d "${TMPDIR:-/tmp}/incus-bootstrap-test.XXXXXX")"
trap 'rm -rf "$WORK"' EXIT

command -v python3 >/dev/null || {
  echo "python3 is required" >&2
  exit 2
}

python3 - "$SOURCE" "$WORK/workspace-bootstrap.sh" <<'PY'
from pathlib import Path
import re
import sys
import textwrap

source = Path(sys.argv[1]).read_text()

def heredoc(name):
    match = re.search(
        rf"(?ms)^  {name} = <<-EOT\n(.*?)^  EOT\s*$",
        source,
    )
    assert match, f"{name} heredoc missing"
    return textwrap.dedent(match.group(1))

bootstrap = heredoc("workspace_bootstrap")
code_server = heredoc("code_server_provision")
docker_provision = heredoc("docker_provision")
bootstrap_unit = heredoc("bootstrap_unit")

# Verify pinned code-server provisioning.
assert 'VERSION="4.151.0"' in code_server
assert 'SHA256="91df6a8166151ff511b353a9e6b55eb07ac510c72f22d1ec2b6283e97a3bdd1a"' in code_server
assert 'PREFIX="$BASE/code-server"' in code_server
assert 'EXT_DIR="/home/coder/.local/share/code-server/extensions"' in code_server
assert 'sha256sum -c -' in code_server
assert 'install_extension "anthropic.claude-code"' in code_server
assert 'install_extension "openai.chatgpt"' in code_server
assert 'grep -Fxiq "$ID"' in code_server
assert 'chown -R coder:coder' in code_server

# Verify module uses the same offline installation.
assert 'version                 = "1.6.0"' in source
assert 'install_version         = "4.151.0"' in source
assert 'install_prefix          = "/home/coder/.local/opt/code-server"' in source
assert 'extensions_dir          = "/home/coder/.local/share/code-server/extensions"' in source
assert 'offline                 = true' in source
assert 'use_cached              = false' in source
assert 'auto_install_extensions = false' in source
agent_unit = heredoc("agent_unit")

# Verify Docker provisioning is conditional on Incus nesting.
assert 'if [ "${local.nesting}" = "true" ]; then' in docker_provision
assert "curl -fsSL https://get.docker.com | sh" in docker_provision
assert "systemctl enable --now docker.service" in docker_provision
assert "usermod -aG docker coder" in docker_provision
assert docker_provision.count("if [") == 1

# Verify bootstrap invokes both provisioning stages exactly once.
assert bootstrap.count("${local.code_server_provision}") == 1
assert bootstrap.count("${local.docker_provision}") == 1

bootstrap = bootstrap.replace(
    "${local.code_server_provision}",
    '"$BOOTSTRAP_SHIM"',
)
# Docker behavior is checked above; keep this test focused on bootstrap
# success/failure and systemd wiring.
bootstrap = bootstrap.replace("${local.docker_provision}", ":")

bootstrap = bootstrap.replace(
    'LOG=/var/log/code-server-bootstrap.log',
    'LOG="$BOOTSTRAP_LOG"',
)

# Bootstrap must not enable or start the agent itself.
assert "enable --now coder-agent.service" not in bootstrap
assert "systemctl daemon-reload" not in bootstrap

# Verify systemd ordering and fail-closed dependency.
assert "Type=oneshot" in bootstrap_unit
assert "RemainAfterExit=yes" in bootstrap_unit
assert "ExecStart=/usr/local/sbin/cloudos-workspace-bootstrap.sh" in bootstrap_unit

assert "Requires=cloudos-workspace-bootstrap.service" in agent_unit
assert "After=network-online.target cloudos-workspace-bootstrap.service" in agent_unit

# Verify cloud-init installs both files before enabling the agent.
assert re.search(
    r'path\s*=\s*"/usr/local/sbin/cloudos-workspace-bootstrap.sh".*?'
    r'content\s*=\s*local\.workspace_bootstrap',
    source,
)
assert re.search(
    r'path\s*=\s*"/etc/systemd/system/cloudos-workspace-bootstrap.service".*?'
    r'content\s*=\s*local\.bootstrap_unit',
    source,
)
assert re.search(
    r'path\s*=\s*"/etc/systemd/system/coder-agent.service".*?'
    r'content\s*=\s*local\.agent_unit',
    source,
)
assert re.search(
    r'(?s)runcmd\s*=\s*\[\s*'
    r'\["bash",\s*"-lc",\s*'
    r'"systemctl daemon-reload && systemctl enable --now coder-agent.service"\]'
    r'\s*\]',
    source,
), "runcmd must only reload systemd and enable the agent"

Path(sys.argv[2]).write_text(bootstrap)
PY

mkdir -p "$WORK/bin"

cat > "$WORK/bin/chown" <<'MOCK'
#!/usr/bin/env bash
exit 0
MOCK
chmod +x "$WORK/bin/chown"

cat > "$WORK/bootstrap.sh" <<'MOCK'
#!/usr/bin/env bash
printf 'bootstrap-ran\n' >> "$BOOTSTRAP_LOG"
exit "${BOOTSTRAP_RC:-0}"
MOCK
chmod +x "$WORK/bootstrap.sh"

export BOOTSTRAP_SHIM="$WORK/bootstrap.sh"
export BOOTSTRAP_LOG="$WORK/bootstrap.log"
export PATH="$WORK/bin:$PATH"

# Success: provisioning completes.
: > "$BOOTSTRAP_LOG"
BOOTSTRAP_RC=0 bash "$WORK/workspace-bootstrap.sh"
grep -Fxq "bootstrap-ran" "$BOOTSTRAP_LOG"
echo "PASS: bootstrap succeeds"

# Failure: fail-closed shell exits non-zero.
: > "$BOOTSTRAP_LOG"
rc=0
BOOTSTRAP_RC=17 bash "$WORK/workspace-bootstrap.sh" || rc=$?
[[ "$rc" -ne 0 ]]
grep -Fxq "bootstrap-ran" "$BOOTSTRAP_LOG"
echo "PASS: bootstrap failure propagates"

echo "PASS: systemd dependency and cloud-init wiring"
echo "RESULT: PASS"
