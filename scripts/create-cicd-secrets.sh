#!/usr/bin/env bash
# create-cicd-secrets.sh - store the GitLab tokens of the CI/CD setup as
# Kubernetes Secrets. One part at a time, in the order of the live steps:
#   bash scripts/create-cicd-secrets.sh runner     # before install-gitlab-runner.sh
#   bash scripts/create-cicd-secrets.sh argocd     # before the handover to ArgoCD
#   bash scripts/create-cicd-secrets.sh registry   # before the handover to ArgoCD
# Runs on the WSL laptop. Safe to run again: an existing Secret is never
# changed (the script prints how to replace it).
#
# Create each token in GitLab only when this script asks for it, then paste it
# at the prompt: it is never saved anywhere else. Tokens are read with hidden
# input. No token is printed, written to a file or passed as a command
# argument: the values reach kubectl only through stdin.
#
# Secrets:
#   runner    gitlab-runner/gitlab-runner-token          runner authentication token (glrt-)
#   argocd    argocd/repo-gitlab-cloud-cartographer      deploy token, scope read_repository
#   registry  sample-app/gitlab-registry                 deploy token, scope read_registry
set -euo pipefail

ROOT="$(cd "$(dirname "$0")/.." && pwd)"
PROJECT_URL=https://gitlab.com/zeeshankhan-devops/cloud-cartographer
REPO_URL="$PROJECT_URL.git"
REGISTRY=registry.gitlab.com
TOKEN_EXPIRY=2027-02-28

