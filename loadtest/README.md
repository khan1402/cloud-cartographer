<!--
loadtest/README.md - how the load test of the Sample application works and how to run it.
Where it runs: Locust on carto-vm (user devops, outside the Minikube container, in tmux);
the control script, the account script and the collector on the WSL laptop.
How to use: read it before the first run; the commands below are run from the repo root.
-->

# Load test and performance baseline

This folder has the load generator (Locust) and its inputs. `scripts/loadtest-vm.sh` (on
the laptop) copies them to carto-vm and starts `scripts/run-loadtest.sh` there in tmux. The
results are copied back to `docs/measurements/` and read with
`scripts/collect-loadtest-results.py` on the laptop.

Locust runs on carto-vm itself, outside the Minikube container, as the user devops:
- The first run from the laptop over Wi-Fi was limited by the test setup, not by the
  application (see `docs/build-log.md`): up to 500 users by the Wi-Fi, and from the ramp to
  1000 users also by the connections of the VM nginx (`worker_connections 768`). On carto-vm
  there is no Wi-Fi between Locust and the cluster, and the VM nginx now has
  `worker_connections 4096` and 8192 open files per worker.
- The run goes on when the laptop sleeps or loses Wi-Fi, because it runs in tmux on carto-vm.
- Locust sends to `app.192.168.0.122.nip.io`. On carto-vm this name points to 192.168.0.122
  through `/etc/hosts`, so the requests take the same way as those of an external user: the VM
  nginx (TCP forwarder, port 80), then the Ingress. No internet DNS is needed.
- Locust is not in a pod and not in the node container. So the per-pod values and the node
  cgroup values do NOT include Locust. The VM values of node-exporter (CPU, RAM, network of
  the whole VM) DO include it. CPU and RAM of every Locust process are recorded, so this share
  is known.

## Files

- `locustfile.py`: the simulated users, the load steps, the stop rules, the phase records
  and the Locust process sampler.
- `requirements.txt`: Locust 2.48.0 and all its libraries, each with an exact version and a
  SHA-256 hash.
- `growth-inputs.toml`: the growth ASSUMPTIONS (new accounts per month, daily profile, upper
  bound). The collection script reads them, and they can be changed in this one place.
- `test-accounts.secret`: the test accounts with their random passwords. This file is created
  by `scripts/loadtest-create-accounts.py` with mode 600. It is ignored by Git (`*.secret`)
  and is never printed.

## Setup (once, on the WSL laptop)

```bash
python3 scripts/loadtest-create-accounts.py     # only if loadtest/test-accounts.secret is missing
bash scripts/loadtest-vm.sh setup
```

`loadtest-vm.sh setup` first checks the tools on carto-vm: the `TOOLS` list of
`run-loadtest.sh` plus the tools of the setup itself. If one is missing, it stops and prints
the `apt-get install` command (docker, kubectl and minikube come from
`scripts/setup-cluster.sh`). Then it puts everything into `~/cloud-cartographer-loadtest/` of devops on
carto-vm:
- uv 0.14.0 into `~/.local/bin`. The download is checked against its official SHA-256 before
  it is installed; a wrong hash stops the setup.
- Python 3.12.16 through uv (uv checks the SHA-256 of the Python build itself). The Python 3.10
  of the system is not used and not changed.
- the venv `.venv/` with `pip install --require-hashes -r loadtest/requirements.txt`
- `loadtest/locustfile.py`, `loadtest/requirements.txt`, `scripts/run-loadtest.sh` and
  `VERSION.json` (Git commit, uncommitted changes yes / no, SHA-256 of each copied file)
- `loadtest/test-accounts.secret` with mode 600. It is sent through ssh stdin, never as a
  command argument, and is never printed.
- a block in `/etc/hosts` (between `# BEGIN cloud-cartographer loadtest` and
  `# END cloud-cartographer loadtest`) with `app.192.168.0.122.nip.io` and
  `prometheus.192.168.0.122.nip.io`. sudo asks for the password of devops.

It is safe to run again: uv, Python and the venv are skipped when the version is already
there, the files and the `/etc/hosts` block are replaced. After a change of
`locustfile.py` or `run-loadtest.sh` it is run again, so carto-vm has the same files as the
repo.

The account script creates 50 accounts, `loadtest-01@example.com` to `loadtest-50@example.com`,
in batches of 10. The backend leaks one database connection for every register request, so the
script restarts the backend after each batch and once more at the end. It records the
connection counts before and after each batch as evidence of the leak. It is safe to run again:
existing accounts are checked with a login and are not created again.

## User model (assumptions)

