#!/usr/bin/env bash
# install-argocd.sh - install or upgrade ArgoCD with Helm and make its web UI
# reachable through the Ingress.
# Runs on the WSL laptop:  bash scripts/install-argocd.sh
# Safe to run again: Helm upgrades in place, kubectl apply changes nothing
# that is already equal.
#
# The Application of the sample app is NOT created here: the handover from
# Helm to ArgoCD is a manual step (docs/build-log.md, CI/CD section).
set -euo pipefail

ROOT="$(cd "$(dirname "$0")/.." && pwd)"
NAMESPACE=argocd
CHART_VERSION=10.20.14         # ArgoCD v3.6.7 (checked in https://argoproj.github.io/argo-helm on 2026-12-26)
UI_HOST=argocd.192.168.0.122.nip.io
VM=carto-vm

for tool in kubectl helm ssh; do
  command -v "$tool" >/dev/null || { echo "ERROR: '$tool' not found"; exit 1; }
done

disk_space() { ssh -o BatchMode=yes "$VM" df -h / || echo "WARNING: could not read the disk space on $VM"; }

echo "==> Free disk space on $VM BEFORE"
disk_space

echo "==> 1/4 Namespace '$NAMESPACE'"
kubectl apply -f "$ROOT/argocd/install/namespace.yaml"

echo "==> 2/4 Helm chart argo-cd $CHART_VERSION"
helm upgrade --install argocd argo-cd \
  --repo https://argoproj.github.io/argo-helm \
  --version "$CHART_VERSION" \
  --namespace "$NAMESPACE" \
  --values "$ROOT/argocd/install/values.yaml" \
  --wait --timeout 10m

echo "==> 3/4 Ingress for the web UI"
kubectl apply -f "$ROOT/manifests/ingress/tools.yaml"

echo "==> 4/4 ArgoCD components"
kubectl get deployments,statefulsets,pods -n "$NAMESPACE"

echo "==> Free disk space on $VM AFTER"
disk_space

cat <<EOF

ArgoCD is installed.
  UI:              http://$UI_HOST/
  Admin password:  argocd admin initial-password -n $NAMESPACE
  CLI login:       argocd login $UI_HOST:80 --grpc-web --plaintext --username admin
EOF
