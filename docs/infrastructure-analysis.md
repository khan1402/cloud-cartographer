<!--
docs/infrastructure-analysis.md - Infrastructure Analysis Report of Cloud Cartographer.
What: measured resource use of the local setup, dependency and data flow maps, security
requirements and the provider-neutral target specification for test, prod and shared.
Read it in GitLab, Gitea or GitHub: the diagrams are Mermaid and render there.
-->

# Infrastructure Analysis Report

Sample application (React frontend, Go backend, PostgreSQL) with its monitoring stack and
CI/CD, measured on a local Kubernetes cluster. This report is the base for the provider
comparison, the cost analysis and the risk plan.

Labels used for every number:
- **MEASURED**: read from a file in `docs/measurements/` (named in each table).
- **ESTIMATE**: calculated from measured values; the calculation is shown.
- **ASSUMPTION**: chosen value; the reason is given, and an official source for tools that
  were not measured.

Main sources (short names used in the tables):
- **[LT]** `docs/measurements/loadtest-20261227T191339Z-run-summary.md` (the valid load test)
- **[LTQ]** `docs/measurements/loadtest-20261227T191339Z-run/collected-queries.json` (raw query results of [LT])
- **[DISK]** `docs/measurements/loadtest-20261227T191339Z-run/disk-start.txt`, `disk-end.txt`, `disk-later.txt`
- **[CIJOB]** `docs/measurements/ci-job-usage-20261227T092959Z.txt`
- **[CICOLD]** `docs/measurements/cicd-traffic-20261226T105634Z-cold-pipeline.txt`
- **[DEPCOLD]** `docs/measurements/cicd-traffic-20261226T111856Z-cold-deploy.txt`
- **[CIWARM]** `docs/measurements/cicd-traffic-20261226T201058Z-warm-redeploy.txt`
- **[LAYERS]** `docs/measurements/code-change-estimate-20261226T201812Z.txt`
- **[ACC]** `docs/measurements/loadtest-accounts-20261227T092948Z.txt`
- **[SERIES]** `docs/measurements/prometheus-series-20261228T103053Z.txt`
- **[PSTOR]** `docs/measurements/prometheus-storage-20261228T105018Z.txt` (Prometheus WAL, blocks and head chunks)
- **[LOG]** `docs/build-log.md` (decisions, problems and results of each part of the project)

Not used anywhere in this report: the trial run (`loadtest-20261227T093231Z-trial`) and the
run `loadtest-20261227T175636Z-run` (limited by the Wi-Fi and the VM nginx, see [LOG]).

All calculations were checked with a script. Sizes: 1 KiB = 1024 B, 1 MiB = 1024 KiB,
1 GiB = 1024 MiB. CPU: 1000 millicores (m) = 1 core = 1 vCPU.

---

## 1. Summary

- At 1000 simultaneous users the application passed: 348,580 requests, 0 failures, login
  p95 0.214 s on the server, no limit reached (MEASURED, [LT]).
- The backend is the component that needs the most resources: 3316.9 m average and
  3559.1 m peak at 1000 users, about 0.2 CPU seconds per login (bcrypt). Its CPU grows in a
  straight line with the logins (MEASURED and ESTIMATE, section 6).
- External traffic at 1000 users: about 1256 KiB/s out (ESTIMATE, pod counters) and
  148.4 KiB/s in. 97.2 % of the response bodies is one uncompressed JavaScript file
  (MEASURED, section 8).
- The database is small and quiet: 87.058 transactions/s, at most 4 connections (`ps`; the
  exporter saw 5 once), 7.46 MiB of data (MEASURED, [LT]). The risks are in the code: a connection leak at each register
  request, a superuser login and `sslmode=disable` (section 6 and 9).
- Prod target: 3 zones, 3 node groups with autoscaling, managed PostgreSQL with a standby
  in a second zone, prod holds 1000 users with one zone down (section 10 and 11).

---

## 2. Current infrastructure

- Proxmox VM "cloud-cartographer": 16 vCPU, 128 GB RAM, 40 GB disk ([LOG], section VM and local cluster).
- Single-node Minikube (Docker driver), Kubernetes v1.37.0, containerd 2.3.4, addons
  ingress and metrics-server ([LOG], sections VM and local cluster, Monitoring and logging).
- nginx on the VM forwards ports 80, 443 and 8443 to the Minikube node (TCP).
- Web UIs and the application through the Ingress at `<tool>.192.168.0.122.nip.io`, HTTP only.

| namespace | component | version / image | replicas | storage |
|---|---|---|---|---|
| sample-app | frontend (nginx with the React build) | own image, base `nginx:1.27-alpine3.21` | 1 | - |
| sample-app | backend (Go, Fiber, pgx v4.18.2, golang-migrate v4.18.1) | own image, base `alpine:3.21` | 1 | - |
| sample-app | PostgreSQL 17 (StatefulSet) | `postgres:17-alpine3.21` | 1 | 2Gi volume |
| ingress-nginx | ingress-nginx controller (Minikube addon) | v1.15.1 | 1 | - |
| monitoring | Prometheus, Operator, kube-state-metrics, node-exporter (kube-prometheus-stack 96.9.5) | Prometheus v3.17.0 | 1 each | 10Gi, retention 30d / 8GB |
| monitoring | Grafana | 13.4.1 | 1 | 1Gi |
| monitoring | Loki (monolithic, filesystem) | 3.7.11 | 1 | 5Gi |
| monitoring | Alloy (DaemonSet) | v1.23.0 | 1 per node | - |
| monitoring | Postgres exporter | v0.21.1 | 1 | - |
| argocd | ArgoCD (chart 10.20.14) | v3.6.7 | 1 per part | - |
| gitlab-runner | GitLab runner manager (chart 0.96.0), Kubernetes executor | runner 19.7.0 helper | 1 | - |
| gitlab-runner-jobs | CI job pods, rootless BuildKit | `moby/buildkit:v0.35.2-rootless` | 1 at a time | emptyDir up to 6Gi |

Sources: `charts/sample-app/`, `manifests/`, `argocd/`, `.gitlab-ci.yml`, [LOG] sections Sample application on Kubernetes, Monitoring and logging, CI/CD.

Git and CI/CD: GitLab.com is the source of truth. The pipeline lints the chart, builds both
images, pushes them to the GitLab registry and commits the new image tags. ArgoCD deploys
from Git. The pipeline never runs kubectl or helm.

---

## 3. Method of metric collection

### 3.1 Tools

| what | tool | how often | where it is stored |
|---|---|---|---|
| CPU, RAM, network, disk per container | cAdvisor in the kubelet, scraped by Prometheus | 15 s | Prometheus |
| node CPU, RAM, disk, network, pressure | node-exporter | 15 s | Prometheus |
| object state (pods, requests, jobs) | kube-state-metrics | 15 s | Prometheus |
| database (transactions, rows, connections, size) | Prometheus Postgres exporter, own role `postgres_exporter` | 15 s | Prometheus |
| HTTP requests: path, status, bytes, server times | ingress access log, read by Alloy | each request | Loki |
| application and system logs | Alloy (DaemonSet) reads `/var/log/pods` | continuous | Loki |
| load and client times | Locust 2.48.0, 4 worker processes, on carto-vm outside the Minikube container | each request | CSV files |
| node container CPU, throttling, RAM | sampler of `run-loadtest.sh`: cgroup files of the Minikube container | 15 s | `node-cpu-sampler.csv` |
| database connections | sampler of `run-loadtest.sh`: `ps` in the postgres container (works also when all connections are used), SQL values when possible | 15 s | `db-sampler.csv` |
| Locust's own CPU and RAM | sampler in the Locust file (psutil) | 5 s | `loadgen-sampler.csv` |
| CI job traffic | eth0 counters of each job pod, printed in `after_script` | per job | job log, [CICOLD], [CIWARM] |
| image pulls | kubelet "Pulled" events | per pull | [CICOLD], [DEPCOLD], [CIWARM] |
| volume sizes | `du -sb` on the Minikube node, `df` on the VM | start, end, 2 h later | [DISK] |

Every query, with its time and raw result, is in [LTQ]. The collector
`scripts/collect-loadtest-results.py` turns them into [LT].

### 3.2 Load profile and user model

- Profile (`loadtest/locustfile.py`, profile "short"): hold times idle 300 s, 100 users
  300 s, 500 users 300 s, 1000 users 900 s, cooldown 300 s, each after its ramp-up. Run on
  2026-12-27, 19:13:42 to 19:52:20 UTC (MEASURED, [LT] "Phases").
- One user = one browser: a visit is the start page, a login, 3 reloads of the session page
  and a logout. Think time 5 to 15 s. 30 % new visitors load the static files. One canary
  calls `/api/ping` once per second.
- The 50 test accounts exist before the run. The test sends no register requests, because
  each register request leaks one database connection ([ACC]).

### 3.3 Definitions

- **Window**: one load step, from 60 s after the target users are reached to 5 s before the
  step ends. Window lengths: 236 s at 100 users, 235 s at 500 users, 836 s at 1000 users
  ([LT] "Phases").
- **Average**: `avg_over_time((rate(x[1m]))[window:15s])`, the mean of the 1-minute rates.
- **Peak**: `max_over_time` of the same expression, the highest 1-minute average.
- **RAM**: working set (`container_memory_working_set_bytes`), average and highest of the
  15 s samples.
- **PASS** of a step: p95 of `upstream_response_time` per path at most 2 s for `/api/login`
  and 1 s for other paths, and failures below 1 %.

### 3.4 Limits of the method

- One run. Each step was measured once.
- One node. Traffic between nodes and zones, and between several replicas, is not measured.
- HTTP only. The CPU cost of TLS is not measured.
- Locust runs on the same VM. Its CPU and RAM are in the VM values of node-exporter, but not
  in the pod values or in the node container values. Locust used 0.445 cores average and
  0.504 cores peak at 1000 users (MEASURED, [LT] "Load generator").
- No CPU limits on any pod, so the real peaks are visible. Memory limits exist.
- Disk I/O per container: cAdvisor has no series for a container without block-device I/O
  ("no series"). The local volumes are hostPath folders. The disk table of the VM device
  is more useful ([LOG], section Monitoring and logging).
- Database latency is the server's active time per transaction. It is not the time the
  backend waits.

---

## 4. Resource use per component

Source of all tables in this section: [LT], section "CPU, RAM, network and disk per
component" and "Node". MEASURED. Values are average / peak in the window of each step.

### 4.1 CPU (millicores)

