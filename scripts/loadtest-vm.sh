#!/usr/bin/env bash
# loadtest-vm.sh - set up, start, watch and fetch the load test that runs on carto-vm.
# Runs on the WSL laptop, from the repo root. Locust runs on carto-vm itself (user devops,
# outside the Minikube container) inside tmux, so the run goes on when the laptop sleeps
# or loses Wi-Fi. The collector stays on the laptop.
#   bash scripts/loadtest-vm.sh setup             install uv, Python 3.12, the Locust venv,
#                                                 the test files, the accounts file and the
#                                                 /etc/hosts names on carto-vm
#   bash scripts/loadtest-vm.sh start [--trial|--full] [--label NAME]
#                                                 start run-loadtest.sh in tmux and attach
#   bash scripts/loadtest-vm.sh status            tmux session, phases, last status lines
#   bash scripts/loadtest-vm.sh attach            reconnect to the tmux session
#   bash scripts/loadtest-vm.sh fetch [RUN]       copy a run (default: the newest) to
#                                                 docs/measurements/ on the laptop
#   bash scripts/loadtest-vm.sh disk-later RUN    later disk snapshot on carto-vm, then fetch
#   bash scripts/loadtest-vm.sh cleanup           remove everything this script put on carto-vm
# Leave tmux without stopping the run: Ctrl+B, then D.
# Safe to run again: setup skips what is already there and replaces the copied files and
# the /etc/hosts block; fetch copies the files again.
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
VM="carto-vm"
VM_IP="192.168.0.122"
REMOTE="cloud-cartographer-loadtest"      # folder in the home folder of devops on carto-vm
SESSION="loadtest"                        # tmux session name
UV_VERSION="0.14.0"
# SHA-256 of uv-x86_64-unknown-linux-gnu.tar.gz 0.14.0, from the official release file
# https://github.com/astral-sh/uv/releases/download/0.14.0/uv-x86_64-unknown-linux-gnu.tar.gz.sha256
# (checked 2026-12-27).
UV_SHA256="5ef099434875a9c9178db4c6d058b829f9b0619aaf9258ee38dec848acc216b9"
# Python 3.12.16 (newest 3.12 on python.org, checked 2026-12-27). uv downloads the build of
# python-build-standalone 20261215 and checks its SHA-256 against its own list, which is the
# same as the release's SHA256SUMS (482ab7e3...609aad, checked 2026-12-27).
PY_VERSION="3.12.16"
HOSTS_NAMES="app.$VM_IP.nip.io prometheus.$VM_IP.nip.io"
HOSTS_BEGIN="# BEGIN cloud-cartographer loadtest"
HOSTS_END="# END cloud-cartographer loadtest"
# Files the test needs on carto-vm (paths as in the repo).
FILES=(loadtest/locustfile.py loadtest/requirements.txt scripts/run-loadtest.sh)
ACCOUNTS="loadtest/test-accounts.secret"
SSH_OPTS=(-o BatchMode=yes -o ConnectTimeout=10)
RUN_RE='^loadtest-[0-9]{8}T[0-9]{6}Z-[a-z0-9-]{1,30}$'

die() { echo "ERROR: $*" >&2; exit 1; }
say() { echo "[$(date -u '+%H:%M:%S')] $*"; }
# The commands run on carto-vm; they are built here on purpose.
# shellcheck disable=SC2029
r() { ssh "${SSH_OPTS[@]}" "$VM" "$@"; }
# With a terminal: for sudo (password prompt) and tmux.
# shellcheck disable=SC2029
rt() { ssh -t "$VM" "$@"; }

cd "$ROOT"

session_running() { r "tmux has-session -t $SESSION 2>/dev/null"; }

newest_run() {
  r "ls -1d ~/$REMOTE/docs/measurements/loadtest-*/ 2>/dev/null | sort | tail -1" | xargs -r -n1 basename
}

# fetch RUN: copy one run directory from carto-vm into docs/measurements/ (tar keeps the
# file times; existing local files of the same run are replaced by the newer copy).
fetch_run() {
  local run="$1"
  [[ "$run" =~ $RUN_RE ]] || die "not a run name: '$run' (expected loadtest-<UTC>-<label>)"
  r "test -f ~/$REMOTE/docs/measurements/$run/phases.csv" || die "no $run with phases.csv on $VM"
  if session_running && r "grep -qE ',(running|planned),' ~/$REMOTE/docs/measurements/$run/phases.csv"; then
    die "$run is still running (see: bash scripts/loadtest-vm.sh status)"
  fi
  mkdir -p docs/measurements
  r "tar -C ~/$REMOTE/docs/measurements -cf - $run" | tar -C docs/measurements -xf -
  say "Copied: docs/measurements/$run ($(find "docs/measurements/$run" -type f | wc -l) files)"
  echo "Next: python3 scripts/collect-loadtest-results.py run docs/measurements/$run"
}