usage() {
  echo "Usage: bash scripts/create-cicd-secrets.sh runner|argocd|registry"
  exit 1
}
[[ $# -eq 1 ]] || usage

for tool in kubectl base64; do
  command -v "$tool" >/dev/null || { echo "ERROR: '$tool' not found"; exit 1; }
done

exists() {  # exists KIND NAME NAMESPACE
  [[ -n "$(kubectl get "$1" "$2" -n "$3" --ignore-not-found -o name)" ]]
}

need_namespace() {  # need_namespace NAME HINT
  if [[ -z "$(kubectl get namespace "$1" --ignore-not-found -o name)" ]]; then
    echo "ERROR: namespace '$1' does not exist. $2"
    exit 1
  fi
}

# base64 reads from stdin (printf is a bash builtin, so no process list shows the value)
b64() { printf '%s' "$1" | base64 -w0; }

# read_hidden VAR PROMPT PATTERN DESCRIPTION - hidden input, checked against a pattern
read_hidden() {
  local __var="$1" prompt="$2" pattern="$3" what="$4" value=""
  while true; do
    read -r -s -p "$prompt" value; echo
    if [[ "$value" =~ $pattern ]]; then break; fi
    echo "That does not look like $what. Try again (Ctrl+C to stop)."
  done
  printf -v "$__var" '%s' "$value"
}

# read_visible VAR PROMPT PATTERN DESCRIPTION - for the deploy token username (not secret)
read_visible() {
  local __var="$1" prompt="$2" pattern="$3" what="$4" value=""
  while true; do
    read -r -p "$prompt" value
    if [[ "$value" =~ $pattern ]]; then break; fi
    echo "That does not look like $what. Try again (Ctrl+C to stop)."
  done
  printf -v "$__var" '%s' "$value"
}

already() {  # already NAME NAMESPACE
  echo "Secret '$1' already exists in '$2'. Nothing changed."
  echo "To replace it (for example after a token rotation):"
  echo "  kubectl delete secret $1 -n $2   and run this script again."
}

# Patterns. GitLab token prefixes: glrt- (runner), gldt- (deploy token).
# The rest of a token is letters, digits, "_", "-" and "." in GitLab's formats.
RUNNER_TOKEN_RE='^glrt-[A-Za-z0-9._-]{10,}$'
DEPLOY_TOKEN_RE='^gldt-[A-Za-z0-9._-]{10,}$'
# Default username format gitlab+deploy-token-N, or a custom name
DEPLOY_USER_RE='^[A-Za-z0-9._+-]{1,255}$'

# --- runner ---------------------------------------------------------------------------
create_runner() {
  local ns=gitlab-runner name=gitlab-runner-token token=""
  kubectl apply -f "$ROOT/manifests/gitlab-runner/namespaces.yaml"
  if exists secret "$name" "$ns"; then already "$name" "$ns"; return; fi
  cat <<EOF

Create the runner in GitLab now:
  $PROJECT_URL/-/settings/ci_cd  > Runners > Create project runner
  - Tags: cloud-cartographer
  - "Run untagged jobs": off
  - Description: cloud-cartographer minikube
  - Select "Create runner", platform Linux, and copy the runner
    authentication token (glrt-...). It is shown only once.
Do not run the "gitlab-runner register" command that GitLab shows: the Helm
chart registers the runner with this token.
EOF
  read_hidden token "Runner authentication token (hidden): " "$RUNNER_TOKEN_RE" "a runner token (glrt-...)"
  # runner-registration-token stays empty: registration tokens are deprecated,
  # but the chart mounts the key.
  printf '%s\n' \
    "apiVersion: v1" "kind: Secret" \
    "metadata:" "  name: $name" "  namespace: $ns" \
    "  labels:" "    app.kubernetes.io/part-of: cloud-cartographer" \
    "type: Opaque" "data:" \
    "  runner-token: $(b64 "$token")" \
    "  runner-registration-token: \"\"" \
    | kubectl create -f -
  token=""
}

# --- argocd ---------------------------------------------------------------------------
create_argocd() {
  local ns=argocd name=repo-gitlab-cloud-cartographer user="" token=""
  need_namespace "$ns" "Run bash scripts/install-argocd.sh first."
  if exists secret "$name" "$ns"; then already "$name" "$ns"; return; fi
  cat <<EOF

Create the deploy token for ArgoCD in GitLab now:
  $PROJECT_URL/-/settings/repository  > Deploy tokens > Add token
  - Name: argocd-repo        (never "gitlab-deploy-token": that name is
                              given to every CI job automatically)
  - Expiration date: $TOKEN_EXPIRY
  - Username: leave empty (GitLab uses gitlab+deploy-token-N)
  - Scopes: read_repository only
  Then copy the username and the token. The token is shown only once.
EOF
  read_visible user "Deploy token username: " "$DEPLOY_USER_RE" "a deploy token username"
  read_hidden token "Deploy token (hidden): " "$DEPLOY_TOKEN_RE" "a deploy token (gldt-...)"
  # The label tells ArgoCD that this Secret is a repository with its login
  printf '%s\n' \
    "apiVersion: v1" "kind: Secret" \
    "metadata:" "  name: $name" "  namespace: $ns" \
    "  labels:" "    app.kubernetes.io/part-of: cloud-cartographer" \
    "    argocd.argoproj.io/secret-type: repository" \
    "type: Opaque" "data:" \
    "  type: $(b64 git)" \
    "  url: $(b64 "$REPO_URL")" \
    "  username: $(b64 "$user")" \
    "  password: $(b64 "$token")" \
    | kubectl create -f -
  token=""
}

# --- registry -------------------------------------------------------------------------
create_registry() {
  local ns=sample-app name=gitlab-registry user="" token="" auth="" json=""
  need_namespace "$ns" "Run bash scripts/create-secrets.sh first."
  if exists secret "$name" "$ns"; then already "$name" "$ns"; return; fi
  cat <<EOF

Create the deploy token for image pulls in GitLab now:
  $PROJECT_URL/-/settings/repository  > Deploy tokens > Add token
  - Name: sample-app-pull    (never "gitlab-deploy-token")
  - Expiration date: $TOKEN_EXPIRY
  - Username: leave empty (GitLab uses gitlab+deploy-token-N)
  - Scopes: read_registry only
  Then copy the username and the token. The token is shown only once.
EOF
  read_visible user "Deploy token username: " "$DEPLOY_USER_RE" "a deploy token username"
  read_hidden token "Deploy token (hidden): " "$DEPLOY_TOKEN_RE" "a deploy token (gldt-...)"
  # Docker config JSON. The patterns above allow no quote or backslash, so
  # the values can be placed in the JSON without escaping.
  auth="$(b64 "$user:$token")"
  json="{\"auths\":{\"$REGISTRY\":{\"username\":\"$user\",\"password\":\"$token\",\"auth\":\"$auth\"}}}"
  printf '%s\n' \
    "apiVersion: v1" "kind: Secret" \
    "metadata:" "  name: $name" "  namespace: $ns" \
    "  labels:" "    app.kubernetes.io/part-of: cloud-cartographer" \
    "type: kubernetes.io/dockerconfigjson" "data:" \
    "  .dockerconfigjson: $(b64 "$json")" \
    | kubectl create -f -
  token=""; auth=""; json=""
}

case "$1" in
  runner)   create_runner ;;
  argocd)   create_argocd ;;
  registry) create_registry ;;
  *)        usage ;;
esac

echo "Done. Check (shows only names and key names, no values):"
case "$1" in
  runner)   echo "  kubectl describe secret gitlab-runner-token -n gitlab-runner" ;;
  argocd)   echo "  kubectl describe secret repo-gitlab-cloud-cartographer -n argocd" ;;
  registry) echo "  kubectl describe secret gitlab-registry -n sample-app" ;;
esac