| component | idle | 100 users | 500 users | 1000 users |
|---|---|---|---|---|
| frontend | 0.2 / 0.2 | 6.6 / 7.6 | 31.0 / 31.9 | 55.2 / 59.2 |
| backend | 2.6 / 2.7 | 340.3 / 468.2 | 1733.2 / 1833.3 | 3316.9 / 3559.1 |
| postgres | 64.4 / 69.1 | 67.6 / 75.0 | 79.7 / 84.1 | 109.1 / 119.1 |
| ingress-nginx | 6.8 / 7.4 | 37.4 / 41.9 | 148.8 / 154.4 | 271.9 / 286.2 |
| prometheus | 84.7 / 98.7 | 85.6 / 100.8 | 87.2 / 97.6 | 81.0 / 94.6 |
| grafana | 44.3 / 51.1 | 44.2 / 52.1 | 43.2 / 49.7 | 41.4 / 49.9 |
| loki | 24.4 / 26.9 | 27.6 / 29.7 | 32.9 / 35.7 | 37.7 / 43.4 |
| alloy | 55.2 / 59.0 | 61.5 / 66.7 | 90.5 / 95.1 | 115.9 / 122.7 |
| postgres-exporter | 6.1 / 7.6 | 6.1 / 7.2 | 6.1 / 7.8 | 5.9 / 8.0 |
| other monitoring (operator, kube-state-metrics, node-exporter) | 20.4 / 22.4 | 20.0 / 22.5 | 20.5 / 23.0 | 18.9 / 22.9 |
| gitlab-runner manager | 14.8 / 23.1 | 13.2 / 21.9 | 12.9 / 17.3 | 12.8 / 22.9 |
| argocd (all parts) | 23.3 / 27.7 | 32.2 / 90.7 | 31.3 / 84.8 | 26.1 / 86.0 |
| coredns | 6.6 / 7.6 | 6.7 / 7.7 | 7.0 / 7.4 | 8.2 / 9.3 |
| kube-apiserver | 166.2 / 193.7 | 166.7 / 210.1 | 169.2 / 231.6 | 152.7 / 198.0 |
| etcd | 66.8 / 69.5 | 65.3 / 73.0 | 64.9 / 70.0 | 62.0 / 71.1 |

No CI job ran during the load test ([LT]: "no job running" in every step). CI jobs are in 4.4.

### 4.2 RAM (MiB, working set)

| component | idle | 100 users | 500 users | 1000 users |
|---|---|---|---|---|
| frontend | 4.0 / 4.0 | 4.1 / 4.2 | 4.2 / 4.2 | 4.2 / 4.7 |
| backend | 2.4 / 2.6 | 7.7 / 7.9 | 8.5 / 8.9 | 9.6 / 10.2 |
| postgres | 39.1 / 43.0 | 42.1 / 42.3 | 42.4 / 46.8 | 42.2 / 44.2 |
| ingress-nginx | 223.1 / 223.4 | 223.6 / 223.9 | 225.1 / 225.6 | 226.6 / 227.3 |
| prometheus | 323.6 / 325.1 | 318.8 / 320.7 | 315.6 / 319.3 | 309.5 / 315.7 |
| grafana | 560.8 / 561.0 | 560.8 / 560.9 | 560.8 / 560.9 | 560.6 / 560.8 |
| loki | 96.2 / 105.3 | 111.4 / 117.1 | 139.0 / 143.0 | 162.5 / 176.6 |
| alloy | 101.9 / 102.1 | 98.8 / 102.0 | 97.2 / 97.5 | 96.3 / 96.5 |
| postgres-exporter | 11.6 / 12.3 | 11.4 / 12.2 | 11.1 / 11.9 | 11.4 / 12.4 |
| other monitoring | 63.2 / 65.0 | 63.0 / 65.0 | 63.3 / 64.4 | 62.9 / 64.9 |
| gitlab-runner manager | 97.2 / 97.3 | 97.3 / 97.6 | 97.3 / 97.4 | 97.4 / 101.7 |
| argocd (all parts) | 231.1 / 237.9 | 252.8 / 260.2 | 228.8 / 248.9 | 229.3 / 261.8 |
| coredns | 23.2 / 23.5 | 24.6 / 24.8 | 24.2 / 25.6 | 24.3 / 26.1 |
| kube-apiserver | 709.2 / 717.2 | 715.2 / 716.3 | 701.3 / 716.5 | 690.9 / 730.0 |
| etcd | 89.3 / 91.7 | 87.8 / 91.7 | 87.3 / 92.5 | 87.0 / 93.1 |

The application uses little RAM: the backend 10.2 MiB at peak. Grafana (560.8 MiB with its
sidecar) and Prometheus (315.7 MiB) use the most RAM.

### 4.3 Network per component (KiB/s)

These counters include every connection of the pod (internal and external). Section 8
separates them.

| component | in, idle | in, 1000 users | out, idle | out, 1000 users |
|---|---|---|---|---|
| frontend | 0.1 / 0.1 | 96.4 / 101.3 | 0.3 / 0.4 | 1179.6 / 1301.2 |
| backend | 0.6 / 0.6 | 139.5 / 143.6 | 0.4 / 0.4 | 73.0 / 75.4 |
| postgres | 0.6 / 0.8 | 13.1 / 13.8 | 3.5 / 4.8 | 36.2 / 38.4 |
| ingress-nginx | 1.0 / 1.1 | 1388.0 / 1545.2 | 1.0 / 1.0 | 1455.7 / 1614.8 |
| prometheus | 66.6 / 77.7 | 67.5 / 83.3 | 1.9 / 2.1 | 1.9 / 2.2 |
| grafana | 11.7 / 18.6 | 13.4 / 24.8 | 3.6 / 4.1 | 3.5 / 4.4 |
| loki | 1.1 / 1.2 | 24.9 / 25.8 | 2.4 / 3.1 | 2.6 / 3.4 |
| alloy | 0.2 / 0.2 | 0.3 / 0.4 | 1.5 / 1.7 | 25.2 / 26.4 |
| postgres-exporter | 4.1 / 4.9 | 4.0 / 5.2 | 2.0 / 2.3 | 1.9 / 2.4 |
| other monitoring | 1.3 / 1.6 | 1.3 / 1.7 | 28.5 / 32.2 | 28.0 / 36.4 |
| gitlab-runner manager | 0.2 / 0.4 | 0.2 / 0.6 | 0.1 / 0.2 | 0.1 / 0.3 |
| argocd | 2.4 / 4.3 | 6.9 / 80.3 | 1.2 / 1.9 | 1.5 / 4.9 |
| coredns | 0.4 / 0.4 | 0.5 / 0.6 | 0.6 / 0.7 | 1.0 / 1.2 |

kube-apiserver and etcd use the host network: no per-pod counters. The 100 and 500 user
values are in [LT].

### 4.4 CI jobs

Source: [CIJOB] (Prometheus raw samples per job pod) and job durations from [LOG],
section CI/CD. MEASURED. The CPU of a short job is a lower limit (the last seconds after the last
scrape are missing).

| job | cold run: duration, avg cores, peak cores, RAM peak | warm run: duration, avg cores, peak cores, RAM peak |
|---|---|---|
| lint-chart | 25 s, 0.205, 0.270, 69.9 MiB | 19 s, 0.284, 0.211, 90.4 MiB |
| build-backend | 147 s, 1.458, 5.261, 473.8 MiB | 23 s, 0.241, 0.217, 94.1 MiB |
| build-frontend | 203 s, 1.209, 2.144, 908.8 MiB | 19 s, 0.250, 0.182, 15.5 MiB |
| update-image-tags | 16 s, 0.269, 0.162, 24.4 MiB | 12 s, 0.347, 0.127, 28.2 MiB |

- Cold = first run, empty build cache (2026-12-26 10:56 UTC). Warm = no code change, cache
  hit (2026-12-26 20:10 UTC). Peak cores are the build container only; average cores and
  RAM peak are all containers of the pod.
- Cold pipeline: 391 s of job time. Warm pipeline: 73 s.
- The runner allows 1 job at a time (`concurrent: 1`). A job requests 500m and 1Gi, limit
  4Gi, no CPU limit (`manifests/gitlab-runner/gitlab-runner-values.yaml`).

### 4.5 Node and VM

Source: [LT] "Node". MEASURED. Node container = the Minikube node with all pods and
Kubernetes services. VM values include Locust.

| average / peak | idle | 100 users | 500 users | 1000 users |
|---|---|---|---|---|
| node container CPU (cores) | 1.149 / 1.180 | 1.581 / 1.616 | 3.267 / 3.328 | 5.188 / 5.328 |
| node container CPU (of 16 cores) | 7.18 % / 7.37 % | 9.88 % / 10.10 % | 20.42 % / 20.80 % | 32.43 % / 33.30 % |
| node container RAM (MiB) | 3316.7 / 3351.2 | 3352.5 / 3367.6 | 3342.2 / 3381.4 | 3353.4 / 3424.7 |
| VM CPU busy (cores, incl. Locust) | 1.209 / 1.249 | 1.772 / 1.903 | 3.775 / 3.909 | 5.879 / 6.041 |
| VM RAM used (MiB) | 4435.0 / 4468.8 | 4483.4 / 4505.3 | 4500.2 / 4532.5 | 4539.8 / 4600.3 |
| CPU pressure (share of time waiting) | 0.012 / 0.013 | 0.013 / 0.014 | 0.016 / 0.017 | 0.026 / 0.029 |
| memory and I/O pressure | 0 | 0 | 0 | 0 |

The node container had no CPU quota and no throttling (0.00 % in every step).

---

## 5. Storage growth, disk I/O and database

### 5.1 Disk I/O

Source: [LT] "Node", device sda of the VM, and the per-component disk tables. MEASURED.

| average / peak | idle | 100 users | 500 users | 1000 users |
|---|---|---|---|---|
| write (KiB/s) | 132.9 / 149.4 | 161.5 / 178.9 | 288.7 / 322.8 | 451.2 / 505.0 |
| write operations/s | 19.025 / 20.800 | 18.541 / 19.800 | 18.369 / 19.489 | 18.971 / 20.844 |
| read (KiB/s) | 3.8 / 12.6 | 2.7 / 6.4 | 1.2 / 3.5 | 0.9 / 6.9 |
| busy (share of time) | 0.017 / 0.018 | 0.018 / 0.019 | 0.017 / 0.019 | 0.018 / 0.021 |

- The I/O pattern is small writes, almost no reads. The disk was busy less than 3 % of the
  time.
- The writers at 1000 users (average / peak KiB/s, [LT]): Loki 156.4 / 243.6, etcd
  28.5 / 32.9, Prometheus 19.2 / 26.0, Alloy 1.6 / 1.9 (its position file) and Grafana
  0.8 / 1.5. All other components wrote 0.0 KiB/s, and the backend has no series in the
  first three steps.
- PostgreSQL wrote 0.0 KiB/s: the test only reads (WAL 0 B/s, [LT] "Database").

### 5.2 Volume sizes

Source: [DISK], `du -sb` on the Minikube node. MEASURED.

| volume | 19:13:39 UTC (start) | 19:52:42 UTC (end) | 22:18:30 UTC (2 h later) |
|---|---|---|---|
| Prometheus | 450,922,591 B | 499,935,109 B | 692,282,273 B |
| Loki | 11,245,937 B | 51,511,428 B | 28,721,347 B |
| Grafana | 58,101,036 B | 58,101,036 B | 58,101,036 B |
| PostgreSQL | 40,625,876 B | 40,625,876 B | 40,625,876 B |

- VM disk used: 13,627,064,320 B (33 %) at the start, 13,994,217,472 B (34 %) later.
- Loki shrinks after the end: the compactor removes data that was written twice. For this
  reason the compression ratio uses the later size.
