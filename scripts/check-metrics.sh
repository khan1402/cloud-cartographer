#!/usr/bin/env bash
# check-metrics.sh - check that Prometheus and Loki deliver every number the
# Infrastructure Analysis Report needs, per component and metric.
# Runs on the WSL laptop:  bash scripts/check-metrics.sh
#   Other Prometheus address:  PROM_URL=http://host bash scripts/check-metrics.sh
#
# Output per line:
#   PASS     the metric exists (the current value is shown)
#   MISSING  no data: the line below it names another real source
#   FAIL     the query failed or the service did not answer
# Exit code 1 if any line is FAIL. Values are only READ and shown, never filled in.
#
# Prometheus is asked through its Ingress. Loki has no Ingress (its push API
# has no login), so a temporary kubectl port-forward is started and stopped.
set -euo pipefail

PROM_URL="${PROM_URL:-http://prometheus.192.168.0.122.nip.io}"
LOKI_PORT=13100
LOKI_URL="http://127.0.0.1:${LOKI_PORT}"

for tool in curl jq kubectl python3; do
  command -v "$tool" >/dev/null || { echo "ERROR: '$tool' not found"; exit 1; }
done

PASS=0; MISSING=0; FAIL=0
line() { printf '%-8s %-22s %-34s %s\n' "$1" "$2" "$3" "$4"; }
hint() { printf '         -> %s\n' "$1"; }

# prom EXPR -> prints the JSON "result" array, or returns 1 on an error
prom() {
  local out
  out="$(curl -sS --max-time 20 -G --data-urlencode "query=$1" "$PROM_URL/api/v1/query" 2>&1)" || return 1
  jq -e '.status == "success"' <<<"$out" >/dev/null 2>&1 || return 1
  jq -c '.data.result' <<<"$out"
}

# loki EXPR -> same, against Loki's instant query API
loki() {
  local out
  out="$(curl -sS --max-time 30 -G --data-urlencode "query=$1" "$LOKI_URL/loki/api/v1/query" 2>&1)" || return 1
  jq -e '.status == "success"' <<<"$out" >/dev/null 2>&1 || return 1
  jq -c '.data.result' <<<"$out"
}

# finite_sum: reads one value per line on stdin, prints their sum.
# Exits 1 when there is no value or when a value is NaN or +/-Inf. Prometheus returns
# NaN for 0/0 (for example bytes per sample before the first compaction) and Inf for
# x/0. Such a value is not a measurement, so it must count as MISSING, never as PASS.
finite_sum() {
  python3 -I -c '
import math, sys
vals = [line.strip() for line in sys.stdin if line.strip()]
try:
    nums = [float(v) for v in vals]
except ValueError:
    sys.exit(1)
if not nums or not all(math.isfinite(n) for n in nums):
    sys.exit(1)
print(repr(sum(nums)))'
}

# Human-readable number with a unit
fmt() {  # fmt VALUE UNIT
  python3 -I -c '
import sys
v, unit = float(sys.argv[1]), sys.argv[2]
if unit in ("B", "B/s"):
    for u in ("", "Ki", "Mi", "Gi", "Ti"):
        if abs(v) < 1024 or u == "Ti":
            print(f"{v:.1f} {u}{unit}"); break
        v /= 1024
else:
    print(f"{v:.4g} {unit}".strip())' "$1" "$2"
}

# check SOURCE COMPONENT METRIC EXPR UNIT -> PASS / MISSING / FAIL; returns 1 when not PASS
check() {
  local src="$1" comp="$2" metric="$3" expr="$4" unit="$5" result n value
  if ! result="$("$src" "$expr")"; then
    line FAIL "$comp" "$metric" "query error or no answer"
    FAIL=$((FAIL + 1)); return 1
  fi
  n="$(jq 'length' <<<"$result")"
  if [[ "$n" == 0 ]]; then
    line MISSING "$comp" "$metric" "no data"
    MISSING=$((MISSING + 1)); return 1
  fi
  # -r keeps the raw strings ("NaN", "+Inf") so finite_sum can see them
  if ! value="$(jq -r '.[].value[1]' <<<"$result" | finite_sum)"; then
    line MISSING "$comp" "$metric" "value is NaN, Inf or empty (for example a division by zero)"
    MISSING=$((MISSING + 1)); return 1
  fi
  line PASS "$comp" "$metric" "$(fmt "$value" "$unit")"
  PASS=$((PASS + 1))
}

