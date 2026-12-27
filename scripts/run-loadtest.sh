#!/usr/bin/env bash
# run-loadtest.sh - run one load test of the Sample application with Locust, with all
# checks before the start, the database and node samplers, and disk snapshots.
# Runs on carto-vm, outside the Minikube container, inside tmux. It is copied there by
# "bash scripts/loadtest-vm.sh setup" and started from the laptop with
# "bash scripts/loadtest-vm.sh start" (see loadtest/README.md). On carto-vm:
#   bash scripts/run-loadtest.sh                 short profile (default), about 42 min in all
#   bash scripts/run-loadtest.sh --label second  short profile, other label
#   bash scripts/run-loadtest.sh --full          full profile, about 1 h 50 min in all
#   bash scripts/run-loadtest.sh --trial         trial profile, about 6 min, label "trial"
#   bash scripts/run-loadtest.sh --disk-later RUN_DIR
#                                                 only the later disk snapshot (stored Loki
#                                                 size, at least 2 hours after the run)
# Results: docs/measurements/loadtest-<UTC>-<label>/ in the copy on carto-vm. The laptop
# copies them with "bash scripts/loadtest-vm.sh fetch" and runs the collector there.
#
# Why on carto-vm: over the laptop's Wi-Fi the network was the limit (docs/build-log.md).
# Locust runs as user devops on the VM itself, not in Kubernetes, so the per-pod values
# and the node container's cgroup values do not include it; the VM values of
# node-exporter do. Inside tmux the run goes on when the laptop sleeps or loses Wi-Fi.
#
# Before the start it restarts the backend pod: every register request of the school's
# backend leaks a database connection, and a restart gives them back (nothing in Git
# changes, so ArgoCD does not undo it). It stops when a CI job or an ArgoCD sync is
# running, when the VM disk is above 70 %, when a value of the node cgroup files cannot be
# read, when the open-files limit is too low for Locust, or when the VM nginx (the TCP
# forwarder from port 80 to the Minikube node) cannot hold the connections of the
# largest step.
#
# The samplers start BEFORE Locust, so their own small load (one kubectl exec and one
# docker exec every 15 s) is part of the idle baseline.
# Safe to run again: every run writes a new directory.
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
VM_IP="192.168.0.122"
APP_HOST="app.$VM_IP.nip.io"
PROM_HOST="prometheus.$VM_IP.nip.io"
APP_URL="${APP_URL:-http://$APP_HOST}"
PROM_URL="${PROM_URL:-http://$PROM_HOST}"
VENV="$ROOT/loadtest/.venv"
ACCOUNTS="$ROOT/loadtest/test-accounts.secret"
LOCUST_VERSION="2.48.0"
SAMPLE_S=15
DISK_MAX_PCT=70
# Locust's own minimum for the open-files limit (locust/main.py, minimum_open_file_limit).
LOCUST_NOFILE_MIN=10000
# Connections of the forwarder: 2 per client connection (client side and upstream side).
# 25 % more for connections that are opened again after a close.
FWD_MARGIN_PCT=125
# Paths of the VM's nginx and kernel (variables, so the offline test can use fake files).
NGINX_CONF="${NGINX_CONF:-/etc/nginx/nginx.conf}"
PROC="${PROC:-/proc}"
# NGINX_PID_FILE (optional): pid file of the VM nginx; default: the "pid" line of NGINX_CONF,
# else /run/nginx.pid.

die() { echo "ERROR: $*" >&2; exit 1; }
say() { echo "[$(date -u '+%H:%M:%S')] $*"; }

