# Coder code-server installer download guard

## Root cause

The Coder module previously executed the mutable installer at `https://code-server.dev/install.sh`. Download success and a non-empty body did not authenticate the script contents. Executing that script allowed the installer logic to select and fetch a release dynamically.

## Remediation in this branch

- Vendored the Coder code-server module into `templates/incus/modules/code-server/`.
- Replaced remote installer execution with a direct download of the immutable standalone release asset `v4.151.0` for Linux AMD64.
- The downloaded archive must match the SHA-256 digest published in the GitHub Release API metadata before it is listed, extracted, or installed.
- The archive is validated and extracted into a temporary staging directory; the expected executable is checked before copying into the configured install prefix.
- `templates/incus/main.tf` references the local vendored module instead of a floating registry constraint.
- Tests cover download failure, empty response, digest mismatch, corrupt archive, missing executable, and successful installation.

## Pinned release evidence

- Release: https://github.com/coder/code-server/releases/tag/v4.151.0
- Release is marked immutable by GitHub.
- Asset: `code-server-4.151.0-linux-amd64.tar.gz`
- Asset URL: https://github.com/coder/code-server/releases/download/v4.151.0/code-server-4.151.0-linux-amd64.tar.gz
- GitHub Release API asset digest: `sha256:91df6a8166151ff511b353a9e6b55eb07ac510c72f22d1ec2b6283e97a3bdd1a`
- Asset size reported by GitHub: 223,948,752 bytes.

**Trust limitation:** the digest is supplied by GitHub's release metadata. It detects an asset mismatch against the reviewed pinned value, but it is not an independently verified publisher signature or a separate transparency proof.

## Upstream source provenance

The vendored module files were fetched from the public `coder/registry` repository at the pinned commit:
- Registry commit: `6abc6438e083d9f8b24ec3b933b862d51213a8fb`
- Commit URL: https://github.com/coder/registry/commit/6abc6438e083d9f8b24ec3b933b862d51213a8fb
- `registry/coder/modules/code-server/main.tf`, blob SHA `f1f21ef85f19123bab7194b889068337d11ac10e`
- `registry/coder/modules/code-server/run.sh`, blob SHA `2abcbdf263d4e16a70934b696ad14a7bef87b614`

This pins the upstream source used for patch validation; it does not establish which registry revision the historical workspace build #3 resolved. That historical module version remains unknown.

## Verification boundary

CI passing will prove the source checks and test scenarios run in GitHub Actions. It will not prove:
- that the historical build #3 used this exact source revision;
- that a disposable Coder workspace has completed a build with the vendored module;
- that the live `admin/alpha` workspace was rebuilt or repaired by this change.

No live workspace or production template has been changed by this branch. Promote only after a disposable workspace build, code-server process check, Coder app-health check, and endpoint probe all pass.
