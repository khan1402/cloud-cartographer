#!/usr/bin/env bash
# install-monitoring.sh - install or upgrade the monitoring stack in the
# namespace "monitoring": Prometheus and Grafana (kube-prometheus-stack), Loki,
# Grafana Alloy, the Postgres exporter, the dashboards and the Ingress.
# Runs on the WSL laptop:  bash scripts/install-monitoring.sh
# Safe to run again: existing Secrets are kept, Helm upgrades in place.
#
# Asks once for the Grafana admin password (hidden input) and stores it only in
# the Secret "grafana-admin". Creates the database role "postgres_exporter"
# (built-in role pg_monitor only) and its Secret "postgres-exporter" with a
# random password. No secret value is printed, written to a file or passed as
# a command argument: values go to kubectl and psql through stdin.
set -euo pipefail

ROOT="$(cd "$(dirname "$0")/.." && pwd)"
M="$ROOT/manifests/monitoring"
NS=monitoring
APP_NS=sample-app
VM=carto-vm

# Pinned chart versions (checked in the official repositories on 2026-12-25)
KPS_VERSION=96.9.5            # Prometheus Operator v0.96.0, Prometheus v3.17.0, Grafana 13.4.1
LOKI_VERSION=22.6.1           # Loki 3.7.11
ALLOY_VERSION=1.17.0          # Alloy v1.23.0
PGEXP_VERSION=8.4.0           # postgres_exporter v0.21.1
PROMETHEUS_COMMUNITY=https://prometheus-community.github.io/helm-charts
GRAFANA_COMMUNITY=https://grafana-community.github.io/helm-charts   # Loki moved here on 2026-03-16
GRAFANA=https://grafana.github.io/helm-charts                       # Alloy

for tool in kubectl helm ssh base64; do
  command -v "$tool" >/dev/null || { echo "ERROR: '$tool' not found"; exit 1; }
done

disk_space() { ssh -o BatchMode=yes "$VM" df -h / || echo "WARNING: could not read the disk space on $VM"; }

exists() {  # exists KIND NAME NAMESPACE - empty output means "missing"
  [[ -n "$(kubectl get "$1" "$2" -n "$3" --ignore-not-found -o name)" ]]
}