# disk_snapshot FILE: VM disk use and the size of every volume (hostPath provisioner).
# du returns an error when Prometheus or Loki deletes a file while du reads the folder.
# The other sizes are still printed, so the snapshot is kept: a failed df or du gives a
# warning on the screen and a "# WARNING" line in the file, and the script goes on.
# (With set -e and pipefail, an unchecked error here would stop the script before the
# test, or after it without the next steps.)
disk_snapshot() {
  local file="$1" df_out du_out df_rc=0 du_rc=0 line
  df_out="$(df -B1 --output=used,avail,pcent / 2>&1 | tail -1)" || df_rc=$?
  du_out="$(minikube ssh -- 'sudo du -sb /tmp/hostpath-provisioner/*/*' 2>&1 | tr -d '\r')" || du_rc=$?
  {
    echo "utc $(date -u '+%Y-%m-%d %H:%M:%S')"
    echo "# df -B1 / on carto-vm: used available use%"
    if [[ "$df_rc" -eq 0 ]]; then
      echo "$df_out"
    else
      echo "# WARNING: df failed with exit code $df_rc: VM disk use is missing in this snapshot"
    fi
    echo "# du -sb per volume on the Minikube node"
    # Size lines stay as they are; error lines of du become comments, so the collection
    # script reads only real sizes.
    while IFS= read -r line; do
      [[ -z "$line" ]] && continue
      if [[ "$line" =~ ^[0-9]+[[:space:]]+/ ]]; then
        echo "$line"
      else
        echo "# du message: $line"
      fi
    done <<<"$du_out"
    if [[ "$du_rc" -ne 0 ]]; then
      echo "# WARNING: du failed with exit code $du_rc (a file changed or vanished while du read it): the sizes above can be a little too small, a volume without a line is missing"
    fi
  } > "$file"
  [[ "$df_rc" -eq 0 ]] || say "WARNING: df failed (exit code $df_rc) for $(basename "$file"); the run goes on"
  [[ "$du_rc" -eq 0 ]] || say "WARNING: du failed (exit code $du_rc) for $(basename "$file"), see the '# WARNING' line in it; the run goes on"
  return 0
}

# --- mode: only the later disk snapshot -------------------------------------------------
if [[ "${1:-}" == "--disk-later" ]]; then
  RUN_DIR="${2:-}"
  [[ -n "$RUN_DIR" && -f "$RUN_DIR/phases.csv" ]] || die "usage: $0 --disk-later RUN_DIR (a directory with phases.csv)"
  disk_snapshot "$RUN_DIR/disk-later.txt"
  say "Written: $RUN_DIR/disk-later.txt"
  exit 0
fi

PROFILE="short"
LABEL="run"
while [[ $# -gt 0 ]]; do
  case "$1" in
    --trial) PROFILE="trial"; shift ;;
    --full) PROFILE="full"; shift ;;
    --label) LABEL="${2:-}"; shift 2 ;;
    *) die "unknown option $1 (see the header of this script)" ;;
  esac
done
# Trial results are never used in the report: their label is always "trial".
[[ "$PROFILE" == "trial" ]] && LABEL="trial"
[[ "$LABEL" =~ ^[a-z0-9-]{1,30}$ ]] || die "label: lowercase letters, digits and '-' only"
[[ "$PROFILE" != "trial" && "$LABEL" == *trial* ]] && die "the label 'trial' is reserved for --trial"
# The time scale exists only for offline tests of the Locust file.
[[ -z "${LOADTEST_TIME_SCALE:-}" || "${LOADTEST_TIME_SCALE}" == "1" ]] || die "LOADTEST_TIME_SCALE must not be set for a real run"

# Tools this script needs on carto-vm. scripts/loadtest-vm.sh setup reads this list (the
# line below) and checks it before it copies anything, so keep it on one line.
TOOLS=(kubectl docker minikube curl jq python3 awk sed grep getent timeout nproc df tr cut wc column)
for tool in "${TOOLS[@]}"; do
  command -v "$tool" >/dev/null || die "'$tool' not found (bash scripts/loadtest-vm.sh setup shows the install command)"
done
docker inspect minikube >/dev/null 2>&1 \
  || die "no local Minikube container: this script runs on carto-vm (from the laptop: bash scripts/loadtest-vm.sh start)"