- Prometheus grew by 241,359,682 B in 3 h 4 min 51 s (78.3 MB/h). Taken in a straight line,
  that is 52.5 GiB in 30 days. This is not the long-term growth. Most of it was the
  write-ahead log (WAL), which is cut back again ([PSTOR], MEASURED with read-only queries on
  2026-12-28):

| time (UTC) | WAL | blocks | head chunks | sum |
|---|---|---|---|---|
| 2026-12-27 19:00 | 264,431,144 B | 154,645,667 B | 39,306,349 B | 458,383,160 B |
| 2026-12-27 22:00 | 422,789,585 B | 206,569,874 B | 39,176,022 B | 668,535,481 B |
| 2026-12-28 10:30 | 139,500,712 B | 229,204,671 B | 4,194,281 B | 372,899,664 B |

  - The sum follows the volume: 458,383,160 B at 19:00 against 450,922,591 B (du) at 19:13,
    668,535,481 B at 22:00 against 692,282,273 B at 22:18.
  - From 19:30 to 22:00 the WAL grew by 157,089,246 B, the blocks by 29,024,129 B (one
    2-hour block) and the head chunks by 14,685,657 B.
  - The WAL holds the newest raw data. The official documentation: "Write-ahead log files are
    stored in the `wal` directory in 128MB segments. These files contain raw data that has not
    yet been compacted; thus they are significantly larger than regular block files.
    Prometheus will retain a minimum of three write-ahead log files."
    (https://prometheus.io/docs/prometheus/latest/storage/, checked 2026-12-28). The highest
    WAL size in 3 days was 448,907,561 B, about 3.34 segments of 128 MiB. After the restart on
    2026-12-28 09:40 UTC it was 108,483,442 B.
  - The long-term data are the blocks. They hold 187,373,095 samples in 229,204,671 B:
    1.223 B per sample, index included (the 0.87 B in [LOG], section CI/CD, was the chunk data without the
    index). The documentation gives "an average of only 1-2 bytes per sample".
  - So the size of Prometheus = blocks (grow with retention) + WAL and head chunks (limited,
    at most 448,907,561 B + 45,461,477 B measured).

### 5.3 Growth per month and per retention

Source: [LT] "Growth rates and monthly volumes" and [LOG], section Load test and performance baseline, "Live results".
Daily profile = 8 h at 1000 users and 16 h at 100 users per day. Upper bound = 24 h at 1000
users. Both are ASSUMPTIONS (`loadtest/growth-inputs.toml`). One month = 730 h.

| item | daily profile | upper bound | basis |
|---|---|---|---|
| Prometheus blocks, kept 30 days | 9.14 GiB | 9.14 GiB | ESTIMATE 3096 samples/s x 1.223 B/sample x 30 days ([PSTOR]); plus WAL and head chunks, peak 0.46 GiB, so 9.60 GiB on disk |
| sample-app logs, uncompressed per month | 40.14 GiB | 100.16 GiB | ESTIMATE [LT] |
| sample-app logs, stored, kept 365 days | 52.50 GiB | 131.01 GiB | ESTIMATE: kept uncompressed x 0.109 |
| other logs (incl. ingress access log), stored, kept 30 days | 9.58 GiB | 23.74 GiB | ESTIMATE: kept uncompressed x 0.109 |
| all logs, stored | 62.08 GiB | 154.75 GiB | ESTIMATE [LOG] |
| database | 996.09 KiB per month (5000 new accounts x 204.0 B) | same | ESTIMATE [LT]; 11.67 MiB per year |

- Loki compression: stored / received = (27.39 MiB - 10.72 MiB) / 153.10 MiB = 0.109,
  measured 2026-12-27 22:18 UTC. Cross-check with Loki's own counters: 20,233,209 B stored /
  202,842,343 B received = 0.0997 (without the index files). 0.109 is kept and is a little
  high ([LOG]).
- Prometheus here has 1 node. More nodes and pods give more series: section 11.4 calculates
  21.5 GiB of blocks for prod.
- The local limit `retentionSize: 8GB` (Prometheus reads it as 8 GiB) is below the 9.60 GiB
  of 30 days. Locally, metrics older than about 25 days would be deleted. The local setup
  stays as it is; the cloud values are in 10.8.
- The Prometheus samples/s differ between the measurements: 2708 (2026-12-26, after one
  day, [LOG]), 3096 (load test at 1000 users, [LT]), 2552 (idle on 2026-12-28, [SERIES]).
  This report uses 3096, the value under load. The 6.11 GB in [LOG], section CI/CD, uses 2708 samples/s,
  0.87 B/sample without the index, and GB, not GiB; it is replaced by the values above.

### 5.4 Database

Source: [LT] "Database (PostgreSQL)". MEASURED. Latency = active time per transaction
(`rate(active_time) / rate(commits + rollbacks)`); it includes the exporter's own queries.

| average / peak | idle | 100 users | 500 users | 1000 users |
|---|---|---|---|---|
| transactions/s | 2.333 / 2.356 | 10.624 / 11.667 | 43.897 / 45.467 | 87.058 / 89.200 |
| active time per transaction (ms) | 3.5 / 3.8 | 0.9 / 0.9 | 0.3 / 0.3 | 0.2 / 0.2 |
| rows returned/s | 230.733 / 235.911 | 661.510 / 720.089 | 2392.004 / 2477.756 | 4635.161 / 4750.356 |
| connections (ps), peak | 2 of 100 | 4 of 100 | 4 of 100 | 4 of 100 |
| connections (exporter), peak | 2 | 4 | 4 | 5 |
| cache hit ratio | 1.000 | 1.000 | 1.000 | 1.000 |

- Size: 7.46 MiB at the end. The volume holds 40,625,876 B ([DISK]).
- Throughput is reads: 87 commits/s, WAL 0 B/s. In real use the register requests write.
- The idle latency (3.5 ms) is the exporter's statistics queries. Under load the short
  login queries dominate.

---

## 6. Performance bottlenecks and scaling limits

None of these limits was reached in the test: 0 failures, every p95 within its limit, no
HTTP 5xx, no "too many clients", no `worker_connections` lines, no ingress `[error]` lines
([LT] "Bottlenecks"). Each one is the next limit when the load grows.

### 6.1 Backend CPU at login (bcrypt) - the main resource user

- Evidence: backend CPU average 340.3 m, 1733.2 m and 3316.9 m at 1.648, 8.281 and 16.580
  logins/s (MEASURED [LT]; logins/s = `/api/login` lines / window = 389 / 236, 1946 / 235,
  13861 / 836).
- Per login (ESTIMATE, all backend CPU counted as login CPU, so an upper bound):
  0.3403 / 1.648 = 0.206, 1.7332 / 8.281 = 0.209, 3.3169 / 16.580 = 0.200 CPU seconds.
- Cause: the backend checks the password with `bcrypt.CompareHashAndPassword`; hashes have
  cost 10 (`app/backend/packages/utils/utils.go`).
- Per user: 3559.1 m peak / 1000 users = 3.56 m per user (ESTIMATE). The other paths are
  cheap: p95 0.007 s for `/api/session`.
- Not reached: one replica used 3.3 cores of 16 and the login p95 stayed at 0.211 to
  0.214 s. Where one replica stops scaling was not measured.

### 6.2 Uncompressed JavaScript - the largest external traffic

- Evidence: at 1000 users `/static/js/main.caa52fa9.js` sent 934.07 MiB of the 960.52 MiB
  of response bodies: 934.07 / 960.52 = 97.2 %. Per download 934.07 MiB / 4212 = 227.1 KiB
  (MEASURED [LT], per-route table).
- Cause: `app/frontend/config/nginx.conf` replaces the whole nginx config and has no `gzip`
  line. Locust sent `Accept-Encoding: gzip, deflate, br` like a browser.
- Effect: egress cost grows with new visitors, not with API calls. Not a speed limit (p95
  of the file 0.006 s). Compression at the ingress controller is possible without changing
  `app/`, but it was not measured, so this report uses the measured sizes.

### 6.3 Database connection leak

- Evidence: every register request kept one more backend connection: +10 per batch of 10,
  +1 for an existing email ([ACC]). `max_connections` is 100.
- The backend logs in as the superuser `postgres`, so the leak can also use the reserved
  slots and block the exporter and admin logins ([LOG], section Sample application on Kubernetes).
- Not reached: the test sent no register requests and used at most 4 of 100 connections.
  About 100 registrations between two backend restarts fill the database. The limit depends
  on registrations, not on users.

### 6.4 One replica per component, frontend nginx with defaults

- Evidence: `replicaCount: 1` for backend and frontend, `replicas: 1` for PostgreSQL
  (`charts/sample-app/`). The frontend `nginx.conf` has no `worker_processes` (default 1)
  and an empty `events` block (default `worker_connections` 512).
- Effect: no redundancy (a pod restart is downtime), no scaling across nodes, and at most
  512 connections in the frontend at the same time.
- Not reached: 0 `worker_connections` lines in the frontend log; frontend CPU 59.2 m peak.
  The number of open frontend connections was not measured.

### 6.5 Components that need the most resources

| rank | component | why | 1000 users, peak |
|---|---|---|---|
| 1 | backend | CPU, bcrypt per login | 3559.1 m |
| 2 | ingress controller | CPU and traffic, every request passes it | 286.2 m, 1614.8 KiB/s out |
| 3 | Grafana, Prometheus | RAM, fixed (does not grow with users) | 560.8 MiB, 315.7 MiB |
| 4 | Loki | disk writes and storage, grows with requests | 243.6 KiB/s write |
| 5 | CI build jobs | short CPU and RAM peaks | 5.261 cores, 908.8 MiB (cold) |

---

## 7. Dependency map

Each map says where it applies: **local** (measured setup today), **cloud** (target design,
section 10) or **both**. Ports of the scrape targets are read from Prometheus
(`/api/v1/targets`, [SERIES]).

### 7.1 Application path, local (as measured)

```mermaid
flowchart LR
  user["Browser user"] -->|"DNS query"| nip["nip.io public wildcard DNS"]
  user -->|"HTTP 80"| vmnginx["VM nginx (TCP forwarder)"]
  vmnginx -->|"TCP 80"| ing["ingress-nginx"]
  ing -->|"HTTP 3000: / and static files"| fe["frontend (nginx)"]
  ing -->|"HTTP 8080: /api"| be["backend (Go)"]
  be -->|"PostgreSQL 5432, sslmode=disable, superuser"| db[("PostgreSQL pod")]
  exp["Postgres exporter"] -->|"PostgreSQL 5432, role postgres_exporter"| db
```

The backend runs the migrations itself at each start, on its own connection.

### 7.2 Application path, cloud (target)

```mermaid
flowchart LR
  user["Browser user"] -->|"DNS query"| pubdns["Public DNS zone"]
  user -->|"HTTPS 443 (80 redirects)"| elb["External L4 load balancer"]
  elb -->|"TCP, client IP kept"| etr["External Traefik (main)"]
  etr -->|"HTTP 3000"| fe["frontend"]
  etr -->|"HTTP 8080: /api"| be["backend"]
  be -->|"localhost 5432, no TLS"| pgb["PgBouncer sidecar"]
  pgb -->|"PostgreSQL 5432, TLS verify-full"| db[("Managed PostgreSQL")]
  mig["Migration job"] -->|"PostgreSQL 5432, TLS verify-full"| db
  exp["Postgres exporter"] -->|"PostgreSQL 5432, TLS"| db
```

### 7.3 Metrics scrapes (both)

```mermaid
flowchart LR
  prom["Prometheus"] -->|"HTTP 9100"| nodeexp["node-exporter (each node)"]
  prom -->|"HTTPS 10250"| kubelet["kubelet and cAdvisor (each node)"]
  prom -->|"HTTP 8080"| ksm["kube-state-metrics"]
  prom -->|"HTTP 9187"| exp["Postgres exporter"]
  prom -->|"HTTP 3100"| loki["Loki"]
  prom -->|"HTTP 12345"| alloy["Alloy (each node)"]
  prom -->|"HTTP 3000"| graf["Grafana"]
  prom -->|"HTTPS 10250"| op["Prometheus Operator"]
  prom -->|"HTTP 9153"| dns["CoreDNS"]
  prom -->|"HTTPS (local 8443, cloud 443)"| api["kube-apiserver"]
  prom -->|"HTTP 9090 and 8080: itself and its config reloader"| prom
```

### 7.4 Logs and dashboards (both, storage differs)

```mermaid
flowchart LR
  logs["container log files /var/log/pods"] -->|"read"| alloy["Alloy (each node)"]
  alloy -->|"HTTP 3100: push"| loki["Loki"]
  loki -->|"local: volume"| vol[("Loki volume")]
  loki -->|"cloud: HTTPS 443, private endpoint"| bucket[("Object storage bucket")]
  graf["Grafana"] -->|"HTTP 9090"| prom["Prometheus"]
  graf -->|"HTTP 3100"| loki
```

### 7.5 Kubernetes API and DNS (both)

```mermaid
flowchart LR
  pods["all pods"] -->|"DNS 53 UDP and TCP"| dns["CoreDNS"]
  dns -->|"HTTPS: watch Services"| api["kube-apiserver (Service kubernetes)"]
  op["Prometheus Operator"] -->|"HTTPS"| api
  ksm["kube-state-metrics"] -->|"HTTPS"| api
  side["Grafana sidecar (dashboards)"] -->|"HTTPS"| api
  ingc["ingress controller (local ingress-nginx, cloud Traefik)"] -->|"HTTPS"| api
  alloy["Alloy"] -->|"HTTPS: pod list"| api
  prom["Prometheus"] -->|"HTTPS: service discovery"| api
  argo["ArgoCD"] -->|"HTTPS: apply"| api
  runner["runner manager"] -->|"HTTPS: job pods"| api
```

### 7.6 Admin access (both, path differs)

```mermaid
flowchart LR
  admin["Admin"] -->|"local: HTTP 80 via VM nginx and ingress-nginx"| ui["Grafana, Prometheus, ArgoCD"]
  admin -->|"cloud: VPN, then HTTPS 443"| ilb["Internal L4 load balancer"]
  ilb --> itr["Internal Traefik (tools)"]
  itr -->|"HTTP"| ui
  admin -->|"local: HTTPS 8443 via VM nginx"| api["kube-apiserver"]
  admin -->|"cloud: VPN, then HTTPS 443 private endpoint"| api
  admin -->|"cloud: DNS query over VPN"| pdns["Private DNS zone"]
```

### 7.7 Cloud-only services

```mermaid
flowchart LR
  extdns["ExternalDNS"] -->|"HTTPS 443: DNS API"| pubdns["Public DNS zone"]
  extdns -->|"HTTPS 443: DNS API"| pdns["Private DNS zone"]
  cm["cert-manager"] -->|"HTTPS 443 via NAT: ACME"| le["Let's Encrypt"]
  cm -->|"HTTPS 443: DNS challenge record"| pubdns
  eso["External Secrets Operator"] -->|"HTTPS 443, private endpoint, workload identity"| store["Secret store"]
  eso -->|"HTTPS: writes Secrets"| api["kube-apiserver"]
  loki["Loki"] -->|"HTTPS 443, private endpoint"| bucket[("Log bucket")]
  ca["cluster autoscaler"] -->|"HTTPS 443: cloud API"| cloud["Provider API"]
```

The DNS challenge for cert-manager is an ASSUMPTION; an HTTP challenge through the external
load balancer also works.

### 7.8 CI/CD and deployment (both)

```mermaid
flowchart LR
  dev["Developer"] -->|"HTTPS 443: git push"| gl["GitLab.com"]
  runner["Runner manager"] -->|"HTTPS 443: poll jobs, send logs"| gl
  runner -->|"HTTPS: create job pods"| api["kube-apiserver"]
  job["CI job pod (BuildKit)"] -->|"HTTPS 443: clone, tag commit"| gl
  job -->|"HTTPS 443: push images and cache"| reg["Container registry (local GitLab, cloud shared account)"]
  job -->|"HTTPS 443: base images, packages, Helm"| web["Docker Hub, package mirrors, get.helm.sh"]
  argo["ArgoCD"] -->|"HTTPS 443: git fetch every 30 s"| gl
  argo -->|"HTTPS: apply manifests"| api
  kubelet["kubelet / containerd"] -->|"HTTPS 443: pull images"| reg
  kubelet -->|"HTTPS 443: public images"| web
```

### 7.9 Connection list

| where | from | to | port, protocol | authentication today | TLS today |
|---|---|---|---|---|---|
| local | browser | VM nginx -> ingress-nginx | 80, HTTP | JWT in a cookie (frontend), after login | no |
| cloud | browser | external load balancer -> external Traefik | 443, HTTPS | same | yes (target) |
| both | browser | public DNS (local nip.io) | 53, DNS | - | - |
| both | ingress controller | frontend | 3000, HTTP | none | no |
| both | ingress controller | backend | 8080, HTTP | JWT (HS256) checked by the backend | no |
| local | backend | PostgreSQL | 5432, PostgreSQL | password of the superuser `postgres` | no (`sslmode=disable` in the code) |
| cloud | backend -> PgBouncer | managed PostgreSQL | 5432, PostgreSQL | own app role | yes, `verify-full` (target) |
| cloud | migration job | managed PostgreSQL | 5432, PostgreSQL | own migration role | yes, `verify-full` (target) |
| both | Postgres exporter | PostgreSQL | 5432, PostgreSQL | role `postgres_exporter` (`pg_monitor`) | no (cloud: yes) |
| both | Prometheus | node-exporter, kube-state-metrics, exporter, Loki, Alloy, Grafana, CoreDNS | 9100, 8080, 9187, 3100, 12345, 3000, 9153, HTTP | none | no |
| both | Prometheus | kubelet, Prometheus Operator | 10250, HTTPS | service account token (kubelet) | yes |
| both | Prometheus | kube-apiserver | HTTPS (local 8443) | service account token | yes |
| both | Prometheus, Alloy, Operator, kube-state-metrics, Grafana sidecar, ingress controller, CoreDNS, ArgoCD, runner manager | kube-apiserver (Service `kubernetes`) | HTTPS | service account token | yes |
| both | all pods | CoreDNS | 53, DNS UDP and TCP | none | no |
| both | Alloy | Loki | 3100, HTTP | none (`auth_enabled: false`) | no |
| both | Grafana | Prometheus, Loki | 9090, 3100, HTTP | none | no |
| local | admin browser | Grafana, Prometheus, ArgoCD | 80, HTTP via ingress | Grafana and ArgoCD admin password; Prometheus none | no |
| cloud | admin browser | internal load balancer -> internal Traefik -> Grafana, Prometheus, ArgoCD | VPN, then 443, HTTPS | VPN + identity provider (target) | yes (target) |
| local | admin laptop | kube-apiserver | 8443 via VM nginx | client certificate | yes |
| cloud | admin laptop | private API endpoint | VPN, then 443 | cloud identity (target) | yes |
| cloud | VPN clients | private DNS zone | 53, DNS | VPN | - |
| both | runner manager | GitLab.com | 443, HTTPS | runner token (never expires) | yes |
| both | CI job | GitLab.com, registry | 443, HTTPS | `CI_JOB_TOKEN` (valid during the job) | yes |
| both | ArgoCD | GitLab.com | 443, HTTPS | deploy token `read_repository` (expires 2027-02-28) | yes |
| both | kubelet | container registry | 443, HTTPS | local: deploy token `read_registry` (expires 2027-02-28); cloud: node identity | yes |
| cloud | Loki | log bucket | 443, HTTPS, private endpoint | workload identity | yes |
| cloud | ExternalDNS | public and private DNS zones | 443, HTTPS | workload identity | yes |
| cloud | cert-manager | Let's Encrypt (ACME) | 443, HTTPS via NAT | ACME account key | yes |
| cloud | External Secrets Operator | secret store | 443, HTTPS, private endpoint | workload identity | yes |
| cloud | cluster autoscaler | provider API | 443, HTTPS | workload identity | yes |

Sources: `charts/`, `manifests/`, `argocd/`, `.gitlab-ci.yml`, `app/backend/packages/db/db.go`,
[SERIES] (scrape targets), [LOG] sections Sample application on Kubernetes, Monitoring and
logging, CI/CD.

### 7.10 Shared resources

- Today (one VM): CPU, RAM and disk of one VM; the VM nginx for all traffic; one ingress
  controller for the application and the tools; one PostgreSQL for the backend and the
  exporter; the kube-apiserver used by Alloy, ArgoCD, the runner and Prometheus.
- Cloud: the container registry and its build cache (used by CI, test and prod), the GitLab
  project (one repository for both environments), the domain and public DNS zone, the VPN.

### 7.11 Components that need care in the migration

| component | why | what to do |
|---|---|---|
| backend database login | `sslmode=disable` and port 5432 fixed in the code; superuser login | PgBouncer sidecar with TLS; own role without superuser (10.6) |
| backend migrations | run at every start of a pod, with an advisory lock (10.6) | one migration job |
| connection leak | each register request keeps a connection | PgBouncer keeps it away from the database; not fixed (10.6) |
| ingress-nginx | archived on 2026-03-24, no more fixes | Traefik (10.4) |
| Loki | filesystem storage, one volume | object storage bucket (10.8) |
| Alloy | reads all pods without a node filter; correct for one node only | add a `spec.nodeName` selector per node |
| images | `postgres:17-alpine3.21` unpatched since 2025-11-15; images run as root | managed database replaces it; scan the own images |
| JWT key | a demo key is in the image's `.env` | keep it overridden by the Secret; key from the secret store |

---

## 8. Data flow and network

### 8.1 Measured flows at 1000 users

Source: [LT] "Internal traffic between services" and "External traffic", [LTQ]. Internal
pairs are derived from the pod counters (ESTIMATE where marked in [LT]). Average KiB/s in the
836 s window.

```mermaid
flowchart LR
  user["1000 users"] -->|"in 148.4 KiB/s"| ing["Ingress"]
  ing -->|"out 1256.0 KiB/s"| user
  ing -->|"96.4"| fe["frontend"]
  fe -->|"1179.6"| ing
  ing -->|"106.9"| be["backend"]
  be -->|"60.5"| ing
  be -->|"12.5"| db[("PostgreSQL")]
  db -->|"32.7"| be
  exp["exporter"] -->|"4.1 in + out"| db
  alloy["Alloy"] -->|"25.2"| loki["Loki"]
  targets["scrape targets"] -->|"67.5"| prom["Prometheus"]
```

| flow | KiB/s average | bytes per user request | type |
|---|---|---|---|
| client -> ingress (requests) | 148.4 (peak 574.5) ESTIMATE | - | external in |
| ingress -> client (responses) | 1256.0 (peak 1411.3) ESTIMATE | - | external out |
| ingress -> frontend / back | 96.4 / 1179.6 | 345 / 4226 | internal |
| ingress -> backend / back | 106.9 / 60.5 ESTIMATE | 383 / 217 | internal |
| backend -> PostgreSQL / back | 12.5 / 32.7 ESTIMATE | 45 / 117 | internal |
| PostgreSQL <-> exporter | 4.1 | 15 | monitoring |
| Alloy -> Loki | 25.2 | 90 | logs |
| scrapes into Prometheus | 67.5 | 242 | monitoring |
| CoreDNS in / out | 1.5 | 5 | internal |

External traffic, two sources:
- Ingress pod counters minus the upstream side (ESTIMATE, includes headers and TCP/IP):
  1,286,130.06 B/s average, 1,445,212.09 B/s peak out; 151,989.69 B/s average in ([LTQ]
  entries 348 to 351). In the window: 1,286,130.06 B/s x 836 s = 1,075,204,728 B = 1.001 GiB.
- Access log (HTTP bytes only): 1,007,177,002 B of response bodies (960.52 MiB) and
  89,397,632 B of requests with headers (85.26 MiB) for 239,771 requests ([LTQ] entries 353
  and 354).

The cost documents use the ESTIMATE from the counters, because it includes headers and
TCP/IP.

### 8.2 Peak hour and per month

Peak hour = an hour at 1000 users (ASSUMPTION of the daily profile).

| item | calculation | ESTIMATE |
|---|---|---|
| egress, peak hour | 1,286,130.06 B/s x 3600 s | 4.31 GiB |
| ingress, peak hour | 151,989.69 B/s x 3600 s | 521.8 MiB |
| egress per day, daily profile | 8 h x 3600 x 1,286,130.06 B/s + 16 h x 3600 x 125.0 KiB/s | 41.36 GiB |
| egress per month, daily profile | 41.36 GiB per day x 730 h / 24 h | 1258.1 GiB |
| egress per month, upper bound | 1,286,130.06 B/s x 730 h x 3600 s | 3147.8 GiB |

- The 100-user egress is 28.81 MiB in the 236 s window = 125.0 KiB/s ([LT] external table).
- [LT] gives 1145.57 GiB per month for the response bodies only (access log). The 1258.1 GiB
  above includes headers and TCP/IP.

### 8.3 CI/CD pipeline and deployment

Source: [CICOLD], [CIWARM], [DEPCOLD], [LAYERS], [LOG] section CI/CD. Users: 0.

| operation | received | sent | label |
|---|---|---|---|
| cold pipeline (empty cache, 4 jobs, 391 s of jobs) | 336.3 MiB (node) | 436.1 MiB (node) | ESTIMATE without baseline |
| cold pipeline, job pods only | 298.5 MiB | 435.3 MiB | MEASURED, job counters |
| warm pipeline (no code change) | 31.6 MiB (job pods), 31.8 MiB (node) | 868.1 KiB (job pods), 1.0 MiB (node) | MEASURED / ESTIMATE |
| pipeline after a code change | between warm and cold | between warm and cold | not measured (`app/` stays unchanged) |
| deployment after a code change | 8.1 MiB (8,508,507 B) | - | ESTIMATE from the image layers the Dockerfiles add |
| first deployment (2026-12-26) | 8.5 MiB (8,948,370 B) | 0.9 MiB | MEASURED node, without baseline; the base layers were already on the node |
| deployment on a new node | at most 31.6 MiB | - | MEASURED upper limit: full compressed images, backend 11.2 + frontend 20.4 MiB |
| redeploy without code change | at most 0.23 MiB | at most 0.20 MiB | MEASURED upper limit |
| ArgoCD git polling (idle) | 2.4 KiB/s | 1.2 KiB/s | MEASURED [LT] idle |

- Most of a cold pipeline is the image push and the build cache export (build-backend sent
  247.8 MiB, build-frontend 187.2 MiB) and the downloads of base images and packages.
- A warm pipeline is mostly the tool downloads of `lint-chart` (20.1 MiB) and
  `update-image-tags` (10.3 MiB).
- In the cloud the push goes to the registry of the shared account and the pulls come from
  it. Section 10.3 keeps both on private endpoints, not through NAT.

### 8.4 Latency-sensitive and bandwidth-heavy

Latency-sensitive:
- user -> load balancer -> ingress -> backend -> database. Every API request waits for this
  chain. The login p95 (0.214 s) is bcrypt; the database's own time is 0.2 ms per
  transaction. In the cloud the database is a separate service, maybe in another zone:
  that network time was not measured.
- Grafana -> Prometheus and Loki: interactive, but only for admins.

Bandwidth-heavy:
- the JavaScript file: 97.2 % of the response bodies (6.2)
- CI image push and pull: up to 436.1 MiB per cold pipeline
- log ingest: 25.2 KiB/s at 1000 users, all requests are logged twice (ingress and backend)
- scrapes: 67.5 KiB/s, grows with nodes and pods (11.4)
- database backups: small (7.46 MiB of data)

---

## 9. Security requirements mapping

For every point of "Authentication & Access" and "Networking" in the project description,
plus encryption at rest, secrets and images.

### 9.1 Authentication and access

| requirement | today | gap | cloud need |
|---|---|---|---|
| service-to-service authentication | backend -> DB: superuser password; exporter: own role; Prometheus, Alloy -> Loki, Grafana: no authentication; GitLab: tokens | superuser login, no auth inside the cluster, Loki without tenant | app role without superuser; NetworkPolicies so only the right pods reach each service; workload identity (a Kubernetes service account mapped to a cloud role) for registry, bucket, secret store and DNS; no static cloud keys |
| user access management (RBAC) | Grafana and ArgoCD admin accounts; kubectl with the Minikube admin certificate | one admin for everything | cloud identity with groups: admin, developer, read-only; Kubernetes RBAC bound to these groups; ArgoCD and Grafana login with the same identity provider; break-glass account in a safe |
| IAM best practices | job pods get no API token; runner RBAC only in its namespace | GitLab tokens without end date (runner) | least privilege per workload role; runner role may only push to the registry; ArgoCD role only reads Git; MFA for people; no long-lived keys; audit logs on |
| separate accounts for test and prod | one cluster | - | one account (or the provider's equivalent) for test, one for prod |
| separate account for shared resources | GitLab registry outside | - | shared account: registry, public DNS zone, VPN; read access to the registry for test and prod |

### 9.2 Networking

| requirement | today | gap | cloud need |
|---|---|---|---|
| data in transit (TLS) | HTTP only (nip.io); backend -> DB without TLS | everything internal and external is plain | TLS at the ingress (cert-manager, Let's Encrypt); HTTP redirects to HTTPS; DB with TLS through PgBouncer (10.6); internal UIs with TLS |
| security groups / firewall rules | none | - | see 9.3 |
| VPN | none; the home network reaches all ports | admin UIs are public on the home network | one point-to-site VPN in the shared account, peered to test and to prod (not test to prod) |
| no public IPs for control plane, nodes, DB | local | - | private API endpoint; nodes and DB in private subnets; only load balancers and NAT have public IPs |
| external load balancer | VM nginx | - | L4 network load balancer in front of Traefik (public services: the application) |
| internal load balancer | none | - | internal L4 load balancer in front of a second Traefik ingress class (Grafana, Prometheus, ArgoCD) |
| public DNS zone | nip.io | - | public zone `<domain>` in the shared account; `app.<domain>` (prod), `app.test.<domain>` (test); ExternalDNS writes the records |
| private DNS zone | none | - | private zone per environment, for example `grafana.prod.internal.<domain>`; reachable over the VPN |
| domain | none | not chosen | a domain from a registrar; `<domain>` is a placeholder until it is chosen |
| login rate limit | none | one login costs about 0.2 CPU s, so many fake logins can overload the backend (6.1) | Traefik RateLimit middleware on `/api/login` per client IP, 2 per second, burst 10 (10.4); 429 instead of overload. Requirement: the real client IP must reach Traefik (10.4), or all users share one limit. NOT TESTED |
| web application firewall | none | an L4 load balancer has no WAF: it does not inspect HTTP | accepted for now; the rate limit and the HPA protect the login. A WAF needs an L7 load balancer or a WAF service (cost in the next documents) |

### 9.3 Firewall rules (security groups)

| from | to | port | why |
|---|---|---|---|
| internet | external load balancer | 443, 80 | the application; 80 only redirects to 443 |
| external load balancer | main node group | node port of the external Traefik | traffic to the external ingress pods |
| VPN clients | internal load balancer | 443 | admin UIs (Grafana, Prometheus, ArgoCD) |
| VPN clients | private API endpoint | 443 | kubectl |
| internal load balancer | tools node group | node port of the internal Traefik | traffic to the internal ingress pods |
| load balancer health checks (provider addresses) | nodes behind each load balancer | health check port; with `externalTrafficPolicy: Local` the Service's `healthCheckNodePort` | the load balancer sends traffic only to healthy nodes |
| nodes | private API endpoint | 443 | kubelet, and pods that use the apiserver |
| control plane | nodes | 10250 (kubelet), webhook ports of cert-manager and External Secrets | logs, exec, metrics; admission webhooks |
| nodes | nodes (same cluster) | all | pod network, DNS, scrapes |
| main node group | database | 5432 | PgBouncer and the migration job |
| monitoring node group | database | 5432 | Postgres exporter |
| nodes | private endpoints (registry, object storage, secret store, DNS API, cloud API) | 443 | image pulls, Loki bucket, secrets, DNS records, autoscaler |
| nodes | NAT -> internet | 443 (and the DNS and time services of the provider) | see 10.3 |
| everything else | anything | - | denied |

The exact ports of the control plane and of the health checks depend on the provider
(comparison document).

Inside the cluster: NetworkPolicies, default deny per namespace (ingress and egress), then
allow only:
- DNS: all pods -> CoreDNS, 53 UDP and TCP.
- apiserver, 443: the pods that use it (Prometheus, Alloy, Prometheus Operator,
  kube-state-metrics, Grafana sidecar, Traefik, ArgoCD, runner manager, cert-manager,
  ExternalDNS, External Secrets, cluster autoscaler).
- application: Traefik -> frontend 3000 and backend 8080. Backend -> PgBouncer is inside the
  pod (localhost), no policy needed.
- database (outside the cluster, by IP range of the database subnet), 5432: backend pods
  (PgBouncer), the migration job, the Postgres exporter.
- monitoring: Prometheus -> all scrape targets; Alloy -> Loki 3100; Grafana -> Prometheus
  9090 and Loki 3100; Traefik (internal) -> Grafana, Prometheus, ArgoCD.
- egress to the internet (443, through NAT): ArgoCD -> GitLab.com; runner manager and CI jobs
  -> GitLab.com, registries and package mirrors; cert-manager -> Let's Encrypt.
- egress to private endpoints (443): Loki -> bucket, External Secrets -> secret store,
  ExternalDNS -> DNS API, CI jobs -> container registry.

### 9.4 Encryption, secrets and images

| item | today | cloud need |
|---|---|---|
| encryption at rest | none on the local disk | encrypted block volumes (storage class), database, backups, bucket, registry, secret store; provider keys, or own keys if required |
| secrets | created manually with kubectl, never in Git ([LOG]) | provider secret store per account; External Secrets Operator syncs them into Kubernetes Secrets; rotation of the DB password and the JWT key; etcd encryption of Secrets (provider option) |
| images | GitLab registry, own images run as root; base `postgres:17-alpine3.21` without patches | registry in the shared account with scanning on push; immutable tags; cleanup policy that keeps the 5 newest tags and `buildcache` (as today); pinned base images |
| supply chain | Helm and BuildKit pinned with SHA-256 ([LOG], section CI/CD) | same; pull public images through the private registry where possible |

### 9.5 Security challenges compared with on-premises

- The perimeter is gone: every service has an identity and a policy, not only a network.
- Wrong IAM rights are the biggest risk: one role with too many rights can reach all
  accounts.
- Data leaves the building: backups and logs are in cloud storage, so encryption and access
  logs are needed.
- Public endpoints are easy to create by mistake (public bucket, public API endpoint).
- Shared responsibility: the provider secures the hardware and the managed services; the
  project secures the configuration, the identities and the data.

---

## 10. Target specification

Provider-neutral. Sizes in vCPU, GiB and IOPS. Instance types, provider limits and prices
are in the next documents.

### 10.1 Accounts

```mermaid
flowchart TB
  subgraph shared["Shared account"]
    reg["Container registry"]
    pubdns["Public DNS zone"]
    vpn["Point-to-site VPN"]
  end
  subgraph test["Test account (1 zone)"]
    tk["Kubernetes cluster: main, monitoring, tools"]
    tdb[("PostgreSQL, single zone")]
    tb["Log bucket"]
  end
  subgraph prod["Prod account (3 zones)"]
    pk["Kubernetes cluster: main, monitoring, tools"]
    pdb[("PostgreSQL, primary and standby")]
    pb["Log bucket"]
  end
  vpn -->|"peering"| test
  vpn -->|"peering"| prod
  tk -->|"pull, push (CI)"| reg
  pk -->|"pull"| reg
  gl["GitLab.com"] -->|"git"| tk
  gl -->|"git"| pk
```

- Test and prod are not peered with each other.
- Every resource is tagged (environment, owner, purpose; tagging plan in the risk document).

### 10.2 Network and IP plan

| network | CIDR | subnets per zone |
|---|---|---|
| shared | 10.0.0.0/16 | VPN and endpoints |
| test | 10.10.0.0/16 | 1 zone: public /24 (load balancer, NAT), private /19 (nodes, pods), database /24 |
| prod | 10.20.0.0/16 | 3 zones, each: public /24, private /19, database /24 |
| VPN clients | 10.250.0.0/22 | - |

ASSUMPTION: the ranges do not overlap, so peering works. Whether pods take IPs from the
private subnet depends on the provider's network plugin (next document).

### 10.3 Outbound internet access (NAT)

- Prod: one NAT gateway per zone (3). Each zone's private subnet uses its own NAT, so the
  loss of one zone does not cut the outbound traffic of the others.
- Test: one NAT gateway.
- What needs outbound internet:
  - ArgoCD: git fetch from GitLab.com every 30 s
  - runner manager and CI jobs (test only): GitLab.com, Docker Hub, package mirrors, get.helm.sh
  - cert-manager: Let's Encrypt
  - nodes: public images that are not in the private registry (chart images from Docker
    Hub, quay.io, ghcr.io, registry.k8s.io)
  - Grafana and Loki usage reports are off ([LOG], section Monitoring and logging), so they need nothing
- Private endpoints instead of NAT, where the provider has them: container registry,
  object storage (Loki bucket), secret store, DNS API, the cloud API for the autoscaler and
  the load balancer controller. This keeps the image pulls (up to 31.6 MiB per new node) and
  the log writes out of the NAT.

### 10.4 Kubernetes

| item | test | prod |
|---|---|---|
| type | managed control plane, standard mode (no EKS Auto Mode, no Fargate, no AKS Automatic) | same |
| control plane | provider default, private endpoint | highly available control plane (provider's HA option), private endpoint |
| version | newest version both providers support at migration time (local: v1.37.0) | same |
| runtime | containerd (local: 2.3.4) | same |
| zones | 1 | 3 |
| network plugin | provider's plugin with NetworkPolicy enforcement | same |
| storage class | encrypted SSD block volumes, `WaitForFirstConsumer` (volume in the pod's zone) | same |
| node groups | main, monitoring, tools, each with the cluster autoscaler | same, each across 3 zones |
| ingress | Traefik: external class in main (1 replica), internal class in tools (1 replica), each behind an L4 load balancer | external Traefik in main with 3 replicas spread over zones; internal Traefik in tools with 2 replicas in 2 zones |
| autoscaling | HPA on CPU for backend and frontend; cluster autoscaler for nodes | same |
| disruption | - | PodDisruptionBudgets for backend, frontend, Traefik |

Ingress controller: **Traefik Proxy** replaces ingress-nginx.
- Reason: ingress-nginx is retired. Its repository "was archived by the owner on Mar 24,
  2026. It is now read-only" (https://github.com/kubernetes/ingress-nginx). The Kubernetes
  project recommends a move "to Gateway API or another Ingress controller immediately"
  (https://kubernetes.io/blog/2025/11/11/ingress-nginx-retirement/).
- Traefik supports both. Its Kubernetes Ingress NGINX provider "supports many of the
  ingress-nginx annotations", so the existing Ingress objects move with few changes
  (https://doc.traefik.io/traefik/reference/install-configuration/providers/kubernetes/kubernetes-ingress-nginx/).
  It supports Gateway API "Standard version v1.7.0"
  (https://doc.traefik.io/traefik/reference/install-configuration/providers/kubernetes/kubernetes-gateway/).
- Version: Traefik v3.8.3, Helm chart 43.4.0 (newest on
  https://github.com/traefik/traefik/releases and https://traefik.github.io/charts/index.yaml,
  checked 2026-12-28). Pinned when it is installed.
- The chart sets no resources by default (`resources: {}`), so the requests below are
  ASSUMPTIONS based on the measured ingress-nginx: 286.2 m and 227.3 MiB at 1000 users.
  Traefik's own CPU per request was not measured.
- Decision: the internal Traefik (Grafana, Prometheus, ArgoCD) runs in the tools node group,
  2 replicas in prod and 1 in test, 100 m / 128 Mi each. ASSUMPTION: it carries only admin
  traffic, far below the application traffic of the external Traefik.
- Access logs are off by default in the chart (`accessLog.enabled: false`); they must be
  turned on, because the PASS/FAIL and traffic numbers of this report come from them.
- Login rate limit: the RateLimit middleware ("based on a token bucket implementation";
  options `average`, `period`, `burst`, `sourceCriterion`;
  https://doc.traefik.io/traefik/reference/routing-configuration/http/middlewares/ratelimit/)
  on `/api/login`, per client IP. All of it is NOT TESTED.
  - Requirement: the real client IP must reach Traefik. By default the middleware uses "the
    request's remote address field". Behind an L4 load balancer that can be the address of
    the load balancer or of a node. Then all users share one limit, but 1000 users need
    16.58 logins/s ([LT]), far above a per-IP limit. Two official ways:
    - Kubernetes Service with `externalTrafficPolicy: Local`: it "preserves the client
      source IP and avoids a second hop", "but risks potentially imbalanced traffic
      spreading"
      (https://kubernetes.io/docs/tasks/access-application-cluster/create-external-load-balancer/#preserving-the-client-source-ip).
    - PROXY protocol on the load balancer and on the Traefik entry point, with
      `proxyProtocol.trustedIPs` set to the load balancer's addresses only
      (https://doc.traefik.io/traefik/reference/install-configuration/entrypoints/).
      `proxyProtocol.insecure` trusts every connection and is not used.
    - Which one depends on the provider's load balancer (comparison document). The check
      after the migration: the access log must show the client addresses, not the load
      balancer's.
  - Value (ASSUMPTION): average 2 per second, burst 10, per client IP. Reason: one user makes
    16.58 / 1000 = 0.01658 logins/s at the measured load, so one IP at the limit covers about
    121 users at the same time. That is enough for an office or a mobile network where many
    users share one public IP; those users share one limit. Burst 10 lets a short wave of
    logins pass.
  - CPU that one IP can use: 2 logins/s x 0.2 CPU s = 0.4 cores. Without Redis "Traefik uses
    in-memory storage for rate limiting, which works only for the individual Traefik
    instance", so with 3 replicas one IP can reach 3 x 2 = 6 logins/s = 1.2 cores. That is
    33.7 % of the backend peak at 1000 users (3.56 cores); the HPA adds pods for it.
  - A load test from one IP would hit the limit. The middleware has no exception list
    ("excludedIPs" is "not about excluding an IP from the rate limiter"), so for a load test
    the limit is raised or removed in the test values file through Git, and set back after
    the test.

### 10.5 Node groups and compute

See section 11 for the calculation.

| environment | node group | node size | min / max | zones | capacity type |
|---|---|---|---|---|---|
| prod | main | 4 vCPU, 8 GiB, compute-optimised | 3 / 9 | 3 (1 to 3 per zone) | on-demand |
| prod | monitoring | 2 vCPU, 8 GiB, general purpose | 2 / 3 | 2 at minimum, in different zones | on-demand |
| prod | tools | 2 vCPU, 4 GiB, general purpose | 2 / 3 | 2 at minimum, in different zones | on-demand |
| test | main | 2 vCPU, 4 GiB | 1 / 2 | 1 | spot |
| test | monitoring | 2 vCPU, 4 GiB | 1 / 1 | 1 | spot |
| test | tools | 4 vCPU, 8 GiB, 50 GiB disk | 1 / 2 | 1 | spot |

- Node disk: 30 GiB per node, 50 GiB for test tools (ASSUMPTION: the images take about 2.5 GB
  unpacked ([LOG], sections Monitoring and logging, CI/CD); BuildKit may use up to 6 GiB per job).
- Spot in test: an interrupted node only stops a test or a CI job. Prod uses on-demand
  (the pricing models are compared in the next document).

### 10.6 Database

| item | test | prod |
|---|---|---|
| service | managed PostgreSQL 17 | managed PostgreSQL 17 |
| size | smallest burstable class, 2 vCPU, 1 to 2 GiB | 2 vCPU, 8 GiB, general purpose (not burstable) |
| HA | no, 1 zone | primary and synchronous standby in another zone, automatic failover |
| storage | provider minimum, SSD, encrypted | provider minimum, SSD, encrypted, auto-grow on |
| IOPS | baseline of the smallest volume | baseline of the smallest volume |
| backups | daily, kept 7 days, point-in-time recovery 7 days | daily, kept 30 days, point-in-time recovery over 30 days |
| database logs | 3 days in the service's own log storage | 7 days in the service's own log storage |
| network | private subnet, no public IP, TLS required | same |
| login | own app role, not a superuser; exporter role with `pg_monitor` | same |

Reasons:
- Measured use is very small: 119.1 m CPU peak, 44.2 MiB RAM, 87.058 transactions/s,
  7.46 MiB of data, growth 11.67 MiB per year ([LT]). The size is set by HA and by the
  smallest non-burstable class, not by the load.
- Not burstable in prod: a burstable class can run out of CPU credits during a long peak.
- Storage: the need is under 1 GiB in the first years; the provider's minimum volume size
  is larger (looked up in the next document).
- Database logs stay in the service's own log storage. A managed monitoring or log service
  is not used, because the project description forbids managed monitoring.

PgBouncer sidecar and migration job (ALL NOT TESTED, to be tested in the migration project):
- Why: the backend's connection string has `sslmode=disable` and port 5432 fixed
  (`app/backend/packages/db/db.go`), so it cannot use TLS. The backend connects to
  PgBouncer on `localhost:5432` in the same pod; PgBouncer connects to the database with TLS.
- PgBouncer version: 1.26.2, the newest release (2026-12-15, https://www.pgbouncer.org/changelog.html).
  The project publishes source and distribution packages, no container image
  (https://www.pgbouncer.org/downloads/), so the image is built in the pipeline from the
  PostgreSQL apt repository package and stored in the private registry.
- Settings (https://www.pgbouncer.org/config.html):
  - `pool_mode = transaction`: a server connection "is released back to pool after
    transaction finishes".
  - `max_prepared_statements = 200` (non-zero): the backend uses pgx v4.18.2, whose default
    `statement_cache_mode` is "prepare", which "will create prepared statements on the
    PostgreSQL server" (https://pkg.go.dev/github.com/jackc/pgx/v4). PgBouncer supports
    protocol-level named prepared statements in transaction mode since 1.21.0 (2023-10-16),
    and only "when this is set to a non-zero value" (https://www.pgbouncer.org/features.html,
    footnote 2). The backend has 7 SQL statements (`app/backend/packages/db/queries.go`), far
    below 200.
  - `server_tls_sslmode = verify-full` with the provider's CA certificate. The default
    `prefer` "will be established over plain TCP" if TLS is refused, and does not check the
    certificate.
  - `default_pool_size` small (ASSUMPTION 5 per pod): with 15 backend pods at most 75 server
    connections.
  - `max_client_conn` larger than the default 100 (ASSUMPTION 1000), see the leak below.
- Migrations: golang-migrate (v4.18.1 in the backend) takes `SELECT pg_advisory_lock($1)`,
  a session-level lock, on one pinned connection
  (https://github.com/golang-migrate/migrate/blob/master/database/postgres/postgres.go).
  PgBouncer's feature table lists "Session-level advisory locks: Never" for transaction
  pooling (https://www.pgbouncer.org/features.html). So migrations must not go through
  PgBouncer.
  - The backend runs migrations at every start when `RUN_MIGRATION` is "true" (the image's
    `.env`), then starts the server on the same connection
    (`app/backend/packages/api/api.go`, `app/backend/packages/db/db.go`). It cannot be used as a job that ends.
  - Solution: one Kubernetes Job (ArgoCD sync hook, before the Deployment) with the
    golang-migrate CLI image `migrate/migrate` (v4.20.1, newest release on
    https://github.com/golang-migrate/migrate/releases), a direct TLS connection
    (`sslmode=verify-full`) and the migration files copied by an init container from the
    backend image (`/packages/db/migrations`). Both use the table `schema_migrations`
    (default). The backend pods get `RUN_MIGRATION=false`.
- The leak is not fixed. Each register request still leaves one connection open in the
  backend's Go pool, which is a client connection of PgBouncer inside the pod. In
  transaction mode it holds no server connection after its query ends, so the database and
  the exporter are protected. When a pod reaches `max_client_conn`, only that pod fails; a
  restart frees its connections.

### 10.7 Storage

| item | test | prod | basis |
|---|---|---|---|
| Prometheus volume | 30 GiB | 35 GiB | ESTIMATE, see 10.8: 30 days need 17.5 GiB (test) and 22.6 GiB (prod) |
| Grafana volume | 1 GiB | 1 GiB | MEASURED 58,101,036 B used |
| Loki volume (WAL and cache) | 5 GiB | 10 GiB | ASSUMPTION |
| Loki bucket after 1 year | about 5 GiB | 62.08 GiB (upper bound 154.75 GiB) | ESTIMATE 5.3 and [LOG]; test below |
| database storage | provider minimum | provider minimum | MEASURED 7.46 MiB |
| registry | shared | shared | images: backend 11.2 MiB, frontend 20.4 MiB compressed; 5 tags kept + build cache |

Test bucket: ASSUMPTION 100 users for 8 h per day. sample-app logs: 4136.9 B/s x 8 h x 3600 s
x 365 days x 0.109 = 4.41 GiB; other logs for 30 days: 9514.2 B/s x 8 h x 3600 s x 30 days x
0.109 = 0.83 GiB.

Zone failure and the monitoring volumes (prod):
- Block volumes exist in one zone. Prometheus, Grafana and the Loki WAL each have one.
- If that zone fails, the pod cannot start in another zone with its volume. Prometheus stops
  collecting until the zone is back or a new volume is created in another zone (the metrics
  of the lost volume are then gone, or restored from a snapshot).
- Grafana loads its dashboards from ConfigMaps (sidecar), so it can start with a new empty
  volume; only users and settings on the volume are lost.
- Loki keeps its logs in the bucket, which does not depend on a zone. Only the logs in the
  WAL that were not written to the bucket yet are at risk.
- The application is not affected. Monitoring HA (two Prometheus replicas) is not required
  by the project description and doubles its cost; it is a risk for the risk document.

### 10.8 Monitoring per environment

- Each environment has its own Prometheus, Grafana, Loki, Alloy and Postgres exporter, in its
  own monitoring node group. No managed monitoring service.
- Prometheus: `retention: 30d` and a size limit. The limit counts the blocks, the WAL and
  the head chunks; when it is reached, the oldest blocks are deleted ("Only the persistent
  blocks are deleted to honor this retention although WAL and m-mapped chunks are counted
  in the total size"). The documentation recommends "setting the retention size to, at most,
  80-85% of your allocated Prometheus disk space"
  (https://prometheus.io/docs/prometheus/latest/storage/, checked 2026-12-28). Units are
  powers of 2 ("1KB is 1024B"). ESTIMATE ([PSTOR], 11.4):

| | blocks, 30 days | WAL peak (448,907,561 B x factor) | head chunks peak (45,461,477 B x factor) | need | `retentionSize` (need x 1.2, rounded up) | volume (`retentionSize` / 0.80, rounded up to 5 GiB) |
|---|---|---|---|---|---|---|
| prod | 21.5 GiB | 0.98 GiB | 0.10 GiB | 22.6 GiB | 28GB | 35 GiB |
| test | 16.7 GiB | 0.76 GiB | 0.08 GiB | 17.5 GiB | 22GB | 30 GiB |

  - `retentionSize` is above the 30-day need, so the time limit (30 days) deletes data first.
    The extra 20 % (ASSUMPTION) covers more series than estimated.
  - The volume is at least 1 / 0.80 of `retentionSize`. The rest is room for compactions,
    when old and new blocks exist at the same time.
  - The scaling rule in 11.6 raises both when the blocks reach 80 % of `retentionSize`.
- Loki: object storage bucket, encrypted, private endpoint. Retention: 365 days for
  `{namespace="sample-app"}`, 30 days for everything else (as today).
- Alertmanager stays off, as in the local setup (alerts are not part of the task).

Decision: the ingress access logs are not application logs and stay at 30 days.
- The access log is the log of the ingress controller (namespace of the controller), not of
  the application. The application's own logs (backend and frontend) are kept for 365 days.
- What 365 days would need (ESTIMATE, daily profile, [LTQ] entries 176 and 358): ingress logs
  are 2,136,211 B in 236 s at 100 users (9051.7 B/s) and 74,838,877 B in 836 s at 1000 users
  (89,520.2 B/s). Per day: 8 h x 3600 x 89,520.2 + 16 h x 3600 x 9051.7 = 2.89 GiB.
  - 30 days: 86.6 GiB uncompressed, 9.44 GiB stored (x 0.109)
  - 365 days: 1053.64 GiB uncompressed, 114.85 GiB stored
  - so 365 days would add 105.41 GiB in the bucket, about 1.7 times the 62.08 GiB of all
    logs of the daily profile.

### 10.9 Registry, CI/CD and secrets

- Registry: the provider's container registry in the shared account, encrypted, with image
  scanning and a cleanup policy. Test and prod pull with read-only access; the CI runner
  pushes. The GitLab registry stays as a fallback.
- GitLab: GitLab.com Free, one project. Runner: the self-managed Kubernetes runner in the
  tools node group of the test cluster only. Prod never builds; it runs the same image.
- ArgoCD: one in each cluster (tools node group). Test deploys `main` automatically. Prod
  gets the same image tag through a merge request that changes the prod values file.
- Secrets: the provider's secret store in each account, synced by the External Secrets
  Operator with workload identity.

### 10.10 Deployment model per component

| component | model | why |
|---|---|---|
| network, NAT, load balancers, VPN | IaaS (managed network services) | the provider runs them; the project configures them |
| Kubernetes nodes and block volumes | IaaS | virtual machines and disks, sized by the project |
| Kubernetes control plane | PaaS | the provider runs and patches it |
| PostgreSQL | PaaS | managed database with HA, backups and point-in-time recovery |
| container registry, object storage, DNS, secret store | PaaS | managed services, paid per use |
| GitLab.com | SaaS | the project uses it, does not run it |
| frontend, backend, monitoring stack, ArgoCD, Traefik, runner | self-managed on Kubernetes | containers on the project's nodes |

### 10.11 High availability in prod

- What: 3 zones, at least one main node per zone, 3 replicas of frontend and of the external
  Traefik, 2 replicas of the internal Traefik in 2 zones, backend
  pods spread over zones, database standby in a second zone, one NAT per zone, monitoring and
  tools on 2 nodes in 2 zones.
- Benefit: the application survives the loss of one node or one zone with 1000 users (11.3).
- Drawbacks: more nodes and a standby database cost more; traffic between zones costs extra
  and adds latency; more moving parts to operate. Test has none of it.

---

## 11. Sizing decisions and scaling criteria

### 11.1 Rules

- Requests come from the measured peaks at 1000 users ([LT]).
- HPA target 70 % of the CPU request, so a pod has 30 % headroom before a new pod is added.
- No CPU limits (no throttling of bcrypt peaks); memory limits on every container.
- Every node runs DaemonSets: Alloy 60 m / 160 Mi (with its config reloader), node-exporter
  20 m / 32 Mi (today's requests), and the provider's system pods (network plugin, proxy,
  storage driver), ASSUMPTION 100 m / 200 Mi. Together 180 m / 392 Mi per node.
- Percentages below are of the nominal node size. The usable capacity of a node is a bit
  smaller (provider reserve, next document). If a node group gets too full, the cluster
  autoscaler adds a node.

### 11.2 Requests per pod

| pod | CPU / RAM request | basis |
|---|---|---|
| backend | 500 m / 64 Mi | MEASURED 3559.1 m peak at 1000 users; split over HPA pods |
| PgBouncer sidecar | 50 m / 32 Mi | ASSUMPTION, not measured, NOT TESTED |
| frontend | 50 m / 32 Mi | MEASURED 59.2 m / 4.7 MiB; 3 replicas for zones |
| external Traefik (3 in prod, 1 in test, main) | 150 m / 256 Mi | ASSUMPTION from ingress-nginx 286.2 m / 227.3 MiB; 2 replicas carry the peak |
| internal Traefik (2 in prod, 1 in test, tools) | 100 m / 128 Mi | ASSUMPTION: admin traffic only |
| Prometheus prod / test | 250 m / 1024 Mi; 150 m / 768 Mi | ESTIMATE 222 m / 742 MiB and 173 m / 576 MiB (11.4) |
| Grafana with sidecar | 110 m / 704 Mi | ASSUMPTION: above the MEASURED peak 49.9 m / 560.8 MiB (today's request 60 m / 192 Mi is below the use) |
| Loki | prod 250 m / 512 Mi; test 100 m / 256 Mi | MEASURED 43.4 m / 176.6 MiB; ASSUMPTION extra for the bucket and 1-year queries |
| exporter, Operator with the Prometheus config reloader, kube-state-metrics | 20 m / 32 Mi, 50 + 10 m / 64 + 32 Mi, 20 m / 64 Mi | today's requests (`manifests/monitoring/`); MEASURED 8.0 m and 22.9 m |
| ArgoCD (5 pods) | 500 m / 1024 Mi | today's requests (`argocd/install/values.yaml`); MEASURED 86.0 m / 261.8 MiB |
| cert-manager (3), ExternalDNS (1), External Secrets (3) | 10 m / 64 Mi each | ASSUMPTION: small controllers like the measured Prometheus Operator; their charts set no default requests |
| cluster autoscaler | 100 m / 300 Mi | ASSUMPTION, only where the provider does not run it |
| runner manager | 50 m / 128 Mi | today's requests; MEASURED 22.9 m / 101.7 MiB |
| CI job | 500 m / 1 Gi + helper 50 m / 64 Mi | today's requests; MEASURED peak 5.261 cores, 908.8 MiB |

### 11.3 Prod main and the loss of one zone

- Backend pods at 1000 users: ceil(3559.1 m / (500 m x 0.7)) = 11.
- Requests at 1000 users: 11 x (500 + 50) + 3 x 50 + 3 x 150 = 6650 m; with 3 x 180 m
  DaemonSets = 7190 m = 59.9 % of 3 x 4 vCPU. RAM: 12.6 % of 3 x 8 GiB.
- One zone down, the real use: backend 3559.1 + frontend 59.2 + ingress 286.2 + Alloy 122.7 =
  4027.2 m on 2 x 4 vCPU = 50.3 %. So the 2 remaining nodes serve 1000 users at once.
- One zone down, the requests after rescheduling: 6650 + 2 x 180 = 7010 m = 87.6 % of
  2 x 4 vCPU. The cluster autoscaler adds a node in the remaining zones (max 9).
- HPA backend: min 3 (one per zone), max 15. 15 pods carry 15 x 500 m x 0.7 / 3.56 m per user
  = 1475 users (ESTIMATE).
- Node size 4 vCPU / 8 GiB, compute-optimised: the load is CPU (bcrypt); RAM use is small.

### 11.4 Prometheus series in a bigger cluster

Source: [SERIES]. The measured 47,009 series split into a fixed part, a part per node and a
part per pod:
- fixed: apiserver 25,955 + Grafana 3741 + Loki 2492 + Prometheus 1721 + exporter 587 +
  Operator 550 + CoreDNS 297 + recording rules 637 = 35,980
- per node: node-exporter 1630 + kubelet 2185 + cAdvisor machine 19 + Alloy 430 = 4264
- per pod: (cAdvisor 2431 + 1424 + probes 224 + kubelet 31 + kube-state-metrics 2652) / 29
  pods = 233.2
- check: 35,980 + 1 x 4264 + 29 x 233.2 = 47,006 (measured 47,009)

ESTIMATE for the cloud (ASSUMPTION: 2 apiserver endpoints and 2 CoreDNS pods add 25,955 +
297 to the fixed part):

| | nodes | pods | series | factor vs 47,009 | samples/s (x 3096) | blocks, 30 days x 1.223 B | Prometheus RAM (x 315.7 MiB) | CPU (x 94.6 m) |
|---|---|---|---|---|---|---|---|---|
| prod at 1000 users | 7 | 79 | 110,501 | 2.35 | 7278 | 21.5 GiB | 742 MiB | 222 m |
| test | 3 | 46 | 85,750 | 1.82 | 5647 | 16.7 GiB | 576 MiB | 173 m |

- Prod pods: main 17 (11 backend, 3 frontend, 3 external Traefik), monitoring 6, tools 15
  (ArgoCD 5, cert-manager 3, ExternalDNS 1, External Secrets 3, autoscaler 1, internal
  Traefik 2), 5 DaemonSet pods per node x 7, cluster pods 6 (CoreDNS 2, metrics-server 2,
  storage driver 2) = 79 (ASSUMPTION for the system pods).
- Test pods: main 3, monitoring 6, tools 16 (13 + internal Traefik 1 + runner manager + 1
  job), 5 x 3 DaemonSet pods, cluster pods 6 = 46.
- RAM and CPU are scaled with the series: an ASSUMPTION (Prometheus RAM grows mostly with
  the series).

### 11.5 Other node groups

| node group | requests | check |
|---|---|---|
| prod monitoring, 2 x 2 vCPU / 8 GiB | 710 m / 2432 Mi + 2 x 180 m / 392 Mi | 26.8 % CPU, 19.6 % RAM of 2 nodes; one node alone: 44.5 % CPU, 34.5 % RAM |
| prod tools, 2 x 2 vCPU / 4 GiB | 870 m / 2028 Mi (with 2 internal Traefik) + DaemonSets | one node alone holds all tools: 52.5 % CPU, 59.1 % RAM |
| test main, 1 x 2 vCPU / 4 GiB | 750 m / 384 Mi + 180 m / 392 Mi | 46.5 % CPU, 18.9 % RAM with 1 backend pod; at the 100-user peak the HPA wants ceil(468.2 / 350) = 2 backend pods: 1300 m / 480 Mi + DaemonSets = 74.0 % CPU, 21.3 % RAM |
| test monitoring, 1 x 2 vCPU / 4 GiB | 460 m / 1920 Mi + DaemonSets | 32.0 % CPU, 56.4 % RAM |
| test tools, 1 x 4 vCPU / 8 GiB | 1370 m / 3116 Mi with a CI job and 1 internal Traefik + DaemonSets | 38.8 % CPU, 42.8 % RAM; a cold build may use all 4 vCPU (measured 5.261 cores peak without a limit) |

Prod monitoring and tools have 2 nodes in different zones (project description: prod node
groups across zones). One node can hold all pods of its group, so the group survives the
loss of one zone, except the pods with a zonal volume (10.7).

### 11.6 Scaling criteria

| what | scale up when | scale down when | limit |
|---|---|---|---|
| backend pods (HPA) | CPU above 70 % of the request (3.56 m per user) | CPU below 70 % for 5 min (HPA default behaviour) | min 3, max 15 (prod) |
| frontend, Traefik pods | CPU above 70 % of the request | same | min 3, max 6 (prod) |
| nodes (cluster autoscaler) | a pod cannot be scheduled | node under 50 % requested for 10 min | per node group max (10.5) |
| main node size | backend above 12 pods for most of the day | - | then larger nodes, not more |
| database | CPU above 70 % for 15 min, or connections above 70 % of `max_connections`, or storage above 80 % | - | next size class; storage auto-grow |
| Prometheus | used size (blocks + WAL + head chunks) above 80 % of `retentionSize`, or RAM above 80 % of the limit | - | larger `retentionSize` and volume together, or a larger memory limit |
| Loki | bucket growth above the ESTIMATE of 5.3 | - | review retention and log volume |
| users | more than 1475 simultaneous users | - | raise the backend max and the main node max |

---

## 12. Not measured and limits of the data

- TLS CPU cost, traffic between zones, through load balancers and through NAT.
- Several backend replicas, Traefik instead of ingress-nginx, PgBouncer, the migration job.
- Latency and connection limits of the managed database.
- A pipeline after a real code change (between warm and cold, 8.3).
- Loki RAM with one year of logs; Prometheus RAM in a multi-node cluster (11.4 is an
  ESTIMATE).
- Test environment load: ASSUMPTION of 100 users for 8 h per day.
- The open connections of the frontend nginx.
- The provider's reserved node capacity and system pods (ASSUMPTION 100 m / 200 Mi per node).
- The control plane (kube-apiserver 152.7 m and etcd 62.0 m at 1000 users) is managed by the
  provider in the cloud and is not sized here.

---

## 13. Review criteria and sections

| review criterion | section |
|---|---|
| Infrastructure Analysis Report exists | this document |
| Resource utilization metrics include peak and average CPU & RAM usage for each infrastructure component | 4.1, 4.2, 4.4, 4.5 |
| Network traffic volumes are documented for both internal and external communications | 4.3, 8.1, 8.2 |
| Student can explain their approach on metric collections | 3 |
| Dependency map clearly shows all service connections and data flow directions between infrastructure components | 7.1 to 7.10, 8.1 |
| Network traffic volumes are documented for key operations (CI/CD pipeline, deployments) | 8.3 |
| Report documents required cloud security mechanisms | 9.1 to 9.4 |
| Student can explain different cloud security mechanisms | 9 |
| Student can identify and explain potential security challenges in cloud migration compared to on-premises infrastructure | 9.5, 7.11 |
| Document lists detailed specifications for all servers, including compute, storage, and network resources | 10.2 to 10.7 |
| Kubernetes infrastructure requirements are properly documented, including runtime, network and storage specifications | 10.4, 10.5, 10.7 |
| Student can explain their infrastructure sizing decisions and potential scaling requirements | 11.1 to 11.5 |
| Resource scaling criteria established | 11.6 |
| Student can explain the key differences between cloud deployment models (IaaS, PaaS, SaaS) and identify which model best suits different infrastructure components | 10.10 |
| Student can explain the benefits and drawbacks of High Availability (HA) | 10.11 |
| Brief: CPU & RAM, disk growth and I/O, network, database latency, storage and throughput | 4, 5 |
| Brief: performance bottlenecks, scaling limits, components requiring most resources | 6 |
| Quality: depth of infrastructure analysis and assessment methodology | 3, 12 |
| Quality: depth of resource utilization metrics and performance bottleneck documentation | 4, 5, 6 |