echo "Prometheus: $PROM_URL"
if ! curl -fsS --max-time 10 "$PROM_URL/-/ready" >/dev/null; then
  echo "FAIL     Prometheus does not answer at $PROM_URL"
  exit 1
fi

echo "Loki: port-forward to svc/loki on port $LOKI_PORT"
kubectl port-forward -n monitoring svc/loki "${LOKI_PORT}:3100" >/dev/null 2>&1 &
PF_PID=$!
trap 'kill "$PF_PID" 2>/dev/null || true' EXIT
for _ in $(seq 1 20); do
  curl -fsS --max-time 2 "$LOKI_URL/ready" >/dev/null 2>&1 && break
  sleep 1
done

# --- 1. Per component: CPU, RAM, network, disk I/O --------------------------------------
# Same components and pod patterns as the "Component Usage" dashboard
# (scripts/build-dashboards.py, COMPONENTS). Rates over 5 minutes.
COMPONENTS=(
  "frontend|sample-app|frontend-.*"
  "backend|sample-app|backend-.*"
  "postgres|sample-app|postgres-[0-9]+"
  "ingress-nginx|ingress-nginx|ingress-nginx-controller-.*"
  "prometheus|monitoring|prometheus-kps-prometheus-[0-9]+"
  "grafana|monitoring|grafana-.*"
  "loki|monitoring|loki-[0-9]+"
  "alloy|monitoring|alloy-.*"
  "postgres-exporter|monitoring|postgres-exporter-.*"
  "other monitoring|monitoring|kps-(operator|kube-state-metrics|prometheus-node-exporter)-.*"
)
CTR='container!="",container!="POD"'
DISK_MISSING=false

echo
echo "=== 1. Per component (current value, rate over 5m)"
for entry in "${COMPONENTS[@]}"; do
  IFS='|' read -r comp ns pods <<<"$entry"
  s="namespace=\"$ns\",pod=~\"$pods\""
  # node-exporter uses the node's network: left out of the network numbers
  ns_net="$s"
  [[ "$comp" == "other monitoring" ]] && ns_net="namespace=\"$ns\",pod=~\"kps-(operator|kube-state-metrics)-.*\""
  check prom "$comp" "CPU" "sum(rate(container_cpu_usage_seconds_total{$CTR,$s}[5m]))" "cores" || true
  check prom "$comp" "RAM (working set)" "sum(container_memory_working_set_bytes{$CTR,$s})" "B" || true
  check prom "$comp" "network in" \
    "sum(max by (pod, interface) (rate(container_network_receive_bytes_total{interface!=\"lo\",$ns_net}[5m])))" "B/s" || true
  check prom "$comp" "network out" \
    "sum(max by (pod, interface) (rate(container_network_transmit_bytes_total{interface!=\"lo\",$ns_net}[5m])))" "B/s" || true
  check prom "$comp" "disk read" "sum(rate(container_fs_reads_bytes_total{$CTR,$s}[5m]))" "B/s" || DISK_MISSING=true
  check prom "$comp" "disk write" "sum(rate(container_fs_writes_bytes_total{$CTR,$s}[5m]))" "B/s" || DISK_MISSING=true
done

if [[ "$DISK_MISSING" == true ]]; then
  echo
  echo "=== 1b. Other sources for disk I/O (container_fs_* is missing for some components)"
  check prom "all containers" "cgroup block I/O" "sum(rate(container_blkio_device_usage_total[5m]))" "B/s" \
    && hint "per container: container_blkio_device_usage_total{namespace=...,pod=...} (cgroup io.stat)" || true
  check prom "node (whole VM disk)" "disk read" "sum(rate(node_disk_read_bytes_total[5m]))" "B/s" || true
  check prom "node (whole VM disk)" "disk written" "sum(rate(node_disk_written_bytes_total[5m]))" "B/s" || true
  check prom "postgres" "blocks read x 8 KiB" \
    'sum(rate(pg_stat_database_blks_read{datname="postgres"}[5m])) * 8192' "B/s" \
    && hint "reads that missed PostgreSQL's cache (OS cache or disk)" || true
