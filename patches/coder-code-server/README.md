# Coder code-server installer download guard

## Root cause

The Coder module installer path used:

```bash
output=$(curl -fsSL https://code-server.dev/install.sh | sh -s -- "$${ARGS[@]}")
if [ $? -ne 0 ]; then
  echo "Failed to install code-server: $output"
  exit 1
fi
```

The pipeline did not enable `pipefail`. If curl failed while the receiving shell accepted empty input and returned success, the module continued as if installation had succeeded. Later operations then failed because the expected executable did not exist. This matches the workspace startup log supplied for `admin/alpha`.

## Remediation now in this branch

- Vendored the Coder code-server module into `templates/incus/modules/code-server/`.
- The vendored `run.sh` downloads the installer to a temporary file, rejects download errors and empty files, executes only the downloaded file, and verifies that the expected executable exists and is executable.
- `templates/incus/main.tf` now references the local vendored module instead of the floating registry constraint `~> 1.0`.
- The patch artifact remains under this directory for review against upstream source.
- CI validates patch application to the current Coder registry source, shell syntax, and local module wiring.

## Upstream source provenance

The vendored module files were fetched from the public `coder/registry` repository at the pinned commit:
- Registry commit: `6abc6438e083d9f8b24ec3b933b862d51213a8fb`
- Commit URL: https://github.com/coder/registry/commit/6abc6438e083d9f8b24ec3b933b862d51213a8fb
- `registry/coder/modules/code-server/main.tf`, blob SHA `f1f21ef85f19123bab7194b889068337d11ac10e`
- `registry/coder/modules/code-server/run.sh`, blob SHA `2abcbdf263d4e16a70934b696ad14a7bef87b614`

CI fetches this exact commit and verifies the checked-out HEAD before applying the patch. This pins the upstream source used for patch validation; it does not establish which registry revision the historical workspace build #3 resolved. That historical module version remains unknown.

## Verification boundary

CI passing proves the patch applies to the current fetched upstream source and the vendored shell script parses. It does not prove:
- that the historical build #3 used this exact source revision;
- that a disposable Coder workspace has completed a build with the vendored module;
- that the live `admin/alpha` workspace was rebuilt or repaired by this change.

No live workspace or production template has been changed by this branch. Promote only after a disposable workspace build, code-server process check, Coder app-health check, and endpoint probe all pass.
