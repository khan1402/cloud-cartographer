# Load test summary - loadtest-20261227T191339Z-run

- Date: 2026-12-27 19:13:42 to 2026-12-27 19:52:20 UTC. Profile: short. Label: run. Locust 2.48.0, --processes 4, FastHttpUser.
- Target: http://app.192.168.0.122.nip.io. Accounts: 50. Users per phase: see the phase list. Git commit c176142 (uncommitted changes: no).
- User model: think time [5.0, 15.0] s, 3 reloads per visit, 30 % new visitors, 1 canary user (/api/ping 1/s).
- Node CPU basis: 16 cores. The node container has no CPU quota (Docker CPU limit: none (Docker NanoCpus 0); cpu.max 'max', nr_periods 0), so it can use all 16 vCPUs of the VM; 'minikube start --cpus=14' is not applied as a limit. Locust and the cluster use the clock of carto-vm (no offset). Backend connections at the start: 1.
- Load generator: Locust on cloud-cartographer: carto-vm, outside the Minikube container (user devops, tmux). Path: Locust -> VM nginx (TCP forwarder, 192.168.0.122:80) -> Ingress, all on carto-vm; no Wi-Fi. Open files of Locust: soft 10000, hard 1048576. Forwarder (VM nginx): 16 workers, 4096 connections usable per worker, 2503 needed for 1000 users.
- Method limits: one short run; Locust runs on carto-vm, so it shares the CPU, the RAM and the VM nginx with the application (its own CPU and RAM: section 'Load generator'); PASS/FAIL uses the server times of the ingress access log.
- Definitions: window = phase from window_start (target users reached + warm-up) to 5 s before its end (phase borders: whole-second times, clock offset, Locust starts a ramp's first users in one batch); the cooldown from 10 s after its hold (Locust workers report every 3 s). Prometheus, Loki and the samplers use this window. average = avg_over_time((rate(x[1m]))[W:15s]); peak = max_over_time(same) = the highest 1-minute average. RAM = working set, average and highest of the 15 s values.
- Queries: every query with its time and raw result is in collected-queries.json in the run directory. The per-component queries are those of scripts/build-dashboards.py (USAGE).

## Phases

| phase | kind | users | ramp start | window start | end | status | note |
|---|---|---|---|---|---|---|---|
| idle | idle | 0 | 2026-12-27 19:13:42 | 2026-12-27 19:14:43 | 2026-12-27 19:18:44 | done |  |
| users-100 | load | 100 | 2026-12-27 19:18:44 | 2026-12-27 19:20:03 | 2026-12-27 19:24:04 | done |  |
| users-500 | load | 500 | 2026-12-27 19:24:04 | 2026-12-27 19:26:24 | 2026-12-27 19:30:24 | done |  |
| users-1000 | load | 1000 | 2026-12-27 19:30:24 | 2026-12-27 19:33:04 | 2026-12-27 19:47:05 | done |  |
| cooldown | cooldown | 0 | 2026-12-27 19:47:05 | 2026-12-27 19:47:34 | 2026-12-27 19:52:25 | done |  |

## Results per step (server times from the ingress access log)

PASS/FAIL rule of a load step: p95 of upstream_response_time per path (ingress access log, Loki) at most 2 s for /api/login and at most 1 s for every other path, and HTTP errors and connection errors together below 1 % of the requests. Locust runs on carto-vm, so there is no Wi-Fi between Locust and the ingress: connection errors count in the rule. The Locust times are shown below; they do not decide, because the server times measure the application without Locust's own waiting. Failures are split: HTTP errors = the server answered with an error code or a wrong content; connection errors = no complete answer (refused, reset, timeout). Requests/s: load steps from the Locust window (phase-stats.csv); idle and cooldown from locust_stats_history.csv in the server-side window (without the border requests). Failure shares: Locust window (phase-failures.csv). The canary is part of the totals.

| phase | users | requests/s (Locust) | HTTP errors (server answered) | connection errors (no answer) | highest p95 upstream_response_time (path, against its limit) | result |
|---|---|---|---|---|---|---|
| idle | 0 | 1.00 (237 requests) | 0.000 % (0) | 0.000 % (0) | /api/ping 0.002 s (limit 1 s) | - |
| users-100 | 100 | 29.3 | 0.000 % (0) | 0.000 % (0) | /api/login 0.212 s (limit 2 s) | PASS |
| users-500 | 500 | 144.5 | 0.000 % (0) | 0.000 % (0) | /api/login 0.211 s (limit 2 s) | PASS |
| users-1000 | 1000 | 286.9 | 0.000 % (0) | 0.000 % (0) | /api/login 0.214 s (limit 2 s) | PASS |
| cooldown | 0 | 1.00 (285 requests) | 0.000 % (0) | 0.000 % (0) | /api/ping 0.002 s (limit 1 s) | - |

**idle** (0 users)

Server times, ingress access log, window 2026-12-27 19:14:43 to 2026-12-27 19:18:39 UTC (seconds):

| path | requests | p95 upstream_response_time | p95 request_time | limit | within limit |
|---|---|---|---|---|---|
| /api/ping | 236 | 0.002 | 0.002 | 1 | yes |

Locust, client side (not part of the rule), Locust window 2026-12-27 19:14:43 to 2026-12-27 19:18:44 UTC:

| request | requests | req/s | failures % | avg ms | p50 ms | p95 ms | p99 ms | avg body bytes |
|---|---|---|---|---|---|---|---|---|
| api ping (canary) | 240 | 0.999 | 0.0 | 3.6 | 4 | 4 | 6 | 4.0 |
| Aggregated | 240 | 0.999 | 0.0 | 3.6 | 4 | 4 | 6 | 4.0 |

**users-100** (100 users)

Server times, ingress access log, window 2026-12-27 19:20:03 to 2026-12-27 19:23:59 UTC (seconds):

| path | requests | p95 upstream_response_time | p95 request_time | limit | within limit |
|---|---|---|---|---|---|
| / | 375 | 0.002 | 0.002 | 1 | yes |
| /api/login | 389 | 0.212 | 0.212 | 2 | yes |
| /api/logout | 759 | 0.002 | 0.002 | 1 | yes |
| /api/ping | 236 | 0.002 | 0.002 | 1 | yes |
| /api/session | 1972 | 0.002 | 0.002 | 1 | yes |
| /config.js | 1583 | 0.001 | 0.001 | 1 | yes |
| /favicon.ico | 98 | 0.001 | 0.001 | 1 | yes |
| /manifest.json | 98 | 0.001 | 0.001 | 1 | yes |
| /session | 1208 | 0.002 | 0.002 | 1 | yes |
| /static/css/main.9ab1826b.css | 98 | 0.001 | 0.001 | 1 | yes |
| /static/js/main.caa52fa9.js | 98 | 0.006 | 0.006 | 1 | yes |

Locust, client side (not part of the rule), Locust window 2026-12-27 19:20:03 to 2026-12-27 19:24:04 UTC:

| request | requests | req/s | failures % | avg ms | p50 ms | p95 ms | p99 ms | avg body bytes |
|---|---|---|---|---|---|---|---|---|
| api login | 400 | 1.665 | 0.0 | 208.8 | 210 | 210 | 220 | 495.5 |
| api logout | 391 | 1.628 | 0.0 | 3.2 | 3 | 4 | 9 | 2.0 |
| api logout (after arrival) | 385 | 1.603 | 0.0 | 2.7 | 3 | 3 | 4 | 2.0 |
| api ping (canary) | 240 | 0.999 | 0.0 | 3.2 | 3 | 4 | 12 | 4.0 |
| api session | 1619 | 6.74 | 0.0 | 3.8 | 4 | 4 | 9 | 176.8 |
| api session (no token, 401 expected) | 385 | 1.603 | 0.0 | 2.9 | 3 | 3 | 10 | 44.0 |
| config.js | 1604 | 6.677 | 0.0 | 2.5 | 3 | 3 | 3 | 1.9 |
| favicon.ico | 103 | 0.429 | 0.0 | 2.6 | 3 | 3 | 3 | 574.0 |
| manifest.json | 103 | 0.429 | 0.0 | 2.5 | 3 | 3 | 3 | 317.0 |
| page / | 385 | 1.603 | 0.0 | 3.0 | 3 | 4 | 4 | 153.6 |
| page /session | 1219 | 5.075 | 0.0 | 3.1 | 3 | 4 | 4 | 52.3 |
| static css | 103 | 0.429 | 0.0 | 2.6 | 3 | 3 | 3 | 396.0 |
| static js | 103 | 0.429 | 0.0 | 8.4 | 8 | 13 | 16 | 232536.0 |
| Aggregated | 7040 | 29.306 | 0.0 | 14.8 | 3 | 210 | 210 | 3510.4 |

**users-500** (500 users)

Server times, ingress access log, window 2026-12-27 19:26:24 to 2026-12-27 19:30:19 UTC (seconds):

| path | requests | p95 upstream_response_time | p95 request_time | limit | within limit |
|---|---|---|---|---|---|
| / | 1937 | 0.001 | 0.001 | 1 | yes |
| /api/login | 1946 | 0.211 | 0.211 | 2 | yes |
| /api/logout | 3878 | 0.002 | 0.002 | 1 | yes |
| /api/ping | 235 | 0.003 | 0.003 | 1 | yes |
| /api/session | 9784 | 0.005 | 0.005 | 1 | yes |
| /config.js | 7839 | 0.001 | 0.001 | 1 | yes |
| /favicon.ico | 614 | 0.001 | 0.001 | 1 | yes |
| /manifest.json | 614 | 0.001 | 0.001 | 1 | yes |
| /session | 5902 | 0.001 | 0.001 | 1 | yes |
| /static/css/main.9ab1826b.css | 614 | 0.001 | 0.001 | 1 | yes |
| /static/js/main.caa52fa9.js | 614 | 0.006 | 0.006 | 1 | yes |

Locust, client side (not part of the rule), Locust window 2026-12-27 19:26:24 to 2026-12-27 19:30:24 UTC:

| request | requests | req/s | failures % | avg ms | p50 ms | p95 ms | p99 ms | avg body bytes |
|---|---|---|---|---|---|---|---|---|
| api login | 1983 | 8.257 | 0.0 | 205.9 | 210 | 210 | 220 | 495.5 |
| api logout | 1986 | 8.269 | 0.0 | 3.3 | 3 | 6 | 14 | 2.0 |
| api logout (after arrival) | 1980 | 8.244 | 0.0 | 2.9 | 3 | 3 | 15 | 2.0 |
| api ping (canary) | 240 | 0.999 | 0.0 | 3.2 | 3 | 5 | 14 | 4.0 |
| api session | 8005 | 33.332 | 0.0 | 4.0 | 3 | 7 | 18 | 176.8 |
| api session (no token, 401 expected) | 1980 | 8.244 | 0.0 | 3.3 | 3 | 8 | 15 | 44.0 |
| config.js | 8001 | 33.315 | 0.0 | 2.5 | 2 | 3 | 4 | 2.4 |
| favicon.ico | 632 | 2.632 | 0.0 | 2.6 | 3 | 3 | 3 | 574.0 |
| manifest.json | 632 | 2.632 | 0.0 | 2.5 | 3 | 3 | 3 | 317.0 |
| page / | 1980 | 8.244 | 0.0 | 2.8 | 3 | 3 | 4 | 183.2 |
| page /session | 6021 | 25.071 | 0.0 | 2.8 | 3 | 3 | 4 | 60.8 |
| static css | 632 | 2.632 | 0.0 | 2.6 | 3 | 3 | 4 | 396.0 |
| static js | 632 | 2.632 | 0.0 | 7.8 | 7 | 10 | 14 | 232536.0 |
| Aggregated | 34704 | 144.502 | 0.0 | 14.8 | 3 | 210 | 210 | 4351.6 |

**users-1000** (1000 users)

Server times, ingress access log, window 2026-12-27 19:33:04 to 2026-12-27 19:47:00 UTC (seconds):

| path | requests | p95 upstream_response_time | p95 request_time | limit | within limit |
|---|---|---|---|---|---|
| / | 13862 | 0.001 | 0.001 | 1 | yes |
| /api/login | 13861 | 0.214 | 0.213 | 2 | yes |
| /api/logout | 27738 | 0.004 | 0.004 | 1 | yes |
| /api/ping | 836 | 0.005 | 0.005 | 1 | yes |
| /api/session | 69403 | 0.007 | 0.007 | 1 | yes |
| /config.js | 55543 | 0.001 | 0.001 | 1 | yes |
| /favicon.ico | 4212 | 0.001 | 0.001 | 1 | yes |
| /manifest.json | 4212 | 0.001 | 0.001 | 1 | yes |
| /session | 41680 | 0.001 | 0.001 | 1 | yes |
| /static/css/main.9ab1826b.css | 4212 | 0.001 | 0.001 | 1 | yes |
| /static/js/main.caa52fa9.js | 4212 | 0.006 | 0.006 | 1 | yes |

Locust, client side (not part of the rule), Locust window 2026-12-27 19:33:04 to 2026-12-27 19:47:05 UTC:

| request | requests | req/s | failures % | avg ms | p50 ms | p95 ms | p99 ms | avg body bytes |
|---|---|---|---|---|---|---|---|---|
| api login | 13942 | 16.589 | 0.0 | 201.5 | 210 | 220 | 230 | 495.5 |
| api logout | 13946 | 16.594 | 0.0 | 3.4 | 3 | 8 | 15 | 2.0 |
| api logout (after arrival) | 13936 | 16.582 | 0.0 | 2.9 | 2 | 4 | 14 | 2.0 |
| api ping (canary) | 840 | 0.999 | 0.0 | 3.3 | 3 | 7 | 12 | 4.0 |
| api session | 55853 | 66.458 | 0.0 | 4.4 | 3 | 9 | 39 | 176.8 |
| api session (no token, 401 expected) | 13936 | 16.582 | 0.0 | 3.3 | 3 | 8 | 15 | 44.0 |
| config.js | 55847 | 66.451 | 0.0 | 2.4 | 2 | 3 | 4 | 2.3 |
| favicon.ico | 4234 | 5.038 | 0.0 | 2.5 | 2 | 3 | 4 | 574.0 |
| manifest.json | 4234 | 5.038 | 0.0 | 2.5 | 2 | 3 | 4 | 317.0 |
| page / | 13936 | 16.582 | 0.0 | 2.7 | 3 | 3 | 5 | 174.4 |
| page /session | 41911 | 49.869 | 0.0 | 2.7 | 3 | 3 | 5 | 57.9 |
| static css | 4234 | 5.038 | 0.0 | 2.5 | 2 | 3 | 4 | 396.0 |
| static js | 4234 | 5.038 | 0.0 | 7.3 | 7 | 10 | 13 | 232536.0 |
| Aggregated | 241083 | 286.857 | 0.0 | 14.7 | 3 | 190 | 210 | 4199.6 |

**cooldown** (0 users)

Server times, ingress access log, window 2026-12-27 19:47:34 to 2026-12-27 19:52:20 UTC (seconds):

| path | requests | p95 upstream_response_time | p95 request_time | limit | within limit |
|---|---|---|---|---|---|
| /api/ping | 286 | 0.002 | 0.002 | 1 | yes |

Locust, client side (not part of the rule), Locust window 2026-12-27 19:47:34 to 2026-12-27 19:52:25 UTC:

| request | requests | req/s | failures % | avg ms | p50 ms | p95 ms | p99 ms | avg body bytes |
|---|---|---|---|---|---|---|---|---|
| api ping (canary) | 291 | 1.001 | 0.0 | 3.6 | 4 | 4 | 6 | 4.0 |
| Aggregated | 291 | 1.001 | 0.0 | 3.6 | 4 | 4 | 6 | 4.0 |

## Connection errors against the server logs

A connection error is a request without a complete HTTP answer. Before a cause is named, it is compared with the server side in the same phase: (1) requests that Locust completed (history, in the server-side window) against the lines of the ingress access log; (2) status 499 in the access log (the client closed the connection before the answer); (3) '[error]' lines of the ingress controller; (4) '[error]' and 'worker_connections' lines of the frontend nginx. No trace on the server side means the request did not reach the ingress: Locust itself or the VM nginx forwarder. Its log (/var/log/nginx/error.log on carto-vm) is not in Loki and is read before a cause is named. Locust runs on carto-vm: there is no Wi-Fi in between, and connection errors count in the 1 % rule.

| phase | users | connection errors (Locust window) | requests completed (Locust, server window) | access log lines (application) | Locust minus access log | status 499 (access log) | ingress [error] lines | frontend [error] lines | frontend worker_connections lines | finding |
|---|---|---|---|---|---|---|---|---|---|---|
| idle | 0 | 0 | 237 | 236 | 1 | 0 | 0 | 0 | 0 | no connection errors |
| users-100 | 100 | 0 | 6861 | 6914 | -53 | 0 | 0 | 0 | 0 | no connection errors |
| users-500 | 500 | 0 | 33844 | 33977 | -133 | 0 | 0 | 0 | 0 | no connection errors |
| users-1000 | 1000 | 0 | 239308 | 239771 | -463 | 0 | 0 | 0 | 0 | no connection errors |
| cooldown | 0 | 0 | 285 | 286 | -1 | 0 | 0 | 0 | 0 | no connection errors |

- 'Locust minus access log' includes the requests of the 5 s border at the end of a load step and the clock offset; small differences in both directions are normal.

## Bottlenecks

Onset = the first moment in a load phase (ramp included) where a limit is crossed for 30 s in a row. Users = browser users (without the canary), from the Locust history.

- Onset of the failure rate limit (Locust history; HTTP and connection errors together): not reached in this run.
- Onset of the p95 limit (server times: p95 of upstream_response_time per path in the access log over the last 30 s, every 10 s; /api/login above 2 s or another path above 1 s): not reached in this run.

Saturation signals per phase (peak values):

| phase | users | node CPU peak (of 16 cores) | db connections peak (ps) | pg_up average | HTTP 5xx (access log) | 'too many clients' (postgres log) | 'worker_connections' (frontend log) | ingress [error] lines |
|---|---|---|---|---|---|---|---|---|
| idle | 0 | 7.4 % | 2 of 100 | 1.000 | 0 | 0 | 0 | 0 |
| users-100 | 100 | 10.1 % | 4 of 100 | 1.000 | 0 | 0 | 0 | 0 |
| users-500 | 500 | 20.8 % | 4 of 100 | 1.000 | 0 | 0 | 0 | 0 |
| users-1000 | 1000 | 33.3 % | 4 of 100 | 1.000 | 0 | 0 | 0 | 0 |
| cooldown | 0 | 7.7 % | 4 of 100 | 1.000 | 0 | 0 | 0 | 0 |

## CPU, RAM, network and disk per component

One table per component, one row per phase. CPU in millicores (1000 = one core), RAM in MiB, network and disk in KiB/s. Disk: 'no series' = the container's cgroup did no block-device I/O (see docs/build-log.md, monitoring section), it is not a measured 0.

### frontend (namespace sample-app, pods frontend-.*)

| phase | users | CPU (millicores) avg | CPU (millicores) peak | RAM (MiB) avg | RAM (MiB) peak | Network in (KiB/s) avg | Network in (KiB/s) peak | Network out (KiB/s) avg | Network out (KiB/s) peak | Disk read (KiB/s) avg | Disk read (KiB/s) peak | Disk write (KiB/s) avg | Disk write (KiB/s) peak |
|---|---|---|---|---|---|---|---|---|---|---|---|---|---|
| idle | 0 | 0.2 | 0.2 | 4.0 | 4.0 | 0.1 | 0.1 | 0.3 | 0.4 | 0.0 | 0.0 | 0.0 | 0.0 |
| users-100 | 100 | 6.6 | 7.6 | 4.1 | 4.2 | 9.8 | 10.8 | 111.6 | 161.6 | 0.0 | 0.0 | 0.0 | 0.0 |
| users-500 | 500 | 31.0 | 31.9 | 4.2 | 4.2 | 49.3 | 50.8 | 613.8 | 689.1 | 0.0 | 0.0 | 0.0 | 0.0 |
| users-1000 | 1000 | 55.2 | 59.2 | 4.2 | 4.7 | 96.4 | 101.3 | 1179.6 | 1301.2 | 0.0 | 0.0 | 0.0 | 0.0 |
| cooldown | 0 | 2.1 | 31.3 | 4.0 | 4.1 | 3.5 | 43.3 | 36.4 | 503.9 | 0.0 | 0.0 | 0.0 | 0.0 |

### backend (namespace sample-app, pods backend-.*)

| phase | users | CPU (millicores) avg | CPU (millicores) peak | RAM (MiB) avg | RAM (MiB) peak | Network in (KiB/s) avg | Network in (KiB/s) peak | Network out (KiB/s) avg | Network out (KiB/s) peak | Disk read (KiB/s) avg | Disk read (KiB/s) peak | Disk write (KiB/s) avg | Disk write (KiB/s) peak |
|---|---|---|---|---|---|---|---|---|---|---|---|---|---|
| idle | 0 | 2.6 | 2.7 | 2.4 | 2.6 | 0.6 | 0.6 | 0.4 | 0.4 | no series | no series | no series | no series |
| users-100 | 100 | 340.3 | 468.2 | 7.7 | 7.9 | 14.6 | 16.5 | 8.0 | 9.5 | no series | no series | no series | no series |
| users-500 | 500 | 1733.2 | 1833.3 | 8.5 | 8.9 | 68.2 | 72.8 | 35.9 | 38.8 | no series | no series | no series | no series |
| users-1000 | 1000 | 3316.9 | 3559.1 | 9.6 | 10.2 | 139.5 | 143.6 | 73.0 | 75.4 | 0.0 | 0.0 | 0.0 | 0.0 |
| cooldown | 0 | 109.1 | 980.6 | 9.0 | 9.8 | 4.9 | 71.1 | 2.7 | 37.8 | 0.0 | 0.0 | 0.0 | 0.0 |

### postgres (namespace sample-app, pods postgres-[0-9]+)

| phase | users | CPU (millicores) avg | CPU (millicores) peak | RAM (MiB) avg | RAM (MiB) peak | Network in (KiB/s) avg | Network in (KiB/s) peak | Network out (KiB/s) avg | Network out (KiB/s) peak | Disk read (KiB/s) avg | Disk read (KiB/s) peak | Disk write (KiB/s) avg | Disk write (KiB/s) peak |
|---|---|---|---|---|---|---|---|---|---|---|---|---|---|
| idle | 0 | 64.4 | 69.1 | 39.1 | 43.0 | 0.6 | 0.8 | 3.5 | 4.8 | 0.0 | 0.0 | 0.0 | 0.0 |
| users-100 | 100 | 67.6 | 75.0 | 42.1 | 42.3 | 2.1 | 2.4 | 6.7 | 7.7 | 0.0 | 0.0 | 0.0 | 0.0 |
| users-500 | 500 | 79.7 | 84.1 | 42.4 | 46.8 | 7.1 | 7.4 | 19.6 | 20.8 | 0.0 | 0.0 | 0.0 | 0.0 |
| users-1000 | 1000 | 109.1 | 119.1 | 42.2 | 44.2 | 13.1 | 13.8 | 36.2 | 38.4 | 0.0 | 0.0 | 0.0 | 0.0 |
| cooldown | 0 | 64.4 | 88.8 | 42.1 | 42.2 | 0.9 | 5.8 | 4.5 | 16.6 | 0.0 | 0.0 | 0.0 | 0.0 |

### ingress-nginx (namespace ingress-nginx, pods ingress-nginx-controller-.*)

| phase | users | CPU (millicores) avg | CPU (millicores) peak | RAM (MiB) avg | RAM (MiB) peak | Network in (KiB/s) avg | Network in (KiB/s) peak | Network out (KiB/s) avg | Network out (KiB/s) peak | Disk read (KiB/s) avg | Disk read (KiB/s) peak | Disk write (KiB/s) avg | Disk write (KiB/s) peak |
|---|---|---|---|---|---|---|---|---|---|---|---|---|---|
| idle | 0 | 6.8 | 7.4 | 223.1 | 223.4 | 1.0 | 1.1 | 1.0 | 1.0 | 0.0 | 0.0 | 0.0 | 0.0 |
| users-100 | 100 | 37.4 | 41.9 | 223.6 | 223.9 | 135.6 | 232.2 | 142.7 | 242.3 | 0.0 | 0.0 | 0.0 | 0.0 |
| users-500 | 500 | 148.8 | 154.4 | 225.1 | 225.6 | 727.1 | 809.0 | 760.8 | 842.1 | 0.0 | 0.0 | 0.0 | 0.0 |
| users-1000 | 1000 | 271.9 | 286.2 | 226.6 | 227.3 | 1388.0 | 1545.2 | 1455.7 | 1614.8 | 0.0 | 0.0 | 0.0 | 0.0 |
| cooldown | 0 | 19.1 | 147.6 | 224.0 | 225.8 | 59.5 | 926.8 | 62.7 | 973.6 | 0.0 | 0.0 | 0.0 | 0.0 |

### prometheus (namespace monitoring, pods prometheus-kps-prometheus-[0-9]+)

| phase | users | CPU (millicores) avg | CPU (millicores) peak | RAM (MiB) avg | RAM (MiB) peak | Network in (KiB/s) avg | Network in (KiB/s) peak | Network out (KiB/s) avg | Network out (KiB/s) peak | Disk read (KiB/s) avg | Disk read (KiB/s) peak | Disk write (KiB/s) avg | Disk write (KiB/s) peak |
|---|---|---|---|---|---|---|---|---|---|---|---|---|---|
| idle | 0 | 84.7 | 98.7 | 323.6 | 325.1 | 66.6 | 77.7 | 1.9 | 2.1 | 0.0 | 0.0 | 21.1 | 25.0 |
| users-100 | 100 | 85.6 | 100.8 | 318.8 | 320.7 | 66.8 | 76.4 | 1.9 | 2.1 | 0.0 | 0.0 | 21.2 | 24.7 |
| users-500 | 500 | 87.2 | 97.6 | 315.6 | 319.3 | 67.6 | 76.0 | 1.9 | 2.1 | 0.0 | 0.0 | 19.4 | 30.1 |
| users-1000 | 1000 | 81.0 | 94.6 | 309.5 | 315.7 | 67.5 | 83.3 | 1.9 | 2.2 | 0.0 | 0.0 | 19.2 | 26.0 |
| cooldown | 0 | 87.8 | 102.1 | 315.6 | 318.0 | 68.2 | 80.1 | 1.9 | 2.2 | 0.0 | 0.0 | 17.7 | 25.8 |

### grafana (namespace monitoring, pods grafana-.*)

| phase | users | CPU (millicores) avg | CPU (millicores) peak | RAM (MiB) avg | RAM (MiB) peak | Network in (KiB/s) avg | Network in (KiB/s) peak | Network out (KiB/s) avg | Network out (KiB/s) peak | Disk read (KiB/s) avg | Disk read (KiB/s) peak | Disk write (KiB/s) avg | Disk write (KiB/s) peak |
|---|---|---|---|---|---|---|---|---|---|---|---|---|---|
| idle | 0 | 44.3 | 51.1 | 560.8 | 561.0 | 11.7 | 18.6 | 3.6 | 4.1 | 0.0 | 0.0 | 0.8 | 1.2 |
| users-100 | 100 | 44.2 | 52.1 | 560.8 | 560.9 | 13.6 | 20.7 | 3.3 | 3.9 | 1.4 | 5.5 | 0.9 | 1.6 |
| users-500 | 500 | 43.2 | 49.7 | 560.8 | 560.9 | 12.9 | 20.1 | 3.5 | 4.0 | 0.2 | 3.1 | 0.8 | 1.1 |
| users-1000 | 1000 | 41.4 | 49.9 | 560.6 | 560.8 | 13.4 | 24.8 | 3.5 | 4.4 | 0.3 | 4.6 | 0.8 | 1.5 |
| cooldown | 0 | 44.9 | 50.4 | 560.5 | 560.8 | 14.0 | 23.6 | 3.4 | 4.3 | 0.0 | 0.0 | 0.9 | 1.5 |

### loki (namespace monitoring, pods loki-[0-9]+)

| phase | users | CPU (millicores) avg | CPU (millicores) peak | RAM (MiB) avg | RAM (MiB) peak | Network in (KiB/s) avg | Network in (KiB/s) peak | Network out (KiB/s) avg | Network out (KiB/s) peak | Disk read (KiB/s) avg | Disk read (KiB/s) peak | Disk write (KiB/s) avg | Disk write (KiB/s) peak |
|---|---|---|---|---|---|---|---|---|---|---|---|---|---|
| idle | 0 | 24.4 | 26.9 | 96.2 | 105.3 | 1.1 | 1.2 | 2.4 | 3.1 | 0.0 | 0.0 | 2.5 | 15.1 |
| users-100 | 100 | 27.6 | 29.7 | 111.4 | 117.1 | 4.0 | 4.3 | 2.5 | 3.0 | 0.0 | 0.0 | 14.6 | 17.1 |
| users-500 | 500 | 32.9 | 35.7 | 139.0 | 143.0 | 13.2 | 13.8 | 2.4 | 2.9 | 0.0 | 0.0 | 82.5 | 100.1 |
| users-1000 | 1000 | 37.7 | 43.4 | 162.5 | 176.6 | 24.9 | 25.8 | 2.6 | 3.4 | 0.0 | 0.0 | 156.4 | 243.6 |
| cooldown | 0 | 25.5 | 33.1 | 167.9 | 179.0 | 2.2 | 18.5 | 2.4 | 3.0 | 0.0 | 0.0 | 17.4 | 135.5 |

### alloy (namespace monitoring, pods alloy-.*)

| phase | users | CPU (millicores) avg | CPU (millicores) peak | RAM (MiB) avg | RAM (MiB) peak | Network in (KiB/s) avg | Network in (KiB/s) peak | Network out (KiB/s) avg | Network out (KiB/s) peak | Disk read (KiB/s) avg | Disk read (KiB/s) peak | Disk write (KiB/s) avg | Disk write (KiB/s) peak |
|---|---|---|---|---|---|---|---|---|---|---|---|---|---|
| idle | 0 | 55.2 | 59.0 | 101.9 | 102.1 | 0.2 | 0.2 | 1.5 | 1.7 | 0.0 | 0.0 | 1.6 | 1.8 |
| users-100 | 100 | 61.5 | 66.7 | 98.8 | 102.0 | 0.3 | 0.3 | 4.4 | 4.7 | 0.0 | 0.0 | 1.5 | 1.8 |
| users-500 | 500 | 90.5 | 95.1 | 97.2 | 97.5 | 0.3 | 0.3 | 13.8 | 14.2 | 0.0 | 0.0 | 1.6 | 1.9 |
| users-1000 | 1000 | 115.9 | 122.7 | 96.3 | 96.5 | 0.3 | 0.4 | 25.2 | 26.4 | 0.0 | 0.0 | 1.6 | 1.9 |
| cooldown | 0 | 56.8 | 90.8 | 96.8 | 98.6 | 0.2 | 0.3 | 2.4 | 16.1 | 0.0 | 0.0 | 1.6 | 1.8 |

### postgres-exporter (namespace monitoring, pods postgres-exporter-.*)

| phase | users | CPU (millicores) avg | CPU (millicores) peak | RAM (MiB) avg | RAM (MiB) peak | Network in (KiB/s) avg | Network in (KiB/s) peak | Network out (KiB/s) avg | Network out (KiB/s) peak | Disk read (KiB/s) avg | Disk read (KiB/s) peak | Disk write (KiB/s) avg | Disk write (KiB/s) peak |
|---|---|---|---|---|---|---|---|---|---|---|---|---|---|
| idle | 0 | 6.1 | 7.6 | 11.6 | 12.3 | 4.1 | 4.9 | 2.0 | 2.3 | 0.0 | 0.0 | 0.0 | 0.0 |
| users-100 | 100 | 6.1 | 7.2 | 11.4 | 12.2 | 4.0 | 5.1 | 1.9 | 2.3 | 0.0 | 0.0 | 0.0 | 0.0 |
| users-500 | 500 | 6.1 | 7.8 | 11.1 | 11.9 | 3.9 | 4.9 | 1.9 | 2.3 | 0.0 | 0.0 | 0.0 | 0.0 |
| users-1000 | 1000 | 5.9 | 8.0 | 11.4 | 12.4 | 4.0 | 5.2 | 1.9 | 2.4 | 0.0 | 0.0 | 0.0 | 0.0 |
| cooldown | 0 | 6.0 | 7.6 | 11.2 | 11.9 | 3.9 | 4.9 | 1.9 | 2.3 | 0.0 | 0.0 | 0.0 | 0.0 |

### other monitoring (namespace monitoring, pods kps-(operator|kube-state-metrics|prometheus-node-exporter)-.*)

| phase | users | CPU (millicores) avg | CPU (millicores) peak | RAM (MiB) avg | RAM (MiB) peak | Network in (KiB/s) avg | Network in (KiB/s) peak | Network out (KiB/s) avg | Network out (KiB/s) peak | Disk read (KiB/s) avg | Disk read (KiB/s) peak | Disk write (KiB/s) avg | Disk write (KiB/s) peak |
|---|---|---|---|---|---|---|---|---|---|---|---|---|---|
| idle | 0 | 20.4 | 22.4 | 63.2 | 65.0 | 1.3 | 1.6 | 28.5 | 32.2 | 0.0 | 0.0 | 0.0 | 0.0 |
| users-100 | 100 | 20.0 | 22.5 | 63.0 | 65.0 | 1.3 | 1.8 | 27.8 | 33.6 | 0.0 | 0.0 | 0.0 | 0.0 |
| users-500 | 500 | 20.5 | 23.0 | 63.3 | 64.4 | 1.2 | 1.5 | 27.1 | 32.5 | 0.0 | 0.0 | 0.0 | 0.0 |
| users-1000 | 1000 | 18.9 | 22.9 | 62.9 | 64.9 | 1.3 | 1.7 | 28.0 | 36.4 | 0.0 | 0.0 | 0.0 | 0.0 |
| cooldown | 0 | 20.1 | 22.3 | 62.7 | 63.7 | 1.3 | 1.6 | 27.9 | 35.3 | 0.0 | 0.0 | 0.0 | 0.0 |

### gitlab-runner manager (namespace gitlab-runner, pods gitlab-runner-.*)

| phase | users | CPU (millicores) avg | CPU (millicores) peak | RAM (MiB) avg | RAM (MiB) peak | Network in (KiB/s) avg | Network in (KiB/s) peak | Network out (KiB/s) avg | Network out (KiB/s) peak | Disk read (KiB/s) avg | Disk read (KiB/s) peak | Disk write (KiB/s) avg | Disk write (KiB/s) peak |
|---|---|---|---|---|---|---|---|---|---|---|---|---|---|
| idle | 0 | 14.8 | 23.1 | 97.2 | 97.3 | 0.2 | 0.4 | 0.1 | 0.2 | 0.0 | 0.0 | 0.0 | 0.0 |
| users-100 | 100 | 13.2 | 21.9 | 97.3 | 97.6 | 0.2 | 0.3 | 0.1 | 0.2 | 0.0 | 0.0 | 0.0 | 0.0 |
| users-500 | 500 | 12.9 | 17.3 | 97.3 | 97.4 | 0.2 | 0.3 | 0.1 | 0.2 | 0.0 | 0.0 | 0.0 | 0.0 |
| users-1000 | 1000 | 12.8 | 22.9 | 97.4 | 101.7 | 0.2 | 0.6 | 0.1 | 0.3 | 0.0 | 0.0 | 0.0 | 0.0 |
| cooldown | 0 | 12.4 | 18.7 | 98.4 | 117.3 | 0.2 | 0.3 | 0.1 | 0.2 | 0.0 | 0.0 | 0.0 | 0.0 |

### CI job pods (namespace gitlab-runner-jobs, pods .*)

| phase | users | CPU (millicores) avg | CPU (millicores) peak | RAM (MiB) avg | RAM (MiB) peak | Network in (KiB/s) avg | Network in (KiB/s) peak | Network out (KiB/s) avg | Network out (KiB/s) peak | Disk read (KiB/s) avg | Disk read (KiB/s) peak | Disk write (KiB/s) avg | Disk write (KiB/s) peak |
|---|---|---|---|---|---|---|---|---|---|---|---|---|---|
| idle | 0 | no job running | no job running | no job running | no job running | no job running | no job running | no job running | no job running | no job running | no job running | no job running | no job running |
| users-100 | 100 | no job running | no job running | no job running | no job running | no job running | no job running | no job running | no job running | no job running | no job running | no job running | no job running |
| users-500 | 500 | no job running | no job running | no job running | no job running | no job running | no job running | no job running | no job running | no job running | no job running | no job running | no job running |
| users-1000 | 1000 | no job running | no job running | no job running | no job running | no job running | no job running | no job running | no job running | no job running | no job running | no job running | no job running |
| cooldown | 0 | no job running | no job running | no job running | no job running | no job running | no job running | no job running | no job running | no job running | no job running | no job running | no job running |

### argocd (namespace argocd, pods argocd-.*)

| phase | users | CPU (millicores) avg | CPU (millicores) peak | RAM (MiB) avg | RAM (MiB) peak | Network in (KiB/s) avg | Network in (KiB/s) peak | Network out (KiB/s) avg | Network out (KiB/s) peak | Disk read (KiB/s) avg | Disk read (KiB/s) peak | Disk write (KiB/s) avg | Disk write (KiB/s) peak |
|---|---|---|---|---|---|---|---|---|---|---|---|---|---|
| idle | 0 | 23.3 | 27.7 | 231.1 | 237.9 | 2.4 | 4.3 | 1.2 | 1.9 | 0.0 | 0.0 | 0.0 | 0.0 |
| users-100 | 100 | 32.2 | 90.7 | 252.8 | 260.2 | 11.2 | 105.5 | 1.7 | 6.2 | 0.0 | 0.0 | 0.0 | 0.0 |
| users-500 | 500 | 31.3 | 84.8 | 228.8 | 248.9 | 8.8 | 71.9 | 1.5 | 4.4 | 0.0 | 0.0 | 0.0 | 0.0 |
| users-1000 | 1000 | 26.1 | 86.0 | 229.3 | 261.8 | 6.9 | 80.3 | 1.5 | 4.9 | 0.0 | 0.0 | 0.0 | 0.0 |
| cooldown | 0 | 35.2 | 88.6 | 238.9 | 256.1 | 14.9 | 81.9 | 2.0 | 5.6 | 0.0 | 0.0 | 0.0 | 0.0 |

### coredns (namespace kube-system, pods coredns-.*)

| phase | users | CPU (millicores) avg | CPU (millicores) peak | RAM (MiB) avg | RAM (MiB) peak | Network in (KiB/s) avg | Network in (KiB/s) peak | Network out (KiB/s) avg | Network out (KiB/s) peak | Disk read (KiB/s) avg | Disk read (KiB/s) peak | Disk write (KiB/s) avg | Disk write (KiB/s) peak |
|---|---|---|---|---|---|---|---|---|---|---|---|---|---|
| idle | 0 | 6.6 | 7.6 | 23.2 | 23.5 | 0.4 | 0.4 | 0.6 | 0.7 | 0.0 | 0.0 | 0.0 | 0.0 |
| users-100 | 100 | 6.7 | 7.7 | 24.6 | 24.8 | 0.4 | 0.4 | 0.7 | 0.8 | 0.0 | 0.0 | 0.0 | 0.0 |
| users-500 | 500 | 7.0 | 7.4 | 24.2 | 25.6 | 0.4 | 0.4 | 0.7 | 0.8 | 0.0 | 0.0 | 0.0 | 0.0 |
| users-1000 | 1000 | 8.2 | 9.3 | 24.3 | 26.1 | 0.5 | 0.6 | 1.0 | 1.2 | 0.0 | 0.0 | 0.0 | 0.0 |
| cooldown | 0 | 6.7 | 8.0 | 24.1 | 24.4 | 0.4 | 0.5 | 0.7 | 1.0 | 0.0 | 0.0 | 0.0 | 0.0 |

### kube-apiserver (namespace kube-system, pods kube-apiserver-.*)

| phase | users | CPU (millicores) avg | CPU (millicores) peak | RAM (MiB) avg | RAM (MiB) peak | Network in (KiB/s) avg | Network in (KiB/s) peak | Network out (KiB/s) avg | Network out (KiB/s) peak | Disk read (KiB/s) avg | Disk read (KiB/s) peak | Disk write (KiB/s) avg | Disk write (KiB/s) peak |
|---|---|---|---|---|---|---|---|---|---|---|---|---|---|
| idle | 0 | 166.2 | 193.7 | 709.2 | 717.2 | host network | host network | host network | host network | 0.0 | 0.0 | 0.0 | 0.0 |
| users-100 | 100 | 166.7 | 210.1 | 715.2 | 716.3 | host network | host network | host network | host network | 0.0 | 0.0 | 0.0 | 0.0 |
| users-500 | 500 | 169.2 | 231.6 | 701.3 | 716.5 | host network | host network | host network | host network | 0.0 | 0.0 | 0.0 | 0.0 |
| users-1000 | 1000 | 152.7 | 198.0 | 690.9 | 730.0 | host network | host network | host network | host network | 0.0 | 0.0 | 0.0 | 0.0 |
| cooldown | 0 | 163.8 | 200.6 | 705.5 | 709.2 | host network | host network | host network | host network | 0.0 | 0.0 | 0.0 | 0.0 |

### etcd (namespace kube-system, pods etcd-.*)

| phase | users | CPU (millicores) avg | CPU (millicores) peak | RAM (MiB) avg | RAM (MiB) peak | Network in (KiB/s) avg | Network in (KiB/s) peak | Network out (KiB/s) avg | Network out (KiB/s) peak | Disk read (KiB/s) avg | Disk read (KiB/s) peak | Disk write (KiB/s) avg | Disk write (KiB/s) peak |
|---|---|---|---|---|---|---|---|---|---|---|---|---|---|
| idle | 0 | 66.8 | 69.5 | 89.3 | 91.7 | host network | host network | host network | host network | 0.0 | 0.0 | 29.6 | 31.7 |
| users-100 | 100 | 65.3 | 73.0 | 87.8 | 91.7 | host network | host network | host network | host network | 0.0 | 0.0 | 28.8 | 32.9 |
| users-500 | 500 | 64.9 | 70.0 | 87.3 | 92.5 | host network | host network | host network | host network | 0.0 | 0.0 | 28.7 | 32.1 |
| users-1000 | 1000 | 62.0 | 71.1 | 87.0 | 93.1 | host network | host network | host network | host network | 0.0 | 0.0 | 28.5 | 32.9 |
| cooldown | 0 | 63.4 | 73.8 | 85.9 | 86.3 | host network | host network | host network | host network | 0.0 | 0.0 | 29.1 | 32.7 |

## Node: CPU, memory, disk, network

Node container (the Minikube node, all pods and the Kubernetes services): source node-cpu-sampler.csv of run-loadtest.sh, the container's own cgroup files every 15 s (docker exec minikube: cpu.stat, cpu.max, memory.current, memory.stat). Prometheus has no series for it: kube-prometheus-stack drops cAdvisor series without a pod, so id="/" does not exist. CPU utilisation = CPU cores / 16 cores: the node container has no CPU quota (Docker NanoCpus 0, cpu.max 'max', nr_periods 0), so it can use all 16 vCPUs of the VM. RAM = memory.current - inactive_file (the working set rule). Throttling = time the container waited because of a CPU quota; with cpu.max 'max' there is no quota (nr_periods stays 0). The VM values below come from node-exporter, which sees all CPUs of the VM. Locust runs on carto-vm outside the Minikube container: the VM values (node-exporter) INCLUDE Locust; the node container values and the per-pod values do NOT (Locust's own CPU and RAM: section 'Load generator').