- One simulated user = one browser. After every action it waits 5 to 15 s (average 10 s).
- One visit = arrival on `/`, login, 3 reloads of `/session`, logout.
  - Arrival without a token sends `GET /api/session` with "Authorization: undefined", as the
    real page does. The 401 answer is expected and counts as a success. Then `GET /api/logout`.
  - 30 % of the visits are new visitors with an empty cache. They also load the `/static/` files,
    `manifest.json` and `favicon.ico`. Returning visitors send conditional requests for
    `index.html` and `config.js` (answer 304) and do not request `/static/` again
    (nginx sets "expires 1y").
  - Each user's FIRST visit always has an empty cache, so the first visits of all users load the
    static files. Most of this happens during the ramp and the warm-up, which are not part of
    the measured window.
- No register requests during the test: the accounts exist before the run, because each register
  request leaks a database connection.
- One canary user calls `/api/ping` once per second in every phase. It shows the delay of the
  whole chain without database work. It is counted in the totals and subtracted in the growth rates.

## Checks: a wrong answer is a failure

- `/api/session` with a token passes only if `user.email` is the account's email. When the
  database fails, the backend returns 200 with an empty user.
- `/api/login` of a known account must return `success` and a token. When the database fails,
  the backend returns 401.

Failures are of two kinds, and the summary shows them apart:
- HTTP errors: the server answered with an error code or a wrong content.
- Connection errors: no complete HTTP answer (connection refused or reset, timeout). The Locust
  file writes these as "connection error: <type>: <text>". On carto-vm there is no Wi-Fi in
  between, so they count in the 1 % rule (see "Success and stop rules").
  - The HTTP client of Locust (geventhttpclient) sends a GET once more when the connection
    closes without an answer, as a browser does. It does not do this for a POST. So a
    connection error of a GET means that both tries failed.

## Load profiles

The short profile is the default. Locust takes about 39 min (35 min of phases, plus ramps at
5 new users per second up and 50 per second down):

| phase | users | hold | measured window |
|---|---|---|---|
| idle | 0 | 5 min | 235 s |
| users-100 | 100 | 5 min | 235 s |
| users-500 | 500 | 5 min | 235 s |
| users-1000 | 1000 | 15 min | 835 s |
| cooldown | 0 | 5 min | 285 s |

The growth tables of the summary need measured steps at 100 and 1000 users
(`growth-inputs.toml`). The short profile has both.

The full profile (`--full`, about 1 h 45 min of Locust) is kept, but not planned: idle 15 min, 100 users 15 min, 250 / 500 / 750 users 10 min each, 1000 users
30 min, cooldown 10 min.

The measured window of a phase starts 60 s after its target user count is reached. The ramp
and the warm-up are not measured. The cooldown is measured from 10 s after its start: Locust
workers report every 3 s, so requests of the last load step arrive in the first seconds of the
cooldown. The collection script also ends every server-side window (Prometheus, Loki,
samplers) 5 s before the phase end. The phase times are whole seconds (Locust and the cluster
use the same clock of carto-vm). Locust also starts the first users of a ramp in one
batch. Without the 5 s, the first page loads of the next step would be counted in the phase
before it.

The trial profile (`--trial`, about 6 min: idle 1 min, 10 users 2 min, 100 users 2 min,
cooldown 1 min, warm-up 30 s) tests the whole chain: the Locust checks, `phases.csv`, the
samplers and the collection script. Its results get the label "trial", the summary has a
"TRIAL RUN - NOT FOR THE REPORT" banner, and its numbers are never used in the documents.

## Success and stop rules

- A load step passes when, in the ingress access log of its window:
  - the p95 of `upstream_response_time` of `/api/login` is at most 2 s, and that of every other
    path at most 1 s (p95 of `request_time` is shown next to it)
  - HTTP errors plus connection errors are below 1 % of the Locust requests. The summary
    shows both parts, for example "FAIL: failures 1.53 % (HTTP errors 0.03 %, connection
    errors 1.50 %)".
- The Locust times include the client side (Locust and the VM nginx). They stay in the summary
  next to the server times and do not decide.
- Connection errors count, because there is no Wi-Fi between Locust and the cluster: a lost
  connection is a problem of the VM nginx, the Ingress or the application. The summary
  compares them with the server side of the same phase: Locust requests against the access log
  lines, status 499, `[error]` lines of the ingress controller, and `[error]` and
  `worker_connections` lines of the frontend. When the server logs show no trace, the next
  place to look is `/var/log/nginx/error.log` of the VM nginx on carto-vm (it is not in Loki).
