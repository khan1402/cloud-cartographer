# Build log - Cloud Cartographer

What was built in each part of the project, the decisions, and the problems met.
Format per item: **Did** / **Problem** / **Fix**.

Sections:
- VM and local cluster
- Sample application on Kubernetes
- Monitoring and logging
- CI/CD (GitLab, registry, ArgoCD)
- Load test and performance baseline (done)
- Infrastructure Analysis Report (done)

---

## VM and local cluster (done)

**Did**
- Proxmox VM 700 "cloud-cartographer" (16 vCPU, 128 GB RAM, 40 GB disk,
  IP 192.168.0.122), created with `infra/proxmox/create-vm.sh` as a linked
  clone of template 9000.
- Single-node Minikube with the Docker driver, created with
  `scripts/setup-cluster.sh`: Kubernetes v1.37.0, addons ingress and
  metrics-server. Minikube starts with the VM (systemd unit). nginx on the VM
  forwards ports 80, 443 and 8443 to the Minikube node.
- Reboot test passed: the cluster came back by itself after a VM restart.
- Proxmox snapshot "base-cluster" taken as a clean starting point.

**Decisions**
- 14 CPUs and 124 GB RAM for Minikube; the rest stays for the VM itself.
- kubectl and helm run on the WSL laptop against https://192.168.0.122:8443.
- Web UIs through the Ingress at `<tool>.192.168.0.122.nip.io`.

**Problem** - none recorded for the VM and the local cluster.

---

## Sample application on Kubernetes

**Did**
- PostgreSQL in the chart (`charts/sample-app/templates/postgres.yaml`):
  StatefulSet with 1 replica, ClusterIP Service `postgres`, image
  `postgres:17-alpine3.21` (same as `app/docker-compose.yml`), 2Gi volume on
  the StorageClass `standard`, login from the Secret `sample-app-secrets`.
  Switch `postgres.enabled` turns it off for the cloud design (managed
  database).
- Init container `wait-for-db` in the backend Deployment, with the PostgreSQL
  image: waits with `pg_isready` until the database accepts TCP connections.
- `checksum/config` annotation on the frontend pods.
- `scripts/create-secrets.sh`: namespace and Secret with random values.
- `scripts/build-images.sh`: builds both images on carto-vm and loads them
  into Minikube, then cleans up.
- `scripts/smoke-test.sh`: 7 end-to-end checks through the Ingress.
- The application is installed with plain Helm at this step. ArgoCD takes
  over in section CI/CD.

**Decisions**
- PostgreSQL keeps all default settings (also `max_connections=100`), so the
  measurements of the load test show the normal behaviour.
- Memory limit but no CPU limit on all application pods, so the real CPU
  peak is visible.
- PostgreSQL probes use timeoutSeconds 5 and failureThreshold 6, so a slow
  check under load does not restart the database during a measurement.
- The Secret is created with `kubectl create`, never with `kubectl apply`.
  `apply` would save the values in plain text in the
  `last-applied-configuration` annotation.
- An existing Secret is never changed: a new password would not match the
  one stored in the database volume.
- Images are built on the VM because Docker exists only there. Base images,
  build cache and the sample-app entries of minikube's image cache are
  removed after each build, because disk is the tight resource.

**Problems found in app/ (documented, not fixed - app/ stays unchanged)**
- Every register request leaks one database connection, also when the email
  already exists: `UserExists` and `CreateUser` call `Query()` and never
  close the result.
  Effect: about 100 register requests fill PostgreSQL's 100 connections.
  Only a restart of the backend pod gives them back.
- The app logs in as the superuser `postgres`. Superusers may also use the
  reserved connection slots, so the leak can use all of them. Then the
  Postgres exporter (section Monitoring and logging) and admin logins are blocked too.
- When the database fails, `/api/session` returns 200 with an empty user and
  `/api/login` returns 401. The smoke test therefore checks the email in the
  session answer, not only the status code.
- The cookie Domain is set to the full URL (`CLIENT_URL`), so browsers reject
  that cookie. No effect: the frontend saves the token from the JSON answer
  in its own cookie.
- Every probe request on `/api/ping` writes one line to the backend log
  (request logger). Relevant for the log volume in the monitoring and the load test.
- The image tag `postgres:17-alpine3.21` exists on Docker Hub but was last
  updated on 2025-11-15 (checked 2026-12-25): no more security patches. Kept,
  because the local setup must use the school's image. Noted for the risk
  document.

**Problem** - on cloud block disks the volume root contains `lost+found`, and
initdb refuses to start in a folder that is not empty.
**Fix** - `PGDATA=/var/lib/postgresql/data/pgdata`, a subfolder of the volume.

**Problem** - `config.js` is mounted with `subPath`. Kubernetes never updates
`subPath` mounts, so a change in the ConfigMap would not reach running pods.
**Fix** - `checksum/config` annotation on the frontend pod template: a new
config.js gives a new checksum, and the pods restart.

**Problem** - with `imagePullPolicy: IfNotPresent`, rebuilding the same tag
does not change the running pods.
**Fix** - `build-images.sh` prints the restart command. New builds should use
a new tag.

**Problem** - `minikube image load` keeps a tar copy in
`~/.minikube/cache/images` on the VM. A stale copy could hide a rebuild of the
same tag.
**Fix** - `build-images.sh` deletes the sample-app cache entries before and
after the load, uses `--daemon=true --overwrite=true`, and then compares the
image ID in the cluster with the image just built. It stops with exit code 1
if an image is missing or old.

**Problem** - `volumeClaimTemplates` of a StatefulSet cannot be changed after
creation. The normal labels contain the chart version, so a version bump
would break every later upgrade.
**Fix** - only the stable selector labels on the volume template.

**Problem** - `tr < /dev/urandom | head -c N` ends `tr` with SIGPIPE, and
`set -o pipefail` stops the script.
**Fix** - read a fixed 512 bytes with `head` first, then filter with `tr`.

**Live results** - all live tests passed on 2026-12-25.
- `create-secrets.sh`: namespace and Secret created, 3 keys.
- `build-images.sh`: both images built, loaded and verified (backend
  d238f7c5f3b4, frontend bb58875684c9). The image ID check worked at the
  first run. Disk used on the VM: 7.1G before, 7.3G after.
- Helm install: STATUS deployed, revision 1. postgres-0, backend and frontend
  are 1/1 Running with 0 restarts after 40 s. PVC data-postgres-0 is Bound,
  2Gi, StorageClass standard. The backend log shows "All config & secrets set"
  and "running db migrations".
- `smoke-test.sh`: 7 of 7 PASS in 1 s, register with a new account.
- Browser test: register, login, session page and logout work.

---

## Monitoring and logging

**Did**
- Namespace `monitoring` with:
  - kube-prometheus-stack 96.9.5 (Prometheus Operator v0.96.0, Prometheus
    v3.17.0, Grafana 13.4.1 from the grafana-community subchart 15.5.4),
    https://prometheus-community.github.io/helm-charts
  - Loki chart 22.6.1 (Loki 3.7.11), https://grafana-community.github.io/helm-charts
  - Alloy chart 1.17.0 (Alloy v1.23.0), https://grafana.github.io/helm-charts
  - prometheus-postgres-exporter 8.4.0 (postgres_exporter v0.21.1),
    https://prometheus-community.github.io/helm-charts
  - Versions checked in the official repository indexes on 2026-12-25.
- `scripts/install-monitoring.sh`: installs or upgrades everything in order
  and prints the free disk space on carto-vm before and after.
- `scripts/check-metrics.sh`: PASS / MISSING / FAIL per component and metric.
- 3 new generated dashboards (Component Usage, PostgreSQL, Application Logs).
  The 2 existing dashboards are generated unchanged.
- Ingress for Grafana and Prometheus in `manifests/ingress/monitoring.yaml`.
  `tools.yaml` now holds only the ArgoCD Ingress, applied in section CI/CD.

**Decisions**
- No CPU limit on any monitoring container, because their own usage is
  measured too. Every container has a memory request and a memory limit.
  The Prometheus config-reloader gets `--config-reloader-cpu-limit=0`
  (= no limit).
- Prometheus keeps 30d and 8GB. Whether 8GB lasts 30 days is decided after
  the live test: `check-metrics.sh` prints the head series, the ingestion
  rate and the calculated GB for 30 days.
  Result (2026-12-26, after about one day): see "Prometheus storage" in the
  CI/CD live results: 6.11 GB for 30 days, below the 8 GB limit.
- Loki in monolithic mode (one process), filesystem storage, 5Gi volume.
  Off: caches, gateway, canary, ruler, rules sidecar, chart tests.
  - Retention: 30 days for all logs, 1 year for `{namespace="sample-app"}`
    (`retention_stream`), deleted by the compactor.
  - `discover_service_name: []` and `discover_log_levels: false`: Loki 3 would
    otherwise add a `service_name` label and a level taken from the line text.
- Alloy as a DaemonSet reads `/var/log/pods` on the node.
  - The node runs containerd 2.3.4, so `stage.cri` parses the lines and only
    `/var/log` is mounted.
  - Labels: only namespace, pod, container and app. `filename` and `stream` are
    dropped.
  - No line is filtered: the `/api/ping` probe lines are part of the real log
    volume.
- The Postgres exporter logs in as its own role `postgres_exporter`. The role
  has LOGIN and the built-in role `pg_monitor` only. Its Secret is in
  `monitoring`, because a pod cannot read a Secret from another namespace.
- Database latency = **average active time per transaction**:
  - Calculation: `rate(pg_stat_database_active_time_seconds_total)` divided by
    `rate(xact_commit + xact_rollback)` for the database "postgres".
  - PostgreSQL keeps its default settings: no pg_stat_statements.
  - Note: the exporter's own queries run in the same database "postgres", so
    they are included in this value and in the transactions per second.
- Grafana and Loki send no usage reports to grafana.com. Such reports would
  add outbound traffic that does not belong to the application.

**Traffic: how internal and external are separated**
- The ingress-nginx metrics are off in the Minikube addon. In ingress-nginx
  v1.15.1, `--enable-metrics` defaults to false. A patch would be undone by
  every `minikube start` (also at every VM boot), so the addon is not changed.
- Internal traffic: the cAdvisor network counters per pod.
  - PostgreSQL traffic is internal only: the backend and the exporter.
  - Prometheus receives the scrape answers, Loki receives the logs from Alloy.
- External traffic, source 1 - ingress access log in Loki. Fields are parsed
  at query time, nothing becomes a label.
  - `$request_length` = request line + request headers + request body.
  - `$body_bytes_sent` = response BODY only. The response headers are not
    counted, so this is lower than the real outbound bytes.
  - Only lines with upstream `sample-app-*` count as external user traffic.
    `monitoring-*` (Grafana and Prometheus from the browser) is shown apart.
- External traffic, source 2 - network counters (an ESTIMATE). The ingress
  pod's counters contain both sides: client <-> ingress and
  ingress <-> upstream pods. The upstream side is subtracted:
  - external in  = ingress rx - frontend tx - (backend tx - postgres rx)
  - external out = ingress tx - frontend rx - (backend rx - postgres tx)
  - Why "backend - postgres": the backend's counters also contain its traffic
    with PostgreSQL. That part is taken from the postgres pod's counters.
- Limits of source 2:
  - The postgres pod also talks to the exporter, so a small part of the
    exporter traffic is subtracted by mistake.
  - Grafana and Prometheus used from the browser also go through the ingress
    pod. Their pods have other traffic too (scrapes, queries), so they cannot
    be subtracted. Source 2 is valid only while Grafana and Prometheus are not
    used from the browser during the measurement.
  - Network counters include TCP/IP and Ethernet overhead. The access log
    counts HTTP bytes only. Source 2 is therefore higher than source 1.
  - Kubelet probes and DNS lookups are also in the pod counters (small).

**Problem** - the Loki chart for open-source users moved: since 2026-03-16 it
is maintained in grafana-community/helm-charts. The chart in
grafana/helm-charts (7.8.0, Loki 3.6.21) is for Grafana Enterprise Logs only
(grafana/loki issue #20705).
**Fix** - Loki 22.6.1 from https://grafana-community.github.io/helm-charts.

**Problem** - Loki chart defaults are too large for one node:
`chunksCache.allocatedMemory` = 8192 MB, 3 replicas each of backend, read and
write, a gateway and a canary.
**Fix** - caches, gateway and canary off. backend, read and write set to 0
replicas: the chart refuses monolithic mode while they have replicas.

**Problem** - `discovery.kubernetes` makes one target per container port, so
a container with several ports would be read several times.
**Fix** - `labelkeep` on the final labels makes those targets identical.

**Problem** - `storageSpec.disableMountSubPath` is marked deprecated in the
Prometheus CRD.
**Fix** - kept for now. On Minikube's hostPath volumes the subPath folder is
created for root only, and Prometheus runs as non-root. It still works in
v0.96.0.

**Problem** - Minikube's hostPath volumes do not enforce their size (5Gi for
Loki), and Loki has no size limit.
**Fix** - `check-metrics.sh` prints the command for the real disk use:
`ssh carto-vm "minikube ssh -- sudo du -sh /tmp/hostpath-provisioner/*/*"`.

**Problem** - ingress-nginx is archived upstream: the GitHub repository is
read-only and receives no more fixes. Noted for the risk document.

**Disk estimate (ESTIMATE, before the live test)**
- Images: about 1.0 GB compressed (registry manifests for linux/amd64),
  about 2 to 2.5 GB unpacked (estimated as compressed x 2 to 2.5).
- Volumes: Prometheus at most 8 GB (retentionSize), Loki 5Gi, Grafana 1Gi
  (real use under 0.1 GB).
- Worst case: 7.3 + 2.5 + 8 + 5 + 0.1 = about 23 GB of the 30 GB limit.

**Problem** - offline check found a bug in the first version of the Component
Usage queries: the templates lost a closing brace (12 queries).
**Fix** - plain string templates. All 75 PromQL queries of the 5 dashboards
were then parsed by a local, empty Prometheus 3.17.0 without errors. The
LogQL queries ran against a local Loki 3.7.11 with the rendered config and
sample access-log lines. The sums matched the known values: 2 requests, 610
request bytes, 124 body bytes, and the Grafana upstream was kept apart.

**Problem** - live test: `check-metrics.sh` showed "bytes per sample" as PASS
although the value was NaN. Before the first compaction Prometheus divides
0 by 0. jq turned "NaN" into null, Python stopped with a ValueError, and the
line was still counted.
**Fix** - new helper `finite_sum`: it sums the raw values and fails on an
empty value, NaN, +Inf or -Inf (also from a division by zero). `check()`
then reports MISSING. The 30-day calculation uses the same helper for both
inputs, so it prints the TODO line instead of a wrong number.

**Problem** - live test: the Component Usage table showed the frontend CPU as
0.000 cores. The real value was 0.0002107 cores.
**Fix** - the table shows CPU in millicores (1000 = one full core) with 2
decimals. The time series panel stays in cores.

