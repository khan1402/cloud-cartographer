#!/usr/bin/env bash
# build-images.sh - build the backend and frontend images on carto-vm with the
# school's own Dockerfiles (unchanged) and load them into Minikube.
# Runs on the WSL laptop:  bash scripts/build-images.sh [TAG]
#   TAG is optional, default 1.0.0 (the chart's appVersion).
# Needs: the SSH alias "carto-vm". Docker and minikube exist only on the VM.
# Safe to run again: every run starts from a fresh copy and cleans up at the end.
#
# Images: sample-app/backend:TAG and sample-app/frontend:TAG
# Local fallback only: normally the GitLab pipeline (.gitlab-ci.yml) builds the
# images and pushes them to the GitLab registry, and ArgoCD deploys them. Local
# images need the repository and tag overrides of the chart, for example
#   --set backend.image.repository=sample-app/backend --set backend.image.tag=TAG
#
# Disk is the tight resource on the VM, so the cleanup removes the copied
# source, the built images and their base images, the build cache and the
# sample-app entries of minikube's image cache. It never touches the Minikube
# container, its base image (kicbase) or anything else in ~/.minikube.
set -euo pipefail

ROOT="$(cd "$(dirname "$0")/.." && pwd)"
TAG="${1:-1.0.0}"
VM=carto-vm
# shellcheck disable=SC2016  # single quotes on purpose: $HOME is the VM's home
BUILD_DIR='$HOME/sample-app-build'        # expanded on the VM, not here
# shellcheck disable=SC2016
CACHE_DIR='$HOME/.minikube/cache/images'  # where "minikube image load" keeps a tar copy
COMPONENTS=(backend frontend)

# A Docker tag: letters, digits, "_", "." and "-", at most 128 characters
if [[ ! "$TAG" =~ ^[A-Za-z0-9_][A-Za-z0-9_.-]{0,127}$ ]]; then
  echo "ERROR: '$TAG' is not a valid image tag"
  exit 1
fi

for tool in ssh tar jq; do
  command -v "$tool" >/dev/null || { echo "ERROR: '$tool' not found"; exit 1; }
done

on_vm() { ssh -o BatchMode=yes "$VM" "$@"; }

# Base images from the FROM lines of the Dockerfiles, removed again after the build
BASE_IMAGES=()
for c in "${COMPONENTS[@]}"; do
  while read -r img; do BASE_IMAGES+=("$img"); done \
    < <(awk 'toupper($1) == "FROM" { print $2 }' "$ROOT/app/$c/Dockerfile")
done

echo "==> Checking SSH to $VM"
on_vm true || { echo "ERROR: cannot reach $VM over SSH"; exit 1; }

echo "==> Free disk space on the VM BEFORE"
on_vm df -h /

# Runs on every exit, also after an error or Ctrl+C. Each step may fail
# without stopping the others ("|| true"), so the cleanup always finishes.
cleanup() {
  local rc=$?
  echo "==> Cleanup on the VM"
  on_vm "bash -s" <<EOF || echo "WARNING: cleanup on the VM did not finish"
rm -rf "$BUILD_DIR"
for img in ${COMPONENTS[*]/#/sample-app/}; do docker rmi "\$img:$TAG" >/dev/null 2>&1 || true; done
for img in ${BASE_IMAGES[*]}; do docker rmi "\$img" >/dev/null 2>&1 || true; done
# Only untagged leftovers of the builds; images in use are never removed
docker image prune -f >/dev/null || true
docker builder prune -af >/dev/null || true
# Only the sample-app entries of minikube's image cache
rm -rf "$CACHE_DIR"/*/sample-app "$CACHE_DIR"/*/docker.io/sample-app
EOF
  echo "==> Free disk space on the VM AFTER"
  on_vm df -h / || true
  exit "$rc"
}
trap cleanup EXIT

echo "==> 1/4 Copying app/ to $VM (hidden .env files included)"
on_vm "rm -rf $BUILD_DIR && mkdir -p $BUILD_DIR"
# Local build output is not part of the source, so it is not copied
tar -C "$ROOT/app" \
  --exclude=./frontend/node_modules --exclude=./frontend/build \
  -cf - . | on_vm "tar -xf - -C $BUILD_DIR"

echo "==> 2/4 Building the images on $VM"
for c in "${COMPONENTS[@]}"; do
  echo "--- sample-app/$c:$TAG"
  on_vm "cd $BUILD_DIR/$c && docker build -t sample-app/$c:$TAG ."
done

echo "==> 3/4 Loading the images into Minikube"
# Old cache entries go first, so the cache cannot serve an older copy of
# the same tag. --daemon: take the image from the VM's Docker only.
# --overwrite: replace an image with the same name and tag in the cluster.
on_vm "rm -rf $CACHE_DIR/*/sample-app $CACHE_DIR/*/docker.io/sample-app"
for c in "${COMPONENTS[@]}"; do
  on_vm "minikube image load --daemon=true --overwrite=true sample-app/$c:$TAG"
done

echo "==> 4/4 Checking that the cluster has exactly the images just built"
cluster_images="$(on_vm "minikube image ls --format json")"
for c in "${COMPONENTS[@]}"; do
  # The image just built, by two IDs: the ID Docker shows, and the digest of
  # the image config. Which one the cluster reports depends on how each Docker
  # stores images (classic store: config digest; containerd store: manifest
  # digest), so a match with either one proves it is the new image.
  built_id="$(on_vm "docker image inspect --format '{{.Id}}' sample-app/$c:$TAG")"
  built_id="${built_id#sha256:}"
  config_id="$(on_vm "docker save sample-app/$c:$TAG | tar -xOf - manifest.json" \
    | jq -r '.[0].Config | sub("^blobs/sha256/"; "") | sub("\\.json$"; "")')"
  # The cluster lists the name with a "docker.io/" prefix
  cluster_id="$(jq -r --arg name "sample-app/$c:$TAG" \
    '[.[] | select(any(.repoTags[]?; . == $name or endswith("/" + $name))) | .id][0] // empty' \
    <<<"$cluster_images")"
  cluster_id="${cluster_id#sha256:}"
  if [[ -z "$cluster_id" ]]; then
    echo "ERROR: sample-app/$c:$TAG is NOT in the cluster after the load"
    exit 1
  fi
  if [[ "$cluster_id" != "$built_id" && "$cluster_id" != "$config_id" ]]; then
    echo "ERROR: sample-app/$c:$TAG in the cluster is NOT the image just built"
    echo "       built: ${built_id:0:12} (config ${config_id:0:12})   in cluster: ${cluster_id:0:12}"
    exit 1
  fi
  echo "OK  sample-app/$c:$TAG  (image ${built_id:0:12})"
done

cat <<EOF

Both images are in the cluster with tag $TAG.
Note: with imagePullPolicy IfNotPresent, running pods keep the old image when
the same tag is built again. Then restart them (WSL laptop):
  kubectl rollout restart deployment/backend deployment/frontend -n sample-app
A new tag avoids this: bash scripts/build-images.sh 1.0.1, then set
backend.image.tag and frontend.image.tag to 1.0.1.
EOF
