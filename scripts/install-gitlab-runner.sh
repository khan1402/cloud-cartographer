#!/usr/bin/env bash
# install-gitlab-runner.sh - install or upgrade the GitLab Runner (Kubernetes
# executor) for the GitLab.com project of this repository.
# Runs on the WSL laptop:  bash scripts/install-gitlab-runner.sh
# Needs first:  bash scripts/create-cicd-secrets.sh runner
# Safe to run again: kubectl apply and helm upgrade change only what differs.
#
# Namespaces: gitlab-runner (runner manager), gitlab-runner-jobs (job pods).
set -euo pipefail

ROOT="$(cd "$(dirname "$0")/.." && pwd)"
R="$ROOT/manifests/gitlab-runner"
NS=gitlab-runner
JOB_NS=gitlab-runner-jobs
CHART_VERSION=0.96.0           # GitLab Runner 19.7.0 (checked in https://charts.gitlab.io on 2026-12-26)
VM=carto-vm

for tool in kubectl helm ssh; do
  command -v "$tool" >/dev/null || { echo "ERROR: '$tool' not found"; exit 1; }
done

disk_space() { ssh -o BatchMode=yes "$VM" df -h / || echo "WARNING: could not read the disk space on $VM"; }

echo "==> Free disk space on $VM BEFORE"
disk_space

echo "==> 1/3 Namespaces '$NS' and '$JOB_NS'"
kubectl apply -f "$R/namespaces.yaml"

# Without the token Secret the runner pod would start and fail, so stop here
if [[ -z "$(kubectl get secret gitlab-runner-token -n "$NS" --ignore-not-found -o name)" ]]; then
  echo "ERROR: Secret gitlab-runner-token is missing in '$NS'."
  echo "       Run first:  bash scripts/create-cicd-secrets.sh runner"
  exit 1
fi

echo "==> 2/3 Helm chart gitlab-runner $CHART_VERSION"
helm upgrade --install gitlab-runner gitlab-runner \
  --repo https://charts.gitlab.io \
  --version "$CHART_VERSION" \
  --namespace "$NS" \
  --values "$R/gitlab-runner-values.yaml" \
  --wait --timeout 5m

echo "==> 3/3 Runner pod and its last log lines"
kubectl get pods -n "$NS"
# The log shows whether the token was accepted. It never contains the token.
kubectl logs -n "$NS" deployment/gitlab-runner --tail=15 || true

echo "==> Free disk space on $VM AFTER"
disk_space

cat <<EOF

The runner is installed. In GitLab it must now show as online (green):
  https://gitlab.com/zeeshankhan-devops/cloud-cartographer/-/settings/ci_cd  > Runners
EOF