# Random letters and digits (see scripts/create-secrets.sh for why head comes first)
random_alnum() {
  local length="$1" raw=""
  while (( ${#raw} < length )); do
    raw+="$(head -c 512 /dev/urandom | LC_ALL=C tr -dc 'A-Za-z0-9')"
  done
  printf '%s' "${raw:0:length}"
}

# base64 reads the value from stdin, so it never appears in a process list.
# The Secrets use "data" (base64): any character in a password is safe there.
b64() { printf '%s' "$1" | base64 -w0; }

# "kubectl create", not "apply": apply would keep the values in plain text in
# the last-applied-configuration annotation.
create_secret() {  # create_secret NAME NAMESPACE KEY1 VALUE1 KEY2 VALUE2
  printf '%s\n' \
    "apiVersion: v1" \
    "kind: Secret" \
    "metadata:" \
    "  name: $1" \
    "  namespace: $2" \
    "  labels:" \
    "    app.kubernetes.io/part-of: cloud-cartographer" \
    "type: Opaque" \
    "data:" \
    "  $3: $(b64 "$4")" \
    "  $5: $(b64 "$6")" \
    | kubectl create -f -
}

echo "==> Free disk space on $VM BEFORE"
disk_space

echo "==> 1/8 Namespace '$NS'"
kubectl apply -f "$M/namespace.yaml"

echo "==> 2/8 Secret 'grafana-admin'"
if exists secret grafana-admin "$NS"; then
  echo "Secret already exists. Nothing changed."
else
  while true; do
    read -r -s -p "Grafana admin password (at least 12 characters): " pw1; echo
    read -r -s -p "Repeat the password: " pw2; echo
    if [[ "$pw1" != "$pw2" ]]; then
      echo "The passwords do not match. Try again."
    elif (( ${#pw1} < 12 )); then
      echo "Too short. Try again."
    else
      break
    fi
  done
  create_secret grafana-admin "$NS" admin-user admin admin-password "$pw1"
  unset pw1 pw2
fi

echo "==> 3/8 Database role 'postgres_exporter' and Secret 'postgres-exporter'"
kubectl wait --for=condition=Ready pod/postgres-0 -n "$APP_NS" --timeout=120s >/dev/null
if exists secret postgres-exporter "$NS"; then
  # Keep the password of the existing Secret, so the exporter keeps working.
  # It is set on the role again, so role and Secret always match.
  exporter_pw="$(kubectl get secret postgres-exporter -n "$NS" -o jsonpath='{.data.password}' | base64 -d)"
  new_secret=false
else
  exporter_pw="$(random_alnum 32)"
  new_secret=true
fi
# The SQL goes to psql through stdin. log_min_error_statement=panic: if a
# statement fails, PostgreSQL must not write it (with the password) to its log.
# The role gets LOGIN and pg_monitor only: it can read statistics, nothing else.
printf '%s\n' \
  "SET log_min_error_statement = 'panic';" \
  "SET log_statement = 'none';" \
  "DO \$\$ BEGIN" \
  "  IF NOT EXISTS (SELECT FROM pg_roles WHERE rolname = 'postgres_exporter') THEN" \
  "    CREATE ROLE postgres_exporter;" \
  "  END IF;" \
  "END \$\$;" \
  "ALTER ROLE postgres_exporter WITH LOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE NOREPLICATION PASSWORD '${exporter_pw}';" \
  "GRANT pg_monitor TO postgres_exporter;" \
  | kubectl exec -i -n "$APP_NS" postgres-0 -c postgres -- \
      sh -c 'psql -q -v ON_ERROR_STOP=1 -U "$POSTGRES_USER" -d "$POSTGRES_DB"'
if [[ "$new_secret" == true ]]; then
  create_secret postgres-exporter "$NS" username postgres_exporter password "$exporter_pw"
else
  echo "Secret already exists (password kept, role updated)."
fi
unset exporter_pw

echo "==> 4/8 kube-prometheus-stack $KPS_VERSION (Prometheus, Grafana, CRDs)"
helm upgrade --install kps kube-prometheus-stack \
  --repo "$PROMETHEUS_COMMUNITY" --version "$KPS_VERSION" \
  --namespace "$NS" --values "$M/kube-prometheus-stack-values.yaml" \
  --wait --timeout 10m

echo "==> 5/8 Loki $LOKI_VERSION"
helm upgrade --install loki loki \
  --repo "$GRAFANA_COMMUNITY" --version "$LOKI_VERSION" \
  --namespace "$NS" --values "$M/loki-values.yaml" \
  --wait --timeout 10m

echo "==> 6/8 Alloy $ALLOY_VERSION"
helm upgrade --install alloy alloy \
  --repo "$GRAFANA" --version "$ALLOY_VERSION" \
  --namespace "$NS" --values "$M/alloy-values.yaml" \
  --wait --timeout 5m

echo "==> 7/8 Postgres exporter $PGEXP_VERSION"
helm upgrade --install postgres-exporter prometheus-postgres-exporter \
  --repo "$PROMETHEUS_COMMUNITY" --version "$PGEXP_VERSION" \
  --namespace "$NS" --values "$M/postgres-exporter-values.yaml" \
  --wait --timeout 5m

echo "==> 8/8 Dashboards and Ingress"
kubectl apply -f "$M/dashboards/"
kubectl apply -f "$ROOT/manifests/ingress/monitoring.yaml"

echo "==> Pods in '$NS'"
kubectl get pods -n "$NS"

echo "==> Free disk space on $VM AFTER"
disk_space

cat <<EOF

Monitoring is installed.
  Grafana:     http://grafana.192.168.0.122.nip.io/   (user: admin)
  Prometheus:  http://prometheus.192.168.0.122.nip.io/
  Check:       bash scripts/check-metrics.sh
EOF
