#!/usr/bin/env bash
# create-secrets.sh - create the namespace "sample-app" and the Secret
# "sample-app-secrets" (keys: username, password, jwt-key).
# Runs on the WSL laptop:  bash scripts/create-secrets.sh
# Safe to run again: an existing Secret is never changed.
#
# Why an existing Secret is kept: PostgreSQL stores the password in its
# volume at the first start. A new random password would no longer match it,
# and the backend could not log in.
# To start over completely, the Secret AND the PostgreSQL volume
# (PVC data-postgres-0) must both be deleted - this deletes all data.
#
# No secret value is printed or written to a file. The values exist only in
# shell variables and are piped to kubectl through stdin.
set -euo pipefail

NAMESPACE=sample-app
SECRET=sample-app-secrets
DB_USER=postgres
REQUIRED_KEYS=(username password jwt-key)

command -v kubectl >/dev/null || { echo "ERROR: 'kubectl' not found"; exit 1; }

# Random letters and digits only: the backend puts the password into a
# connection string, where other characters could break it.
# head reads a fixed amount first. A direct "tr < /dev/urandom | head"
# would end tr with SIGPIPE, and set -o pipefail would stop the script.
random_alnum() {
  local length="$1" raw=""
  while (( ${#raw} < length )); do
    raw+="$(head -c 512 /dev/urandom | LC_ALL=C tr -dc 'A-Za-z0-9')"
  done
  printf '%s' "${raw:0:length}"
}

# --ignore-not-found: "missing" gives empty output, while a cluster that
# cannot be reached still gives an error and stops the script.
echo "==> 1/2 Namespace '$NAMESPACE'"
if [[ -n "$(kubectl get namespace "$NAMESPACE" --ignore-not-found -o name)" ]]; then
  echo "Namespace already exists."
else
  kubectl create namespace "$NAMESPACE"
  kubectl label namespace "$NAMESPACE" app.kubernetes.io/part-of=cloud-cartographer >/dev/null
fi

echo "==> 2/2 Secret '$SECRET'"
if [[ -n "$(kubectl get secret "$SECRET" -n "$NAMESPACE" --ignore-not-found -o name)" ]]; then
  # Read only the key NAMES, never the values.
  # shellcheck disable=SC2016  # $k and $v belong to the go-template, not to bash
  keys="$(kubectl get secret "$SECRET" -n "$NAMESPACE" \
    -o go-template='{{range $k, $v := .data}}{{$k}}{{"\n"}}{{end}}')"
  missing=()
  for key in "${REQUIRED_KEYS[@]}"; do
    grep -qx -- "$key" <<<"$keys" || missing+=("$key")
  done
  if (( ${#missing[@]} > 0 )); then
    echo "ERROR: Secret exists, but these keys are missing: ${missing[*]}"
    echo "Nothing was changed. Fix the Secret manually."
    exit 1
  fi
  echo "Secret already exists with all keys (${REQUIRED_KEYS[*]}). Nothing changed."
  exit 0
fi

db_password="$(random_alnum 32)"
jwt_key="$(random_alnum 64)"

# printf is a shell builtin, so the values never appear in a process list.
# "kubectl create", not "apply": apply would store the whole object, values
# included, in plain text in the last-applied-configuration annotation.
printf '%s\n' \
  "apiVersion: v1" \
  "kind: Secret" \
  "metadata:" \
  "  name: ${SECRET}" \
  "  namespace: ${NAMESPACE}" \
  "  labels:" \
  "    app.kubernetes.io/part-of: cloud-cartographer" \
  "type: Opaque" \
  "stringData:" \
  "  username: \"${DB_USER}\"" \
  "  password: \"${db_password}\"" \
  "  jwt-key: \"${jwt_key}\"" \
  | kubectl create -f -

unset db_password jwt_key
echo "Secret created: username '$DB_USER', random password (32) and JWT key (64)."