| avg / peak | idle (0) | users-100 (100) | users-500 (500) | users-1000 (1000) | cooldown (0) |
|---|---|---|---|---|---|
| node container CPU (cores) | 1.149 / 1.180 | 1.581 / 1.616 | 3.267 / 3.328 | 5.188 / 5.328 | 1.160 / 1.234 |
| node container RAM (MiB, memory.current - inactive_file) | 3316.7 / 3351.2 | 3352.5 / 3367.6 | 3342.2 / 3381.4 | 3353.4 / 3424.7 | 3379.4 / 3411.4 |
| node container CPU utilisation (of 16 cores) | 7.18 % / 7.37 % | 9.88 % / 10.10 % | 20.42 % / 20.80 % | 32.43 % / 33.30 % | 7.25 % / 7.71 % |
| node container throttled share of time (cpu.stat) | 0.00 % (no CPU quota: cpu.max max, nr_periods +0) | 0.00 % (no CPU quota: cpu.max max, nr_periods +0) | 0.00 % (no CPU quota: cpu.max max, nr_periods +0) | 0.00 % (no CPU quota: cpu.max max, nr_periods +0) | 0.00 % (no CPU quota: cpu.max max, nr_periods +0) |
| all containers CPU (cores) | 0.669 / 0.708 | 1.062 / 1.197 | 2.638 / 2.783 | 4.392 / 4.610 | 0.797 / 1.885 |
| VM CPU busy (cores, node-exporter, user+system+other) | 1.209 / 1.249 | 1.772 / 1.903 | 3.775 / 3.909 | 5.879 / 6.041 | 1.461 / 4.184 |
| VM CPU iowait (cores) | 0.004 / 0.005 | 0.004 / 0.005 | 0.004 / 0.005 | 0.004 / 0.005 | 0.004 / 0.005 |
| VM CPU steal (cores) | 0.002 / 0.002 | 0.002 / 0.002 | 0.004 / 0.011 | 0.002 / 0.004 | 0.002 / 0.003 |
| VM RAM used (MiB, total - available) | 4435.0 / 4468.8 | 4483.4 / 4505.3 | 4500.2 / 4532.5 | 4539.8 / 4600.3 | 4550.4 / 4574.2 |
| CPU pressure (share of time waiting) | 0.012 / 0.013 | 0.013 / 0.014 | 0.016 / 0.017 | 0.026 / 0.029 | 0.013 / 0.021 |
| memory pressure (share of time waiting) | 0.000 / 0.000 | 0.000 / 0.000 | 0.000 / 0.000 | 0.000 / 0.000 | 0.000 / 0.000 |
| I/O pressure (share of time waiting) | 0.000 / 0.000 | 0.000 / 0.000 | 0.000 / 0.000 | 0.000 / 0.000 | 0.000 / 0.000 |
| VM CPUs seen by node-exporter | 16 | 16 | 16 | 16 | 16 |

