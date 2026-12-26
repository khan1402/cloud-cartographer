# Build log - Cloud Cartographer

What was built in each group, the decisions, and the problems met.
Format per item: **Did** / **Problem** / **Fix**.

Groups:
- Group 0 - VM and local cluster
- Group 1 - Sample application on Kubernetes
- Group 2 - Monitoring and logging
- Group 3 - CI/CD (GitLab, registry, ArgoCD)
- Group 4 - Load test and measurements

---

## Group 0 - VM and local cluster (done)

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

**Problem** - none recorded for this group.

---

## Group 1 - Sample application on Kubernetes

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
- The application is installed with plain Helm in this group. ArgoCD takes
  over in Group 3.

**Decisions**
- PostgreSQL keeps all default settings (also `max_connections=100`), so the
  measurements in Group 4 show the normal behaviour.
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
  Postgres exporter (Group 2) and admin logins are blocked too.
- When the database fails, `/api/session` returns 200 with an empty user and
  `/api/login` returns 401. The smoke test therefore checks the email in the
  session answer, not only the status code.
- The cookie Domain is set to the full URL (`CLIENT_URL`), so browsers reject
  that cookie. No effect: the frontend saves the token from the JSON answer
  in its own cookie.
- Every probe request on `/api/ping` writes one line to the backend log
  (request logger). Relevant for the log volume in Groups 2 and 4.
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

## Group 2 - Monitoring and logging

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
  `tools.yaml` now holds only the ArgoCD Ingress, applied in Group 3.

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

## Group 3 - CI/CD (GitLab, registry, ArgoCD)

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
