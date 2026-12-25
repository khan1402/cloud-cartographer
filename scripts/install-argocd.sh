#!/usr/bin/env bash
# install-argocd.sh - install or upgrade ArgoCD with Helm.
# Runs on the WSL laptop:  bash scripts/install-argocd.sh
# Safe to run again.
set -euo pipefail

ROOT="$(cd "$(dirname "$0")/.." && pwd)"
NAMESPACE=argocd
CHART_VERSION=10.20.9          # ArgoCD v3.6.6, the version tested in Project 6
UI_HOST=argocd.192.168.0.122.nip.io

for tool in kubectl helm; do
  command -v "$tool" >/dev/null || { echo "ERROR: '$tool' not found"; exit 1; }
done

echo "==> 1/3 Namespace '$NAMESPACE'"
kubectl apply -f "$ROOT/argocd/install/namespace.yaml"

echo "==> 2/3 Helm chart argo-cd $CHART_VERSION"
helm upgrade --install argocd argo-cd \
  --repo https://argoproj.github.io/argo-helm \
  --version "$CHART_VERSION" \
  --namespace "$NAMESPACE" \
  --values "$ROOT/argocd/install/values.yaml" \
  --wait --timeout 10m

echo "==> 3/3 ArgoCD components"
kubectl get deployments,statefulsets -n "$NAMESPACE"

cat <<EOF

ArgoCD is installed.
  UI:              http://$UI_HOST/   (after manifests/ingress/tools.yaml is applied)
  Admin password:  argocd admin initial-password -n $NAMESPACE
  CLI login:       argocd login $UI_HOST:80 --grpc-web --plaintext --username admin
EOF