- For the old run from the laptop (`run-info.json` without `load_generator`) the collector
  keeps the old rule: connection errors are shown and do not decide.
- The onset of the p95 limit (section "Bottlenecks") uses the same server times: the p95 per
  path over the last 30 s, every 10 s, above its limit for 30 s in a row.
- The stop rules below use the Locust values (they protect the run, they are not the result).
- Automatic stop: more than 10 % failures, OR p95 above 10 s, OR the busiest Locust process
  above 90 % of one core, during 2 minutes without a break (checked every 10 s). Each Locust
  process uses at most one core, so a process at 90 % means that Locust itself becomes the
  limit. The CPU of the whole VM is not used, because it also contains the application. The remaining load steps are then skipped, and
  the cooldown still runs. `phases.csv` marks each phase as done, stopped, not run or
  interrupted.
- The stop takes effect after the ramp that is running ends (Locust finishes a started ramp).
  This is at most 100 s later in the short profile (the ramp from 500 to 1000 users), and at
  most 50 s in the full profile.

## Run (all commands on the WSL laptop)

```bash
bash scripts/loadtest-vm.sh start           # short profile, about 42 min in all
bash scripts/loadtest-vm.sh start --trial   # chain test, about 6 min
bash scripts/loadtest-vm.sh status          # phases and the last status lines, without tmux
bash scripts/loadtest-vm.sh attach          # reconnect to the tmux session
bash scripts/loadtest-vm.sh fetch           # copy the newest run to docs/measurements/
```

`start` opens the tmux session "loadtest" on carto-vm and attaches to it. The script waits
for Enter before the load starts. Leave tmux without stopping the run with Ctrl+B, then D.
The laptop can then sleep or lose Wi-Fi. The console output also goes to
`~/cloud-cartographer-loadtest/logs/console-<UTC>.log` on carto-vm. When the run ends, the
tmux window shows the exit code and waits for Enter. `fetch` refuses a run that is still
running.

`run-loadtest.sh` refuses to start outside tmux or without the local Minikube container. It
checks the preconditions first:
- Locust version and the accounts file
- name resolution: both nip.io names must point to 192.168.0.122 (`/etc/hosts`)
- app, Prometheus and ArgoCD (Synced, Healthy, no sync running)
- no CI job pods, VM disk below 70 %
- open files of Locust: the hard limit must be at least 10000; the soft limit is raised to
  10000 for the run. Each user holds open connections, and Locust itself asks for 10000.
- the VM nginx (TCP forwarder): each forwarded connection uses 2 nginx connections, and
  nginx does not spread the connections evenly over its workers. So each worker must hold
  2 x (users + 1 canary) x 1.25 connections: 2503 for 1000 users. The check reads
  `worker_connections` from `/etc/nginx/nginx.conf` and "Max open files" of each worker from
  `/proc`, plus the local port range and the conntrack table. Only the workers of the VM's
  own nginx count: the children of the master PID in `/run/nginx.pid`, without workers that
  are shutting down. The nginx workers of the ingress controller and the frontend run in the
  Minikube container, but are visible on the VM too, so a search by process name would also
  find them. If a value is too low, the
  script stops and prints the fix. The Ubuntu default (`worker_connections 768`) is too low
  for 1000 users. `scripts/setup-cluster.sh` sets the values below for a new VM. On the live
  VM the fix is a manual change on carto-vm:
  - in `/etc/nginx/nginx.conf`: `worker_rlimit_nofile 8192;` at the top and
    `worker_connections 4096;` in the `events` block
  - then `sudo nginx -t && sudo systemctl reload nginx`
- node cgroup files: one read of every value the node sampler needs (CPU, throttling,
  memory). A missing value stops the script before the start.
- CPU basis: 16 VM CPUs, cpu.max "max" and no Docker CPU limit are expected; otherwise a
  warning

Then it restarts the backend, which closes connections leaked earlier, and waits for Enter.
During the run it prints one status line per minute: phase, users, requests/s, failures,
p95, database connections and the CPU of the busiest Locust process.

During the run: keep the browser closed (no Grafana, Prometheus or ArgoCD tabs), start
nothing else on carto-vm, and do not push to Git (a push would start the pipeline).

## Result files

All results are written to `docs/measurements/loadtest-<UTC>-<label>/`:

- `run-info.json`: settings, versions, CPU basis and the values behind it, the node cgroup
  values of the preflight, open-files limits, the forwarder check, Git commit (from
  `VERSION.json`), and `load_generator`: where the load came from (host, path, whether the VM
  values and the pod and node cgroup values include Locust). Runs without this key came from
  the laptop over Wi-Fi.