Disk per device (avg / peak):

| device | value | idle | users-100 | users-500 | users-1000 | cooldown |
|---|---|---|---|---|---|---|
| sda | read (KiB/s) | 3.8 / 12.6 | 2.7 / 6.4 | 1.2 / 3.5 | 0.9 / 6.9 | 0.0 / 0.0 |
| sda | write (KiB/s) | 132.9 / 149.4 | 161.5 / 178.9 | 288.7 / 322.8 | 451.2 / 505.0 | 152.4 / 373.4 |
| sda | read operations/s | 0.051 / 0.178 | 0.080 / 0.244 | 0.018 / 0.111 | 0.027 / 0.222 | 0.000 / 0.000 |
| sda | write operations/s | 19.025 / 20.800 | 18.541 / 19.800 | 18.369 / 19.489 | 18.971 / 20.844 | 18.436 / 20.467 |
| sda | busy (share of time) | 0.017 / 0.018 | 0.018 / 0.019 | 0.017 / 0.019 | 0.018 / 0.021 | 0.016 / 0.018 |
| sr0 | read (KiB/s) | 0.0 / 0.0 | 0.0 / 0.0 | 0.0 / 0.0 | 0.0 / 0.0 | 0.0 / 0.0 |
| sr0 | write (KiB/s) | 0.0 / 0.0 | 0.0 / 0.0 | 0.0 / 0.0 | 0.0 / 0.0 | 0.0 / 0.0 |
| sr0 | read operations/s | 0.000 / 0.000 | 0.000 / 0.000 | 0.000 / 0.000 | 0.000 / 0.000 | 0.000 / 0.000 |
| sr0 | write operations/s | 0.000 / 0.000 | 0.000 / 0.000 | 0.000 / 0.000 | 0.000 / 0.000 | 0.000 / 0.000 |
| sr0 | busy (share of time) | 0.000 / 0.000 | 0.000 / 0.000 | 0.000 / 0.000 | 0.000 / 0.000 | 0.000 / 0.000 |