fi

# --- 2. Storage used ---------------------------------------------------------------------
echo
echo "=== 2. Storage used"
check prom "all volumes" "kubelet volume stats" "sum(kubelet_volume_stats_used_bytes)" "B" \
  || { hint "Minikube's volumes are hostPath folders, which report no volume stats. Real source, run:";
       hint "ssh carto-vm \"minikube ssh -- sudo du -sh /tmp/hostpath-provisioner/*/*\""; }
check prom "prometheus" "TSDB blocks" "sum(prometheus_tsdb_storage_blocks_bytes)" "B" || true
check prom "prometheus" "WAL" "sum(prometheus_tsdb_wal_storage_size_bytes)" "B" || true
check prom "prometheus" "head chunks" "sum(prometheus_tsdb_head_chunks_storage_size_bytes)" "B" || true
check prom "postgres" "database size" 'sum(pg_database_size_bytes{datname="postgres"})' "B" || true

# --- 3. Prometheus: is 8GB enough for 30 days? ---------------------------------------------
echo
echo "=== 3. Prometheus capacity (retentionSize 8GB, retention 30d)"
check prom "prometheus" "head series" "sum(prometheus_tsdb_head_series)" "series" || true
check prom "prometheus" "ingestion rate" "sum(rate(prometheus_tsdb_head_samples_appended_total[5m]))" "samples/s" || true
check prom "prometheus" "bytes per sample" \
  "sum(prometheus_tsdb_compaction_chunk_size_bytes_sum) / sum(prometheus_tsdb_compaction_chunk_samples_sum)" "B/sample" || true
rate_json="$(prom 'sum(rate(prometheus_tsdb_head_samples_appended_total[5m]))' || echo '[]')"
bps_json="$(prom 'sum(prometheus_tsdb_compaction_chunk_size_bytes_sum) / sum(prometheus_tsdb_compaction_chunk_samples_sum)' || echo '[]')"
# Both values must be finite numbers; before the first compaction bytes per sample is 0/0 = NaN
rate_v="$(jq -r '.[].value[1]' <<<"$rate_json" | finite_sum || true)"
bps_v="$(jq -r '.[].value[1]' <<<"$bps_json" | finite_sum || true)"
if [[ -n "$rate_v" && -n "$bps_v" ]]; then
  python3 -I -c '
import sys
rate, bps = float(sys.argv[1]), float(sys.argv[2])
gb = rate * bps * 30 * 86400 / 1e9
print(f"ESTIMATE  30 days = {rate:.0f} samples/s x {bps:.2f} B/sample x 2,592,000 s = {gb:.2f} GB (chunks only, no index)")
print("          ->", "fits in 8GB" if gb <= 8 else "MORE than 8GB: the size limit deletes data before 30 days")
' "$rate_v" "$bps_v"
else
  echo "TODO      30-day size: bytes per sample is known only after the first compaction"
  hint "(about 2-3 hours after Prometheus started). Run this script again later."
fi

# --- 4. Database -------------------------------------------------------------------------
echo
echo "=== 4. Database (postgres_exporter)"
check prom "postgres" "pg_up" "max(pg_up)" "" || true
check prom "postgres" "connections used" "sum(pg_stat_activity_count)" "" || true
check prom "postgres" "max_connections" "max(pg_settings_max_connections)" "" || true
check prom "postgres" "transactions/s" \
  'sum(rate(pg_stat_database_xact_commit{datname="postgres"}[5m])) + sum(rate(pg_stat_database_xact_rollback{datname="postgres"}[5m]))' "tx/s" || true
check prom "postgres" "avg active time per tx" \
  'sum(rate(pg_stat_database_active_time_seconds_total{datname="postgres"}[5m])) / (sum(rate(pg_stat_database_xact_commit{datname="postgres"}[5m])) + sum(rate(pg_stat_database_xact_rollback{datname="postgres"}[5m])))' "s" || true
