# Coder code-server installer download guard

## Problem

The published Coder code-server module install path pipes the remote installer
directly into a shell:

```bash
curl -fsSL https://code-server.dev/install.sh | sh -s -- "$${ARGS[@]}"
```

Without `pipefail`, a failed `curl` can leave the receiving shell with empty
input and a successful exit status. The module can then report installation
success even though the expected executable was never created; later symlink
or extension steps fail with a misleading missing-file error.

## Proposed patch

Apply `run.sh.patch` to the matching upstream module `run.sh`. It changes the
sequence to download → verify non-empty → execute → verify executable. Existing
symlink and extension logic remains after the guarded block.

## Scope and evidence

- This is a patch artifact against the currently published upstream module
  source, not a vendored copy of the module.
- The exact historical module version resolved by workspace build #3 has not
  been recovered. Do not assume the current registry version was used.
- The active Coder template declares `version = "~> 1.0"`, which is not an
  exact pin.
- This patch is not yet integrated into the template and does not change any
  running workspace.

## Required validation before integration

1. Obtain the exact `run.sh` for the module version to be deployed.
2. Apply the patch and inspect the resulting diff; stop if the hunk does not
   match cleanly or `CODE_SERVER` / `ARGS` differ.
3. Run shell syntax validation.
4. Test download failure, empty download, installer non-zero exit, installer
   success without executable, and successful installation.
5. Test in a disposable Coder template/workspace.
6. Promote only after the code-server process starts, the Coder app health
   check reports healthy, and the configured endpoint responds.

No production template, workspace, or deployment has been modified by this
branch.