[[ -n "${TMUX:-}" ]] || die "not inside tmux: start the run from the laptop with 'bash scripts/loadtest-vm.sh start', so it goes on when the laptop sleeps"
[[ -x "$VENV/bin/locust" ]] || die "no Locust in $VENV (run 'bash scripts/loadtest-vm.sh setup' on the laptop)"
got="$("$VENV/bin/python" -c 'import locust; print(locust.__version__)' 2>/dev/null)"
[[ "$got" == "$LOCUST_VERSION" ]] || die "Locust $got in $VENV, expected $LOCUST_VERSION"
[[ -f "$ACCOUNTS" ]] || die "no $ACCOUNTS (run 'bash scripts/loadtest-vm.sh setup' on the laptop)"
n_accounts=$(( $(wc -l < "$ACCOUNTS") - 1 ))
(( n_accounts >= 1 )) || die "no accounts in $ACCOUNTS"
# The names are in /etc/hosts (setup), so the test needs no internet DNS. They point to the
# VM's own address: the same path as from outside, through the VM nginx to the Ingress.
for h in "$APP_HOST" "$PROM_HOST"; do
  [[ "$(getent hosts "$h" | awk '{ print $1; exit }')" == "$VM_IP" ]] \
    || die "$h does not resolve to $VM_IP from /etc/hosts (run 'bash scripts/loadtest-vm.sh setup' on the laptop)"
done

# --- checks before the start ----------------------------------------------------------
say "Checks before the start"
[[ "$(curl -fsS --max-time 5 "$APP_URL/api/ping" 2>/dev/null || true)" == "pong" ]] || die "$APP_URL/api/ping does not answer pong"
curl -fsS --max-time 5 -G --data-urlencode 'query=vector(1)' "$PROM_URL/api/v1/query" >/dev/null || die "Prometheus does not answer at $PROM_URL"
argo="$(kubectl get application sample-app -n argocd -o jsonpath='{.status.sync.status} {.status.health.status} {.status.operationState.phase}')"
read -r sync health opphase <<<"$argo"
[[ "$sync" == "Synced" && "$health" == "Healthy" ]] || die "ArgoCD application is '$sync $health' (expected Synced Healthy)"
[[ "${opphase:-}" != "Running" ]] || die "an ArgoCD sync is running"
jobs_running="$(kubectl get pods -n gitlab-runner-jobs --no-headers 2>/dev/null | wc -l)"
(( jobs_running == 0 )) || die "$jobs_running CI job pod(s) running in gitlab-runner-jobs"
disk_pct="$(df --output=pcent / | tail -1 | tr -dc '0-9')"
(( disk_pct < DISK_MAX_PCT )) || die "VM disk is ${disk_pct} % used (limit ${DISK_MAX_PCT} %)"

# CPU basis: the node container has no CPU quota (Docker NanoCpus 0, cpu.max "max",
# nr_periods stays 0), so it can use all 16 vCPUs of the VM. "minikube start --cpus=14"
# is not applied as a limit. The values found are checked below and saved.
NODE_CPU_BASIS=16
docker_cpus="$(docker inspect minikube --format '{{.HostConfig.NanoCpus}}' | tr -dc '0-9')"
docker_cpus="$(python3 -c 'import sys; print(int(sys.argv[1]) / 1e9 if sys.argv[1] else "")' "${docker_cpus:-}")"
vm_cpus="$(nproc | tr -dc '0-9')"
# CPU, throttling and memory of the node container: its own cgroup files, read inside the
# container. Prometheus has no series for the node container: kube-prometheus-stack drops
# cAdvisor series without a pod ("Drop cgroup metrics with no pod"), so id="/" is missing.
# The $(...) parts must run inside the container, so the text stays in single quotes.
# shellcheck disable=SC2016
CGROUP_READ='cat /sys/fs/cgroup/cpu.stat; echo "cpu_max $(cut -d" " -f1 /sys/fs/cgroup/cpu.max 2>/dev/null)"; echo "memory_current $(cat /sys/fs/cgroup/memory.current 2>/dev/null)"; grep -E "^(anon|file|inactive_file) " /sys/fs/cgroup/memory.stat 2>/dev/null'
CGROUP_FIELDS="usage_usec nr_periods nr_throttled throttled_usec cpu_max memory_current anon file inactive_file"
cgroup_read() { docker exec minikube sh -c "$CGROUP_READ"; }
# One read before the start, with the same command and parser as the sampler. Every value
# must be there; otherwise the run would only show it afterwards in the summary.
cg_once="$(cgroup_read 2>/dev/null | awk '{ v[$1] = $2 } END { for (k in v) print k, v[k] }' || true)"
cg_missing=""
for f in $CGROUP_FIELDS; do
  grep -qE "^$f [^ ]+$" <<<"$cg_once" || cg_missing+=" $f"