Node network per device (avg / peak, KiB/s):

| device | value | idle | users-100 | users-500 | users-1000 | cooldown |
|---|---|---|---|---|---|---|
| eth0 | received (KiB/s) | 1.7 / 1.8 | 16.6 / 18.0 | 76.8 / 78.4 | 150.3 / 153.5 | 8.9 / 92.4 |
| eth0 | sent (KiB/s) | 2.6 / 2.6 | 123.6 / 189.4 | 658.5 / 711.8 | 1278.9 / 1410.7 | 61.0 / 784.6 |

## Database (PostgreSQL)

From the exporter (role postgres_exporter, which gets no connection from 97 used connections on) and from the database sampler of run-loadtest.sh (ps in the postgres container every 15 s: works also when all connections are used; SQL values only when a connection is still possible).

| avg / peak | idle (0) | users-100 (100) | users-500 (500) | users-1000 (1000) | cooldown (0) |
|---|---|---|---|---|---|
| transactions/s | 2.333 / 2.356 | 10.624 / 11.667 | 43.897 / 45.467 | 87.058 / 89.200 | 5.751 / 49.489 |
| latency: active time per transaction (ms) | 3.5 / 3.8 | 0.9 / 0.9 | 0.3 / 0.3 | 0.2 / 0.2 | 3.0 / 3.6 |
| connections (exporter, pg_stat_activity) | 2 / 2 | 4 / 4 | 4 / 4 | 4 / 5 | 4 / 4 |
| rows fetched/s | 101.967 / 102.200 | 101.972 / 102.200 | 112.615 / 118.467 | 189.029 / 212.222 | 105.726 / 161.800 |
| rows returned/s | 230.733 / 235.911 | 661.510 / 720.089 | 2392.004 / 2477.756 | 4635.161 / 4750.356 | 409.165 / 2687.511 |
| exporter can connect (pg_up, 1 = yes) | 1.000 / 1.000 | 1.000 / 1.000 | 1.000 / 1.000 | 1.000 / 1.000 | 1.000 / 1.000 |
| cache hit ratio (blocks) | 1.000 | 1.000 | 1.000 | 1.000 | 1.000 |
| database size at the end | 7.46 MiB | 7.46 MiB | 7.46 MiB | 7.46 MiB | 7.46 MiB |
| client connections (ps) avg / peak | 2.0 / 2 | 4.0 / 4 | 4.0 / 4 | 4.0 / 4 | 4.0 / 4 |
| backend connections (ps) avg / peak | 1.0 / 1 | 3.0 / 3 | 3.0 / 3 | 3.0 / 3 | 3.0 / 3 |
| exporter connections (ps) avg / peak | 1.0 / 1 | 1.0 / 1 | 1.0 / 1 | 1.0 / 1 | 1.0 / 1 |
| new connections/s (pg_stat_database.sessions) | 0.433 | 0.436 | 0.538 | 1.271 | 0.433 |
| WAL bytes/s (pg_stat_wal) | 0.000 | 0.000 | 0.000 | 0.000 | 0.000 |
| commits/s (SQL sampler) | 2.329 | 10.658 | 44.222 | 86.958 | 2.330 |
| SQL sampler could connect (share of samples) | 100 % | 100 % | 100 % | 100 % | 100 % |

