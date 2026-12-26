#!/usr/bin/env bash
# ci-update-image-tags.sh - write the new image tags into
# charts/sample-app/image-tags.yaml and push that commit to main.
# Runs ONLY inside the GitLab CI job "update-image-tags" (.gitlab-ci.yml),
# after both images are pushed. ArgoCD sees the commit and deploys it.
# Safe to run again (job retry): when main already has these tags, the script
# ends successfully without a commit.
#
# Login: the CI/CD job token, valid only while the job runs. It needs the
# project setting "Allow Git push requests to the repository". A push with the
# job token starts no new pipeline (GitLab docs, CI/CD job token), so there is
# no loop. The token is read from the environment by a Git credential helper:
# it never appears in a URL, a remote, a file or the log.
#
# Two pipelines at the same time:
# - the job has resource_group "image-tags", so only one runs at a time
# - if main has a newer change to app/, .gitlab-ci.yml or the tag file than
#   the commit of this pipeline, a newer pipeline is responsible: stop
#   successfully, so older tags never overwrite newer ones
# - a push rejected because main moved on is retried after a new fetch
set -euo pipefail

: "${CI_COMMIT_SHA:?runs only in GitLab CI}"
: "${CI_COMMIT_SHORT_SHA:?}"
: "${CI_JOB_TOKEN:?}"
: "${CI_SERVER_URL:?}"
: "${CI_PROJECT_PATH:?}"
: "${CI_DEFAULT_BRANCH:?}"
: "${CI_PIPELINE_ID:?}"

TAG_FILE=charts/sample-app/image-tags.yaml
TAG="$CI_COMMIT_SHORT_SHA"
BRANCH="$CI_DEFAULT_BRANCH"
URL="$CI_SERVER_URL/$CI_PROJECT_PATH.git"
ATTEMPTS=3

# A short commit SHA: hexadecimal only. Anything else is not written.
if [[ ! "$TAG" =~ ^[0-9a-f]{7,40}$ ]]; then
  echo "ERROR: '$TAG' is not a short commit SHA"
  exit 1
fi

# Every git call that talks to GitLab uses only this helper. The first, empty
# credential.helper clears any other helper. The single quotes keep
# ${CI_JOB_TOKEN} as text here; the helper's own shell reads it from the
# environment when Git asks for the password.
# shellcheck disable=SC2016
HELPER='!f() { echo username=gitlab-ci-token; echo "password=${CI_JOB_TOKEN}"; }; f'
git_auth() { git -c credential.helper= -c credential.helper="$HELPER" "$@"; }

# The content of the tag file, tags always quoted (a SHA like 12345678 or
# 1234e567 would otherwise be read as a number)
render_tags() {
  cat <<EOF
# image-tags.yaml - the image tags of the backend and frontend.
# Written by the CI job update-image-tags (.gitlab-ci.yml); do not edit manually.
# Empty until the first pipeline has pushed both images: the chart then refuses
# to render, so nothing is deployed with an image that does not exist.
# The tags are always quoted: a short SHA such as 12345678 or 1234e567 would
# otherwise be read by YAML as a number.
backend:
  image:
    tag: "$1"
frontend:
  image:
    tag: "$1"
EOF
}

# A bot identity without a personal email address
git config user.name "cloud-cartographer-ci"
git config user.email "ci@cloud-cartographer.invalid"

for attempt in $(seq 1 "$ATTEMPTS"); do
  echo "==> Attempt $attempt/$ATTEMPTS: fetch $BRANCH"
  git_auth fetch --no-tags "$URL" "+refs/heads/$BRANCH:refs/remotes/ci/$BRANCH"

  # 1. Already done (for example a retry of this job after a successful push)
  if [[ "$(git show "ci/$BRANCH:$TAG_FILE" 2>/dev/null || true)" == "$(render_tags "$TAG")" ]]; then
    echo "OK: $TAG_FILE on $BRANCH already has tag $TAG. Nothing to commit."
    exit 0
  fi

  # 2. A newer change exists after this pipeline's commit: a newer pipeline
  #    builds and writes its own tags
  if ! git merge-base --is-ancestor "$CI_COMMIT_SHA" "ci/$BRANCH"; then
    echo "SKIP: $CI_COMMIT_SHA is no longer part of $BRANCH. Nothing to commit."
    exit 0
  fi
  newer="$(git rev-list --count "$CI_COMMIT_SHA..ci/$BRANCH" -- app .gitlab-ci.yml "$TAG_FILE")"
  if (( newer > 0 )); then
    echo "SKIP: $BRANCH has $newer newer commit(s) that change app/, .gitlab-ci.yml"
    echo "      or $TAG_FILE. The newer pipeline writes its own tags."
    exit 0
  fi

  # 3. Commit on top of the newest main
  git checkout -q -B ci-image-tags "ci/$BRANCH"
  render_tags "$TAG" > "$TAG_FILE"
  git add "$TAG_FILE"
  # [ci skip]: a second guard against a pipeline loop, also on the copies of
  # the repository (Gitea, GitHub)
  git commit -q -m "Update image tags to $TAG [ci skip]" \
    -m "Images built by pipeline $CI_PIPELINE_ID from commit $CI_COMMIT_SHA."
  echo "==> Commit $(git rev-parse --short HEAD): backend and frontend tag $TAG"

  if git_auth push "$URL" "HEAD:refs/heads/$BRANCH"; then
    echo "OK: pushed to $BRANCH. ArgoCD deploys this commit."
    exit 0
  fi
  echo "Push rejected (main moved on). Fetching again in 5 s."
  sleep 5
done

echo "ERROR: push failed $ATTEMPTS times"
exit 1