- `phases.csv`: start, hold, measured window, end and status of every phase
- `phase-stats.csv`, `phase-failures.csv`: Locust results per phase and request (window only)
- `locust_*.csv`, `locust-report.html`, `locust-log.txt`: Locust's own files
- `status.txt`: the status lines
- `loadgen-sampler.csv`: every 5 s, CPU and RAM of carto-vm and of all Locust processes (the
  master and its 4 workers): number of processes, CPU sum and busiest process (% of one core),
  RSS sum and largest RSS. The old laptop run has `laptop-sampler.csv` instead.
- `db-sampler.csv`: database connections from `ps` in the postgres container every 15 s, plus
  WAL, sessions and commits through SQL when a connection is still possible. When kubectl
  fails, the connection columns stay empty (not 0).
- `node-cpu-sampler.csv`: CPU use, throttling (cpu.stat, cpu.max) and memory (memory.current,
  memory.stat) of the Minikube node container, from its own cgroup files every 15 s. Prometheus
  has no series for the node container (kube-prometheus-stack drops cAdvisor series without a pod).
  The CPU utilisation is calculated against 16 cores. The node container has no CPU quota
  (Docker NanoCpus 0, cpu.max "max", nr_periods 0), so it can use all 16 vCPUs of the VM.
  `minikube start --cpus=14` is not applied as a limit.
- `disk-start.txt`, `disk-end.txt`, `disk-later.txt`: VM disk and volume sizes

The samplers start in the idle phase, so their own load is part of the baseline.

After the run (on the WSL laptop):

```bash
bash scripts/loadtest-vm.sh fetch
python3 scripts/collect-loadtest-results.py run docs/measurements/loadtest-<UTC>-<label>
bash scripts/loadtest-vm.sh disk-later loadtest-<UTC>-<label>     # 2 h 15 min or more after the end
python3 scripts/collect-loadtest-results.py run docs/measurements/loadtest-<UTC>-<label>
```

The collection script writes `docs/measurements/loadtest-<UTC>-<label>-summary.md`. It has
the average and peak per component and phase, and sections for the node, the database,
external and internal traffic, the load generator, bottlenecks, checks and the growth ESTIMATE. Every
query, with its time and raw result, goes to `collected-queries.json` in the run directory.
A missing value is written as "TODO: measure" together with its query. Loki writes its chunks
to disk later, so the stored size of the logs (the compression ratio) can only be measured
with `disk-later`.

External traffic of a run on carto-vm comes from the ingress access log and the ingress pod
counters. There are no laptop network counters for these runs.

The summary of `loadtest-20261227T175636Z-run` (laptop over Wi-Fi) starts with the banner
"TEST SETUP LIMITED (Wi-Fi and VM nginx) - NOT FOR THE REPORT", also when it is collected
again. Its files are kept,
and its numbers are not used in the documents.

## Limits of this method

- One short run: each load step is measured once, 235 s per step (835 s at 1000 users). There
  is no second run to show how much the values vary between runs.
- Locust shares carto-vm with the cluster: its CPU and RAM, and the VM nginx. The application
  can use less CPU than it would with a separate load generator. The Locust process sampler
  shows how much Locust used. The per-pod and node container values do not include it; the VM
  values of node-exporter do.
- The VM nginx serves both Locust and the application traffic, so its limits apply to the
  test. The preflight checks them, but its log is not in Loki.
- No real internet path: there is no Wi-Fi or internet latency between Locust and the cluster.
  Response times come from the server log. `upstream_response_time` is the time from the
  ingress to the answer of the frontend or backend. `request_time` also includes reading the
  request and sending the answer to the client. The time a real user waits on the internet is
  not measured.
- Locust uses 4 worker processes. A worker uses at most one core; the stop rule protects
  against Locust itself becoming the limit.

## After the last run: cleanup

1. Remove everything the test put on carto-vm (on the WSL laptop):
   ```bash
   bash scripts/loadtest-vm.sh cleanup
   ```
   It refuses while the tmux session runs, and when a run on carto-vm was not fetched to
   `docs/measurements/` yet (`--force` removes it anyway). After "yes" it removes Python
   3.12.16 of uv, uv itself with its cache and data (only if this script installed it),
   `~/cloud-cartographer-loadtest/` with the venv, the accounts file, the runs and the console
   logs, and the `/etc/hosts` block. The nginx change, if one was made, stays: it is a manual
   change and is undone manually.
2. Delete the test accounts from the database and `loadtest/test-accounts.secret` on the
   laptop. The commands for this are in `docs/build-log.md`.