## External traffic (client <-> ingress)

Sources: (1) Locust: response body bytes of all requests (no request bytes, no headers). (3) Ingress access log (Loki, upstreams sample-app-*): $request_length = request line + headers + body; $body_bytes_sent = response body only. (4) Ingress pod counters minus the upstream side (ESTIMATE, incl. TCP/IP; formula in docs/build-log.md). Bytes in the window. Requests (Locust): idle and cooldown from the history in the server-side window; load steps from the Locust window, which is up to 5 s longer.

| phase | users | requests (Locust) | requests (access log) | response bodies (Locust) | response bodies (access log) | requests incl. headers (access log) | ingress in ESTIMATE | ingress out ESTIMATE |
|---|---|---|---|---|---|---|---|---|
| idle | 0 | 237 | 236 | 960 B | 944 B | 32.04 KiB | 191.39 KiB | 887.44 KiB |
| users-100 | 100 | 7040 | 6914 | 23.57 MiB | 22.44 MiB | 2.43 MiB | 4.19 MiB | 28.81 MiB |
| users-500 | 500 | 34704 | 33977 | 144.02 MiB | 139.94 MiB | 12.05 MiB | 19.40 MiB | 152.15 MiB |
| users-1000 | 1000 | 241083 | 239771 | 965.54 MiB | 960.52 MiB | 85.26 MiB | 121.18 MiB | 1.00 GiB |
| cooldown | 0 | 285 | 286 | 1.14 KiB | 1.12 KiB | 38.82 KiB | 5.97 MiB | 16.45 MiB |

