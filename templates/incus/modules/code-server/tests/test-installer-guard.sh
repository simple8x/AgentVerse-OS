#!/usr/bin/env bash
set -Eeuo pipefail
ROOT="$(git rev-parse --show-toplevel)"
MODULE="$ROOT/templates/incus/modules/code-server/run.sh"
TMP="$(mktemp -d)"
trap 'rm -rf "$TMP"' EXIT
mkdir -p "$TMP/bin"

awk '
  /# Install an immutable upstream standalone release/ { capture=1 }
  /^  printf "🥳 code-server has been installed/ { exit }
  capture { print }
' "$MODULE" | sed 's/\$\${/${/g' > "$TMP/guard.sh"
{ printf '%s\n' 'if true; then'; cat "$TMP/guard.sh"; printf '%s\n' 'fi'; } > "$TMP/wrapped.sh"

cat > "$TMP/bin/curl" <<'CURL'
#!/usr/bin/env bash
set -eu
out=""
while (($#)); do
  if [[ "$1" == --output ]]; then out="$2"; shift 2; else shift; fi
done
[[ -n "$out" ]]
case "${CURL_MODE:-ok}" in
  fail) exit 22 ;;
  empty) : > "$out" ;;
  ok) printf 'mock archive bytes\n' > "$out" ;;
esac
CURL
cat > "$TMP/bin/sha256sum" <<'SHA'
#!/usr/bin/env bash
case "${SHA_MODE:-ok}" in
  mismatch) exit 1 ;;
  ok) cat >/dev/null; exit 0 ;;
esac
SHA
cat > "$TMP/bin/tar" <<'TAR'
#!/usr/bin/env bash
set -eu
case "$1" in
  -tzf) [[ "${TAR_MODE:-ok}" == ok || "${TAR_MODE:-ok}" == missing_binary ]] ;;
  -xzf)
    [[ "${TAR_MODE:-ok}" == ok || "${TAR_MODE:-ok}" == missing_binary ]] || exit 2
    shift; archive="$1"; shift
    [[ "$1" == -C ]]; dest="$2"; shift 2
    mkdir -p "$dest/bin"
    if [[ "${TAR_MODE:-ok}" != missing_binary ]]; then
      printf '#!/bin/sh\nexit 0\n' > "$dest/bin/code-server"
      chmod +x "$dest/bin/code-server"
    fi
    ;;
  *) exit 2 ;;
esac
TAR
chmod +x "$TMP/bin/"*

run_case() {
  local name="$1" curl_mode="$2" sha_mode="$3" tar_mode="$4" expected="$5" expect_binary="$6"
  local home="$TMP/$name"
  mkdir -p "$home"
  local rc=0
  PATH="$TMP/bin:/usr/bin:/bin" HOME="$home" TMPDIR="$home" \
    CURL_MODE="$curl_mode" SHA_MODE="$sha_mode" TAR_MODE="$tar_mode" \
    INSTALL_PREFIX="$home/prefix" CODE_SERVER="$home/prefix/bin/code-server" \
    bash "$TMP/wrapped.sh" >"$home/stdout" 2>"$home/stderr" || rc=$?
  [[ "$rc" -eq "$expected" ]] || { echo "$name: expected exit $expected, got $rc"; cat "$home/stderr"; return 1; }
  if [[ "$expect_binary" == yes ]]; then
    [[ -x "$home/prefix/bin/code-server" ]] || { echo "$name: expected executable missing"; return 1; }
  else
    [[ ! -e "$home/prefix/bin/code-server" ]] || { echo "$name: binary must not be installed"; return 1; }
  fi
  echo "PASS $name"
}
run_case download_failure fail ok ok 1 no
run_case empty_download empty ok ok 1 no
run_case digest_mismatch ok mismatch ok 1 no
run_case corrupt_archive ok ok corrupt 1 no
run_case missing_binary ok ok missing_binary 1 no
run_case success ok ok ok 0 yes