cmd_setup() {
  local f check
  for f in "${FILES[@]}"; do
    [[ -f "$f" ]] || die "missing $f on the laptop"
  done
  [[ -f "$ACCOUNTS" ]] || die "missing $ACCOUNTS on the laptop (run scripts/loadtest-create-accounts.py first)"
  say "Checking carto-vm (architecture and tools)"
  # Tools of run-loadtest.sh (its TOOLS line, so both lists stay the same) plus the tools
  # this setup and the start, status and cleanup commands use on carto-vm.
  local run_tools all t missing_tools=() pkgs=() cluster_tools=()
  run_tools="$(sed -n 's/^TOOLS=(\(.*\))$/\1/p' scripts/run-loadtest.sh)"
  [[ -n "$run_tools" ]] || die "no TOOLS=(...) line in scripts/run-loadtest.sh"
  all="$run_tools tmux sudo tee mktemp install tar gzip sha256sum head tail sort basename"
  # The loop runs on carto-vm, so "$t" must not expand here.
  # shellcheck disable=SC2016
  check="$(r 'uname -m; for t in '"$all"'; do command -v "$t" >/dev/null || echo "missing $t"; done')" \
    || die "ssh $VM failed"
  [[ "$(head -1 <<<"$check")" == "x86_64" ]] || die "carto-vm is not x86_64: $(head -1 <<<"$check")"
  mapfile -t missing_tools < <(sed -n 's/^missing //p' <<<"$check")
  if (( ${#missing_tools[@]} > 0 )); then
    for t in "${missing_tools[@]}"; do
      # Ubuntu package of each tool. docker, kubectl and minikube come from
      # scripts/setup-cluster.sh, not from apt.
      case "$t" in
        docker|kubectl|minikube) cluster_tools+=("$t") ;;
        column) pkgs+=(bsdextrautils) ;;
        getent) pkgs+=(libc-bin) ;;
        awk) pkgs+=(gawk) ;;
        timeout|nproc|df|tr|cut|wc|tee|mktemp|install|sha256sum|head|tail|sort|basename) pkgs+=(coreutils) ;;
        *) pkgs+=("$t") ;;      # jq, tmux, curl, python3, sed, grep, sudo, tar, gzip
      esac
    done
    echo "ERROR: tools missing on carto-vm: ${missing_tools[*]}" >&2
    if (( ${#pkgs[@]} > 0 )); then
      echo "  Install them on carto-vm: ssh -t $VM 'sudo apt-get install -y $(printf '%s\n' "${pkgs[@]}" | sort -u | tr '\n' ' ' | sed 's/ $//')'" >&2
    fi
    if (( ${#cluster_tools[@]} > 0 )); then
      echo "  ${cluster_tools[*]}: installed by scripts/setup-cluster.sh; check the PATH of devops on carto-vm" >&2
    fi
    exit 1
  fi

  say "Copying the test files to ~/$REMOTE on carto-vm"
  r "mkdir -p ~/$REMOTE/docs/measurements ~/$REMOTE/logs ~/$REMOTE/loadtest ~/$REMOTE/scripts"
  tar -cf - "${FILES[@]}" | r "tar -xf - -C ~/$REMOTE"
  # The accounts file: through stdin (never in a command line or a log), created with mode
  # 600 under umask 077, then moved in place.
  r "umask 077 && cat > ~/$REMOTE/$ACCOUNTS.tmp && chmod 600 ~/$REMOTE/$ACCOUNTS.tmp && mv ~/$REMOTE/$ACCOUNTS.tmp ~/$REMOTE/$ACCOUNTS" < "$ACCOUNTS"
  # VERSION.json: which repo state the copy is (carto-vm has no Git copy of the repo).
  python3 - "$UV_VERSION" "$PY_VERSION" "${FILES[@]}" <<'PYEOF' | r "cat > ~/$REMOTE/VERSION.json"
import datetime, hashlib, json, subprocess, sys
uv, py, files = sys.argv[1], sys.argv[2], sys.argv[3:]
def git(*a):
    try:
        return subprocess.run(["git", *a], capture_output=True, text=True, check=True).stdout.strip()
    except (OSError, subprocess.CalledProcessError):
        return ""
print(json.dumps({
    "git_commit": git("rev-parse", "--short", "HEAD") or "unknown",
    "git_dirty": ("unknown" if not git("rev-parse", "--short", "HEAD") else
                  # Untracked files count too: a file that is not in Git yet is not in the commit.
                  "yes" if git("status", "--porcelain", "--untracked-files=all", "--", *files) else "no"),
    "copied_utc": datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%d %H:%M:%S"),
    "uv": uv, "python": py,
    "sha256": {f: hashlib.sha256(open(f, "rb").read()).hexdigest() for f in files},
}, indent=2))
PYEOF

  say "uv $UV_VERSION (SHA-256 checked) in ~/.local/bin on carto-vm"
  r bash -s -- "$UV_VERSION" "$UV_SHA256" "$REMOTE" <<'EOF'
set -euo pipefail
v="$1"; sha="$2"; remote="$3"
if [[ "$("$HOME/.local/bin/uv" --version 2>/dev/null | awk '{ print $2 }')" == "$v" ]]; then
  echo "  uv $v is already installed"
  exit 0
fi
tmp="$(mktemp -d)"
trap 'rm -rf "$tmp"' EXIT
curl -fsSL --max-time 120 -o "$tmp/uv.tar.gz" "https://github.com/astral-sh/uv/releases/download/$v/uv-x86_64-unknown-linux-gnu.tar.gz"
echo "$sha  $tmp/uv.tar.gz" | sha256sum -c --quiet - || { echo "  SHA-256 of uv does NOT match: not installed" >&2; exit 1; }
tar -xzf "$tmp/uv.tar.gz" -C "$tmp"
mkdir -p "$HOME/.local/bin"
install -m 755 "$tmp/uv-x86_64-unknown-linux-gnu/uv" "$tmp/uv-x86_64-unknown-linux-gnu/uvx" "$HOME/.local/bin/"
# Marker: cleanup removes uv only when this script installed it.
touch "$HOME/$remote/.installed-uv"
echo "  uv $v installed (SHA-256 checked)"
EOF

  say "Python $PY_VERSION and the Locust venv (hash-pinned requirements) on carto-vm"
  r bash -s -- "$PY_VERSION" "$REMOTE" <<'EOF'
set -euo pipefail
py="$1"; cd "$HOME/$2"
uv="$HOME/.local/bin/uv"
"$uv" python install --quiet "$py"
pybin="$("$uv" python find "$py")"
if [[ ! -x loadtest/.venv/bin/python ]] || [[ "$(loadtest/.venv/bin/python -c 'import platform; print(platform.python_version())')" != "$py" ]]; then
  "$pybin" -m venv --clear loadtest/.venv
fi
loadtest/.venv/bin/pip install --quiet --disable-pip-version-check --require-hashes -r loadtest/requirements.txt
echo "  $(loadtest/.venv/bin/python --version), $(loadtest/.venv/bin/locust --version 2>/dev/null | head -1)"
EOF

  say "Names in /etc/hosts on carto-vm (sudo may ask for the password of devops)"
  rt "sudo sed -i '/^$HOSTS_BEGIN\$/,/^$HOSTS_END\$/d' /etc/hosts && printf '%s\n' '$HOSTS_BEGIN' '$VM_IP $HOSTS_NAMES' '$HOSTS_END' | sudo tee -a /etc/hosts >/dev/null"
  for h in $HOSTS_NAMES; do
    got="$(r "getent hosts $h | awk '{ print \$1; exit }'")"
    [[ "$got" == "$VM_IP" ]] || die "$h resolves to '$got' on carto-vm, expected $VM_IP"
  done
  say "Setup done. Start the test with: bash scripts/loadtest-vm.sh start"
}

cmd_start() {
  local args=() inner log
  while [[ $# -gt 0 ]]; do
    case "$1" in
      --trial|--full) args+=("$1"); shift ;;
      --label) [[ "${2:-}" =~ ^[a-z0-9-]{1,30}$ ]] || die "label: lowercase letters, digits and '-' only"
               args+=("$1" "$2"); shift 2 ;;
      *) die "unknown option $1 (start [--trial|--full] [--label NAME])" ;;
    esac
  done
  session_running && die "the tmux session '$SESSION' exists already: bash scripts/loadtest-vm.sh attach (or status)"
  r "test -x ~/$REMOTE/loadtest/.venv/bin/locust" || die "not set up: bash scripts/loadtest-vm.sh setup"
  # The window stays open at the end, so the last lines can be read. pipe-pane copies the
  # console to logs/ on carto-vm, for "status" before the run directory exists.
  inner="bash scripts/run-loadtest.sh ${args[*]:-}; rc=\$?; echo; echo \"run-loadtest.sh ended (exit code \$rc). Press Enter to close this window.\"; read -r _"
  log="console-$(date -u +%Y%m%dT%H%M%SZ).log"
  r "cd ~/$REMOTE && tmux new-session -d -s $SESSION -c ~/$REMOTE $(printf %q "$inner") \\; pipe-pane -o -t $SESSION \"cat >> \$HOME/$REMOTE/logs/$log\""
  say "Started in tmux session '$SESSION' on carto-vm. Attaching: answer the Enter prompt, then leave with Ctrl+B, then D."
  rt "tmux attach -t $SESSION"
}

cmd_status() {
  r bash -s -- "$REMOTE" "$SESSION" <<'EOF'
cd "$HOME/$1" 2>/dev/null || { echo "not set up on carto-vm"; exit 0; }
if tmux has-session -t "$2" 2>/dev/null; then echo "tmux session $2: running"; else echo "tmux session $2: not running"; fi
d="$(ls -1d docs/measurements/loadtest-*/ 2>/dev/null | sort | tail -1)"
if [ -z "$d" ]; then
  echo "no run directory yet; last console lines:"
  tail -n 8 "$(ls -1 logs/*.log 2>/dev/null | sort | tail -1)" 2>/dev/null
  exit 0
fi
echo "newest run: $(basename "$d")"
column -s, -t < "$d/phases.csv" 2>/dev/null | cut -c1-160
echo "last status lines:"
tail -n 3 "$d/status.txt" 2>/dev/null || echo "  (none yet)"
EOF
}

cmd_cleanup() {
  local force="${1:-}" runs run missing=""
  session_running && die "the tmux session '$SESSION' is running: wait for the end of the run"
  # No run on carto-vm is a normal case: "|| true", or set -e would end the script silently.
  runs="$(r "ls -1d ~/$REMOTE/docs/measurements/loadtest-*/ 2>/dev/null || true" | xargs -r -n1 basename)"
  for run in $runs; do
    [[ -f "docs/measurements/$run/phases.csv" ]] || missing+=" $run"
  done
  if [[ -n "$missing" && "$force" != "--force" ]]; then
    die "not yet on the laptop:$missing (bash scripts/loadtest-vm.sh fetch RUN, or cleanup --force)"
  fi
  echo "This removes from carto-vm: ~/$REMOTE (venv, test files, accounts file, results copy, logs),"
  echo "Python $PY_VERSION of uv, uv and its cache (only if setup installed uv), and the /etc/hosts block."
  read -r -p "Type yes to remove: " answer
  [[ "$answer" == "yes" ]] || die "nothing removed"
  r bash -s -- "$REMOTE" "$PY_VERSION" <<'EOF'
set -euo pipefail
remote="$HOME/$1"; uv="$HOME/.local/bin/uv"
[[ -x "$uv" ]] && "$uv" python uninstall "$2" >/dev/null 2>&1 || true
if [[ -f "$remote/.installed-uv" ]]; then
  rm -f "$HOME/.local/bin/uv" "$HOME/.local/bin/uvx"
  rm -rf "$HOME/.cache/uv" "$HOME/.local/share/uv"
  echo "  uv removed"
fi
rm -rf "$remote"
echo "  $remote removed"
EOF
  rt "sudo sed -i '/^$HOSTS_BEGIN\$/,/^$HOSTS_END\$/d' /etc/hosts"
  r "grep -c 'cloud-cartographer loadtest' /etc/hosts || true; ls -d ~/$REMOTE 2>/dev/null || echo 'nothing left in ~/$REMOTE'" \
    | sed 's/^0$/no \/etc\/hosts block left/'
  say "Cleanup done."
}

case "${1:-}" in
  setup) shift; cmd_setup "$@" ;;
  start) shift; cmd_start "$@" ;;
  status) cmd_status ;;
  attach) rt "tmux attach -t $SESSION" ;;
  fetch) run="${2:-$(newest_run)}"; [[ -n "$run" ]] || die "no run on $VM"; fetch_run "$run" ;;
  disk-later)
    [[ "${2:-}" =~ $RUN_RE ]] || die "usage: $0 disk-later RUN (loadtest-<UTC>-<label>)"
    r "cd ~/$REMOTE && bash scripts/run-loadtest.sh --disk-later docs/measurements/$2"
    fetch_run "$2" ;;
  cleanup) shift; cmd_cleanup "$@" ;;
  *) sed -n '2,19p' "$0"; exit 1 ;;
esac