Peak (highest 1-minute average) of the ingress ESTIMATE, KiB/s in / out:

| phase | in peak | out peak |
|---|---|---|
| idle | 1.2 | 5.0 |
| users-100 | 65.0 | 221.9 |
| users-500 | 175.8 | 751.8 |
| users-1000 | 574.5 | 1411.3 |
| cooldown | 390.9 | 875.8 |

Per route (access log): requests, bytes and server time p95 (ingress $request_time, s):

**idle**

| class | path | requests | status codes | request bytes | body bytes | p95 request_time | p95 upstream_response_time |
|---|---|---|---|---|---|---|---|
| /api/ping | /api/ping | 236 | 200: 236 | 32.04 KiB | 944 B | 0.002 | 0.002 |

**users-100**

| class | path | requests | status codes | request bytes | body bytes | p95 request_time | p95 upstream_response_time |
|---|---|---|---|---|---|---|---|
| page | / | 375 | 200: 98, 304: 277 | 102.87 KiB | 54.93 KiB | 0.002 | 0.002 |
| /api/login | /api/login | 389 | 200: 389 | 160.31 KiB | 188.23 KiB | 0.212 | 0.212 |
| /api/logout | /api/logout | 759 | 200: 759 | 198.64 KiB | 1.48 KiB | 0.002 | 0.002 |
| /api/ping | /api/ping | 236 | 200: 236 | 32.04 KiB | 944 B | 0.002 | 0.002 |
| /api/session | /api/session | 1972 | 200: 1597, 401: 375 | 1.06 MiB | 291.81 KiB | 0.002 | 0.002 |
| /config.js | /config.js | 1583 | 200: 98, 304: 1485 | 456.26 KiB | 2.87 KiB | 0.001 | 0.001 |
| /favicon.ico | /favicon.ico | 98 | 200: 98 | 25.74 KiB | 54.93 KiB | 0.001 | 0.001 |
| /manifest.json | /manifest.json | 98 | 200: 98 | 25.94 KiB | 30.34 KiB | 0.001 | 0.001 |
| page | /session | 1208 | 200: 109, 304: 1099 | 345.89 KiB | 61.10 KiB | 0.002 | 0.002 |
| static | /static/css/main.9ab1826b.css | 98 | 200: 98 | 27.37 KiB | 37.90 KiB | 0.001 | 0.001 |
| static | /static/js/main.caa52fa9.js | 98 | 200: 98 | 27.18 KiB | 21.73 MiB | 0.006 | 0.006 |