done
[[ -z "$cg_missing" ]] || die "node cgroup files: missing value(s):$cg_missing (command: docker exec minikube sh -c '$CGROUP_READ')"
cg_val() { awk -v k="$1" '$1 == k { print $2 }' <<<"$cg_once"; }
cg_json="$(python3 -c 'import json, sys; v = dict(l.split(" ", 1) for l in sys.argv[2].splitlines() if " " in l); print(json.dumps({k: v[k] for k in sys.argv[1].split()}))' \
  "$CGROUP_FIELDS" "$cg_once")"
cg_ram_mib="$(( ($(cg_val memory_current) - $(cg_val inactive_file)) / 1048576 ))"

# Open files of Locust: every simulated user holds one connection. The soft limit is
# raised here, for Locust and its worker processes; the hard limit must allow it.
nofile_hard="$(ulimit -Hn)"
if [[ "$nofile_hard" != "unlimited" ]] && (( nofile_hard < LOCUST_NOFILE_MIN )); then
  die "open-files hard limit $nofile_hard is below $LOCUST_NOFILE_MIN (Locust's minimum); raise it in /etc/security/limits.conf for user $(id -un) and log in again"
fi
nofile_soft="$(ulimit -Sn)"
if [[ "$nofile_soft" != "unlimited" ]] && (( nofile_soft < LOCUST_NOFILE_MIN )); then
  ulimit -Sn "$LOCUST_NOFILE_MIN"
fi
nofile_soft="$(ulimit -Sn)"

# The VM nginx (stream module) forwards port 80 to the Minikube node. Each client
# connection uses 2 of its connections (client side and upstream side). nginx does not
# guarantee an even spread over its workers, so in the worst case one worker holds all
# connections: every worker must be able to hold them. Read without sudo: the config file
# and /proc/<pid>/limits are readable by every user.
max_users="$(LOADTEST_RUN_DIR="" PYTHONWARNINGS=ignore "$VENV/bin/python" -c '
import sys
sys.path.insert(0, sys.argv[1])
import locustfile as m
print(max(u for _, _, u, _ in m.PROFILES[sys.argv[2]]["phases"]))' "$ROOT/loadtest" "$PROFILE" 2>/dev/null)"
[[ "$max_users" =~ ^[0-9]+$ ]] || die "could not read the largest user count of profile $PROFILE from loadtest/locustfile.py"
fwd_need=$(( (2 * (max_users + 1) * FWD_MARGIN_PCT + 99) / 100 ))   # + 1 = the canary user
# Only the workers of the VM's own nginx count. The nginx workers of the ingress controller
# and of the frontend run in the Minikube container, but their processes are visible on the
# VM too, with other limits. So the workers are the children of the master PID in the pid
# file of the VM nginx. Workers "shutting down" (old workers after a reload) are left out:
# they take no new connections.
ngx_pid_file="$(awk '$1 == "pid" { gsub(";", "", $2); v = $2 } END { print v }' "$NGINX_CONF")"
ngx_pid_file="${NGINX_PID_FILE:-${ngx_pid_file:-/run/nginx.pid}}"
ngx_master="$(tr -dc '0-9' 2>/dev/null < "$ngx_pid_file" || true)"
[[ -n "$ngx_master" && -d "$PROC/$ngx_master" ]] \
  || die "VM nginx not running (no master PID in $ngx_pid_file): the TCP forwarder to the Minikube node is down"
