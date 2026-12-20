#!/usr/bin/env bash
set -Eeuo pipefail

ROOT="$(git rev-parse --show-toplevel)"
MODULE="$ROOT/templates/incus/modules/code-server/run.sh"
TMP="$(mktemp -d)"
trap 'rm -rf "$TMP"' EXIT
mkdir -p "$TMP/bin"

echo 'if true; then' > "$TMP/guard.sh"
awk '
  /^[[:space:]]*# Make the code-server available in PATH/ { exit }
  /# Download first; never execute an empty response/ { capture=1 }
  capture { print }
' "$MODULE" | sed 's/\$\${/${/g' >> "$TMP/guard.sh"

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
  partial) printf '#!/bin/sh\n# truncated' > "$out"; exit 22 ;;
  empty) : > "$out" ;;
  ok) printf '# fake installer\n' > "$out" ;;
esac
CURL
cat > "$TMP/bin/mktemp" <<'MKTEMP'
#!/usr/bin/env bash
if [[ "${MKTEMP_MODE:-ok}" == fail ]]; then exit 1; fi
exec /usr/bin/mktemp "$@"
MKTEMP
cat > "$TMP/bin/sh" <<'SH'
#!/usr/bin/env bash
set -eu
printf x >> "$SH_CALLS"
case "${INSTALL_MODE:-ok}" in
  fail) echo "simulated installer failure" >&2; exit 7 ;;
  missing) exit 0 ;;
  ok)
    mkdir -p "$(dirname "$CODE_SERVER")"
    printf '#!/bin/sh\nexit 0\n' > "$CODE_SERVER"
    chmod +x "$CODE_SERVER"
    ;;
esac
SH
chmod +x "$TMP/bin/curl" "$TMP/bin/mktemp" "$TMP/bin/sh"

run_case() {
  local name="$1" curl_mode="$2" install_mode="$3" expected="$4" expected_calls="$5" mktemp_mode="${6:-ok}"
  local home="$TMP/$name"
  mkdir -p "$home"
  rm -f "$TMP/sh-calls"
  local rc=0
  PATH="$TMP/bin:/usr/bin:/bin" HOME="$home" TMPDIR="$home" \
    CURL_MODE="$curl_mode" INSTALL_MODE="$install_mode" MKTEMP_MODE="$mktemp_mode" SH_CALLS="$TMP/sh-calls" \
    CODE_SERVER="$home/prefix/bin/code-server" \
    bash -c 'ARGS=(--method=standalone); source "$1"' _ "$TMP/guard.sh" \
    >"$home/stdout" 2>"$home/stderr" || rc=$?
  [[ "$rc" -eq "$expected" ]] || { echo "$name: expected exit $expected, got $rc"; cat "$home/stderr"; return 1; }
  local calls=0
  [[ -f "$TMP/sh-calls" ]] && calls="$(wc -c < "$TMP/sh-calls")"
  [[ "$calls" -eq "$expected_calls" ]] || { echo "$name: expected sh calls $expected_calls, got $calls"; return 1; }
  echo "PASS $name"
}

run_case download_failure fail ok 1 0
run_case empty_download empty ok 1 0
run_case partial_download partial ok 1 0
run_case mktemp_failure ok ok 1 0 fail
run_case installer_failure ok fail 1 1
run_case missing_binary ok missing 1 1
run_case success ok ok 0 1