**users-500**

| class | path | requests | status codes | request bytes | body bytes | p95 request_time | p95 upstream_response_time |
|---|---|---|---|---|---|---|---|
| page | / | 1937 | 200: 614, 304: 1323 | 528.08 KiB | 344.18 KiB | 0.001 | 0.001 |
| /api/login | /api/login | 1946 | 200: 1946 | 801.96 KiB | 941.64 KiB | 0.211 | 0.211 |
| /api/logout | /api/logout | 3878 | 200: 3878 | 1014.95 KiB | 7.57 KiB | 0.002 | 0.002 |
| /api/ping | /api/ping | 235 | 200: 235 | 31.90 KiB | 940 B | 0.003 | 0.003 |
| /api/session | /api/session | 9784 | 200: 7847, 401: 1937 | 5.23 MiB | 1.40 MiB | 0.005 | 0.005 |
| /config.js | /config.js | 7839 | 200: 614, 304: 7225 | 2.20 MiB | 17.99 KiB | 0.001 | 0.001 |
| /favicon.ico | /favicon.ico | 614 | 200: 614 | 161.29 KiB | 344.18 KiB | 0.001 | 0.001 |
| /manifest.json | /manifest.json | 614 | 200: 614 | 162.49 KiB | 190.08 KiB | 0.001 | 0.001 |
| page | /session | 5902 | 200: 625, 304: 5277 | 1.65 MiB | 350.34 KiB | 0.001 | 0.001 |
| static | /static/css/main.9ab1826b.css | 614 | 200: 614 | 171.49 KiB | 237.45 KiB | 0.001 | 0.001 |
| static | /static/js/main.caa52fa9.js | 614 | 200: 614 | 170.29 KiB | 136.16 MiB | 0.006 | 0.006 |

**users-1000**

| class | path | requests | status codes | request bytes | body bytes | p95 request_time | p95 upstream_response_time |
|---|---|---|---|---|---|---|---|
| page | / | 13862 | 200: 4212, 304: 9650 | 3.70 MiB | 2.31 MiB | 0.001 | 0.001 |
| /api/login | /api/login | 13861 | 200: 13861 | 5.58 MiB | 6.55 MiB | 0.213 | 0.214 |
| /api/logout | /api/logout | 27738 | 200: 27738 | 7.09 MiB | 54.18 KiB | 0.004 | 0.004 |
| /api/ping | /api/ping | 836 | 200: 836 | 113.48 KiB | 3.27 KiB | 0.005 | 0.005 |
| /api/session | /api/session | 69403 | 200: 55541, 401: 13862 | 37.07 MiB | 9.95 MiB | 0.007 | 0.007 |
| /config.js | /config.js | 55543 | 200: 4212, 304: 51331 | 15.61 MiB | 123.40 KiB | 0.001 | 0.001 |
| /favicon.ico | /favicon.ico | 4212 | 200: 4212 | 1.08 MiB | 2.31 MiB | 0.001 | 0.001 |
| /manifest.json | /manifest.json | 4212 | 200: 4212 | 1.09 MiB | 1.27 MiB | 0.001 | 0.001 |
| page | /session | 41680 | 200: 4207, 304: 37473 | 11.64 MiB | 2.30 MiB | 0.001 | 0.001 |
| static | /static/css/main.9ab1826b.css | 4212 | 200: 4212 | 1.15 MiB | 1.59 MiB | 0.001 | 0.001 |
| static | /static/js/main.caa52fa9.js | 4212 | 200: 4212 | 1.14 MiB | 934.07 MiB | 0.006 | 0.006 |

**cooldown**

| class | path | requests | status codes | request bytes | body bytes | p95 request_time | p95 upstream_response_time |
|---|---|---|---|---|---|---|---|
| /api/ping | /api/ping | 286 | 200: 286 | 38.82 KiB | 1.12 KiB | 0.002 | 0.002 |

## Internal traffic between services (for the data flow map)

cAdvisor counts bytes per pod, not per pair. Pairs are derived (ESTIMATE): the exporter's share of the PostgreSQL traffic = the PostgreSQL rate in the idle phase; backend <-> PostgreSQL = PostgreSQL rate minus that share; ingress <-> backend = backend rate minus its PostgreSQL part. Average B/s and bytes per user request.

| phase | flow | avg KiB/s (ESTIMATE where derived) | bytes per user request |
|---|---|---|---|
| idle | ingress -> frontend | 0.1 | - |
| idle | frontend -> ingress | 0.3 | - |
| idle | ingress -> backend | 0.6 | - |
| idle | backend -> ingress | 0.4 | - |
| idle | backend -> postgres | 0.0 | - |
| idle | postgres -> backend | 0.0 | - |
| idle | postgres <-> exporter (idle rate, in + out) | 4.1 | - |
| idle | alloy -> loki (alloy out) | 1.5 | - |
| idle | loki in (all) | 1.1 | - |
| idle | prometheus in (scrapes) | 66.6 | - |
| idle | coredns in / out | 1.0 | - |
| users-100 | ingress -> frontend | 9.8 | 356 |
| users-100 | frontend -> ingress | 111.6 | 4036 |
| users-100 | ingress -> backend | 11.4 | 412 |
| users-100 | backend -> ingress | 6.5 | 234 |
| users-100 | backend -> postgres | 1.6 | 56 |
| users-100 | postgres -> backend | 3.2 | 116 |
| users-100 | postgres <-> exporter (idle rate, in + out) | 4.1 | 148 |
| users-100 | alloy -> loki (alloy out) | 4.4 | 160 |
| users-100 | loki in (all) | 4.0 | 143 |
| users-100 | prometheus in (scrapes) | 66.8 | 2415 |
| users-100 | coredns in / out | 1.1 | 39 |
| users-500 | ingress -> frontend | 49.3 | 352 |
| users-500 | frontend -> ingress | 613.8 | 4380 |
| users-500 | ingress -> backend | 52.0 | 371 |
| users-500 | backend -> ingress | 29.4 | 210 |
| users-500 | backend -> postgres | 6.5 | 46 |
| users-500 | postgres -> backend | 16.1 | 115 |
| users-500 | postgres <-> exporter (idle rate, in + out) | 4.1 | 29 |
| users-500 | alloy -> loki (alloy out) | 13.8 | 99 |
| users-500 | loki in (all) | 13.2 | 94 |
| users-500 | prometheus in (scrapes) | 67.6 | 483 |
| users-500 | coredns in / out | 1.0 | 7 |
| users-1000 | ingress -> frontend | 96.4 | 345 |
| users-1000 | frontend -> ingress | 1179.6 | 4226 |
| users-1000 | ingress -> backend | 106.9 | 383 |
| users-1000 | backend -> ingress | 60.5 | 217 |
| users-1000 | backend -> postgres | 12.5 | 45 |
| users-1000 | postgres -> backend | 32.7 | 117 |
| users-1000 | postgres <-> exporter (idle rate, in + out) | 4.1 | 15 |
| users-1000 | alloy -> loki (alloy out) | 25.2 | 90 |
| users-1000 | loki in (all) | 24.9 | 89 |
| users-1000 | prometheus in (scrapes) | 67.5 | 242 |
| users-1000 | coredns in / out | 1.5 | 5 |
| cooldown | ingress -> frontend | 3.5 | - |
| cooldown | frontend -> ingress | 36.4 | - |
| cooldown | ingress -> backend | 3.8 | - |
| cooldown | backend -> ingress | 2.3 | - |
| cooldown | backend -> postgres | 0.4 | - |
| cooldown | postgres -> backend | 1.0 | - |
| cooldown | postgres <-> exporter (idle rate, in + out) | 4.1 | - |
| cooldown | alloy -> loki (alloy out) | 2.4 | - |
| cooldown | loki in (all) | 2.2 | - |
| cooldown | prometheus in (scrapes) | 68.2 | - |
| cooldown | coredns in / out | 1.0 | - |

## Load generator (Locust on carto-vm)