**Problem** - the RAM column names in the table were long ("RAM (working set)
avg").
**Fix** - short names "RAM avg" and "RAM peak". The panel description says
that RAM is the working set (`container_memory_working_set_bytes`).

**Why disk read and write are missing for some components**
- Live result: `container_fs_reads_bytes_total` and
  `container_fs_writes_bytes_total` have no series for backend,
  postgres-exporter and "other monitoring".
- Answer from the source code: yes, a container has no such series as long
  as its cgroup has done no block-device I/O. The chain, at the versions
  Kubernetes v1.37.0 uses (its go.mod: `github.com/google/cadvisor/lib
  v0.60.5`, `github.com/opencontainers/cgroups v0.0.7`):
  1. Linux kernel, `block/blk-cgroup.c`, `blkcg_print_one_stat()`: io.stat
     prints the device name, but `rbytes=... wbytes=... rios=... wios=...`
     only `if (rbytes || wbytes || rios || wios)`. A device without any I/O
     gives a line with only "MAJ:MIN".
     https://github.com/torvalds/linux/blob/master/block/blk-cgroup.c
  2. opencontainers/cgroups v0.0.7, `fs2/io.go`: `readCgroup2MapFile()` skips
     every line with fewer than 2 fields (`if len(parts) < 2 { continue }`).
     `statIo()` fills `IoServiceBytesRecursive` only from `rbytes` and
     `wbytes`. So the list stays empty.
     https://github.com/opencontainers/cgroups/blob/v0.0.7/fs2/io.go
  3. cAdvisor lib/v0.60.5, `lib/container/libcontainer/helpers.go`:
     `diskStatsCopy()` returns nothing for an empty list.
     `lib/metrics/prometheus.go`: `ioValues()` emits one series per entry
     of `DiskIo.IoServiceBytes`. No entry means no series.
     https://github.com/google/cadvisor/blob/lib/v0.60.5/lib/metrics/prometheus.go
  4. The kubelet enables this metric set: `cadvisormetrics.DiskIOMetrics` in
     `pkg/kubelet/server/server.go` (v1.37.0).
     https://github.com/kubernetes/kubernetes/blob/v1.37.0/pkg/kubelet/server/server.go
- The kernel documentation (`Documentation/admin-guide/cgroup-v2.rst`,
  io.stat) defines only the format. It does not say that devices without I/O
  are left out. That follows from the code in point 1.
- Only block-device I/O counts. Reads served from the page cache are not
  block I/O.
- This chain is for cgroup v2. Confirmed live on 2026-12-25:
  `ssh carto-vm "minikube ssh -- stat -fc %T /sys/fs/cgroup"` returns
  `cgroup2fs`, so the Minikube node uses cgroup v2.
- Source code checked on 2026-12-25.

**Live results** - live test on 2026-12-25.
- First run of `install-monitoring.sh` stopped at step 6/8 with "TLS
  handshake timeout" of the Kubernetes API. The API server had not
  restarted. Shortly after, the disk wait was 0%. Cause not confirmed. The
  second run finished, and both Secrets were kept.
- 8 pods Running with 0 restarts, 3 volumes Bound. Disk used on the VM: 7.6G
  before, 11G after.
- `check-metrics.sh`: 0 FAIL. 84 PASS and 8 MISSING after correcting the NaN
  line.
- Real volume use (`du`): grafana 57M, prometheus 27M, loki 1.5M, postgres
  39M.
- Prometheus: 51,520 head series, 3,402 samples/s. The 30-day size is still
  open (bytes per sample known only after the first compaction).
- Cross-check, external traffic: 5 pings sent = 5 requests and 20 bytes body
  in the access log.
- Cross-check, logs: 180 lines in 5 minutes for sample-app = the expected
  number of probe requests (backend 90, frontend 90). No line is read twice.
- All Prometheus targets are up. The dashboards PostgreSQL and Component
  Usage show data.
- Grafana memory: the Grafana container uses 296 MiB of its 512 MiB memory
  limit. The two sidecars use 80 MiB and 77 MiB.

---

## CI/CD (GitLab, registry, ArgoCD)

**Did**
- `.gitlab-ci.yml` on GitLab.com (Free plan, private project
  https://gitlab.com/zeeshankhan-devops/cloud-cartographer):
  - `lint-chart`: `helm lint` and `helm template` of `charts/sample-app`.
  - `build-backend`, `build-frontend`: rootless BuildKit, push to the
    project's registry as `<component>:<short commit SHA>`, never `latest`.
  - `update-image-tags`: writes both tags into
    `charts/sample-app/image-tags.yaml` and pushes that commit to main
    (`scripts/ci-update-image-tags.sh`).
  - ArgoCD sees the commit and deploys it. The pipeline never runs kubectl
    or helm against the cluster.
- GitLab Runner chart 0.96.0 (Runner 19.7.0) with the Kubernetes executor:
  `manifests/gitlab-runner/`, `scripts/install-gitlab-runner.sh`.
- ArgoCD chart 10.20.14 (ArgoCD v3.6.7): `scripts/install-argocd.sh` also
  applies the ArgoCD Ingress. Application and AppProject now point to GitLab.
- `scripts/create-cicd-secrets.sh`: the three token Secrets, one at a time.
- `scripts/measure-cicd-traffic.py`: traffic of one pipeline run and one
  deployment, and the code change ESTIMATE.
- Component Usage dashboard: rows for the runner manager, the CI job pods
  and ArgoCD.
- Versions checked in the official sources on 2026-12-26:
  - https://charts.gitlab.io/index.yaml (gitlab-runner 0.96.0)
  - https://argoproj.github.io/argo-helm/index.yaml (argo-cd 10.20.14)
  - https://github.com/moby/buildkit/releases/tag/v0.35.2, image
    `moby/buildkit:v0.35.2-rootless@sha256:0d706fe3...2585` (Docker Hub)
  - `alpine:3.25.1@sha256:deacde40...dc2e` (Docker Hub, official image)
  - https://github.com/helm/helm/releases/tag/v4.3.3: SHA-256 of
    `helm-v4.3.3-linux-amd64.tar.gz` = `6cdf79e6...0656`, the same on
    get.helm.sh. The value is pinned in `.gitlab-ci.yml`.

**Decisions**
- Image build with rootless BuildKit (`buildctl-daemonless.sh`), the way
  GitLab documents it (https://docs.gitlab.com/ci/docker/using_buildkit/).
  - Docker-in-Docker was rejected: it needs a privileged container.
  - Buildah needs the same unconfined profiles, and GitLab's example uses
    the `vfs` driver (a full copy per layer: bad for the tight disk).
  - Kaniko is archived (read-only since 2025-06).
- Rootless BuildKit on Kubernetes needs seccomp and AppArmor "Unconfined"
  (BuildKit `docs/rootless.md`, `examples/kubernetes/job.rootless.yaml`).
  - Only the build container gets them. The helper container keeps
    seccomp RuntimeDefault and has no AppArmor setting (see the Problem
    below). The container is not privileged.
  - Pod Security "baseline" forbids an explicit Unconfined, so the job
    namespace `gitlab-runner-jobs` has the level privileged (warn and audit:
    baseline). The runner manager is in `gitlab-runner` (restricted).
  - Only the runner can create pods there, only with the two pinned images
    (`allowed_images`), and job pods get no Kubernetes API token.
- Runner RBAC: a Role in `gitlab-runner-jobs` only, with the rights from
  https://docs.gitlab.com/runner/executors/kubernetes/#configure-runner-api-permissions.
  No cluster-wide rights.
- `concurrent = 1`: one job at a time. Less disk in use at the same moment,
  and the traffic of each job can be measured on its own.
- Resources: no CPU limits (runner, job pods, ArgoCD), so the real peaks are
  measured. Memory limits everywhere. A job pod: 4Gi memory, 6Gi ephemeral
  storage, BuildKit state in an emptyDir with a 6Gi size limit.
- Build only when `app/**` or `.gitlab-ci.yml` changes, or on a manual
  "Run pipeline". Any other push runs the lint job only.
- Registry build cache on (`<component>:buildcache`, mode=max). The
  registry cleanup policy must keep this tag.
- Tag commit with `CI_JOB_TOKEN` and the project setting "Allow Git push
  requests to the repository" (Free tier, GA since GitLab 18.4,
  https://docs.gitlab.com/ci/jobs/ci_job_token/):
  - "When you use a job token to push to the project, no CI/CD pipelines are
    triggered": no loop. `[ci skip]` in the message as a second guard.
  - The token has the same access as the user who started the job. The docs
    do not describe protected branches for job token pushes; the first run
    confirms it (main is protected by default, no force push).
  - The job token is read by a Git credential helper from the environment.
    It never appears in a URL, a remote, a file or the log.
  - Two pipelines at the same time: `resource_group: image-tags` (one at a
    time), "Auto-cancel redundant pipelines" with interruptible build jobs,
    and a guard: if main has a newer change to `app/`, `.gitlab-ci.yml` or
    the tag file after the pipeline's commit, the job stops successfully. A
    rejected push is retried after a new fetch (at most 3 times).
  - Job retry: when main already has the same tags, the job ends
    successfully without a commit.
- Tags are always quoted in `image-tags.yaml`. The chart refuses an empty
  tag (`required`) and a tag that is not a string (`kindIs "string"`).
  Before the first pipeline the tags are empty, so ArgoCD would show a
  render error instead of deploying an image that does not exist.
  `lint-chart` uses test tags with `--set-string` for that reason.
- Chart version stays 0.1.0: it is in the `helm.sh/chart` label of every pod
  template, so a new version would restart PostgreSQL.
- The registry pull Secret is used only by the backend and frontend pods.
  The PostgreSQL pod template does not change, so the handover does not
  restart PostgreSQL.
- Credentials:
  - Runner authentication token (`glrt-`): project runner, tag
    `cloud-cartographer`, created in Settings > CI/CD > Runners. Secret
    `gitlab-runner/gitlab-runner-token`. Expiry on GitLab.com: "Never
    expires" (runner page, checked 2026-12-26).
  - CI_JOB_TOKEN: registry push and the tag commit, valid only while the job
    runs, not stored.
  - Deploy token `argocd-repo` (`read_repository`), Secret
    `argocd/repo-gitlab-cloud-cartographer`, expires 2027-02-28.
  - Deploy token `sample-app-pull` (`read_registry`), Secret
    `sample-app/gitlab-registry`, expires 2027-02-28.
  - Never the name `gitlab-deploy-token`: GitLab gives a token with that
    name to every CI job.
  - The laptop's own git push token is not used by any script.
- Instance runners off for the project: no job runs on GitLab's hosted
  runners (Free: 400 compute minutes per month).
- ArgoCD: no CPU limits (like the monitoring stack). The Application has no
  `resources-finalizer` and no CreateNamespace; the AppProject allows no
  cluster-wide objects.
- Helm's release Secrets stay until the end of the project (way back).

**Handover from Helm to ArgoCD**
- ArgoCD renders the chart with `helm template`. The release name is the
  Application name `sample-app` = the Helm release, `Release.Service` is
  always "Helm" (Helm source `pkg/chart/common/util/values.go`). So all
  labels and selectors stay the same.
- ArgoCD 3.6 tracks with the annotation `argocd.argoproj.io/tracking-id`
  (default). Pruning deletes only tracked objects that are no longer in
  Git. Not tracked, so never pruned: `sample-app-secrets`, `gitlab-registry`,
  the PVC `data-postgres-0` and Helm's release Secrets.
- Offline check: the chart of commit c871ee7 and the new chart, rendered
  and compared. Same: the Deployment selectors, the StatefulSet selector,
  serviceName, volumeClaimTemplates and podManagementPolicy, all Services,
  and the whole PostgreSQL pod template. Changed: only the backend and
  frontend image and `imagePullSecrets`.
- Way back (Helm 4.3.3 source `pkg/action/rollback.go`,
  `pkg/action/upgrade.go`):
  - `helm rollback` with the default `--server-side=auto` uses the apply
    method of the release. A Helm 4 install uses server-side apply by
    default (`pkg/cmd/install.go`: `--server-side` default true).
  - With server-side apply, fields that ArgoCD has changed belong to
    ArgoCD's field manager, and the rollback fails with a conflict. The
    flag `--force-conflicts` takes them over. With client-side apply this
    flag is an error ("forceConflicts enabled when serverSideApply
    disabled").
  - `helm get metadata sample-app -n sample-app` shows `APPLY_METHOD`.
  - Fields only ArgoCD added (`imagePullSecrets`) stay after the rollback:
    harmless, the Secret exists.
- Order, so that no browser traffic is in the measurement:
  1. apply the AppProject, and the Application with automated sync off
     (`sed 's/enabled: true/enabled: false/' ... | kubectl apply -f -`)
  2. check the diff in the ArgoCD UI, then close the page
  3. start `measure-cicd-traffic.py run cold-deploy`
  4. apply `argocd/apps/sample-app.yaml` unchanged: automated sync on
     starts the sync
  5. wait with `kubectl wait` until the Application is Synced and Healthy,
     then press Enter
- Wait commands (WSL laptop). `REV` is the commit ArgoCD must deploy: for the
  handover the current GitLab main, for the warm run the new tag commit
  (read after the pipeline has finished):
  ```
  git fetch gitlab && REV=$(git rev-parse gitlab/main)
  kubectl wait application/sample-app -n argocd --for=jsonpath='{.status.operationState.syncResult.revision}'="$REV" --timeout=15m
  kubectl wait application/sample-app -n argocd --for=jsonpath='{.status.operationState.phase}'=Succeeded --timeout=10m
  kubectl rollout status deployment/backend -n sample-app --timeout=10m
  kubectl rollout status deployment/frontend -n sample-app --timeout=10m
  kubectl wait application/sample-app -n argocd --for=jsonpath='{.status.sync.status}'=Synced --timeout=5m
  kubectl wait application/sample-app -n argocd --for=jsonpath='{.status.health.status}'=Healthy --timeout=5m
  ```
  The first wait matters in the warm run: before the sync of the new
  commit, the old state is already Synced and Healthy.
- The warm run waits the same way for the new tag commit. The GitLab UI
  ("Run pipeline") is allowed during a run: it talks to gitlab.com only and
  is not in the VM counters. The ArgoCD UI goes through the VM's Ingress.

**Traffic measurement (method)**
- Job pods: each job prints its pod's eth0 counters at the end
  (`NETWORK-COUNTERS ...` in the job log). Exact for the whole pod (all
  containers share one counter). Prometheus' last scraped value per pod is
  the cross-check; it misses the last seconds and pods shorter than 15 s.
- Image pulls by containerd (job images, app images) are not in any pod
  counter:
  - kubelet "Pulled" events: "Image size" is the compressed size of the
    whole image (containerd v2.3.4 `internal/cri/store/image/image.go`), so
    an upper limit. Events are kept for 1 hour.
  - node counters (node-exporter, device eth0) minus the baseline of the
    10 minutes before the run: an ESTIMATE of all external traffic.
- BuildKit pulls the base images itself, inside the job pod: they are in the
  job pod counters, not in the pull events.
- Cases: cold (first pipeline, first deployment = handover sync) and warm
  ("Run pipeline" again). Warm deployment = "redeploy without code change".
  A normal code change is calculated as an ESTIMATE from the image
  manifests on the node (`code-change-estimate`).

**Disk estimate (ESTIMATE, before the live test)**
- New images, compressed (registry manifests, linux/amd64): runner 69 MiB,
  helper 40 MiB, BuildKit 119 MiB, alpine 3 MiB, ArgoCD 217 MiB, redis
  32 MiB = 480 MiB. Unpacked about x2 to x2.5 = about 1.0 to 1.2 GB.
- One job pod at a time: at most 6 GB build state, deleted with the pod.
- Worst case: 11 + 1.2 + 6 = about 18 GB of the 30 GB limit.
- The kubelet removes unused images only above 85 % disk use (above the
  30 GB limit).
- No `crictl rmi --prune` now: it would also delete the local images
  `sample-app/backend:1.0.0` and `sample-app/frontend:1.0.0`, which the
  Helm release revision of the way back (`helm rollback`) uses. Old images
  are removed only when the way back to Helm is no longer needed (end of the
  project), and only after a disk check. Measured disk use: see the live
  results.

**Problem** - the chart's default runner Role allows every resource in the
core API group.
**Fix** - explicit `rbac.rules` with the documented minimum, in the job
namespace only.

**Problem** - an unquoted tag is read by YAML as a number: offline,
`12345678`, `1234e56`, `12e4` and `00123456` became float64.
(`1234e567` stayed a string only because the number is too large.)
**Fix** - the tags are always written in quotes, and the chart fails with a
clear message when a tag is not a string. Tested offline with
"12345678", "1234e567" and "0abc1234".

**Problem** - the first version of the image helper rendered a line break
in front of the image name.
**Fix** - `{{- end -}}` after the guard. Found by the offline render.

**Problem** - BuildKit v0.35.2 has no "cacheonly" exporter, which the
first preflight version used.
**Fix** - the preflight builds without any `--output`, as in BuildKit's own
Kubernetes example.

**Problem** - kubeconform finds no schema for CustomResourceDefinition
(tested with the Kubernetes versions 1.36.0, 1.37.0 and master).
**Fix** - the 3 ArgoCD CRDs from the upstream chart are not validated. The
Application and AppProject are validated with schemas generated from those
CRDs.

**Problem** - with an explicit AppArmor RuntimeDefault, a container fails
to start when containerd does not detect AppArmor. Checked in the
containerd v2.3.4 source:
- `pkg/apparmor/apparmor_linux.go` `hostSupports()`: AppArmor counts as
  supported only if `/sys/kernel/security/apparmor` exists, the variable
  `container` is NOT set in containerd's environment, `/sbin/apparmor_parser`
  exists and `/sys/module/apparmor/parameters/enabled` starts with "Y". The
  Minikube node is itself a Docker container, so whether these checks pass
  there is not known offline.
- `internal/cri/sputil/apparmor_linux.go` `GenerateApparmorSpecOpts()`:
  when AppArmor is not detected, any profile other than Unconfined returns
  the error "apparmor is not supported". With no profile set, nothing is
  applied. When AppArmor is detected, no profile means RuntimeDefault.
**Fix** - the AppArmor setting of the helper container is removed. Seccomp
RuntimeDefault stays. Unconfined for the build container and the preflight
works in both cases.

**Problem** - the deployment part of the cold-deploy measurement showed 0 B
for the node and the runner. The 14 s sync lay between two scrapes (15 s),
so the instant queries at its start and end read the same sample.
**Fix** - `measure-cicd-traffic.py` now reads the raw samples and uses, per
series, the last sample at or before the start and the first sample at or
after the end. It prints this real window. Pipeline part and deployment part
share one split sample (no byte in both parts). If a job pod was still
running near the split sample, it prints "Separation NOT SAFE". Without a new
sample it prints "TODO: measure", never 0 B. The two raw result files keep
their output and have a "Correction" section.

**Problem** - the helper image was counted 4 times in the image pulls
(165.7 MiB). Three of the pulls took about 1 s: the layers were already on
the node.
**Fix** - the script counts each image once and lists its events.

**Problem** - the 10 min baseline of the cold pipeline contained the
download of the runner images (installed just before), 128199.7 B/s
received instead of about 181 B/s.
**Fix** - the script compares the 10, 5 and 2 min rates before the start and
warns (and asks) when they differ by more than 2x and 2 KiB/s. The cold
pipeline result was calculated again with the clean 5 min baseline.

Offline test of the new script (fake Prometheus with raw samples, fake
kubectl): 21/21 checks passed, among them a 14 s deployment inside one 15 s
scrape interval (deployment part = burst + background over the real
window, exactly; pipeline part + deployment part = whole, exactly), a
duplicate cAdvisor series counted once, a job pod near the split sample
(NOT SAFE reported), the helper image counted once, the noisy baseline
warning before the start, and a missing end sample (TODO, no 0 B).

**Live results** (2026-12-26, users: 0)
- Preflight: `PREFLIGHT OK`. Rootless BuildKit works in the job namespace
  without a sysctl change.
- First pipeline (cold, empty build cache): 4 jobs green, 6 min 32 s. Image
  tag `900ca447`. The tag commit `23b0a3b` was pushed with the job token to
  the protected branch main and started no second pipeline.
- Handover to ArgoCD: Synced and Healthy, revision
  `23b0a3b953953614ea186430a09448356eb7388a`. Sync and rollout took 14 s
  (11:19:03 -> 11:19:17 UTC). postgres-0 did not restart, the PVC UID is
  unchanged (`3b5cc454-c1e9-4a01-b2d6-5be840567fe8`), smoke test 7/7.
- Traffic, cold pipeline (2026-12-26 10:56:34 to 11:04:13 UTC, 460 s;
  `docs/measurements/cicd-traffic-20261226T105634Z-cold-pipeline.txt`,
  section "Correction"):
  - node eth0 (all external traffic), ESTIMATE without the clean 5 min
    baseline (181.3 B/s received, 102.7 B/s sent): received 336.3 MiB,
    sent 436.1 MiB.
  - job pods, exact (NETWORK-COUNTERS), received / sent: lint-chart 20.1 /
    0.3 MiB, build-backend 148.5 / 247.8 MiB, build-frontend 119.6 / 187.2
    MiB, update-image-tags 10.3 / 0.1 MiB; sum 298.5 / 435.3 MiB.
    Prometheus' last scraped values differ by less than 0.1 MiB.
  - image pulls by containerd, each image once (upper limit): helper 40.5
    MiB + alpine 3.7 MiB = 44.2 MiB.
  - runner manager: received 6.4 MiB, sent 1.2 MiB. ArgoCD: received 0.2
    MiB, sent 0.2 MiB (both include Kubernetes API traffic inside the node).
- Traffic, cold deployment (node eth0, counter difference read manually,
  2026-12-26 11:18:56 to 11:20:14 UTC, 78 s;
  `docs/measurements/cicd-traffic-20261226T111856Z-cold-deploy.txt`, section
  "Correction"):
  - received 9031206 B (8.6 MiB), sent 1046820 B (1.0 MiB). ESTIMATE without
    the baseline (1062 B/s received, 1149 B/s sent): 8.5 MiB received, 0.9
    MiB sent.
  - full compressed image size (kubelet events): backend 11.2 MiB + frontend
    20.4 MiB = 31.6 MiB. Reason for the lower node value: the base layers
    were already on the node from the locally built images. CONFIRMED by the
    code change estimate: the added layers of both images are 8508507 B
    (8.1 MiB); the cold deployment received 8948370 B (8.5 MiB, without
    baseline), 439863 B more (other traffic in the window).
  - for the cost analysis: 8.6 MiB = deployment on an existing node,
    31.6 MiB = upper limit for a new node.
- Warm run = "redeploy without code change" (2026-12-26 20:10:58 to
  20:16:00 UTC, 302 s; users: 0;
  `docs/measurements/cicd-traffic-20261226T201058Z-warm-redeploy.txt`,
  section "Correction"): manual pipeline on main, green; ArgoCD sync to
  `b3584ff`, image tag `23b0a3b9`, Synced and Healthy, smoke test 7/7. Start
  of the measurement to the sync: about 2.5 min.
  - job pods, exact (NETWORK-COUNTERS), received / sent: lint-chart 20.1 MiB
    / 266.6 KiB, build-backend 608.4 / 238.4 KiB, build-frontend 607.2 /
    264.5 KiB, update-image-tags 10.3 MiB / 98.6 KiB; sum 33086729 B (31.6
    MiB) / 888960 B (868.1 KiB). Prometheus: 31.6 MiB / 868.3 KiB.
  - node eth0, whole run, ESTIMATE without baseline: received 31.8 MiB,
    sent 1.0 MiB.
  - deployment: the script's deployment part (8.1 MiB) is mostly the
    update-image-tags job ("Separation NOT SAFE"). Upper limit = node whole
    run - job pods: received 0.23 MiB (0.18 to 0.28), sent 0.20 MiB (0.15
    to 0.25), because the node values are rounded to 0.1 MiB.
  - image pulls: the 72.1 MiB of the events is only an upper limit. Backend
    and frontend were pulled in about 1 s: their layers were already on the
    node.
- Code change ESTIMATE (2026-12-26 20:18:12 UTC;
  `docs/measurements/code-change-estimate-20261226T201812Z.txt`): layers
  added by the Dockerfiles, plus config and manifest: backend 8089219 B
  (7.7 MiB), frontend 419288 B (409.5 KiB), total 8508507 B (8.1 MiB).
- Limit (documented, not measured): a real code change cannot be measured,
  because `app/` stays unchanged. The pipeline traffic of a code change lies
  between the warm run (build cache hit) and the cold run (empty cache).
  The measurement script and the result file say the same.
- Prometheus storage (2026-12-26, after about one day): 40850 series, 2708
  samples/s, 0.87 B/sample. 2708 x 86400 x 30 x 0.87 B = 6.11 GB for 30
  days (without the index), below the limit of 8 GB.
- VM disk after the measurements: 13G of 39G used.
- Not done: `crictl rmi --prune` (see "Disk estimate": the local images
  `sample-app/*:1.0.0` are needed for the way back to Helm).

**Traffic numbers for the report** (2026-12-26, users: 0; details above)
- Cold pipeline (first run, empty build cache, 4 jobs, 6 min 32 s): node
  ESTIMATE received 336.3 MiB, sent 436.1 MiB; job pods exact 298.5 MiB /
  435.3 MiB.
- Warm pipeline (no code change, build cache hit): job pods exact 31.6 MiB
  received, 868.1 KiB sent; node whole run ESTIMATE 31.8 MiB / 1.0 MiB.
- Pipeline after a code change: not measured; between the warm and the cold
  pipeline (documented limit).
- Deployment after a code change, on an existing node: ESTIMATE 8508507 B
  (8.1 MiB) from the image layers; confirmed by the cold deployment, 8948370
  B (8.5 MiB) received (without baseline), 0.9 MiB sent.
- Deployment without code change (warm redeploy): upper limit 0.23 MiB
  received, 0.20 MiB sent.
- Deployment on a new node (no layers cached): upper limit 31.6 MiB (full
  compressed images, backend 11.2 + frontend 20.4 MiB).
- Runner token expiry: "Never expires" (GitLab runner page, checked
  2026-12-26). Note for the risk document: the token has no end date, so it
  must be replaced manually (rotation is not automatic). To revoke it, delete
  the runner in GitLab.
- Registry cleanup policy, set in GitLab: runs weekly, keeps the 5 most
  recent tags, keeps tags matching `buildcache`, removes tags older than 7
  days.
- Job durations of the warm run (runner page, in the order the jobs were
  started): 19 s, 23 s, 19 s and 12 s, together 73 s. Needed later for the
  GitLab CI cost comparison (compute minutes on hosted runners).
- Job durations of the cold run (2026-12-26 10:56-11:04 UTC, GitLab jobs
  page): lint-chart 25 s, build-backend 147 s, build-frontend 203 s,
  update-image-tags 16 s, together 391 s. Input for
  `python3 scripts/collect-loadtest-results.py ci-jobs --cold-durations 25,147,203,16`.

## Load test and performance baseline (done)

**Did**
- `loadtest/locustfile.py` (Locust 2.48.0, FastHttpUser):
  - browser-like users and the load steps
  - the canary user (`/api/ping` once per second)
  - the stop rules, and the phase records `phases.csv`, `phase-stats.csv` and
    `phase-failures.csv`
  - a status line every minute and the laptop sampler
- `loadtest/requirements.txt`: Locust and its 36 libraries, exact versions with
  SHA-256 hashes, generated with uv 0.14.0.
- `loadtest/growth-inputs.toml`: the growth assumptions, in one place.
- `loadtest/README.md`: setup, user model, profiles, run and result files.
- `scripts/loadtest-create-accounts.py`: 50 test accounts in batches of 10, with a
  backend restart after each batch. It records:
  - the connection counts as evidence of the leak
  - one register with an existing email
  - the users table sizes (input for the database growth)
- `scripts/run-loadtest.sh`:
  - preconditions, then a backend restart
  - the database and node CPU samplers, started before the idle phase
  - Locust, then the disk snapshots and the next commands
- `scripts/collect-loadtest-results.py`:
  - average and peak per component and phase (queries from
    `scripts/build-dashboards.py`)
  - node, database, external and internal traffic
  - laptop proof, bottlenecks, checks and the growth ESTIMATE
  - mode `ci-jobs`: CPU and RAM of the CI job pods of the two measured pipelines
- Versions checked in the official sources on 2026-12-27:
  - https://pypi.org/project/locust/2.48.0/ (Locust 2.48.0, needs Python 3.11 or newer;
    the laptop has 3.12.3)
  - https://pypi.org/project/uv/ (uv 0.14.0, used only to generate the hashes). The
    SHA-256 of the GitHub release tarball was checked:
    `5ef09943...216b9`.

**Decisions**
- User model (assumptions):
  - think time 5 to 15 s
  - one visit = arrival + login + 3 reloads of `/session` + logout
  - 30 % new visitors with an empty cache; each user's first visit is always one
  - no register requests during the run
  - the page's 401 on arrival without a token is expected (the frontend sends
    "Authorization: undefined")
- Checks on the content, not only the status:
  - session must return the account's own email
  - login of a known account must return a token
  - Reason: when the database fails, the backend answers 200 with an empty user
    and 401 on login.
- Load profile, full (about 1 h 45 min):
  - idle 15 min, 100 users 15 min, 250 / 500 / 750 users 10 min each, 1000 users
    30 min, cooldown 10 min
  - ramp 5 users/s; the measured window starts 60 s after the target is reached
- Trial profile (about 6 min) for the chain test. Its label is always "trial", its
  summary has a banner, and its numbers are never used in the documents.
- Success per step: failures below 1 %, p95 of login at most 2 s, other p95 at most 1 s.
- Automatic stop:
  - when: more than 10 % failures, or p95 above 10 s, or laptop CPU above 90 %, for 2 min
  - what follows: the remaining load steps are skipped, the cooldown still runs, and
    `phases.csv` stays complete
  - the laptop CPU rule was replaced by the busiest Locust process, see "Load generator on
    carto-vm" below
- CPU utilisation is measured against 14 cores (`minikube start --cpus=14`, read with
  `docker inspect minikube`), not the 16 of the VM. Throttling of the node container
  comes from its `cpu.stat`. Replaced by 16 cores, see "Change of plan" below.
- The samplers (database via `kubectl exec`, node CPU via ssh) start before the idle
  phase, so their own load is part of the baseline.
- The database sampler counts connections with `ps` in the postgres container:
  - This works also when all 100 connections are used.
  - SQL values (WAL, sessions, commits) only when a connection is still possible.
- Locust runs with `--processes 4` on the laptop (12 logical CPUs). Its CPU and the
  laptop CPU are recorded, and Locust's CPU warning is checked. Moved to carto-vm, see
  "Load generator on carto-vm" below.
- Growth (ESTIMATE, `loadtest/growth-inputs.toml`):
  - 5000 new accounts per month
  - daily profile: 8 h at 1000 users + 16 h at 100 users
  - upper bound: 24 h at 1000 users, always shown next to the profile
- Test accounts are deleted after the last run. The password file is kept until then.
- The test logs may stay in Loki (365 days for `sample-app`, 30 days for the ingress).

**Problem**
- Correction of the plan's code facts: one register request leaks ONE connection, not
  two.
  - For a new email, `rows.Next()` of the existence check returns false, and
    database/sql closes those rows itself. The INSERT through `Query()` is never closed:
    1 leak.
  - For an existing email, the SELECT rows are never closed: 1 leak.
  - Invalid input leaks nothing.
- On the Locust master, `user_classes_count` is all zeros.
- The automatic stop takes effect only after the running ramp ends: Locust's `start()`
  finishes a started ramp (at most 50 s in the full profile).
- In the collector test, a sampler row exactly at a phase boundary was counted in two
  phases.
- `du` in the disk snapshot returns an error when Prometheus or Loki deletes a file while
  du reads the folder. With `set -e` and `pipefail`, the run script then stopped, before
  the test or after it, without the next steps.
- Trial run (2026-12-27 09:32-09:39 UTC, label trial, not for the report):
  - Node container CPU, throttling and RAM were "TODO: measure" in every phase.
    kube-prometheus-stack drops cAdvisor series without a pod
    (cAdvisorMetricRelabelings, "Drop cgroup metrics with no pod"), so `id="/"` never exists.
  - Docker CPU limit of the node container: NanoCpus 0, and `nr_periods` stayed 0. So
    Docker sets no CPU quota on the node container: 14 cores is the calculation basis
    (`minikube start --cpus=14`), not an enforced limit, and throttling cannot happen.
  - CI job pods without a series were shown as "TODO: measure", and the TODO list had queries
    of several thousand characters.
  - Idle: Locust 33 requests, access log 52 (5 page loads more). Cooldown: Locust 110,
    access log 64.
  - Check with the trial files:
    - Cooldown: Locust's reporting delay. Workers report every 3 s. After the cooldown start
      (09:37:53), the Locust total still rose by 48 within 2 s with only the canary running:
      these were requests of the last seconds of users-100.
    - Idle: not Locust (Locust has no request at start-up, and its idle count was right).
      The 5 extra requests were the first page loads (/, config.js, css, js, all 200) of the
      users-10 ramp. Locust starts the 5 users of the first second in one batch (5 at
      09:33:36). The phase times are whole seconds, and the VM clock was up to 0.361 s behind
      the laptop (the measured offset includes the ssh delay). So these page loads fell inside the server-side idle window.

**Fix**
- The leak fact is corrected here and in the account script.
- Browser users = `user_count - 1` (the canary).
- The stop delay is documented in `loadtest/README.md`. The skipped phases are marked
  "not run" with the reason.
- Sampler windows are half-open (start <= time < end).
- Node container from the cgroup sampler of `run-loadtest.sh` (the monitoring is unchanged).
  One `docker exec` per 15 s reads `cpu.stat`, `cpu.max`, `memory.current` and
  `memory.stat` (anon, file, inactive_file).
  - CPU = usage_usec rate; the peak is the highest average over a span of at least 60 s.
  - Utilisation is calculated against 14 cores.
  - Throttling = throttled_usec rate; with cpu.max "max" the summary says "no CPU quota".
  - RAM = memory.current - inactive_file.
  - The summary names this source. `run-info.json` records the CPU basis (14) and the
    Docker limit as found, separately.
  - Tested offline: the read and parse chain with fake cgroup files, and the collector
    with known sampler values.
- CI job pods without a series: "no job running", not in the TODO list. The TODO list
  cuts each query at 150 characters; the full query stays in `collected-queries.json`.
- Phase borders:
  - every server-side window ends 5 s before the phase end
  - the cooldown window starts 10 s after its hold (`locustfile.py` and the collector)
  - idle and cooldown requests/s and failures come from `locust_stats_history.csv` in
    the same window as the server side
  - windows shorter than 20 s are skipped (the trial idle window, now 25 s, is kept)
- Collector test with a local Prometheus and Loki: 68 of 68 checks passed. Rerun on a copy
  of the trial files (live Prometheus over HTTP, no Loki, no kubectl):
  - idle 27 requests in 25 s and cooldown 48 in 46 s: only the canary
  - node CPU 1.122 / 1.223 / 1.641 / 1.090 cores (8.01 to 11.72 % of 14)
  - throttling 0.00 % (no CPU quota)
  - RAM TODO, because the trial sampler did not yet save the memory files
- `disk_snapshot` keeps the sizes that du printed, writes du's error lines as comments
  and a `# WARNING` line (exit code) into the snapshot file, prints a warning and goes on.
  The same for a failed df. Tested offline with a fake du error (exit code 1) and a fake
  df error (exit code 255): the script went on, and the collection script read only the
  real sizes.

**Offline tests** (2026-12-27; no cluster)
- Locust file against a local mock of the app:
  - modes: normal, empty user, login 401, 502, slow; ETag and 304
  - trial at time scale 6: all phases done
  - full at time scale 20 with 502s from users-500:
    - automatic stop at 50.1 % failures
    - users-750 and users-1000 marked "not run"
    - the cooldown done; Locust exit code 1
  - empty user and login 401 counted as failures with their own names
  - interrupt with Ctrl+C: the running phase "interrupted", the rest "not run"
  - trial at real speed, end to end with the collector
- Collector against a local Prometheus 3.17.0 (TSDB built with `promtool tsdb
  create-blocks-from openmetrics`) and a local Loki 3.7.11, both with known values,
  and a fake kubectl:
  - 57 of 57 checks passed: every value was checked, together with the "TODO: measure"
    and "no series" cases, the trial banner, the growth calculations and the ci-jobs mode.
- ruff, shellcheck and `bash -n`: clean.

**Change of plan: one short run over Wi-Fi** (2026-12-27)

*Did*
- New profile "short", the default of `run-loadtest.sh` and of `locustfile.py`:
  - idle 5 min, 100 users 5 min, 500 users 5 min, 1000 users 15 min, cooldown 5 min
  - warm-up 60 s; the user model and the stop rules are unchanged
  - measured windows: 235 s per step, 835 s at 1000 users, cooldown 285 s
  - Locust takes about 39 min (2100 s of holds + 220 s of ramps); the whole script
    about 42 min
  - `--full` keeps the full profile; `--trial` is unchanged
- PASS/FAIL from the server times. Per path in the ingress access log, the p95 of
  `upstream_response_time` must be at most 2 s for `/api/login` and at most 1 s for every
  other path. The p95 of `request_time` is shown next to it.
  - The Locust tables stay in the summary, marked "includes Wi-Fi".
  - The onset of the p95 limit is also calculated from the server times: a Loki range query,
    every 10 s, of the p95 per path over the last 30 s, above the limit for 30 s in a row.
  - The failure onset stays on the Locust history; the summary says that it includes both
    kinds of failure.
- Failures split into two groups:
  - HTTP errors (the server answered with an error code or a wrong content) decide, with the
    same 1 % limit as before
  - connection errors (no complete answer) are shown apart and do not decide
  - `locustfile.py` writes "connection error: <type>: <text>" for them
  - a new summary section compares the connection errors of each phase with the server
    side: Locust requests against access log lines, status 499, ingress `[error]` lines, and
    frontend `[error]` and `worker_connections` lines. It names "fits the Wi-Fi" only when
    the server logs show no trace.
- Preflight of `run-loadtest.sh`:
  - 100 pings to carto-vm (0.2 s apart, 20 s). Loss and rtt min / avg / max / mdev go to
    `run-info.json` (`network_to_vm`) and the summary header. A warning only, from 1 % loss
    or 20 ms average.
  - One read of the node cgroup files with the sampler's own command and parser. A missing
    value of the 9 stops the run before the start, so no second trial run is needed. The
    values go to `run-info.json` (`node_cgroup_preflight`).
- CPU basis 16 cores instead of 14 (`run-loadtest.sh`, collector default and texts).
- `run-loadtest.sh` prints the next steps also when Locust stopped before it wrote
  `phases.csv`.
- `loadtest/README.md`: short profile, the new rule, the failure groups, the preflight, and
  the section "Limits of this method".

*Decisions*
- Response times from the server log, because the load generator is on Wi-Fi (ping to
  carto-vm 3 to 160 ms, about 2 % loss). A client time with such a network would decide
  PASS/FAIL by the Wi-Fi, not by the application.
- Connection errors do not decide. They are shown in every table, and their share is added to
  the result of a step from 1 %. Reason: the request did not get an answer, so the server time
  cannot be judged, and the cause is checked in the server logs first.
- CPU basis 16 cores: the node container has no CPU quota (Docker NanoCpus 0, cpu.max "max",
  nr_periods stays 0 in the trial). So it can use all 16 vCPUs of the VM, and
  `minikube start --cpus=14` is not applied as a limit. With 14, the utilisation would be too
  high by a factor of 16 / 14.
- The stop rules stay on the Locust values: they protect the run (and the laptop), they are
  not the result.

*Limits of this method*
- One short run: each step is measured once (235 s; 835 s at 1000 users). No second run
  shows how much the values vary.
- The load generator is on Wi-Fi. The Locust times and the connection errors include this
  network.
- Response times come from the server log. `upstream_response_time` is the time from the
  ingress to the answer of the frontend or backend. `request_time` also includes reading the
  request and sending the answer. Neither includes the network between the laptop and the
  ingress, so the time a real user waits is not measured.
- "Fits the Wi-Fi" for connection errors is a conclusion from missing server traces, not a
  proof.

*Problem*
- Offline test: the expected 401 of `/api/session` without a token was reported as a
  connection error. FastHttpUser sets `r.error` also for HTTP error codes
  (`LocustBadStatusCode`, which is a subclass of ConnectionError, with the real status code).
- Offline test with a mock that closes 20 % of the connections without an answer: most of
  the dropped GETs did not become failures. geventhttpclient sends an idempotent request
  (GET) once more when the connection closes without an answer (RFC 9110 9.2.2), and does not
  do this for a POST. So a GET connection error means that both tries failed, and the access
  log can have more lines than Locust has requests.
- `run-loadtest.sh` ended without the next steps when `phases.csv` was missing (Locust
  stopped at once): `column` and `cat` failed under `set -e`.

*Fix*
- Connection error = status 0, or an error that is not `LocustBadStatusCode`. The collector
  sorts the error texts with the "connection error:" prefix and, for texts without it, with
  the names of the connection exceptions.
- The retry is documented in `loadtest/README.md`. The "Locust minus access log" column of
  the connection section shows the difference in both directions.
- `run-loadtest.sh` checks that `phases.csv` exists before it prints it.

*Offline tests* (2026-12-27; no cluster)
- Collector against the local Prometheus 3.17.0 and Loki 3.7.11 with known values: 111 of
  111 checks passed, among them:
  - server rule: users-100 PASS with a Locust login p95 of 2500 ms, because the server p95 is
    0.500 s; users-250 FAIL with server login p95 2.500 s > 2 s and HTTP errors 15.00 %
  - rule borders: HTTP 0.99 % and login 2.000 s and ping 1.000 s = PASS; HTTP 1.00 % = FAIL;
    `/api/session` 1.001 s = FAIL; login 2.001 s = FAIL; 90 % connection errors only = PASS
    with the note; no server times = TODO
  - split: users-100 5 HTTP errors (0.032 %) and 234 connection errors (1.500 %), with and
    without the "connection error:" prefix; users-250 1500 and 30
  - connection section: users-100 "no trace" (no 499, no error lines); users-250
    "server-side trace: 3 x 499, 1 ingress [error]"
  - p95 onset from the server times at T0+1900 with 250 users (the Locust p95 above 2 s at
    T0+1100 is no longer the onset)
  - CPU basis 16: 7 cores = 43.75 %; the ping line in the header
  - growth tables with the short profile's 100 / 500 / 1000 users: 5,184,000 user requests
    per day in the daily profile, 12,960,000 in the upper bound, no TODO
- Locust file against the mock app (trial profile, time scale 6, 2 processes): mode "reset"
  gave only connection errors (34), mode "err502" only HTTP errors (111 and 742); the split of
  the collector agreed with Locust's failure count in both.
- `run-loadtest.sh` with a fake ssh, kubectl, ping and cgroup files: ping 2 % loss = warning,
  run goes on; `inactive_file` missing = stop; no cgroup files = stop with the 9 names;
  `run-info.json` with `network_to_vm`, `node_cgroup_preflight` and the basis 16.

**Run loadtest-20261227T175636Z-run: TEST SETUP LIMITED (Wi-Fi and VM nginx) - NOT FOR THE REPORT** (2026-12-27)

*Did*
- The short run from the laptop over Wi-Fi, 2026-12-27 17:56:39 to 18:21:44 UTC. The
  1000-user step was stopped automatically 30 s into its measured window (18:16:29 UTC,
  "p95 11000 ms > 10000 ms for 120 s").
- The files in `docs/measurements/loadtest-20261227T175636Z-run/` are kept unchanged. The
  summary starts with the banner "TEST SETUP LIMITED (Wi-Fi and VM nginx) - NOT FOR THE
  REPORT" (first "NETWORK-LIMITED", corrected after the nginx log was read). The collector adds it
  again on every new collect (`NOT_FOR_REPORT` in `scripts/collect-loadtest-results.py`). Its
  numbers are not used in the documents.

*Problem* (evidence from the summary of this run and from the VM nginx log)
- Result: up to 500 users the Wi-Fi was the limit (slow downloads, no nginx errors). During
  the ramp to 1000 users and at 1000 users there were two limits: the Wi-Fi and the
  connections of the VM nginx. The application was not the limit (no HTTP 5xx, login p95
  0.216 s).
- Server side normal: server login p95 0.239 s at 500 users and 0.216 s at 1000 users, no
  HTTP errors, node container CPU peak 23.41 % of 16 cores at 1000 users.
- Client side slow: the Locust p95 of all requests at 1000 users was 22000 ms, the login p95
  7200 ms (server `request_time` 216 ms).
- Throughput too low for the user model (about 0.29 requests/s per user): 122.7 requests/s
  at 500 users and 147.1 requests/s at 1000 users. The user model gives about 145 and 290.
  This is an ESTIMATE: 0.29 x 500 = 145, 0.29 x 1000 = 290.
- The laptop received 121.12 MiB in the 235 s window at 500 users and 13.24 MiB in the 25 s
  window at 1000 users. That is 121.12 / 235 = 0.52 MiB/s and 13.24 / 25 = 0.53 MiB/s: no
  more at twice the users.
- The laptop was not busy: CPU peak 2 % (500 users) and 4 % (1000 users) of all cores,
  busiest Locust process 3 % and 4 %.
- Ping before the run: 0 % loss, average 5.483 ms. So the ping did not show the limit; it was
  the throughput of the Wi-Fi under load.
- The VM nginx (TCP forwarder) was also a limit, from the ramp to 1000 users on.
  `/var/log/nginx/error.log` on carto-vm (read manually, it is not in Loki) has 791 lines
  "worker_connections are not enough", all from this run, per minute (UTC): 18:13 51,
  18:14 311, 18:15 202, 18:16 227. None earlier, so none during the 100 and 500 user steps.
  The ramp from 500 to 1000 users started at 18:13:19. The limit was 768 connections per
  worker, 16 workers (Ubuntu default). Each forwarded connection uses 2 of them.
- A second problem in the same run: the database sampler wrote 0 connections when
  `kubectl exec ... ps` failed. Rows at 18:13:40, 18:14:02, 18:14:41, 18:15:13 and 18:15:55
  show 0. At 18:14:22 `ps` gave 0 while the SQL query worked (`numbackends` 5). A failed read
  looked like a measured 0. The kubectl failures are in the same minutes as the nginx
  errors, and kubectl uses the same VM nginx (port 8443 to the Kubernetes API). This is a
  likely cause, not proven.

*Fix*
- The load generator moves to carto-vm, see the next block.
- The VM nginx limits are raised (live change below) and checked before every run.
- The database sampler writes empty values when kubectl fails or `ps` gives no output. The
  collector shows "unknown" for an empty value.

**Load generator on carto-vm** (2026-12-27)

*Did*
- Locust runs on carto-vm itself (user devops), outside the Minikube container, in the tmux
  session "loadtest". The run goes on when the laptop sleeps or loses Wi-Fi. The short
  profile and the user model are unchanged.
- New `scripts/loadtest-vm.sh` (on the laptop): `setup`, `start [--trial|--full] [--label]`,
  `status`, `attach`, `fetch [RUN]`, `disk-later RUN`, `cleanup [--force]`.
  - `setup` installs into the home folder of devops: uv 0.14.0 (SHA-256 checked before the
    install), Python 3.12.16 through uv, the hash-pinned Locust venv, the files the test needs,
    `VERSION.json` and the accounts file (mode 600, through ssh stdin). It adds a marked
    block with `app.192.168.0.122.nip.io` and `prometheus.192.168.0.122.nip.io` to
    `/etc/hosts`, so the test needs no internet DNS.
  - `cleanup` removes all of this again.
- `scripts/run-loadtest.sh` runs completely on carto-vm, with local docker, kubectl and
  minikube instead of ssh. It refuses to run outside tmux or without the local Minikube
  container.
- Stop rule: the busiest Locust process above 90 % of one core (instead of the laptop CPU),
  together with the unchanged rules (failures above 10 %, p95 above 10 s, 2 min in a row).
- New sampler `loadgen-sampler.csv` every 5 s: CPU and RAM of carto-vm and of all Locust
  processes (count, CPU sum, busiest process, RSS sum, largest RSS). The summary has a section
  "Load generator (Locust on carto-vm)". It says that the node-exporter VM values include
  Locust and the per-pod and node cgroup values do not.
- `run-info.json` has `load_generator` (host, path, include / exclude flags). The collector
  writes its texts from it. A run without this key is the laptop over Wi-Fi, so old runs keep
  their old texts. For carto-vm runs, "includes Wi-Fi" and the laptop network columns are
  gone. External traffic comes from the access log and the ingress counters.
- PASS/FAIL stays on the server times. On carto-vm, connection errors count in the 1 % rule
  together with the HTTP errors.
- Preflight: the ping is replaced by
  - the open-files limit for Locust (hard at least 10000; the soft limit is raised to 10000)
  - the VM nginx: `worker_connections` and "Max open files" of each worker, the local port
    range and the conntrack table
  - the name check (both names point to 192.168.0.122)
  The clock check is gone: Locust and the cluster use the same clock.
- `loadtest/README.md`: method, preflight, limits and cleanup.

*Decisions*
- The names point to 192.168.0.122, not to the Minikube IP. So Locust uses the same way as an
  external user (VM nginx, then Ingress), and the ingress access log and counters see all of
  the traffic.
- Connection errors count in the rule: without Wi-Fi in between, a lost connection is a
  problem of the VM nginx, the Ingress or the application.
- Forwarder rule per worker: each forwarded connection uses 2 nginx connections, and nginx
  does not guarantee an even spread over its workers. So each worker must hold
  2 x (users + 1 canary) x 1.25 = 2503 connections for 1000 users. The Ubuntu default
  `worker_connections 768` is too low; the script stops and prints the fix
  (`worker_rlimit_nofile 8192;`, `worker_connections 4096;`, `sudo nginx -t`, reload).
  The change of nginx is a manual live change; `scripts/setup-cluster.sh` is not changed.
- Python 3.12 from uv in the home folder: the system Python 3.10 of carto-vm stays unchanged
  and no sudo is needed for it.
- Versions (checked 2026-12-27):
  - uv 0.14.0, newest on PyPI (https://pypi.org/project/uv/). SHA-256 of
    `uv-x86_64-unknown-linux-gnu.tar.gz`
    `5ef099434875a9c9178db4c6d058b829f9b0619aaf9258ee38dec848acc216b9`, from
    https://github.com/astral-sh/uv/releases/download/0.14.0/uv-x86_64-unknown-linux-gnu.tar.gz.sha256
  - Python 3.12.16, newest 3.12 on https://www.python.org/downloads/. uv downloads the
    python-build-standalone 20261215 build and checks its SHA-256
    (`482ab7e324d42b0701f9ae88a8a86e9591b84a9a89d69e91d760796474609aad`), the same value
    as the SHA256SUMS of that release.

*Limits of this method*
- Locust shares carto-vm with the cluster: CPU, RAM and the VM nginx. The Locust sampler
  shows its share.
- No internet path: the time a real user waits on the internet is not measured.
- One short run, each step measured once.

*Problem*
- Offline test: `VERSION.json` said "no" uncommitted changes when Git was not available.
- Offline test: `cleanup` left `~/.local/share/uv` (the Python builds of uv).
- Offline test: `cleanup` ended without a message when carto-vm had no run folder: `ls`
  failed, and `pipefail` with `set -e` stopped the script.

*Fix*
- `VERSION.json` says "unknown" without Git.
- `cleanup` also removes `~/.local/share/uv` and `~/.cache/uv`, but only if `setup`
  installed uv (marker file).
- The run listing of `cleanup` ends with `|| true`, with a comment why.

*Offline tests* (2026-12-27; no cluster, no carto-vm)
- Collector against the local Prometheus 3.17.0 and Loki 3.7.11: 132 of 132 checks passed,
  among them:
  - carto-vm rule borders: 50 HTTP + 49 connection errors = PASS; 50 + 50 = FAIL with both
    parts; 100 connection errors only = FAIL
  - a carto-vm run: no "includes Wi-Fi", no laptop columns, the load generator section with
    known values (CPU 1.506 / 2.500 cores, busiest process 85 %, RSS 400.0 / 400.0 MiB, 5
    processes, VM CPU 20 / 35 %), the include / exclude texts, the nginx log in the
    connection finding, "unknown" backend connections
  - the "not for the report" banner only on `loadtest-20261227T175636Z-run`
  - the laptop-mode checks of before still pass
- `run-loadtest.sh` on a fake carto-vm (fake docker, kubectl, minikube, nginx config and
  `/proc`): all OK (soft limit 1024 raised to 10000); stop with the fix hint for nginx 768,
  nginx open files 1024, no nginx, wrong DNS, no tmux, hard limit 4096 and a full conntrack
  table; trial (100 users need 253) OK with nginx 768. Full fake runs: `run-info.json` with
  `load_generator`, `open_files`, `forwarder` and the Git values of `VERSION.json`;
  `db-sampler.csv` with counts when `ps` works and empty counts when it fails.
- `loadtest-vm.sh` with a fake ssh (local fake home, sudo, getent, tmux on its own socket, a
  local mirror for uv and Python): setup installs everything, the accounts file is mode 600
  and never in the ssh log; a second setup changes nothing and leaves one hosts block; a
  wrong uv hash stops the install; start, status, fetch (refused while running), disk-later
  and cleanup ("no" removes nothing, "yes" removes everything) work.
- Locust against the mock app (trial profile, time scale 6, `--processes 4`):
  `loadgen-sampler.csv` shows 5 processes; with the limit set to 0.5 % in a copy, the stop
  "busiest Locust process CPU 2 % > 0 % for 20 s" came, and the cooldown still ran.
- ruff, shellcheck and `bash -n`: clean.

**Fixes before the live run on carto-vm** (2026-12-27)

*Problem*
- Forwarder check: `pgrep -f '^nginx: worker process'` on carto-vm also finds the nginx
  workers of the ingress controller and of the frontend. They run in the Minikube container,
  but their processes are visible on the VM, with other open-files limits. The check could
  stop because of a foreign worker, or count the wrong workers.
- `run-loadtest.sh` needs jq (and column, getent, timeout and others) on carto-vm, but the
  tool check of `loadtest-vm.sh setup` did not look for them. The run would only stop after
  the setup, in tmux.
- A new VM from `scripts/setup-cluster.sh` gets the Ubuntu nginx defaults
  (`worker_connections 768`, 1024 open files per worker), too low for 1000 users.

*Fix*
- `run-loadtest.sh` takes the master PID of the VM nginx from its pid file (the `pid` line of
  `/etc/nginx/nginx.conf`, else `/run/nginx.pid`). The workers are the processes with this
  parent PID (`PPid` in `/proc/<pid>/status`) whose title starts with "nginx: worker process",
  without "shutting down" (old workers after a reload). It stops when the pid file has no
  running master or the master has no worker. `pgrep` is no longer used.
- `run-loadtest.sh` has one `TOOLS=(...)` line. `loadtest-vm.sh setup` reads this line and
  adds its own tools (tmux, sudo, tee, mktemp, install, tar, gzip, sha256sum, head, tail,
  sort, basename). If one is missing on carto-vm, the setup stops before it copies anything
  and prints the install command, for example
  `ssh -t carto-vm 'sudo apt-get install -y bsdextrautils jq'`. docker, kubectl and minikube
  are named as tools of `scripts/setup-cluster.sh`.
- `scripts/setup-cluster.sh` sets `worker_rlimit_nofile 8192;` (main context) and
  `worker_connections 4096;` (events block) in `/etc/nginx/nginx.conf`: a line that exists
  gets the value, a missing line is added. Then `nginx -t` and the restart as before.

*Offline tests* (2026-12-27; no cluster, no carto-vm)
- Fake `/proc`: VM nginx master 100 with workers 101 and 102 (8192 open files), an old worker
  103 "shutting down" (1024), and a foreign master 200 (the ingress controller) with workers
  201 and 202 (1024):
  - short profile (1000 users, need 2503): 2 workers found (101, 102), 4096 usable, OK
  - pid file of the foreign master: stop, "open files 1024 -> 1008 usable, need 2503"
  - worker 101 at 1024: stop with the same message and the fix
  - only the shutting-down worker left: stop, "has no worker process"
  - pid file with a PID that does not run, and no pid file: stop, "VM nginx not running"
  - pid file from the `pid` line of the config and from `NGINX_PID_FILE`: both work
- `loadtest-vm.sh setup` with a fake ssh and a fake PATH on "carto-vm": without jq and
  column it stops with `sudo apt-get install -y bsdextrautils jq`; without docker it names
  `scripts/setup-cluster.sh`; nothing is copied in both cases. With all tools it goes on to
  the copy.
- The nginx part of `setup-cluster.sh` (without sudo, on copies): the Ubuntu default config,
  a config without `worker_connections` and one without an `events` block all get both
  values; a second run gives the same file. Not tested with a real `nginx -t` (no nginx
  offline); the script runs `nginx -t` before the restart.
- shellcheck and `bash -n`: clean.

**Live change on carto-vm** (2026-12-27 19:00 UTC, made manually)
- jq 1.6 installed (Ubuntu package), because `run-loadtest.sh` needs it.
- `/etc/nginx/nginx.conf`: `worker_rlimit_nofile 8192;` and `worker_connections 4096;`. Backup
  of the old file: `/etc/nginx/nginx.conf.bak`. nginx reloaded.
- Checked after the reload: all 16 workers of the VM nginx have 8192 open files.
- `scripts/setup-cluster.sh` sets the same values, so a new VM gets them too.
- Offline check of jq 1.6: `run-loadtest.sh` has two jq commands (the forwarder values and
  `run-info.json`). jq 1.6 refused `$label`: "label" is a keyword in jq 1.6 (not in 1.7 and
  later), so the script would have stopped at the start. The variable is now `$lbl` and the
  key is quoted. With the official jq 1.6 binary
  (https://github.com/jqlang/jq/releases/download/jq-1.6/jq-linux64) and jq 1.8.2 on the
  fake carto-vm, `run-info.json` is identical (without the time fields).

**Live results: run loadtest-20261227T191339Z-run** (valid, for the report)

Source of every number in this block:
`docs/measurements/loadtest-20261227T191339Z-run-summary.md` (raw files in
`docs/measurements/loadtest-20261227T191339Z-run/`). Values computed from it are marked
ESTIMATE with the calculation.

- Date: 2026-12-27 19:13:42 to 19:52:20 UTC. Profile short: idle 5 min, 100, 500 and 1000
  users (5, 5 and 15 min), cooldown 5 min. Locust 2.48.0 on carto-vm, 4 worker processes.
- Measured windows (window start to 5 s before the phase end): 236 s at 100 users, 235 s at
  500 users, 836 s at 1000 users (19:33:04 to 19:47:00 UTC).
- Requests: 348,580 in the whole run (Locust, `locust_stats.csv`, row "Aggregated"), 0
  failures. HTTP errors 0 and connection errors 0 in every step.
- Result: PASS at 100, 500 and 1000 users. No limit was reached: the failure onset and the
  p95 onset were "not reached in this run", no HTTP 5xx, no "too many clients", no
  `worker_connections` lines of the frontend, no ingress `[error]` lines. The VM nginx log
  still has only the 791 lines of the earlier run, so no new ones.
- No second run is planned. Each step was measured once (see "Limits of this method").

Load and server times (ingress access log, p95 of `upstream_response_time`):

| users | requests/s (Locust) | logins/s | p95 `/api/login` | highest p95 of another path |
|---|---|---|---|---|
| 100 | 29.3 | 1.648 | 0.212 s | `/static/js/main.caa52fa9.js` 0.006 s |
| 500 | 144.5 | 8.281 | 0.211 s | `/static/js/main.caa52fa9.js` 0.006 s |
| 1000 | 286.9 | 16.580 | 0.214 s | `/api/session` 0.007 s |

logins/s = `/api/login` lines of the access log / window: 389 / 236, 1946 / 235,
13861 / 836 (ESTIMATE of the rate, calculation shown). The growth table of the summary uses
16.589 logins/s at 1000 users (Locust).

CPU and RAM per component at 1000 users (average / peak; CPU in millicores, RAM in MiB;
every phase is in the summary):

| component | CPU idle avg | CPU 1000 users avg / peak | RAM 1000 users avg / peak |
|---|---|---|---|
| backend | 2.6 | 3316.9 / 3559.1 | 9.6 / 10.2 |
| frontend | 0.2 | 55.2 / 59.2 | 4.2 / 4.7 |
| postgres | 64.4 | 109.1 / 119.1 | 42.2 / 44.2 |
| ingress-nginx | 6.8 | 271.9 / 286.2 | 226.6 / 227.3 |
| prometheus | 84.7 | 81.0 / 94.6 | 309.5 / 315.7 |
| grafana | 44.3 | 41.4 / 49.9 | 560.6 / 560.8 |
| loki | 24.4 | 37.7 / 43.4 | 162.5 / 176.6 |
| alloy | 55.2 | 115.9 / 122.7 | 96.3 / 96.5 |
| postgres-exporter | 6.1 | 5.9 / 8.0 | 11.4 / 12.4 |
| other monitoring (operator, kube-state-metrics, node-exporter) | 20.4 | 18.9 / 22.9 | 62.9 / 64.9 |
| gitlab-runner manager | 14.8 | 12.8 / 22.9 | 97.4 / 101.7 |
| argocd | 23.3 | 26.1 / 86.0 | 229.3 / 261.8 |
| coredns | 6.6 | 8.2 / 9.3 | 24.3 / 26.1 |
| kube-apiserver | 166.2 | 152.7 / 198.0 | 690.9 / 730.0 |
| etcd | 66.8 | 62.0 / 71.1 | 87.0 / 93.1 |

No CI job ran during the run ("no job running" in every phase).

Node and VM (average / peak):
- Node container CPU: 1.149 / 1.180 cores idle, 5.188 / 5.328 cores at 1000 users, that is
  32.43 % / 33.30 % of 16 cores. No throttling (no CPU quota).
- Node container RAM (memory.current - inactive_file): 3316.7 / 3351.2 MiB idle,
  3353.4 / 3424.7 MiB at 1000 users.
- VM CPU busy (node-exporter, includes Locust): 5.879 / 6.041 cores at 1000 users. VM RAM
  used 4539.8 / 4600.3 MiB. CPU pressure 0.026 / 0.029, memory and I/O pressure 0.
- Locust at 1000 users: 0.445 / 0.504 cores for all 5 processes, busiest process 14 % of
  one core, RSS 265.2 / 265.7 MiB. So Locust was not the limit.
- Disk sda at 1000 users: write 451.2 / 505.0 KiB/s, busy 0.018 / 0.021.
- Database: 87.058 / 89.200 transactions/s at 1000 users; at most 4 of 100 connections
  (ps); cache hit ratio 1.000; size 7.46 MiB; WAL 0 B/s (the test only reads).

External traffic (client <-> ingress, window of each step; access log):

| users | requests (access log) | response bodies | requests incl. headers | ingress out ESTIMATE (pod counters) |
|---|---|---|---|---|
| 100 | 6914 | 22.44 MiB | 2.43 MiB | 28.81 MiB |
| 500 | 33977 | 139.94 MiB | 12.05 MiB | 152.15 MiB |
| 1000 | 239771 | 960.52 MiB | 85.26 MiB | 1.00 GiB |

Peak of the ingress ESTIMATE at 1000 users: 574.5 KiB/s in, 1411.3 KiB/s out.

Growth (ESTIMATE, `loadtest/growth-inputs.toml`, calculations in the summary):
- Daily profile (8 h at 1000 users, 16 h at 100 users): 9,863,194 user requests per day,
  300,005,472 per month; response bodies 37.66 GiB per day, 1145.57 GiB per month; requests
  3.45 GiB per day, 104.84 GiB per month; sample-app logs 40.14 GiB per month uncompressed,
  481.65 GiB kept for 365 days; Prometheus 6.51 GiB for 30 days.
- Upper bound (24 h at 1000 users): 2948.66 GiB of response bodies and 261.73 GiB of requests
  per month; sample-app logs 1201.95 GiB kept for 365 days.
- Database: 204.0 B per account, 996.09 KiB per month with 5000 new accounts.
- Loki stored / received: (27.39 MiB - 10.72 MiB) / 153.10 MiB = 0.109.
  - Stored: Loki volume `storage-loki-0` 10.72 MiB at the start (`disk-start.txt`,
    2026-12-27 19:13:39 UTC, 11245937 B) and 27.39 MiB later (`disk-later.txt`, measured
    2026-12-27 22:18:30 UTC, 28721347 B), `du -sb` on the Minikube node.
  - Received: 153.10 MiB, `sum(increase(loki_distributor_bytes_received_total[2318s]))` over
    the run (summary, section growth).
  - Probably a little too high: the stored size also has logs that are not in the received
    size, namely logs of the earlier run from 17:56 UTC that were still in memory at the start
    and were written to disk during this run, and logs written between the end of the run
    (19:52 UTC) and 22:18 UTC. So the real ratio is somewhat lower, and the sizes below are on
    the high side.
  - Cross-check with Loki's own counters in Prometheus, 270 min up to 2026-12-27 22:20 UTC
    (both runs of that evening): `loki_ingester_chunk_stored_bytes_total` 20,233,209 B /
    `loki_distributor_bytes_received_total` 202,842,343 B = 0.0997. This value is without
    the index files. So 0.109 is kept: it is a little on the high side.
  - The later disk snapshot (`disk-later.txt`) was made on carto-vm by a timed tmux session
    with `scripts/run-loadtest.sh --disk-later`, not with `loadtest-vm.sh disk-later`.
- Stored log sizes (ESTIMATE: uncompressed volume of the summary x 0.109):

| profile | logs | uncompressed | stored |
|---|---|---|---|
| daily profile | sample-app, per month | 40.14 GiB | 40.14 x 0.109 = 4.38 GiB |
| daily profile | sample-app, kept 365 days | 481.65 GiB | 481.65 x 0.109 = 52.50 GiB |
| daily profile | other namespaces, per month | 89.12 GiB | 89.12 x 0.109 = 9.71 GiB |
| daily profile | other namespaces, kept 30 days | 87.90 GiB | 87.90 x 0.109 = 9.58 GiB |
| daily profile | all logs, per month | 129.41 GiB | 129.41 x 0.109 = 14.11 GiB |
| daily profile | kept in all | | 52.50 + 9.58 = 62.08 GiB |
| upper bound | sample-app, per month | 100.16 GiB | 100.16 x 0.109 = 10.92 GiB |
| upper bound | sample-app, kept 365 days | 1201.95 GiB | 1201.95 x 0.109 = 131.01 GiB |
| upper bound | other namespaces, per month | 220.80 GiB | 220.80 x 0.109 = 24.07 GiB |
| upper bound | other namespaces, kept 30 days | 217.78 GiB | 217.78 x 0.109 = 23.74 GiB |
| upper bound | all logs, per month | 320.94 GiB | 320.94 x 0.109 = 34.98 GiB |
| upper bound | kept in all | | 131.01 + 23.74 = 154.75 GiB |

  The products and sums were checked with a script (Python, rounded to 0.01 GiB).

Note on "uncommitted changes: no" in the header of this summary: wrong. The copied files
(`loadtest/locustfile.py`, `loadtest/requirements.txt`, `scripts/run-loadtest.sh`) were not
in Git yet (untracked), and `loadtest-vm.sh` checked only tracked files
(`git status --untracked-files=no`). The SHA-256 values in `run-info.json`
(`files_version.sha256`) identify the files that ran: they are the same as the files in the
working tree on 2026-12-27 after the run (`d8829986…`, `7effdd1a…`, `8fadcd11…`). The run
files stay unchanged.
- Fix: `loadtest-vm.sh` uses `--untracked-files=all`, so an untracked copied file counts as
  uncommitted. Offline test with the extracted VERSION.json code: this repo (files untracked)
  = "yes"; a test repo with the files committed = "no"; one file changed = "yes"; only another
  untracked file = "no"; no commit = "unknown".

**Bottlenecks and scaling limits** (run loadtest-20261227T191339Z-run, unless named)

None of these limits was reached in the test (0 failures, p95 within its limit, no
saturation signal). Each one is the next limit when the load grows.

1. Backend CPU, from bcrypt at login (measured trend; limit not reached).
   - Evidence: backend CPU average 340.3, 1733.2 and 3316.9 millicores at 1.648, 8.281 and
     16.580 logins/s. Per login (ESTIMATE, all backend CPU counted as login CPU, so an upper
     bound): 0.3403 / 1.648 = 0.206, 1.7332 / 8.281 = 0.209, 3.3169 / 16.580 = 0.200 CPU s.
     The value stays the same at every step, so the CPU grows linearly with the logins.
   - Cause: `app/backend/packages/utils/utils.go` checks the password with
     `bcrypt.CompareHashAndPassword`; the hashes are made with cost 10.
   - The other backend paths are cheap: p95 of `/api/session` 0.007 s, `/api/logout`
     0.004 s at 1000 users. The login p95 stayed at 0.211 to 0.214 s, so no queue formed.
   - Not reached: the backend has no CPU limit and one replica, and it used 3.3 cores of the
     16 of the VM. The test did not show where one replica stops scaling.
2. The JavaScript file is most of the external traffic, and it is not compressed (measured).
   - Evidence: at 1000 users `/static/js/main.caa52fa9.js` sent 934.07 MiB of the
     960.52 MiB response bodies of the access log: 934.07 / 960.52 = 97.2 %. Per download
     934.07 MiB / 4212 = 227.1 KiB, the same in every step (21.73 MiB / 98, 136.16 MiB / 614).
   - Cause: `app/frontend/config/nginx.conf` replaces the whole nginx config and has no `gzip`
     line (the nginx default is off). Locust sends `Accept-Encoding: gzip, deflate, br` like a
     browser, so the size is what a browser gets. The ingress does not compress either.
   - Effect: external traffic (egress cost) grows with the new visitors (30 % of the visits)
     and not with the API calls. This is a cost driver, not a speed limit: the p95 of the
     file was 0.006 s. Not changed: `app/` stays as it is.
3. Database connection leak (measured before the run; not reached in the test).
   - Evidence: `docs/measurements/loadtest-accounts-20261227T092948Z.txt`: every register
     request kept one more backend connection (+10 per batch of 10, +1 for an existing
     email). `max_connections` is 100 (PostgreSQL default; the summary shows "of 100").
   - The backend logs in as the superuser "postgres", so the leak can use all 100
     connections and also block the exporter and admin logins.
   - Not reached: the test sends no register requests (accounts made before), and it used at
     most 4 of 100 connections. In real use about 100 registrations between two backend
     restarts fill the database. This limit depends on the registrations, not on the users.
4. One replica per component, and the frontend nginx with its defaults (configuration; not
   reached).
   - Evidence: `charts/sample-app/values.yaml` `replicaCount: 1` for backend and frontend,
     `charts/sample-app/templates/postgres.yaml` `replicas: 1`. `app/frontend/config/nginx.conf`
     has no `worker_processes` (default 1) and an empty `events` block (default
     `worker_connections 512`).
   - Effect: no redundancy (a pod restart is downtime) and no scaling across nodes. One
     frontend worker can hold at most 512 connections at the same time.
   - Not reached: 0 `worker_connections` lines in the frontend log, frontend CPU 55.2 / 59.2
     millicores at 1000 users. The number of open frontend connections was not measured.

Limits of the test setup, not of the application: Locust and the VM nginx were checked and
were not the limit (busiest Locust process 14 %, no new nginx errors, `worker_connections
4096`).


**After the last run** (commands for later, on the WSL laptop):
```bash
bash scripts/loadtest-vm.sh cleanup
kubectl delete pod -n sample-app -l app.kubernetes.io/name=backend --wait=true
kubectl rollout status deployment/backend -n sample-app --timeout=180s
kubectl exec -n sample-app postgres-0 -c postgres -- sh -c 'psql -U "$POSTGRES_USER" -d "$POSTGRES_DB" -c "DELETE FROM users WHERE email ~ '"'"'^loadtest-[0-9]{2}@example\.com$'"'"';"'
rm -f loadtest/test-accounts.secret
```
The restart first frees connections leaked earlier, so the psql login gets a
connection. Expected: `DELETE 50`.

**Cleanup** (done 2026-12-28, manually, with the commands above)
- `bash scripts/loadtest-vm.sh cleanup`: the test tools are removed from carto-vm (uv,
  Python 3.12.16, the venv, `~/cloud-cartographer-loadtest/` and the `/etc/hosts` block).
- The 50 test accounts are deleted from the database.
- `loadtest/test-accounts.secret` is deleted on the laptop.
- Kept on carto-vm on purpose: jq 1.6 and the VM nginx limits (`worker_rlimit_nofile 8192`,
  `worker_connections 4096`). `scripts/setup-cluster.sh` sets the same nginx limits.

The load test is done.

---

## Infrastructure Analysis Report (done)

**Did**
- `docs/infrastructure-analysis.md`: method, resource use per component (idle, 100, 500
  and 1000 users, CI jobs), storage and database, bottlenecks, dependency map, data flow
  map, security mapping, target specification for test, prod and shared, sizing and
  scaling criteria, limits, and a table review criterion -> section.
- Only source for the load values: run `loadtest-20261227T191339Z-run`. The trial and
  run `loadtest-20261227T175636Z-run` are not used.
- `docs/measurements/prometheus-series-20261228T103053Z.txt`: series per job, per node and
  per pod, read from Prometheus over HTTP (read only, 2026-12-28 10:30:53 to 10:31:09 UTC,
  idle, 0 users). 47,009 series, 1 node, 29 pods, 2552 samples/s.
- Series model from this file: fixed 35,980 + 4264 per node + 233.2 per pod. Check:
  35,980 + 4264 + 29 x 233.2 = 47,006 against 47,009 measured. Prod (7 nodes, 79 pods)
  110,501 series (factor 2.35), test (3 nodes, 46 pods) 85,750 (factor 1.82). This replaces
  the earlier fixed factor 3. The same file also holds the scrape targets
  (`/api/v1/targets`, read 2026-12-28 10:55 UTC), the source of the ports in the maps.
- `docs/measurements/prometheus-storage-20261228T105018Z.txt`: WAL, blocks and head chunks
  of Prometheus, their history since the load test, and the block list (read-only queries,
  2026-12-28 10:50 to 11:05 UTC, 0 users).
- Dependency maps split into 8 small diagrams (local application path, cloud application
  path, scrapes, logs, Kubernetes API and DNS, admin access, cloud-only services, CI/CD),
  each marked local, cloud or both, and a connection list with a "where" column.
- Egress at 1000 users from the raw value of `collected-queries.json` (1,286,130.06 B/s),
  not from the rounded 1.00 GiB: 1256.0 KiB/s, 4.31 GiB per peak hour.
- Official sources checked on 2026-12-28:
  - PgBouncer 1.26.2 (https://www.pgbouncer.org/changelog.html), `max_prepared_statements`
    and `pool_mode` (https://www.pgbouncer.org/config.html), the transaction pooling
    limits (https://www.pgbouncer.org/features.html), no official image
    (https://www.pgbouncer.org/downloads/)
  - pgx v4 `statement_cache_mode` (https://pkg.go.dev/github.com/jackc/pgx/v4)
  - golang-migrate advisory lock (`database/postgres/postgres.go`) and release v4.20.1
    (https://github.com/golang-migrate/migrate)
  - ingress-nginx retirement (https://kubernetes.io/blog/2025/11/11/ingress-nginx-retirement/,
    repository archived on 2026-03-24)
  - Traefik v3.8.3, chart 43.4.0, Ingress NGINX provider, Gateway API provider and
    RateLimit middleware (doc.traefik.io)

**Decisions**
- Provider-neutral: vCPU, GiB, IOPS. No instance names, no prices. Every number is
  MEASURED, ESTIMATE (with the calculation) or ASSUMPTION (with the reason).
- Accounts: test, prod and shared. Registry, public DNS zone and VPN in shared. VPN peered
  to test and to prod, no test to prod peering.
- Prod in 3 zones, test in 1 zone. Test node groups on spot.
- Prod node groups: main 3 to 9 nodes (4 vCPU, 8 GiB), monitoring and tools at least 2
  nodes in different zones. Prod holds 1000 users with one zone down (use 50.3 % of the
  2 remaining main nodes, requests 87.6 %).
- NAT: one per zone in prod, one in test. Private endpoints for registry, bucket, secret
  store and DNS API where the provider has them.
- Traefik replaces the retired ingress-nginx. Its CPU and RAM are an ASSUMPTION based on
  the measured ingress-nginx. External Traefik: 3 replicas in main (prod). Internal
  Traefik: tools node group, 2 replicas in prod, 1 in test, 100 m / 128 Mi each
  (ASSUMPTION, admin traffic only). Prod tools on one node: 52.5 % CPU, 59.1 % RAM.
- Rate limit on `/api/login` (Traefik RateLimit, per client IP): average 2 per second,
  burst 10 (ASSUMPTION). One IP covers about 121 users (16.58 logins/s / 1000 users) and
  uses at most 0.4 cores, 1.2 cores with 3 replicas (no shared state without Redis).
  Requirement: the real client IP reaches Traefik (`externalTrafficPolicy: Local` or PROXY
  protocol with `trustedIPs`). Users behind one IP share a limit; a load test from one IP
  needs the limit raised in the test values. An L4 load balancer has no WAF. NOT TESTED.
- Prometheus size: blocks 1.223 B/sample (index included, MEASURED), plus WAL and head
  chunks. `retentionSize` 28GB on a 35 GiB volume (prod, need 22.6 GiB) and 22GB on a
  30 GiB volume (test, need 17.5 GiB); at most 80 % of the volume, as the Prometheus
  documentation recommends.
- Firewall rules: added internal load balancer -> internal Traefik, health checks, nodes ->
  private API endpoint, control plane -> kubelet and webhooks, nodes -> private endpoints;
  NetworkPolicies list DNS, apiserver, database and egress per workload.
- PgBouncer sidecar (transaction mode, `max_prepared_statements` non-zero, TLS
  `verify-full`) and migrations as one separate job with a direct TLS connection. The leak
  stays in the pod and is not fixed. All NOT TESTED, to be tested in the migration
  project.
- One Prometheus and one Loki per environment. Volumes of Prometheus, Grafana and the Loki
  WAL are in one zone: the effect of a zone failure is described.
- Ingress access logs are not application logs: they stay at 30 days. 365 days would add
  105.41 GiB stored (ESTIMATE).
- A non-superuser database role for the app. No gzip change (only an option).

**Problem**
- The Prometheus volume grew by 241,359,682 B in about 3 h (52.5 GiB per 30 days in a
  straight line), far above the 30-day estimate of 6.51 GiB.
- The local `retentionSize: 8GB` (8 GiB) is below the 9.60 GiB of 30 days at 3096
  samples/s: locally, metrics older than about 25 days would be deleted.
- `@mermaid-js/mermaid-cli` 12.2.0 needs Node 22.13 or newer; the laptop has Node 18. Its
  Chrome also needs libraries that are not installed (libnspr4, libnss3, libasound2).
- The report draft took the egress from the rounded 1.00 GiB.
- The first text of the report had a few wrong labels: one Prometheus samples/s value
  without a source file, the Operator request without its config reloader, the Grafana
  request called "today's request", and the test main node checked with 1 backend pod only.

**Fix**
- Read-only queries showed that most of the growth was the WAL (+157,089,246 B from 19:30 to
  22:00, against +29,024,129 B of blocks). The WAL is limited (peak 448,907,561 B, about
  3.34 segments of 128 MiB; the documentation keeps at least three) and was 108,483,442 B
  after the restart. The long-term part is the blocks: 1.223 B/sample with the index; the
  0.87 B in section CI/CD was without the index. The 30-day estimate is now 9.14 GiB of blocks +
  0.46 GiB WAL and head chunks for the local setup. Source:
  https://prometheus.io/docs/prometheus/latest/storage/ (checked 2026-12-28).
- The local limit is documented in the report, not changed (the local setup is not part of
  this report).
- Node 22.24.0 (SHA-256 checked against the official SHASUMS256) and mermaid-cli in the
  scratchpad, the libraries unpacked from the Ubuntu packages without sudo. Nothing in the
  repo. All 10 diagrams render without errors and were looked at as images.
- Egress calculated from the raw B/s value.
- A check script searched every number of the report in the source files; the wrong
  labels were corrected, the value without a source was removed, and the test main node
  is also checked with 2 backend pods (74.0 % CPU).

**Checks**
- Every number searched in the measurement files, the build log, the charts, the
  manifests and `app/`; all found, or calculated by the calculation script.
- Every calculation (egress, logins, series model, node groups, logs, bytes per request)
  run with one Python script.
- Official sources for the new points, checked 2026-12-28:
  https://kubernetes.io/docs/tasks/access-application-cluster/create-external-load-balancer/#preserving-the-client-source-ip,
  https://doc.traefik.io/traefik/reference/install-configuration/entrypoints/,
  https://doc.traefik.io/traefik/reference/routing-configuration/http/middlewares/ratelimit/,
  https://prometheus.io/docs/prometheus/latest/storage/.
- `git status --porcelain app/`: empty.
- No prices, no instance names (search for currency signs and instance families).
- Not checked: PgBouncer, the migration job, Traefik, the rate limit and the client IP
  preservation (NOT TESTED); the health check port of each provider's load balancer;
  provider node reserve and system pods (ASSUMPTION, next document); rendering in GitLab,
  Gitea and GitHub (their Mermaid versions may differ).

The Infrastructure Analysis Report is done.

## Cloud Provider Comparison (done)

**Did**
- `docs/cloud-comparison.md`: why Azure and AWS, assumptions and units, service mapping,
  AKS and EKS (control plane, network, system pods, usable capacity, system pool), chosen
  node, database and disk types, free tier with several accounts, pricing models, storage,
  transfer, load balancer, DNS, NAT and endpoint prices, VPN and DNS over the VPN, hidden
  costs, GitLab options, a decision table, the points where the Infrastructure Analysis
  Report does not fit a provider, a "Not confirmed" list, the sources and a table review
  criterion -> section. Only unit prices and small examples, no project total.
- `docs/pricing/aws-prices.csv` (63 rows), `docs/pricing/azure-prices.csv` (81 rows),
  `docs/pricing/gitlab-prices.csv` (4 rows): every price used in the document, with SKU or
  meter ID, region, unit, term, source URL and the check date (2026-12-28).
- `scripts/check-prices.py`: read-only. Reads the AWS price list files, the AWS spot file,
  the Azure Retail Prices API and the official pages again and compares them with the CSV
  files. Prints OK, CHANGED or NOT FOUND per row; exit code 1 if a row is not OK.
- Decisions:
  - Regions Sweden Central and eu-north-1, USD without VAT, 730 hours per month.
  - Nodes: AWS c6i and m6i, Azure Dalsv6 and Dasv6. Graviton only for the database
    (db.m8g.large), because the images are built for amd64.
  - Prod: 1-year reserved for the minimum nodes and the database. Test: spot.
  - AKS: test tools is the system pool (2 x D4als_v6 on-demand, because a system pool cannot
    be spot). Prod main is the system pool; this goes against the Microsoft recommendation
    to keep applications in user pools. The reasons (cost, only three groups required) and
    the price of a separate system pool are in the document.
  - AKS max pods 50. EKS prefix delegation with max pods 50 (27 of 29 pods on a c6i.large
    was too tight). The usable RAM is calculated again for each node type.
  - Azure test database: General Purpose, because Burstable is not available in Sweden
    Central. Azure prod HA billed for primary and secondary: 2 x 0.187 = 0.374 per hour,
    storage twice.
  - One zone-redundant NAT per environment; minimal AWS private endpoints (ECR API, ECR
    Docker, STS, S3 gateway).
  - VPN: one WireGuard server with a DNS forwarder in the shared account; the private zones
    are linked to the shared network. Azure DNS Private Resolver and Route 53 Resolver
    are shown as the managed alternative and as hidden costs. One VPN server is no HA.
  - Premium SSD v2 for volumes on Azure (billed per GiB); Premium SSD for OS disks.
  - Data-transfer "GB" taken as 10^9 bytes (the larger amount); storage GB is 2^30 bytes
    on both providers.
  - Azure NAT StandardV2: Standard price, ASSUMPTION, based on "There is no cost difference
    between the two SKUs".

**Problem**
- The first full run of `check-prices.py` stopped with a TimeoutError while reading the large
  AWS EC2 price file.
- The AWS max-pods file `eni-max-pods.txt` gave 404 (moved), and the AWS Organizations
  pricing page gave 404.
- The Azure PostgreSQL price API lists Burstable B1MS for Sweden Central, but the region
  table in the documentation marks it as not available.
- The documentation pages of Azure PostgreSQL moved to a new path on learn.microsoft.com.
- The Infrastructure Analysis Report assumed 100 m / 200 Mi per node for the provider pods
  and left out the cluster pods. With the real requests, two cases need a new node.
- Some numbers have no official value: the Azure NAT StandardV2 price, the meaning of the
  AKS meter "FreeTierInfrastructureCost", the Azure PostgreSQL minimum storage, the
  requests of several managed add-ons.
- The test egress of 104.4 GiB per month was used in the document without the calculation.

**Fix**
- `check-prices.py` logs each URL and uses a 120 s timeout. The next runs: 145 of 145 rows OK.
- Max pods read from `nodeadm/internal/kubelet/instance-info.jsonl` in the official
  awslabs/amazon-eks-ami repository; Organizations prices from the AWS Organizations FAQ
  ("offered at no additional charge").
- The region table is used: Azure test uses General Purpose; the document says that the API
  still lists Burstable.
- Pod requests read from the official charts and manifests (VPC CNI, CoreDNS,
  metrics-server, EBS CSI 2.70.0, Azure Disk CSI 1.36.0, Azure File CSI,
  cloud-provider-azure 1.37.6). Values that are not published stay ASSUMPTION 50 m / 64 Mi.
  The capacity check was run again: AKS prod main with one zone down needs 104.1 % CPU, and
  EKS prod tools with one node alone needs 107.8 % RAM, so the autoscaler adds a node.
  All other cases fit.
- Values without an official source are in the section "Not confirmed" with the next step.
- Test egress calculated: 125.0 KiB/s at 100 users x 8 h x 3600 s x 30.4167 days =
  104.4 GiB (ESTIMATE, from the test load ASSUMPTION of the Infrastructure Analysis Report).

**Points where the Infrastructure Analysis Report does not fit a provider** (report not
changed, taken into the Migration Cost Analysis):
1. Test network "1 zone": AWS needs subnets in 2 zones for EKS and the RDS subnet group.
2. Test "spot" for all groups: the AKS system pool cannot be spot.
3. Tools "2 vCPU, 4 GiB, general purpose": this is a compute-optimised ratio on both providers.
4. Test database "smallest burstable class": not available on Azure in Sweden Central.
5. "One NAT gateway per zone (3)": both providers offer one zone-redundant NAT.
6. Prometheus volume 35 GiB: billed as 64 GiB on Azure Premium SSD; Premium SSD v2 avoids it.
7. Provider pods "100 m / 200 Mi per node" and "5 DaemonSet pods": the real values are higher.
8. Tools pods: EKS also needs the AWS Load Balancer Controller; AKS needs no cluster autoscaler pod.
9. "Control plane: provider default": the AKS default is the Free tier without an SLA.

**Checks**
- Every price in the document found in the CSV files; every CSV row compared with a new
  read of the official source by `check-prices.py` (145 of 145 OK, 2026-12-28).
- Every calculation (capacity, reserves, monthly prices, savings, conversions) run with one
  Python script; every number of the document searched in the script output, the CSV files
  and the Infrastructure Analysis Report.
- All 105 public links in the document open (HTTP 200).
- Component names and sizes match sections 10.5 to 10.7 and 11 of the Infrastructure
  Analysis Report.
- `git status --porcelain app/`: empty. No private group numbers in the new files.
- `ruff check scripts/check-prices.py`: no errors.

**Review changes**
- Did:
  - Traffic between zones on Azure is 0. Source: the Azure update of 2024-05-21, "Azure will
    not charge for the data transfer across availability zones" (text read from the Azure
    updates feed). No newer update changes it. The bandwidth page lists no price between
    zones. The price API still lists 0.01 out and 0.01 in; these rows stay in the CSV,
    marked "NOT USED", plus a row for the official update. AWS stays at 0.01 per GB each way.
    The decision table has a new row with Azure as the better fit.
  - Peering in the same region checked: Azure 0.01 per GB egress and 0.01 per GB ingress
    (API; the page says "charged at both ends"); AWS 0.01 per GB in and out when the traffic
    crosses zones (VPC pricing page, new CSV row).
  - EKS prod tools with one zone down: the Cluster Autoscaler runs in this group. Decision:
    `priorityClassName: system-cluster-critical`, already the default of the official chart
    9.61.0. With it, the critical pods (autoscaler, CoreDNS, metrics-server, EBS controller,
    load balancer controller) use 43.0 % CPU and 53.7 % RAM of one c6i.large with the
    DaemonSets. The priority-0 tools pods miss 249 Mi and wait until the autoscaler adds a
    node. Alternative with price: m6i.large for tools, 16.06 more per month on-demand
    (10.61 reserved), 82.9 % CPU / 47.2 % RAM on one node. Both NOT TESTED.
  - The TODO in section 10 is replaced by a measurement:
    `docs/measurements/loki-chunks-20261228T122149Z.txt` (Prometheus, read only). 11 chunks
    in the 836 s at 1000 users, 1 chunk in the 236 s idle window. ESTIMATE with the daily
    profile: 18,950 object writes per month; S3 0.095, Blob LRS 0.095, Blob ZRS 0.118 per
    month. Index files and compaction add more. New CSV row: Blob Hot ZRS write 0.0625 per
    10,000.
  - Azure Burstable: "cannot be created" replaced by "the official region table marks it as
    not available, so this document does not plan with it".
  - B1s saving checked against 5.4 and 9.1: 3.94 per month. The OS disk (5.8072) and the IP
    (3.65) stay paid; this is now written in 6.4.
- Problem:
  - The Azure update page loads its text with a script; the HTML has no text.
  - `increase()` over the short windows gives extrapolated, non-whole numbers (11.15).
  - The end-of-section report swapped the AWS and Azure values for NAT, private endpoints
    and the managed VPN. The document and this log were correct. Two tables of the document
    (3.1 and 4.1) put Azure before AWS; the others put AWS first. Both now put AWS first:
    the columns were swapped with a script, which checked that every cell and number stayed
    the same (only the "same" in the TLS row of 3.1 moved to Azure).
  - The first link to the Cluster Autoscaler chart values gave 404 (wrong path in the repo).
- Fix:
  - The text is read from the official Azure updates feed
    (`https://www.microsoft.com/releasecommunications/api/v2/azure/...`); `check-prices.py`
    checks that URL.
  - The raw counter values at the window borders are used (76 - 65 = 11, 61 - 60 = 1).
  - The values were checked in the document and in this log: no swap.
  - Link corrected to `cluster-autoscaler/charts/cluster-autoscaler/values.yaml` at tag
    `cluster-autoscaler-chart-9.61.0`.
- Checks:
  - `check-prices.py`: 148 of 148 rows OK (2026-12-28).
  - Calculation script run again; the number check finds no untraced value (only
    definitions, versions, IP addresses and quotes). It found 379.0, corrected to 378.9.
  - All 114 links in the document open (HTTP 200). No TODO in the document.
  - `git status --porcelain app/ docs/infrastructure-analysis.md`: empty.

The Cloud Provider Comparison is done.

## Migration Cost Analysis

- Did:
  - New document `docs/migration-cost.md` (18 sections). Every cost table in it is made by
    `scripts/migration-cost.py` from the price CSV files and `docs/pricing/quantities.toml`.
    `python3 scripts/migration-cost.py --check docs/migration-cost.md` rebuilds every table
    and fails if one cell differs or a rule is broken.
  - New `docs/pricing/quantities.toml`: every quantity has a value, a label (MEASURED,
    ESTIMATE, ASSUMPTION, CALCULATED, PRICE) and a source. The script fails if a quantity
    has no label or no source, or is never used.
  - Three cases for both providers: A on-demand 24/7; B prod minimum nodes and prod database
    reserved for 1 year, test on spot, 24/7; C case B with test on only 10 h x 22 days.
    C is the decision case. C' is case C with the AKS system pool running all month,
    because Microsoft does not guarantee that a stopped cluster starts again when capacity
    is short.
  - Month 12, USD without VAT: A 1,903.96 / 1,993.41, B 1,414.86 / 1,509.92 to 1,568.43,
    C 1,339.65 / 1,228.62 to 1,287.13, C' 1,339.65 / 1,404.06 to 1,462.57 (AWS / Azure; the
    Azure range is the standby reservation, not confirmed; the higher value is used for
    the decision).
  - Decision: only the weights were fixed before the totals: 3-year cost 40 %, availability
    and SLA 20 %, operating effort 20 %, limits and unconfirmed items 10 %, support and cost
    tools 10 %. The scores were not fixed: after the first totals were visible, the Azure
    availability score was changed from 5 to 4 (each provider has one advantage) and the
    Azure operating effort score from 4 to 3. A difference below 0.05 is a tie.
    Case C: AWS 4.22, Azure 4.20, a tie, so the cost decides. Sensitivity with cost weights
    30 % and 50 %, for cases A, B and C', and with one score changed at a time.
  - Recommendation: Azure in case C (cheaper in the operating mode of the task), with the
    full AKS stop as the condition. If the stop test fails, AWS.
  - Support: AWS Business Support+ for the prod account only (design decision), Azure
    Standard. All 3 AWS accounts are shown as a second view.
  - One-time work: 156 h, 187.2 h with a 20 % reserve, low and high case. Hourly rate from
    Statistics Finland 13u6 (industry J, 2024) converted with the ECB rate.
  - Local server: Dell PowerEdge R720, purchase price unknown, so CapEx 0 (ASSUMPTION).
    Power 150 W and 495 W (ASSUMPTION), electricity price from Statistics Finland 13rb.
    Whole server and VM share (40 %) are shown. Monthly admin work is counted for both the
    local server and the cloud, separate from the cloud bill.
  - New price rows: AWS Compute Savings Plans 1 and 3 years, CloudWatch Logs, RDS Single-AZ (cost of
    HA), free items from the AWS pages; Azure savings plans 1 and 3 years, Blob ZRS read,
    Log Analytics, free items from the Azure pages. New file `docs/pricing/other-prices.csv`
    for Statistics Finland, the ECB rate and the domain price.
  - `scripts/check-prices.py` extended: AWS savings plan files, Statistics Finland (json-stat2
    query), ECB CSV, gzip pages, and retry with backoff on HTTP 429. For AWS savings plans
    it also checks that the plan of the rate code has the term of the row (for example
    3yrNoUpfront).
  - AWS test OS disks in case C: billed for 220 of 730 hours. Official AWS pages: a managed
    node group is an EC2 Auto Scaling group, reducing the desired count terminates nodes, a
    root volume attached at launch is deleted on termination by default. Azure OS disks stay
    at 730 hours (no official page found), and the daily image pull is counted on Azure as
    well, as a conservative value.
- Problem:
  - The support line first counted Business Support+ for all 3 AWS accounts, and the scores
    of the first decision table were changed after the totals were visible, while the text
    said the method was fixed before.
  - The full price check stopped with HTTP 429 (too many requests) from the Azure price API.
  - The domain registrar page is always sent gzip-compressed, so the text check found nothing.
  - Some match texts were not found on the AWS pages, because the pages use the full service
    names.
  - Two tables put Azure before AWS.
  - The first budget proposal (950) was below the case C total plus usage changes.
- Fix:
  - Support for the prod account only in the decision, all 3 accounts as a second view. The
    method text now says that only the weights were fixed, and names both score changes.
  - `get()` waits for Retry-After or 5 x 2^n seconds and tries up to 6 times.
  - `page_text()` decompresses gzip answers.
  - The match texts use the exact wording of the pages.
  - The script sorts all rows AWS first, and `--check` fails if Azure comes first.
  - The budgets use 10 % headroom, rounded up to 50 USD.
- Checks:
  - `check-prices.py` on all four CSV files: 201 of 201 rows OK (2026-12-28).
  - `migration-cost.py --check`: 48 of 48 blocks identical, 0 failed checks. A test with one
    changed number (the check fails as it should), an independent recalculation of the 5
    biggest lines per provider (all 10 match), `ruff check scripts/`, Mermaid render with
    mmdc offline (3 diagrams), no TODO, `git status` empty for `app/`,
    `docs/infrastructure-analysis.md` and `docs/cloud-comparison.md`.

- Did (EUR values):
  - Three new generated tables in `docs/migration-cost.md`: the cases A, B, C and C' in EUR
    per month (section 1), the 3-year totals of case C and the one-time work in USD and EUR
    (section 1), and the monthly budgets in EUR (section 14.3).
  - EUR = USD total / 1.0695, the ECB reference rate of 2026-12-24 that was already in
    `docs/pricing/other-prices.csv`. No new rate. All calculations stay in USD.
  - Section 2 explains the currency; section 11 lists the exchange rate as an uncertainty
    that changes both providers in the same way.
- Problem:
  - None. The budgets in EUR are not round numbers, because they are converted from the
    USD budgets.
- Fix:
  - The text says that the budgets are set in USD, because the calculation is in USD.
- Checks:
  - `migration-cost.py --check`: 51 of 51 blocks identical, 0 failed checks. The 48 existing
    blocks and the 3 diagrams are unchanged; only text and the 3 new blocks were added.
  - `ruff check scripts/`: clean. `git status` empty for `app/`,
    `docs/infrastructure-analysis.md` and `docs/cloud-comparison.md`.

The Migration Cost Analysis is done.

## Risk Assessment & Management Plan

- Did:
  - `docs/risk-management.md`: risk register with 21 risks (likelihood x impact, prevention,
    reaction, sign and role for each), budgets and alerts with the implementation for both
    providers, reservations in the cost data, monitoring and cost tracking, Grafana Alerting
    for the cloud design, free tier, tagging, cleanup of images, disks, IPs and snapshots, the
    test schedule with start and stop order, right-sizing, scaling criteria, 14 cloud tests
    with pass values, migration steps with go / no-go points, cutover and rollback, security
    risks compared with on-premises.
  - `scripts/migration-cost.py` makes two new blocks for this plan: the first-month prod
    budget and the hosted runner minutes. `--check` takes several documents; each document
    holds its own blocks.
  - `docs/pricing/quantities.toml`: 5 new ASSUMPTIONS for the runner jobs (minutes per start,
    check and stop job, failed starts per month, retries per failed start).
  - `docs/migration-cost.md`: the uncertainty rows now point to "[CC] 13, point N" (the
    old "[CC] 13.N" did not exist as sections), and 8.3 says that the schedule jobs log in
    with a short-lived OIDC token, with a pointer to this plan for the minutes.
- Problem:
  - [MC] calculates case C with the reservations from month 1, but they are bought after 1
    month of data, so the first prod month costs 315.72 (AWS) or 322.62 (Azure) more than
    the normal prod budget allows.
  - [MC] 8.3 counts 44 hosted runner minutes; with a daily stop job, a check job and retries
    there are more.
  - The new budget block first used the GitLab price rows inside the [MC] sources block, so
    an [MC] block changed.
  - Azure budgets use actual cost, not amortized cost; an upfront reservation would trigger
    the monthly budget in the month of purchase.
  - An ECR lifecycle policy cannot read the prod values file and ECR has no image lock; ACR
    retention and `acr purge` are in preview.
  - A stopped AKS cluster cannot list its PersistentVolumes, so a disk cleanup could delete
    the volumes of stopped test.
  - The local setup uses nip.io in a home network, so public DNS cannot point back to it for
    a rollback.
  - No official list page of the Finnish public holidays was found. Not found on the official
    pages either: whether AWS reservation sharing is on by default and the price of Cost
    Anomaly Detection monitors.
- Fix:
  - A generated first-month prod budget (1,600 AWS, 1,400 Azure, same rule as [MC] 14.3); the
    normal budget from month 2.
  - A generated runner table: 156.83 minutes per month, still inside the 400 free minutes,
    cost 0.
  - The two new blocks are made after all [MC] blocks, so the [MC] blocks stay identical.
  - Azure reservations paid monthly; amortized cost read in Cost Analysis. AWS prod budget with
    `UseAmortized`.
  - A `prod-<commit>` tag at promotion with a priority 1 ECR rule; on Azure a weekly job with
    generally available CLI commands and an image lock on prod tags.
  - The disk report skips every disk of a stopped cluster and makes a snapshot before a
    manual delete.
  - Rollback described as fix forward and restore, with a write stop before the final
    `pg_dump` and the steps to copy new accounts back if a public rollback path is built.
  - The holiday file is filled manually every December; the facts not found are marked NOT
    CONFIRMED.
- Checks:
  - `migration-cost.py --check docs/migration-cost.md docs/risk-management.md`: 51 of 51 and
    2 of 2 blocks identical, 0 failed checks. `ruff check scripts/`: clean.
  - Every quote of an official page in the plan was compared with the page text by a script
    (2026-12-28); three quotes were corrected to the exact wording and page.
  - Mermaid render with mmdc offline (3 diagrams); link check; no TODO; `git status` empty for
    `app/`, `docs/infrastructure-analysis.md` and `docs/cloud-comparison.md`.

- Did (review fixes):
  - Wrong test ids corrected (R02 and section 5.3 point to T14, the cost check; R15 to T13,
    the security test). A script printed every T01 to T14 and R01 to R21 reference next to the
    title of the test or risk; the list was read and no other reference was wrong.
  - The summary names the highest risks as in the register: R03 (16), R10 (12) and the four
    risks with score 10 (R05, R13, R15, R16); R01 (9) as the risk that decides the provider.
  - Section 5.2: a No Upfront reservation is a recurring monthly RI fee, added on the day of
    purchase and on the first day of each billing period (AWS Data Exports page, read on
    2026-12-28). In an actual or unblended view the fees of prod, 623.06 USD (49.8 % of the
    budget), are on day 1, so an early 50 % alert is normal. The same for the Azure monthly
    payment: 457.75 USD (43.6 %) on the anniversary date.
  - Section 8.1: `buildcache` is overwritten by the pipeline, so it cannot be immutable. ECR
    has the mode `IMMUTABLE_WITH_EXCLUSION` with a wildcard filter, so only `buildcache` stays
    mutable; a separate cache repository is the fallback. ACR tags are mutable by default:
    release tags are locked with `--write-enabled false`, `buildcache` is not; the cleanup
    unlocks a tag before it deletes it.
  - Section 8.3: the jobs read the state first (RDS `available` / `stopped`, AKS `powerState`
    `Running` / `Stopped`, Azure PostgreSQL `Ready` / `Stopped`) and send a stop or start
    only when it is needed.
  - Section 8.4: what is lost and what stays when the AKS test cluster is made again.
  - Private review answers: the reason for the larger Azure saving from the test stop, and
    the note that 50.3 % is measured use, not requests (AKS pods wait for a new node).
- Problem:
  - The first text said that unblended cost shows the No Upfront fee every hour, and that
    a second stop of a stopped server does nothing. Neither was taken from an official page.
  - The same ECR page also still says "Tag immutability affects all tags".
- Fix:
  - Both texts were replaced with the official billing rule and a state check.
  - The plan names the separate cache repository as the fallback, in case the exclusion mode is
    refused.
  - The two fee sums were checked with a script: 623.06 and 457.75.

The Risk Assessment & Management Plan is done.

## README and review preparation

- Did:
  - `README.md`: goal, result in short (case C: AWS 1,339.65, Azure 1,287.13 USD per month;
    Azure recommended, AWS if the full AKS stop fails), links to the four documents,
    repository structure, a reviewer path to run the application, the load test and the cost
    calculation again, limits, and a table of all 47 review criteria with document and
    section.
  - Reviewer path: an own minikube profile `cloud-cartographer-review` and an own kubeconfig
    file `~/.kube/cloud-cartographer-review` in every command, so no other cluster is touched;
    minikube v1.39.0, Kubernetes v1.37.0, kubectl v1.37.4, Helm v4.3.3; images built from
    `app/` inside the cluster; the Ingress reached through a port forward; a cleanup command.
- Problem:
  - The chart pulls from the private GitLab registry with a pull secret, and the fixed host
    is a home network address.
  - `scripts/install-monitoring.sh` and `scripts/install-argocd.sh` call ssh for the VM's disk
    space and use fixed `*.192.168.0.122.nip.io` names.
  - `scripts/setup-cluster.sh` installs the newest tools and does not pin Kubernetes.
  - The laptop's WSL has no Docker Engine, so the path could not be run.
- Fix:
  - Helm overrides for the local images, `imagePullSecrets=null` and the host
    `app.127.0.0.1.nip.io` (checked offline with `helm template` and `kubeconform -strict`).
  - The README says what each script needs: `create-secrets.sh` only kubectl; the ssh call of
    `install-monitoring.sh` only prints a WARNING; the UIs are opened with port forwards.
    ArgoCD and the pipeline are left out of the path, because they need the GitLab project.
  - `setup-cluster.sh` is left as it is; the README pins the versions in the reviewer path
    and names the gap under "Limits".
  - Every reviewer command is marked NOT TESTED until it has been run.
- Checks:
  - All 47 criteria have a row; every referenced section exists (script). Links checked;
    no TODO; `git status` empty for `app/`, `docs/infrastructure-analysis.md` and
    `docs/cloud-comparison.md`.