check prom "postgres" "rows returned/s" 'sum(rate(pg_stat_database_tup_returned{datname="postgres"}[5m]))' "rows/s" || true
check prom "postgres" "rows inserted/s" 'sum(rate(pg_stat_database_tup_inserted{datname="postgres"}[5m]))' "rows/s" || true

# --- 5. Logs in Loki ---------------------------------------------------------------------
echo
echo "=== 5. Logs in Loki"
if ! curl -fsS --max-time 2 "$LOKI_URL/ready" >/dev/null 2>&1; then
  line FAIL "loki" "ready" "no answer through the port-forward"
  FAIL=$((FAIL + 1))
else
  for ns in sample-app ingress-nginx monitoring kube-system; do
    check loki "$ns" "log lines (last 5m)" "sum(count_over_time({namespace=\"$ns\"}[5m]))" "lines" || true
  done
  check loki "all namespaces" "log bytes (last 1h)" 'sum(bytes_over_time({namespace=~".+"}[1h]))' "B" || true
  check prom "loki" "bytes received/s" "sum(rate(loki_distributor_bytes_received_total[5m]))" "B/s" || true
  check prom "alloy" "bytes sent to Loki/s" "sum(rate(loki_write_sent_bytes_total[5m]))" "B/s" || true
  # Only these 4 labels may exist
  labels="$(curl -sS --max-time 10 "$LOKI_URL/loki/api/v1/labels" | jq -r '[.data[]?] | sort | join(",")')"
  if [[ "$labels" == "app,container,namespace,pod" ]]; then
    line PASS "loki" "labels" "$labels"; PASS=$((PASS + 1))
  else
    line FAIL "loki" "labels" "expected app,container,namespace,pod - got: ${labels:-none}"; FAIL=$((FAIL + 1))
  fi
fi

# --- 6. Traffic: external (Ingress) and internal ---------------------------------------------
echo
echo "=== 6. Traffic sources"
# Same pattern as the dashboards: the default ingress-nginx access log format.
# shellcheck disable=SC2016  # the backticks belong to LogQL, not to bash
ACCESS='{namespace="ingress-nginx", container="controller"} | pattern `<_> - <_> [<_>] "<method> <path> <_>" <status> <body_bytes_sent> "<_>" "<_>" <request_length> <request_time> [<upstream>] [<_>] <_> <upstream_response_length> <upstream_response_time> <upstream_status> <_>`'
if curl -fsS --max-time 2 "$LOKI_URL/ready" >/dev/null 2>&1; then
  check loki "external (source 1)" "app requests, last 1h" \
    "sum(count_over_time($ACCESS | upstream=~\"sample-app-.*\" | __error__=\"\" [1h]))" "requests" \
    || hint "no access-log line with an upstream sample-app-* in the last hour: open the app once and run again" || true
  check loki "external (source 1)" "request bytes (\$request_length)" \
    "sum(sum_over_time($ACCESS | upstream=~\"sample-app-.*\" | unwrap request_length | __error__=\"\" [1h]))" "B" || true
  check loki "external (source 1)" "body bytes (\$body_bytes_sent)" \
    "sum(sum_over_time($ACCESS | upstream=~\"sample-app-.*\" | unwrap body_bytes_sent | __error__=\"\" [1h]))" "B" || true
fi
check prom "external (source 2)" "ingress pod network rx" \
  'sum(max by (pod, interface) (rate(container_network_receive_bytes_total{interface!="lo",namespace="ingress-nginx"}[5m])))' "B/s" || true
check prom "internal" "postgres pod network rx" \
  'sum(max by (pod, interface) (rate(container_network_receive_bytes_total{interface!="lo",namespace="sample-app",pod=~"postgres-[0-9]+"}[5m])))' "B/s" || true

echo
echo "RESULT: $PASS PASS, $MISSING MISSING, $FAIL FAIL"
if (( FAIL > 0 )); then
  exit 1
fi