Locust runs on carto-vm as user devops, outside the Minikube container (4 worker processes and the master). Its CPU and RAM are INCLUDED in the VM values of node-exporter (section 'Node': VM CPU busy, VM RAM used), and NOT included in the per-pod values or in the node container's cgroup values. Source: loadgen-sampler.csv, every 5 s (psutil). CPU in cores (1.000 = one full core); the busiest process in % of one core (a Locust process uses one core at most; the stop rule is above 90 % for 2 min). RAM = resident memory (RSS). Average and peak of the 5 s samples (the peak is one 5 s value, not a 1-minute average). Client time against server time: Locust p95 against the ingress $request_time p95 of the same path; the difference is the time in Locust and the VM nginx forwarder. Flag: the canary difference grows above 2 x its idle value + 50 ms.

- Locust CPU warning in locust-log.txt: none.
| phase | users | Locust processes | CPU all Locust processes avg / peak (cores) | busiest Locust process peak (% of one core) | RSS all Locust processes avg / peak (MiB) | busiest process RSS peak (MiB) | VM CPU all cores avg / peak (incl. app and Locust) | p95 client / server request_time ms | flag |
|---|---|---|---|---|---|---|---|---|---|
| idle | 0 | 5 | 0.026 / 0.032 | 2 % | 230.7 / 230.9 | 53.1 | 8 / 11 % | api ping (canary): 4.0 / 2.0 ; api login: TODO: measure / TODO: measure ; page /: TODO: measure / TODO: measure ; config.js: TODO: measure / TODO: measure |  |
| users-100 | 100 | 5 | 0.075 / 0.094 | 2 % | 241.6 / 241.9 | 53.9 | 11 / 15 % | api ping (canary): 4.0 / 2.0 ; api login: 210.0 / 212.0 ; page /: 4.0 / 2.0 ; config.js: 3.0 / 1.0 |  |
| users-500 | 500 | 5 | 0.250 / 0.286 | 8 % | 252.2 / 252.5 | 54.7 | 24 / 29 % | api ping (canary): 5.0 / 3.3 ; api login: 210.0 / 211.0 ; page /: 3.0 / 1.0 ; config.js: 3.0 / 1.0 |  |
| users-1000 | 1000 | 5 | 0.445 / 0.504 | 14 % | 265.2 / 265.7 | 56.2 | 37 / 44 % | api ping (canary): 7.0 / 5.0 ; api login: 220.0 / 213.0 ; page /: 3.0 / 1.0 ; config.js: 3.0 / 1.0 |  |
| cooldown | 0 | 5 | 0.030 / 0.036 | 2 % | 259.9 / 259.9 | 56.5 | 8 / 10 % | api ping (canary): 4.0 / 2.0 ; api login: TODO: measure / TODO: measure ; page /: TODO: measure / TODO: measure ; config.js: TODO: measure / TODO: measure |  |

## Checks: what could falsify the result

| phase | access log lines of other upstreams (browser use of Grafana, Prometheus, ArgoCD) | CI job pods | scrape targets down at some time | Prometheus compactions | Loki rejected samples | Alloy dropped entries |
|---|---|---|---|---|---|---|
| idle | 0 | 0 | none | 0 | 0 | 0 |
| users-100 | 0 | 0 | none | 0 | 0 | 0 |
| users-500 | 0 | 0 | none | 0 | 0 | 0 |
| users-1000 | 0 | 0 | none | 0 | 0 | 0 |
| cooldown | 0 | 0 | none | 0 | 0 | 0 |

- ArgoCD last operation started 2026-12-26 20:13:32 UTC: before the run, so no sync during the run.
- 'TODO: measure' for Loki rejected samples or Alloy dropped entries means: the counter has no series yet (nothing was ever rejected or dropped), or the query failed (see collected-queries.json).

## Growth rates and monthly volumes (ESTIMATE)

Measured rates of the load steps, scaled with the assumptions in loadtest/growth-inputs.toml (marked ESTIMATE). Rates are averages over the phase window. Uncompressed log bytes = Loki bytes_over_time (the log line text).

Measured per step:

| users | user requests/s | sample-app log bytes per request | other log bytes per request | response body bytes per request | sample-app log bytes/s per user | Prometheus samples/s | WAL bytes/s |
|---|---|---|---|---|---|---|---|
| 100 | 28.307 | 146 | 336 | 3522 | 41.369 | 3099 | 0.000 |
| 500 | 143.503 | 144 | 318 | 4351 | 41.322 | 3093 | 0.000 |
| 1000 | 285.858 | 143 | 316 | 4215 | 40.924 | 3096 | 0.000 |

**Daily profile** (8 h at 1000 users, 16 h at 100 users; 24 h per day)
| ESTIMATE per | per day: calculation | per day | per month (730 h) | kept (retention) |
|---|---|---|---|---|
| user requests | 8 h x 3600 x 285.858 + 16 h x 3600 x 28.307 = 9863194 | 9863194 | 9863194 x 30.4167 = 300005472 |  |
| logins | 8 h x 3600 x 16.589 + 16 h x 3600 x 1.665 = 573667 | 573667 | 573667 x 30.4167 = 17449044 |  |
| external out, response bodies (access log) | 8 h x 3600 x 1,204,757.179 + 16 h x 3600 x 99,705.220 = 37.66 GiB | 37.66 GiB | 37.66 GiB x 30.4167 = 1145.57 GiB |  |
| external in, requests incl. headers (access log) | 8 h x 3600 x 106,934.967 + 16 h x 3600 x 10,788.072 = 3.45 GiB | 3.45 GiB | 3.45 GiB x 30.4167 = 104.84 GiB |  |
| logs sample-app (uncompressed) | 8 h x 3600 x 40,924.111 + 16 h x 3600 x 4,136.928 = 1.32 GiB | 1.32 GiB | 1.32 GiB x 30.4167 = 40.14 GiB | 481.65 GiB (365 days) |
| logs other namespaces (uncompressed) | 8 h x 3600 x 90,214.855 + 16 h x 3600 x 9,514.220 = 2.93 GiB | 2.93 GiB | 2.93 GiB x 30.4167 = 89.12 GiB | 87.90 GiB (30 days) |
| Loki received, all logs (uncompressed) | 8 h x 3600 x 131,128.223 + 16 h x 3600 x 13,748.862 = 4.25 GiB | 4.25 GiB | 4.25 GiB x 30.4167 = 129.41 GiB |  |
| Prometheus samples | 8 h x 3600 x 3,095.816 + 16 h x 3600 x 3,099.391 = 267684437 | 267684437 | 267684437 x 30.4167 = 8142068279 | 6.51 GiB (30 days x 0.87 B/sample) |
| PostgreSQL WAL | 8 h x 3600 x 0.000 + 16 h x 3600 x 0.000 = 0 B | 0 B | 0 B x 30.4167 = 0 B |  |

**Upper bound** (24 h at 1000 users; 24 h per day)
| ESTIMATE per | per day: calculation | per day | per month (730 h) | kept (retention) |
|---|---|---|---|---|
| user requests | 24 h x 3600 x 285.858 = 24698131 | 24698131 | 24698131 x 30.4167 = 751234824 |  |
| logins | 24 h x 3600 x 16.589 = 1433290 | 1433290 | 1433290 x 30.4167 = 43595892 |  |
| external out, response bodies (access log) | 24 h x 3600 x 1,204,757.179 = 96.94 GiB | 96.94 GiB | 96.94 GiB x 30.4167 = 2948.66 GiB |  |
| external in, requests incl. headers (access log) | 24 h x 3600 x 106,934.967 = 8.60 GiB | 8.60 GiB | 8.60 GiB x 30.4167 = 261.73 GiB |  |
| logs sample-app (uncompressed) | 24 h x 3600 x 40,924.111 = 3.29 GiB | 3.29 GiB | 3.29 GiB x 30.4167 = 100.16 GiB | 1201.95 GiB (365 days) |
| logs other namespaces (uncompressed) | 24 h x 3600 x 90,214.855 = 7.26 GiB | 7.26 GiB | 7.26 GiB x 30.4167 = 220.80 GiB | 217.78 GiB (30 days) |
| Loki received, all logs (uncompressed) | 24 h x 3600 x 131,128.223 = 10.55 GiB | 10.55 GiB | 10.55 GiB x 30.4167 = 320.94 GiB |  |
| Prometheus samples | 24 h x 3600 x 3,095.816 = 267478526 | 267478526 | 267478526 x 30.4167 = 8135805157 | 6.50 GiB (30 days x 0.87 B/sample) |
| PostgreSQL WAL | 24 h x 3600 x 0.000 = 0 B | 0 B | 0 B x 30.4167 = 0 B |  |

- Loki stored / received: TODO: measure - run `bash scripts/run-loadtest.sh --disk-later <run dir>` at least 2 h after the run, then collect again.
- Database growth per account (ESTIMATE, loadtest-accounts-20261227T092948Z.json): row 144.0 B + 4 B line pointer = 148.0 B; primary key entry 16 + 4 = 20 B; email index entry 8 + 24 + 4 = 36 B; total 204.0 B. Page and fill overhead are not included.
- Database growth per month (ESTIMATE): 5000 accounts x 204.0 B = 996.09 KiB; per year 11.67 MiB.

## TODO: missing values

- TODO: measure - Loki compression ratio (disk-later.txt missing; at after the run UTC). Query: `sum(increase(loki_distributor_bytes_received_total[2318s]))`
