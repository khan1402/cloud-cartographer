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