ngx_workers=()
for st in "$PROC"/[0-9]*/status; do
  pid="${st%/status}"; pid="${pid##*/}"
  # A process can end while the loop runs: a missing file gives an empty value.
  ppid="$(sed -n 's/^PPid:[[:space:]]*//p' "$st" 2>/dev/null || true)"
  [[ "$ppid" == "$ngx_master" ]] || continue
  title="$(tr '\0' ' ' 2>/dev/null < "$PROC/$pid/cmdline" || true)"
  if [[ "$title" == "nginx: worker process"* && "$title" != *"shutting down"* ]]; then
    ngx_workers+=("$pid")
  fi
done
(( ${#ngx_workers[@]} > 0 )) || die "the VM nginx (master PID $ngx_master) has no worker process"
ngx_wc="$(awk '$1 == "worker_connections" { gsub(";", "", $2); v = $2 } END { print v }' "$NGINX_CONF")"
ngx_wc="${ngx_wc:-512}"          # nginx's default when the directive is missing
ngx_nofile=""
for p in "${ngx_workers[@]}"; do
  n="$(awk '/^Max open files/ { print $4 }' "$PROC/$p/limits" 2>/dev/null || true)"
  [[ "$n" == "unlimited" ]] && n=1048576
  [[ "$n" =~ ^[0-9]+$ ]] || die "cannot read the open-files limit of nginx worker $p ($PROC/$p/limits)"
  [[ -z "$ngx_nofile" || "$n" -lt "$ngx_nofile" ]] && ngx_nofile="$n"
done
# A worker also holds its listen sockets and log files: 16 descriptors are kept free.
ngx_usable=$(( ngx_wc < ngx_nofile - 16 ? ngx_wc : ngx_nofile - 16 ))
read -r port_lo port_hi < "$PROC/sys/net/ipv4/ip_local_port_range"
ports=$(( port_hi - port_lo + 1 ))
ct_free="not used"
if [[ -r "$PROC/sys/net/netfilter/nf_conntrack_max" && -r "$PROC/sys/net/netfilter/nf_conntrack_count" ]]; then
  ct_free=$(( $(cat "$PROC/sys/net/netfilter/nf_conntrack_max") - $(cat "$PROC/sys/net/netfilter/nf_conntrack_count") ))
fi
fwd_problems=""
(( ngx_usable >= fwd_need )) || fwd_problems+=" nginx per worker: worker_connections $ngx_wc, open files $ngx_nofile -> $ngx_usable usable, need $fwd_need (fix: in $NGINX_CONF set 'worker_connections 4096;' in the events block and 'worker_rlimit_nofile 8192;' at the top, then 'sudo nginx -t && sudo systemctl reload nginx');"
(( ports >= fwd_need )) || fwd_problems+=" local port range $port_lo-$port_hi has $ports ports, need $fwd_need;"
[[ "$ct_free" == "not used" ]] || (( ct_free >= fwd_need )) || fwd_problems+=" conntrack has $ct_free free entries, need $fwd_need;"
[[ -z "$fwd_problems" ]] || die "too low for $max_users users:$fwd_problems"
fwd_json="$(jq -n --argjson workers "${#ngx_workers[@]}" --argjson wc "$ngx_wc" --argjson nofile "$ngx_nofile" \
  --argjson usable "$ngx_usable" --argjson need "$fwd_need" --argjson users "$max_users" --arg ports "$port_lo-$port_hi" \
  --arg ct "$ct_free" '{nginx_workers: $workers, worker_connections: $wc, worker_open_files_min: $nofile,
  usable_per_worker: $usable, needed: $need, max_users: $users, local_port_range: $ports, conntrack_free: $ct}')"

say "  app, Prometheus, ArgoCD ($sync $health), no CI job, VM disk ${disk_pct} %"
say "  node cgroup files: all values found; cpu.max $(cg_val cpu_max), nr_periods $(cg_val nr_periods), RAM (memory.current - inactive_file) ${cg_ram_mib} MiB"
say "  CPU basis ${NODE_CPU_BASIS} cores; VM CPUs ${vm_cpus:-unknown}; Docker CPU limit of the node container: ${docker_cpus:-unknown} (0 = none)"
if [[ "${vm_cpus:-}" != "$NODE_CPU_BASIS" || "$(cg_val cpu_max)" != "max" || "${docker_cpus:-}" != "0.0" ]]; then
  say "  WARNING: expected 16 VM CPUs, cpu.max 'max' and no Docker CPU limit; the CPU basis of ${NODE_CPU_BASIS} cores may be wrong for this run"
fi
say "  open files for Locust: soft $nofile_soft, hard $nofile_hard (minimum $LOCUST_NOFILE_MIN)"
say "  forwarder (VM nginx, master PID $ngx_master): ${#ngx_workers[@]} workers, $ngx_usable connections usable per worker, need $fwd_need for $max_users users; ports $ports; conntrack free $ct_free"

say "Restarting the backend for a clean start (0 leaked connections)"
kubectl delete pod -n sample-app -l app.kubernetes.io/name=backend --wait=true >/dev/null
kubectl rollout status deployment/backend -n sample-app --timeout=180s >/dev/null
for _ in $(seq 1 60); do
  [[ "$(curl -fsS --max-time 3 "$APP_URL/api/ping" 2>/dev/null || true)" == "pong" ]] && break
  sleep 2
done
sleep 5

echo
echo "Before the start:"
echo "  - close every Grafana, Prometheus and ArgoCD page in the browser"
echo "  - no git push during the test (it would start a pipeline)"
echo "  - the run goes on when the laptop sleeps or loses Wi-Fi; leave tmux with Ctrl+B, then D"
read -r -p "Press Enter to start the $PROFILE profile (label '$LABEL'), or Ctrl+C to stop ... " _

STAMP="$(date -u '+%Y%m%dT%H%M%SZ')"
RUN_DIR="docs/measurements/loadtest-${STAMP}-${LABEL}"
mkdir -p "$ROOT/$RUN_DIR"
cd "$ROOT"

# --- samplers (start before Locust, so they are in the idle baseline) --------------------
# db-sampler.csv: client connections from "ps" (works also when all 100 are used) and,
# when a connection is still possible, WAL bytes, database size and sessions from SQL.
# When kubectl fails, the counts stay EMPTY: awk alone would print 0 connections.
DB_SQL="SELECT (SELECT wal_bytes FROM pg_stat_wal), pg_database_size('postgres'), sessions, numbackends, xact_commit FROM pg_stat_database WHERE datname = 'postgres';"
db_counts() {
  local ps_out
  if ps_out="$(timeout 10 kubectl exec -n sample-app postgres-0 -c postgres -- ps -o args 2>/dev/null)" && [[ -n "$ps_out" ]]; then
    awk '
      $1 == "postgres:" && NF >= 5 && ($4 ~ /\([0-9]+\)$/ || $4 == "[local]") {
        t++; if ($2 == "postgres") a++; else if ($2 == "postgres_exporter") e++; else o++
        rest = $5; for (i = 6; i <= NF; i++) rest = rest " " $i
        if (rest ~ /^idle in transaction/) x++; else if (rest ~ /^idle/) d++; else c++ }
      END { printf "%d,%d,%d,%d,%d,%d,%d", t, a, e, o, d, c, x }' <<<"$ps_out"
  else
    echo ",,,,,,"
  fi
}
db_sampler() {
  echo "utc,clients_total,clients_app,clients_exporter,clients_other,idle,active,idle_in_tx,wal_bytes,db_size_bytes,sessions,numbackends,xact_commit,psql_ok" > "$RUN_DIR/db-sampler.csv"
  while [[ ! -e "$RUN_DIR/.stop" ]]; do
    local t0 ts counts sql ok
    t0=$SECONDS
    ts="$(date -u '+%Y-%m-%d %H:%M:%S')"
    counts="$(db_counts)"
    if sql="$(timeout 10 kubectl exec -i -n sample-app postgres-0 -c postgres -- sh -c \
          'PGCONNECT_TIMEOUT=3 psql -q -tA -F, -U "$POSTGRES_USER" -d "$POSTGRES_DB"' <<<"$DB_SQL" 2>/dev/null)" \
        && [[ -n "$sql" ]]; then ok=1; else sql=",,,,"; ok=0; fi
    echo "$ts,$counts,$sql,$ok" >> "$RUN_DIR/db-sampler.csv"
    sleep $(( SAMPLE_S - (SECONDS - t0) > 0 ? SAMPLE_S - (SECONDS - t0) : 0 ))
  done
}
# node-cpu-sampler.csv: CPU time, throttling and memory of the Minikube node container.
# RAM of the node = memory_current - inactive_file (the same rule as the working set).
node_cpu_sampler() {
  echo "utc,usage_usec,nr_periods,nr_throttled,throttled_usec,cpu_max,memory_current,anon,file,inactive_file" > "$RUN_DIR/node-cpu-sampler.csv"
  while [[ ! -e "$RUN_DIR/.stop" ]]; do
    local t0 ts line
    t0=$SECONDS
    ts="$(date -u '+%Y-%m-%d %H:%M:%S')"
    line="$(cgroup_read 2>/dev/null | awk '{ v[$1] = $2 } END { printf "%s,%s,%s,%s,%s,%s,%s,%s,%s", v["usage_usec"], v["nr_periods"], v["nr_throttled"], v["throttled_usec"], v["cpu_max"], v["memory_current"], v["anon"], v["file"], v["inactive_file"] }' || true)"
    echo "$ts,${line:-,,,,,,,,}" >> "$RUN_DIR/node-cpu-sampler.csv"
    sleep $(( SAMPLE_S - (SECONDS - t0) > 0 ? SAMPLE_S - (SECONDS - t0) : 0 ))
  done
}

PIDS=()
cleanup() {
  touch "$RUN_DIR/.stop"
  for p in "${PIDS[@]}"; do wait "$p" 2>/dev/null || true; done
  rm -f "$RUN_DIR/.stop"
}
trap cleanup EXIT

say "Disk snapshot before the run"
disk_snapshot "$RUN_DIR/disk-start.txt"
# Empty (not 0) when kubectl fails, like the sampler.
start_clients=""
if ps_start="$(timeout 10 kubectl exec -n sample-app postgres-0 -c postgres -- ps -o args 2>/dev/null)" && [[ -n "$ps_start" ]]; then
  start_clients="$(grep -c '^postgres: postgres postgres ' <<<"$ps_start" || true)"
fi
# Version of the copied files: VERSION.json from "loadtest-vm.sh setup" (no Git on carto-vm).
version_json="$(cat "$ROOT/VERSION.json" 2>/dev/null || echo '{}')"
# jq 1.6 (carto-vm) has "label" as a keyword: the variable is $lbl and the key is quoted.
jq -n --arg lbl "$LABEL" --arg profile "$PROFILE" --arg start "$(date -u '+%Y-%m-%d %H:%M:%S')" \
  --arg app "$APP_URL" --arg prom "$PROM_URL" --arg locust "$LOCUST_VERSION" --argjson accounts "$n_accounts" \
  --argjson basis "$NODE_CPU_BASIS" --arg docker_cpus "$docker_cpus" --arg vm_cpus "$vm_cpus" \
  --arg cgcmd "docker exec minikube sh -c '$CGROUP_READ'" --argjson cg "$cg_json" \
  --argjson disk "$disk_pct" --arg clients "$start_clients" --arg host "$(hostname)" \
  --argjson fwd "$fwd_json" --arg soft "$nofile_soft" --arg hard "$nofile_hard" --argjson version "$version_json" '{
  "label": $lbl, profile: $profile, trial: ($profile == "trial"), start_utc: $start, app_url: $app, prom_url: $prom,
  locust_version: $locust, accounts: $accounts,
  load_generator: {host: $host, where: "carto-vm, outside the Minikube container (user devops, tmux)",
    path: "Locust -> VM nginx (TCP forwarder, 192.168.0.122:80) -> Ingress, all on carto-vm; no Wi-Fi",
    names: "app and Prometheus names from /etc/hosts on carto-vm", in_vm_values: true,
    in_pod_and_node_cgroup_values: false},
  open_files: {soft: $soft, hard: $hard, locust_minimum: 10000}, forwarder: $fwd,
  node_cpu_basis_cores: $basis, node_docker_cpu_limit_cores: $docker_cpus, vm_cpus: $vm_cpus,
  node_cpu_basis_reason: "no CPU quota on the node container (Docker NanoCpus 0, cpu.max max, nr_periods 0): it can use all VM CPUs",
  node_cgroup_source: $cgcmd, node_cgroup_preflight: $cg,
  clock: "Locust and the cluster use the clock of carto-vm", clock_offset_s: 0,
  vm_disk_pct_at_start: $disk, backend_connections_at_start: $clients,
  git_commit: ($version.git_commit // "unknown"), git_dirty: ($version.git_dirty // "unknown"),
  files_version: $version}' > "$RUN_DIR/run-info.json"
db_sampler & PIDS+=($!)
node_cpu_sampler & PIDS+=($!)
say "Samplers started. Backend connections at the start: ${start_clients:-unknown (kubectl failed)}"

say "Locust starts: profile $PROFILE, results in $RUN_DIR"
say "One status line per minute follows (phase, users, req/s, failures, p95, db connections, busiest Locust process CPU)."
LOCUST_EXIT=0
PYTHONWARNINGS="ignore::DeprecationWarning" \
LOADTEST_RUN_DIR="$RUN_DIR" LOADTEST_PROFILE="$PROFILE" LOADTEST_ACCOUNTS="$ACCOUNTS" \
LOADTEST_DB_SAMPLER="$RUN_DIR/db-sampler.csv" \
  "$VENV/bin/locust" -f loadtest/locustfile.py --headless --processes 4 --host "$APP_URL" \
    --only-summary --csv "$RUN_DIR/locust" --html "$RUN_DIR/locust-report.html" \
    --logfile "$RUN_DIR/locust-log.txt" || LOCUST_EXIT=$?
say "Locust ended with exit code $LOCUST_EXIT (1 = some requests failed; the phases are in phases.csv)"

cleanup
trap - EXIT
say "Disk snapshot after the run"
disk_snapshot "$RUN_DIR/disk-end.txt"

later="$(date -u -d '+2 hours 15 minutes' '+%Y-%m-%d %H:%M UTC')"
RUN_NAME="$(basename "$RUN_DIR")"
echo
echo "Phases:"
# Locust writes phases.csv at its start; without it (Locust failed at once) the next
# steps below are still printed.
if [[ -f "$RUN_DIR/phases.csv" ]]; then
  column -s, -t < "$RUN_DIR/phases.csv" || cat "$RUN_DIR/phases.csv"
else
  echo "  no phases.csv: Locust stopped before the first phase (see $RUN_DIR/locust-log.txt)"
fi
echo
echo "Next steps (WSL laptop, from the repo root):"
echo "  1. Copy the results to the laptop and collect them:"
echo "     bash scripts/loadtest-vm.sh fetch $RUN_NAME"
echo "     python3 scripts/collect-loadtest-results.py run docs/measurements/$RUN_NAME"
echo "  2. After $later (Loki has then written its chunks), the stored log size:"
echo "     bash scripts/loadtest-vm.sh disk-later $RUN_NAME"
echo "     python3 scripts/collect-loadtest-results.py run docs/measurements/$RUN_NAME"
