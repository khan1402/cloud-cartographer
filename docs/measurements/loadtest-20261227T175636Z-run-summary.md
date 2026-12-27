> **TEST SETUP LIMITED (Wi-Fi and VM nginx) - NOT FOR THE REPORT.** The load generator was the WSL laptop on Wi-Fi. Up to 500 users the network was the limit: the laptop received only about 0.5 MiB/s, and the VM nginx logged no errors. During the ramp to 1000 users and at 1000 users there were two limits, the network and the connections of the VM nginx (TCP forwarder): 791 lines 'worker_connections are not enough' in /var/log/nginx/error.log on carto-vm, 18:13 to 18:16 UTC (limit 768 per worker, 16 workers). The application was not the limit: no HTTP 5xx, login p95 0.216 s at 1000 users, node CPU peak 23.4 %. The 1000-user step was stopped after 30 s. Cause and evidence: docs/build-log.md. The files are kept; its numbers are never used in the documents.

# Load test summary - loadtest-20261227T175636Z-run

- Date: 2026-12-27 17:56:39 to 2026-12-27 18:21:44 UTC. Profile: short. Label: run. Locust 2.48.0, --processes 4, FastHttpUser.
- Target: http://app.192.168.0.122.nip.io. Accounts: 50. Users per phase: see the phase list. Git commit c176142 (uncommitted changes: yes).
- User model: think time [5.0, 15.0] s, 3 reloads per visit, 30 % new visitors, 1 canary user (/api/ping 1/s).
- Node CPU basis: 16 cores. The node container has no CPU quota (Docker CPU limit: none (Docker NanoCpus 0); cpu.max 'max', nr_periods 0), so it can use all 16 vCPUs of the VM; 'minikube start --cpus=14' is not applied as a limit. Clock offset laptop - VM (incl. the ssh delay) at the start: -0.063 s. Backend connections at the start: 1.
- Network laptop -> carto-vm before the run (100 pings, 0.2 s apart, target 192.168.0.122): loss 0 %, rtt min / avg / max 2.952 / 5.483 / 30.679 ms. The Locust times and the connection errors include this network.
- Method limits: one short run; the load generator (laptop) is on Wi-Fi; PASS/FAIL uses the server times of the ingress access log, so the time on the network is not in the rule.
- Definitions: window = phase from window_start (target users reached + warm-up) to 5 s before its end (phase borders: whole-second times, clock offset, Locust starts a ramp's first users in one batch); the cooldown from 10 s after its hold (Locust workers report every 3 s). Prometheus, Loki and the samplers use this window. average = avg_over_time((rate(x[1m]))[W:15s]); peak = max_over_time(same) = the highest 1-minute average. RAM = working set, average and highest of the 15 s values.
- Queries: every query with its time and raw result is in collected-queries.json in the run directory. The per-component queries are those of scripts/build-dashboards.py (USAGE).

## Phases

| phase | kind | users | ramp start | window start | end | status | note |
|---|---|---|---|---|---|---|---|
| idle | idle | 0 | 2026-12-27 17:56:39 | 2026-12-27 17:57:40 | 2026-12-27 18:01:40 | done |  |
| users-100 | load | 100 | 2026-12-27 18:01:40 | 2026-12-27 18:03:00 | 2026-12-27 18:07:00 | done |  |
| users-500 | load | 500 | 2026-12-27 18:07:00 | 2026-12-27 18:09:19 | 2026-12-27 18:13:19 | done |  |
| users-1000 | load | 1000 | 2026-12-27 18:13:19 | 2026-12-27 18:15:59 | 2026-12-27 18:16:29 | stopped | automatic stop at 2026-12-27 18:16:29 UTC: p95 11000 ms > 10000 ms for 120 s |
| cooldown | cooldown | 0 | 2026-12-27 18:16:29 | 2026-12-27 18:16:58 | 2026-12-27 18:21:49 | done |  |

## Results per step (server times from the ingress access log)

PASS/FAIL rule of a load step: p95 of upstream_response_time per path (ingress access log, Loki) at most 2 s for /api/login and at most 1 s for every other path, and HTTP errors below 1 % of the requests. The load generator is on Wi-Fi, so the Locust times include the network and do not decide; they are shown below, marked 'includes Wi-Fi'. Failures are split: HTTP errors = the server answered with an error code or a wrong content; connection errors = no complete answer (refused, reset, timeout), which can be the Wi-Fi. Connection errors are shown and compared with the server logs (section 'Connection errors'), but do not decide. Requests/s: load steps from the Locust window (phase-stats.csv); idle and cooldown from locust_stats_history.csv in the server-side window (without the border requests). Failure shares: Locust window (phase-failures.csv). The canary is part of the totals.

| phase | users | requests/s (Locust) | HTTP errors (server answered) | connection errors (no answer) | highest p95 upstream_response_time (path, against its limit) | result |
|---|---|---|---|---|---|---|
| idle | 0 | 0.98 (230 requests) | 0.000 % (0) | 0.000 % (0) | /api/ping 0.002 s (limit 1 s) | - |
| users-100 | 100 | 28.8 | 0.000 % (0) | 0.000 % (0) | /api/login 0.211 s (limit 2 s) | PASS |
| users-500 | 500 | 122.7 | 0.000 % (0) | 0.010 % (3) | /api/login 0.239 s (limit 2 s) | PASS |
| users-1000 | 1000 | 147.1 | 0.000 % (0) | 1.105 % (49) | /api/login 0.216 s (limit 2 s) | PASS; connection errors 1.10 % (not part of the rule, see 'Connection errors') |
| cooldown | 0 | 1.00 (285 requests) | 0.000 % (0) | 0.000 % (0) | /api/ping 0.002 s (limit 1 s) | - |

**idle** (0 users)

Server times, ingress access log, window 2026-12-27 17:57:40 to 2026-12-27 18:01:35 UTC (seconds):

| path | requests | p95 upstream_response_time | p95 request_time | limit | within limit |
|---|---|---|---|---|---|
| /api/ping | 228 | 0.002 | 0.002 | 1 | yes |

Locust, client side, includes Wi-Fi (not part of the rule), Locust window 2026-12-27 17:57:40 to 2026-12-27 18:01:40 UTC:

| request | requests | req/s | failures % | avg ms (incl. Wi-Fi) | p50 ms (incl. Wi-Fi) | p95 ms (incl. Wi-Fi) | p99 ms (incl. Wi-Fi) | avg body bytes |
|---|---|---|---|---|---|---|---|---|
| api ping (canary) | 233 | 0.97 | 0.0 | 70.8 | 8 | 110 | 1900 | 4.0 |
| Aggregated | 233 | 0.97 | 0.0 | 70.8 | 8 | 110 | 1900 | 4.0 |

**users-100** (100 users)

Server times, ingress access log, window 2026-12-27 18:03:00 to 2026-12-27 18:06:55 UTC (seconds):

| path | requests | p95 upstream_response_time | p95 request_time | limit | within limit |
|---|---|---|---|---|---|
| / | 387 | 0.002 | 0.002 | 1 | yes |
| /api/login | 392 | 0.211 | 0.211 | 2 | yes |
| /api/logout | 768 | 0.002 | 0.002 | 1 | yes |
| /api/ping | 234 | 0.002 | 0.002 | 1 | yes |
| /api/session | 1886 | 0.003 | 0.003 | 1 | yes |
| /config.js | 1494 | 0.001 | 0.001 | 1 | yes |
| /favicon.ico | 120 | 0.001 | 0.001 | 1 | yes |
| /manifest.json | 120 | 0.002 | 0.002 | 1 | yes |
| /session | 1107 | 0.002 | 0.002 | 1 | yes |
| /static/css/main.9ab1826b.css | 120 | 0.001 | 0.001 | 1 | yes |
| /static/js/main.caa52fa9.js | 120 | 0.049 | 0.048 | 1 | yes |

Locust, client side, includes Wi-Fi (not part of the rule), Locust window 2026-12-27 18:03:00 to 2026-12-27 18:07:00 UTC:

| request | requests | req/s | failures % | avg ms (incl. Wi-Fi) | p50 ms (incl. Wi-Fi) | p95 ms (incl. Wi-Fi) | p99 ms (incl. Wi-Fi) | avg body bytes |
|---|---|---|---|---|---|---|---|---|
| api login | 396 | 1.648 | 0.0 | 304.7 | 220 | 830 | 1700 | 495.5 |
| api logout | 386 | 1.606 | 0.0 | 92.5 | 9 | 560 | 1500 | 2.0 |
| api logout (after arrival) | 396 | 1.648 | 0.0 | 16.3 | 7 | 56 | 80 | 2.0 |
| api ping (canary) | 239 | 0.995 | 0.0 | 75.8 | 8 | 520 | 1200 | 4.0 |
| api session | 1539 | 6.405 | 0.0 | 38.6 | 8 | 77 | 960 | 176.8 |
| api session (no token, 401 expected) | 396 | 1.648 | 0.0 | 17.3 | 7 | 61 | 130 | 44.0 |
| config.js | 1539 | 6.405 | 0.0 | 42.0 | 7 | 86 | 980 | 2.4 |
| favicon.ico | 122 | 0.508 | 0.0 | 14.4 | 7 | 38 | 60 | 574.0 |
| manifest.json | 122 | 0.508 | 0.0 | 12.0 | 7 | 33 | 61 | 317.0 |
| page / | 396 | 1.648 | 0.0 | 78.9 | 9 | 430 | 1500 | 176.8 |
| page /session | 1143 | 4.757 | 0.0 | 81.1 | 8 | 520 | 1400 | 62.3 |
| static css | 122 | 0.508 | 0.0 | 14.1 | 7 | 40 | 100 | 396.0 |
| static js | 122 | 0.508 | 0.0 | 476.7 | 380 | 940 | 1100 | 232536.0 |
| Aggregated | 6918 | 28.791 | 0.0 | 72.1 | 8 | 350 | 1100 | 4215.0 |

**users-500** (500 users)

Server times, ingress access log, window 2026-12-27 18:09:19 to 2026-12-27 18:13:14 UTC (seconds):

| path | requests | p95 upstream_response_time | p95 request_time | limit | within limit |
|---|---|---|---|---|---|
| / | 1651 | 0.002 | 0.002 | 1 | yes |
| /api/login | 1656 | 0.239 | 0.239 | 2 | yes |
| /api/logout | 3295 | 0.004 | 0.004 | 1 | yes |
| /api/ping | 222 | 0.003 | 0.003 | 1 | yes |
| /api/session | 8336 | 0.038 | 0.038 | 1 | yes |
| /config.js | 6704 | 0.002 | 0.002 | 1 | yes |
| /favicon.ico | 472 | 0.002 | 0.002 | 1 | yes |
| /manifest.json | 469 | 0.003 | 0.002 | 1 | yes |
| /session | 5066 | 0.002 | 0.002 | 1 | yes |
| /static/css/main.9ab1826b.css | 493 | 0.003 | 0.003 | 1 | yes |
| /static/js/main.caa52fa9.js | 492 | 0.049 | 0.048 | 1 | yes |

Locust, client side, includes Wi-Fi (not part of the rule), Locust window 2026-12-27 18:09:19 to 2026-12-27 18:13:19 UTC:

| request | requests | req/s | failures % | avg ms (incl. Wi-Fi) | p50 ms (incl. Wi-Fi) | p95 ms (incl. Wi-Fi) | p99 ms (incl. Wi-Fi) | avg body bytes |
|---|---|---|---|---|---|---|---|---|
| api login | 1683 | 6.999 | 0.0 | 592.6 | 490 | 1300 | 2200 | 495.5 |
| api logout | 1707 | 7.098 | 0.0 | 456.0 | 280 | 1400 | 2700 | 2.0 |
| api logout (after arrival) | 1667 | 6.932 | 0.0 | 371.5 | 270 | 1100 | 3100 | 2.0 |
| api ping (canary) | 226 | 0.94 | 0.0 | 418.6 | 280 | 1300 | 2600 | 4.0 |
| api session | 6859 | 28.522 | 0.0 | 395.6 | 280 | 1300 | 2600 | 176.8 |
| api session (no token, 401 expected) | 1671 | 6.949 | 0.0 | 364.0 | 270 | 1100 | 2500 | 44.0 |
| config.js | 6834 | 28.418 | 0.0 | 371.5 | 270 | 1200 | 2200 | 2.2 |
| favicon.ico | 505 | 2.1 | 0.0 | 362.2 | 260 | 1000 | 2700 | 574.0 |
| manifest.json | 505 | 2.1 | 0.396 | 509.0 | 260 | 1300 | 4200 | 315.7 |
| page / | 1676 | 6.969 | 0.0 | 458.5 | 290 | 1400 | 2500 | 174.0 |
| page /session | 5157 | 21.445 | 0.019 | 410.8 | 280 | 1300 | 2500 | 67.0 |
| static css | 499 | 2.075 | 0.0 | 406.0 | 280 | 1300 | 4600 | 396.0 |
| static js | 506 | 2.104 | 0.0 | 15946.8 | 9700 | 57000 | 87000 | 229319.1 |
| Aggregated | 29495 | 122.652 | 0.01 | 676.3 | 280 | 1500 | 8300 | 4050.3 |

Failures (Locust):

| group | method | request | error | count |
|---|---|---|---|---|
| connection error | GET | manifest.json | CatchResponseError('connection error: RetriesExceeded: URL http://app.192.168.0.122.nip.io/manifest.json: 0, original=timed out') | 2 |
| connection error | GET | page /session | CatchResponseError('connection error: RetriesExceeded: URL http://app.192.168.0.122.nip.io/session: 0, original=timed out') | 1 |

**users-1000** (1000 users)

Server times, ingress access log, window 2026-12-27 18:15:59 to 2026-12-27 18:16:24 UTC (seconds):

| path | requests | p95 upstream_response_time | p95 request_time | limit | within limit |
|---|---|---|---|---|---|
| / | 165 | 0.002 | 0.002 | 1 | yes |
| /api/login | 239 | 0.216 | 0.216 | 2 | yes |
| /api/logout | 440 | 0.005 | 0.004 | 1 | yes |
| /api/session | 1083 | 0.010 | 0.010 | 1 | yes |
| /config.js | 766 | 0.002 | 0.002 | 1 | yes |
| /favicon.ico | 162 | 0.002 | 0.002 | 1 | yes |
| /manifest.json | 127 | 0.002 | 0.003 | 1 | yes |
| /session | 594 | 0.002 | 0.002 | 1 | yes |
| /static/css/main.9ab1826b.css | 70 | 0.002 | 0.002 | 1 | yes |
| /static/js/main.caa52fa9.js | 70 | 0.049 | 0.048 | 1 | yes |

Locust, client side, includes Wi-Fi (not part of the rule), Locust window 2026-12-27 18:15:59 to 2026-12-27 18:16:29 UTC:

| request | requests | req/s | failures % | avg ms (incl. Wi-Fi) | p50 ms (incl. Wi-Fi) | p95 ms (incl. Wi-Fi) | p99 ms (incl. Wi-Fi) | avg body bytes |
|---|---|---|---|---|---|---|---|---|
| api login | 299 | 9.918 | 2.676 | 1681.2 | 500 | 7200 | 30000 | 482.2 |
| api logout | 210 | 6.966 | 0.476 | 1066.2 | 400 | 3100 | 5400 | 2.0 |
| api logout (after arrival) | 304 | 10.084 | 1.316 | 1511.0 | 300 | 4200 | 30000 | 2.0 |
| api session | 999 | 33.138 | 0.601 | 1155.8 | 290 | 3100 | 21000 | 175.7 |
| api session (no token, 401 expected) | 295 | 9.785 | 0.339 | 1884.3 | 290 | 9900 | 30000 | 43.9 |
| config.js | 919 | 30.484 | 0.762 | 1408.7 | 290 | 4100 | 30000 | 2.4 |
| favicon.ico | 169 | 5.606 | 2.367 | 6147.2 | 370 | 31000 | 38000 | 560.4 |
| manifest.json | 135 | 4.478 | 5.926 | 14911.6 | 14000 | 37000 | 40000 | 298.2 |
| page / | 195 | 6.468 | 1.026 | 1922.8 | 490 | 6000 | 33000 | 170.7 |
| page /session | 725 | 24.049 | 0.966 | 1531.2 | 370 | 5200 | 24000 | 121.1 |
| static css | 81 | 2.687 | 0.0 | 1096.9 | 290 | 3800 | 16000 | 396.0 |
| static js | 104 | 3.45 | 0.962 | 65400.1 | 61000 | 106000 | 129000 | 109560.2 |
| Aggregated | 4435 | 147.113 | 1.105 | 3521.7 | 340 | 22000 | 69000 | 2709.9 |

Failures (Locust):

| group | method | request | error | count |
|---|---|---|---|---|
| connection error | GET | api logout | CatchResponseError('connection error: RetriesExceeded: URL http://app.192.168.0.122.nip.io/api/logout: 0, original=timed out') | 1 |
| connection error | GET | api logout (after arrival) | CatchResponseError('connection error: RetriesExceeded: URL http://app.192.168.0.122.nip.io/api/logout: 0, original=timed out') | 4 |
| connection error | GET | api session | CatchResponseError('connection error: RetriesExceeded: URL http://app.192.168.0.122.nip.io/api/session: 0, original=timed out') | 6 |
| connection error | GET | api session (no token, 401 expected) | CatchResponseError('connection error: RetriesExceeded: URL http://app.192.168.0.122.nip.io/api/session: 0, original=timed out') | 1 |
| connection error | GET | config.js | CatchResponseError('connection error: RetriesExceeded: URL http://app.192.168.0.122.nip.io/config.js: 0, original=connecting to app.192.168.0.122.nip.io:80 timed out') | 1 |
| connection error | GET | config.js | CatchResponseError('connection error: RetriesExceeded: URL http://app.192.168.0.122.nip.io/config.js: 0, original=timed out') | 6 |
| connection error | GET | favicon.ico | CatchResponseError('connection error: RetriesExceeded: URL http://app.192.168.0.122.nip.io/favicon.ico: 0, original=connecting to app.192.168.0.122.nip.io:80 timed out') | 1 |
| connection error | GET | favicon.ico | CatchResponseError('connection error: RetriesExceeded: URL http://app.192.168.0.122.nip.io/favicon.ico: 0, original=timed out') | 3 |
| connection error | GET | manifest.json | CatchResponseError('connection error: RetriesExceeded: URL http://app.192.168.0.122.nip.io/manifest.json: 0, original=connecting to app.192.168.0.122.nip.io:80 timed out') | 4 |
| connection error | GET | manifest.json | CatchResponseError('connection error: RetriesExceeded: URL http://app.192.168.0.122.nip.io/manifest.json: 0, original=timed out') | 4 |
| connection error | GET | page / | CatchResponseError('connection error: RetriesExceeded: URL http://app.192.168.0.122.nip.io/: 0, original=timed out') | 2 |
| connection error | GET | page /session | CatchResponseError('connection error: RetriesExceeded: URL http://app.192.168.0.122.nip.io/session: 0, original=connecting to app.192.168.0.122.nip.io:80 timed out') | 1 |
| connection error | GET | page /session | CatchResponseError('connection error: RetriesExceeded: URL http://app.192.168.0.122.nip.io/session: 0, original=timed out') | 6 |
| connection error | GET | static js | CatchResponseError('connection error: RetriesExceeded: URL http://app.192.168.0.122.nip.io/static/js/main.caa52fa9.js: 0, original=timed out') | 1 |
| connection error | POST | api login | CatchResponseError('connection error: HTTPConnectionClosed: connection closed.') | 3 |
| connection error | POST | api login | CatchResponseError('connection error: RetriesExceeded: URL http://app.192.168.0.122.nip.io/api/login: 0, original=connecting to app.192.168.0.122.nip.io:80 timed out') | 1 |
| connection error | POST | api login | CatchResponseError('connection error: RetriesExceeded: URL http://app.192.168.0.122.nip.io/api/login: 0, original=timed out') | 4 |

**cooldown** (0 users)

Server times, ingress access log, window 2026-12-27 18:16:58 to 2026-12-27 18:21:44 UTC (seconds):

| path | requests | p95 upstream_response_time | p95 request_time | limit | within limit |
|---|---|---|---|---|---|
| /api/ping | 286 | 0.002 | 0.002 | 1 | yes |

Locust, client side, includes Wi-Fi (not part of the rule), Locust window 2026-12-27 18:16:58 to 2026-12-27 18:21:49 UTC:

| request | requests | req/s | failures % | avg ms (incl. Wi-Fi) | p50 ms (incl. Wi-Fi) | p95 ms (incl. Wi-Fi) | p99 ms (incl. Wi-Fi) | avg body bytes |
|---|---|---|---|---|---|---|---|---|
| api ping (canary) | 291 | 1.003 | 0.0 | 39.5 | 8 | 160 | 760 | 4.0 |
| Aggregated | 291 | 1.003 | 0.0 | 39.5 | 8 | 160 | 760 | 4.0 |

## Connection errors against the server logs

A connection error is a request without a complete HTTP answer. Before a cause is named, it is compared with the server side in the same phase: (1) requests that Locust completed (history, in the server-side window) against the lines of the ingress access log; (2) status 499 in the access log (the client closed the connection before the answer); (3) '[error]' lines of the ingress controller; (4) '[error]' and 'worker_connections' lines of the frontend nginx. No trace on the server side means the request did not reach the ingress, or the answer was lost on the way back: this fits the Wi-Fi, but does not prove it. Network before the run (laptop -> carto-vm): ping loss 0 %, average 5.483 ms, max 30.679 ms.

| phase | users | connection errors (Locust window) | requests completed (Locust, server window) | access log lines (application) | Locust minus access log | status 499 (access log) | ingress [error] lines | frontend [error] lines | frontend worker_connections lines | finding |
|---|---|---|---|---|---|---|---|---|---|---|
| idle | 0 | 0 | 230 | 228 | 2 | 0 | 0 | 0 | 0 | no connection errors |
| users-100 | 100 | 0 | 6704 | 6748 | -44 | 0 | 0 | 0 | 0 | no connection errors |
| users-500 | 500 | 3 | 28754 | 28856 | -102 | 0 | 0 | 0 | 0 | no trace in the ingress or frontend logs: the requests did not reach the ingress, or the answer was lost on the way back; fits the Wi-Fi, the server is not shown as the cause |
| users-1000 | 1000 | 49 | 3987 | 3716 | 271 | 0 | 0 | 0 | 0 | no trace in the ingress or frontend logs: the requests did not reach the ingress, or the answer was lost on the way back; fits the Wi-Fi, the server is not shown as the cause |
| cooldown | 0 | 0 | 285 | 286 | -1 | 0 | 0 | 0 | 0 | no connection errors |

- 'Locust minus access log' includes the requests of the 5 s border at the end of a load step and the clock offset; small differences in both directions are normal.

## Bottlenecks

Onset = the first moment in a load phase (ramp included) where a limit is crossed for 30 s in a row. Users = browser users (without the canary), from the Locust history.

- Onset of the failure rate limit (Locust history, 1 s rows; failures above 1 % of the requests of the last 10 s; HTTP and connection errors together): 2026-12-27 18:14:54 UTC at 970 users.
- Onset of the p95 limit (server times: p95 of upstream_response_time per path in the access log over the last 30 s, every 10 s; /api/login above 2 s or another path above 1 s): not reached in this run.

Saturation signals per phase (peak values):

| phase | users | node CPU peak (of 16 cores) | db connections peak (ps) | pg_up average | HTTP 5xx (access log) | 'too many clients' (postgres log) | 'worker_connections' (frontend log) | ingress [error] lines |
|---|---|---|---|---|---|---|---|---|
| idle | 0 | 7.5 % | 2 of 100 | 1.000 | 0 | 0 | 0 | 0 |
| users-100 | 100 | 10.0 % | 4 of 100 | 1.000 | 0 | 0 | 0 | 0 |
| users-500 | 500 | 20.3 % | 5 of 100 | 1.000 | 0 | 0 | 0 | 0 |
| users-1000 | 1000 | 23.4 % | 4 of 100 | 1.000 | 0 | 0 | 0 | 0 |
| cooldown | 0 | 8.0 % | 4 of 100 | 1.000 | 0 | 0 | 0 | 0 |

## CPU, RAM, network and disk per component

One table per component, one row per phase. CPU in millicores (1000 = one core), RAM in MiB, network and disk in KiB/s. Disk: 'no series' = the container's cgroup did no block-device I/O (see docs/build-log.md, monitoring section), it is not a measured 0.

### frontend (namespace sample-app, pods frontend-.*)

| phase | users | CPU (millicores) avg | CPU (millicores) peak | RAM (MiB) avg | RAM (MiB) peak | Network in (KiB/s) avg | Network in (KiB/s) peak | Network out (KiB/s) avg | Network out (KiB/s) peak | Disk read (KiB/s) avg | Disk read (KiB/s) peak | Disk write (KiB/s) avg | Disk write (KiB/s) peak |
|---|---|---|---|---|---|---|---|---|---|---|---|---|---|
| idle | 0 | 0.2 | 0.2 | 3.8 | 3.9 | 0.1 | 0.1 | 0.3 | 0.4 | 0.0 | 0.0 | 0.0 | 0.0 |
| users-100 | 100 | 6.6 | 7.1 | 4.1 | 4.2 | 9.9 | 10.5 | 114.9 | 156.4 | 0.0 | 0.0 | 0.0 | 0.0 |
| users-500 | 500 | 25.7 | 28.3 | 4.2 | 4.3 | 42.6 | 48.0 | 450.2 | 623.1 | 0.0 | 0.0 | 0.0 | 0.0 |
| users-1000 | 1000 | 27.8 | 28.0 | 4.1 | 4.1 | 44.0 | 44.2 | 740.3 | 800.8 | 0.0 | 0.0 | 0.0 | 0.0 |
| cooldown | 0 | 2.8 | 27.2 | 4.0 | 4.1 | 4.6 | 46.1 | 56.5 | 579.2 | 0.0 | 0.0 | 0.0 | 0.0 |

### backend (namespace sample-app, pods backend-.*)

| phase | users | CPU (millicores) avg | CPU (millicores) peak | RAM (MiB) avg | RAM (MiB) peak | Network in (KiB/s) avg | Network in (KiB/s) peak | Network out (KiB/s) avg | Network out (KiB/s) peak | Disk read (KiB/s) avg | Disk read (KiB/s) peak | Disk write (KiB/s) avg | Disk write (KiB/s) peak |
|---|---|---|---|---|---|---|---|---|---|---|---|---|---|
| idle | 0 | 2.5 | 2.7 | 2.4 | 2.5 | 0.6 | 0.6 | 0.4 | 0.4 | no series | no series | no series | no series |
| users-100 | 100 | 343.8 | 427.2 | 7.8 | 8.5 | 13.9 | 15.0 | 7.7 | 8.7 | 0.2 | 1.5 | 0.0 | 0.0 |
| users-500 | 500 | 1576.6 | 1759.7 | 9.3 | 9.9 | 63.8 | 72.6 | 35.0 | 39.9 | 0.2 | 1.1 | 0.0 | 0.0 |
| users-1000 | 1000 | 1653.4 | 1683.1 | 9.6 | 9.6 | 62.2 | 63.3 | 34.1 | 34.7 | 0.0 | 0.0 | 0.0 | 0.0 |
| cooldown | 0 | 128.9 | 1521.5 | 9.0 | 9.6 | 5.9 | 61.7 | 3.2 | 33.6 | 0.0 | 0.0 | 0.0 | 0.0 |

### postgres (namespace sample-app, pods postgres-[0-9]+)

| phase | users | CPU (millicores) avg | CPU (millicores) peak | RAM (MiB) avg | RAM (MiB) peak | Network in (KiB/s) avg | Network in (KiB/s) peak | Network out (KiB/s) avg | Network out (KiB/s) peak | Disk read (KiB/s) avg | Disk read (KiB/s) peak | Disk write (KiB/s) avg | Disk write (KiB/s) peak |
|---|---|---|---|---|---|---|---|---|---|---|---|---|---|
| idle | 0 | 63.9 | 68.9 | 38.5 | 38.6 | 0.6 | 0.7 | 3.5 | 4.3 | 0.0 | 0.0 | 0.0 | 0.0 |
| users-100 | 100 | 67.2 | 73.7 | 42.1 | 42.2 | 2.1 | 2.4 | 6.6 | 8.0 | 0.0 | 0.0 | 0.0 | 0.0 |
| users-500 | 500 | 146.2 | 198.2 | 43.1 | 46.1 | 9.3 | 10.5 | 21.1 | 23.3 | 0.0 | 0.0 | 0.0 | 0.0 |
| users-1000 | 1000 | 85.2 | 86.0 | 43.0 | 43.9 | 7.5 | 7.6 | 19.2 | 19.4 | 0.0 | 0.0 | 0.0 | 0.0 |
| cooldown | 0 | 66.9 | 104.6 | 42.3 | 44.6 | 1.2 | 6.8 | 4.9 | 17.2 | 0.0 | 0.0 | 0.0 | 0.0 |

### ingress-nginx (namespace ingress-nginx, pods ingress-nginx-controller-.*)

| phase | users | CPU (millicores) avg | CPU (millicores) peak | RAM (MiB) avg | RAM (MiB) peak | Network in (KiB/s) avg | Network in (KiB/s) peak | Network out (KiB/s) avg | Network out (KiB/s) peak | Disk read (KiB/s) avg | Disk read (KiB/s) peak | Disk write (KiB/s) avg | Disk write (KiB/s) peak |
|---|---|---|---|---|---|---|---|---|---|---|---|---|---|
| idle | 0 | 6.9 | 7.5 | 200.1 | 200.3 | 0.9 | 1.2 | 1.0 | 1.0 | 0.0 | 0.0 | 0.0 | 0.0 |
| users-100 | 100 | 36.6 | 39.5 | 211.8 | 216.4 | 142.2 | 185.8 | 149.0 | 192.8 | 0.0 | 0.0 | 0.0 | 0.0 |
| users-500 | 500 | 135.1 | 146.8 | 224.1 | 224.9 | 541.8 | 726.1 | 571.5 | 756.2 | 0.0 | 0.0 | 0.0 | 0.0 |
| users-1000 | 1000 | 144.6 | 146.6 | 225.1 | 225.1 | 815.4 | 845.1 | 846.0 | 876.2 | 0.0 | 0.0 | 0.0 | 0.0 |
| cooldown | 0 | 19.7 | 142.8 | 222.8 | 224.3 | 69.0 | 707.5 | 72.2 | 740.3 | 0.0 | 0.0 | 0.0 | 0.0 |

### prometheus (namespace monitoring, pods prometheus-kps-prometheus-[0-9]+)

| phase | users | CPU (millicores) avg | CPU (millicores) peak | RAM (MiB) avg | RAM (MiB) peak | Network in (KiB/s) avg | Network in (KiB/s) peak | Network out (KiB/s) avg | Network out (KiB/s) peak | Disk read (KiB/s) avg | Disk read (KiB/s) peak | Disk write (KiB/s) avg | Disk write (KiB/s) peak |
|---|---|---|---|---|---|---|---|---|---|---|---|---|---|
| idle | 0 | 82.6 | 92.9 | 314.0 | 316.6 | 66.0 | 78.4 | 1.9 | 2.1 | 0.0 | 0.0 | 50.2 | 182.7 |
| users-100 | 100 | 78.8 | 91.2 | 309.2 | 314.1 | 66.8 | 78.7 | 1.9 | 2.1 | 0.0 | 0.0 | 20.7 | 25.1 |
| users-500 | 500 | 77.5 | 86.1 | 308.8 | 309.9 | 67.3 | 77.5 | 1.9 | 2.1 | 0.0 | 0.0 | 20.7 | 24.8 |
| users-1000 | 1000 | 80.6 | 82.7 | 311.9 | 311.9 | 60.2 | 62.4 | 1.8 | 1.9 | 0.0 | 0.0 | 22.5 | 22.6 |
| cooldown | 0 | 82.1 | 89.0 | 306.1 | 314.1 | 67.4 | 76.6 | 1.9 | 2.1 | 0.0 | 0.0 | 18.9 | 36.0 |

### grafana (namespace monitoring, pods grafana-.*)

| phase | users | CPU (millicores) avg | CPU (millicores) peak | RAM (MiB) avg | RAM (MiB) peak | Network in (KiB/s) avg | Network in (KiB/s) peak | Network out (KiB/s) avg | Network out (KiB/s) peak | Disk read (KiB/s) avg | Disk read (KiB/s) peak | Disk write (KiB/s) avg | Disk write (KiB/s) peak |
|---|---|---|---|---|---|---|---|---|---|---|---|---|---|
| idle | 0 | 44.7 | 49.6 | 559.8 | 559.9 | 12.8 | 18.8 | 3.5 | 4.1 | 0.5 | 3.0 | 0.9 | 1.8 |
| users-100 | 100 | 44.3 | 50.7 | 559.9 | 560.1 | 13.2 | 20.9 | 3.4 | 4.3 | 0.3 | 2.0 | 0.8 | 1.3 |
| users-500 | 500 | 43.8 | 49.0 | 559.9 | 560.0 | 13.2 | 26.7 | 3.5 | 4.5 | 0.0 | 0.0 | 0.9 | 1.5 |
| users-1000 | 1000 | 47.2 | 50.3 | 560.0 | 560.0 | 7.7 | 15.3 | 3.5 | 4.0 | 0.0 | 0.0 | 1.3 | 1.3 |
| cooldown | 0 | 44.0 | 51.6 | 559.9 | 560.0 | 12.7 | 22.5 | 3.4 | 4.4 | 0.0 | 0.0 | 0.9 | 1.9 |

### loki (namespace monitoring, pods loki-[0-9]+)

| phase | users | CPU (millicores) avg | CPU (millicores) peak | RAM (MiB) avg | RAM (MiB) peak | Network in (KiB/s) avg | Network in (KiB/s) peak | Network out (KiB/s) avg | Network out (KiB/s) peak | Disk read (KiB/s) avg | Disk read (KiB/s) peak | Disk write (KiB/s) avg | Disk write (KiB/s) peak |
|---|---|---|---|---|---|---|---|---|---|---|---|---|---|
| idle | 0 | 23.3 | 26.2 | 97.8 | 99.4 | 1.0 | 1.2 | 2.1 | 2.3 | 0.0 | 0.0 | 5.8 | 28.2 |
| users-100 | 100 | 27.2 | 28.8 | 101.2 | 102.2 | 3.9 | 4.1 | 2.1 | 2.6 | 0.0 | 0.0 | 18.9 | 39.8 |
| users-500 | 500 | 32.2 | 34.7 | 125.5 | 129.8 | 11.9 | 13.4 | 2.1 | 2.3 | 0.0 | 0.0 | 69.0 | 110.0 |
| users-1000 | 1000 | 28.9 | 31.5 | 119.6 | 119.6 | 12.1 | 12.2 | 2.2 | 2.4 | 0.0 | 0.0 | 57.5 | 63.3 |
| cooldown | 0 | 25.6 | 33.0 | 125.0 | 130.3 | 2.1 | 11.5 | 2.0 | 2.4 | 0.0 | 0.0 | 18.9 | 62.6 |

### alloy (namespace monitoring, pods alloy-.*)

| phase | users | CPU (millicores) avg | CPU (millicores) peak | RAM (MiB) avg | RAM (MiB) peak | Network in (KiB/s) avg | Network in (KiB/s) peak | Network out (KiB/s) avg | Network out (KiB/s) peak | Disk read (KiB/s) avg | Disk read (KiB/s) peak | Disk write (KiB/s) avg | Disk write (KiB/s) peak |
|---|---|---|---|---|---|---|---|---|---|---|---|---|---|
| idle | 0 | 46.5 | 50.8 | 102.2 | 102.7 | 0.2 | 0.2 | 1.5 | 1.6 | 0.0 | 0.0 | 1.6 | 1.9 |
| users-100 | 100 | 58.8 | 62.9 | 102.0 | 102.8 | 0.3 | 0.3 | 4.4 | 4.6 | 0.0 | 0.0 | 1.5 | 1.9 |
| users-500 | 500 | 85.2 | 91.8 | 96.3 | 98.9 | 0.3 | 0.3 | 12.2 | 14.3 | 0.0 | 0.0 | 1.6 | 1.9 |
| users-1000 | 1000 | 83.3 | 83.7 | 95.4 | 95.4 | 0.3 | 0.3 | 12.6 | 13.0 | 0.0 | 0.0 | 1.5 | 1.6 |
| cooldown | 0 | 54.0 | 82.0 | 97.3 | 98.7 | 0.2 | 0.3 | 2.2 | 10.6 | 0.0 | 0.0 | 1.5 | 1.8 |

### postgres-exporter (namespace monitoring, pods postgres-exporter-.*)

| phase | users | CPU (millicores) avg | CPU (millicores) peak | RAM (MiB) avg | RAM (MiB) peak | Network in (KiB/s) avg | Network in (KiB/s) peak | Network out (KiB/s) avg | Network out (KiB/s) peak | Disk read (KiB/s) avg | Disk read (KiB/s) peak | Disk write (KiB/s) avg | Disk write (KiB/s) peak |
|---|---|---|---|---|---|---|---|---|---|---|---|---|---|
| idle | 0 | 6.1 | 6.6 | 11.4 | 12.2 | 4.0 | 4.7 | 1.9 | 2.2 | 0.0 | 0.0 | 0.0 | 0.0 |
| users-100 | 100 | 6.2 | 8.3 | 11.0 | 11.9 | 4.0 | 5.1 | 1.9 | 2.4 | 0.0 | 0.0 | 0.0 | 0.0 |
| users-500 | 500 | 6.1 | 7.1 | 11.3 | 12.2 | 4.0 | 4.8 | 1.9 | 2.2 | 0.0 | 0.0 | 0.0 | 0.0 |
| users-1000 | 1000 | 6.5 | 6.7 | 11.3 | 11.4 | 4.1 | 4.4 | 2.0 | 2.1 | 0.0 | 0.0 | 0.0 | 0.0 |
| cooldown | 0 | 6.0 | 7.8 | 11.1 | 11.8 | 3.9 | 4.8 | 1.9 | 2.3 | 0.0 | 0.0 | 0.0 | 0.0 |

### other monitoring (namespace monitoring, pods kps-(operator|kube-state-metrics|prometheus-node-exporter)-.*)

| phase | users | CPU (millicores) avg | CPU (millicores) peak | RAM (MiB) avg | RAM (MiB) peak | Network in (KiB/s) avg | Network in (KiB/s) peak | Network out (KiB/s) avg | Network out (KiB/s) peak | Disk read (KiB/s) avg | Disk read (KiB/s) peak | Disk write (KiB/s) avg | Disk write (KiB/s) peak |
|---|---|---|---|---|---|---|---|---|---|---|---|---|---|
| idle | 0 | 20.5 | 24.0 | 62.6 | 64.5 | 1.3 | 1.6 | 28.3 | 33.3 | 0.0 | 0.0 | 0.0 | 0.0 |
| users-100 | 100 | 20.1 | 22.7 | 63.6 | 64.7 | 1.3 | 1.5 | 28.4 | 32.7 | 0.0 | 0.0 | 0.0 | 0.0 |
| users-500 | 500 | 19.9 | 25.0 | 63.2 | 65.1 | 1.3 | 1.6 | 27.9 | 34.5 | 0.0 | 0.0 | 0.0 | 0.0 |
| users-1000 | 1000 | 18.7 | 18.7 | 63.8 | 64.0 | 1.1 | 1.1 | 23.7 | 26.3 | 0.0 | 0.0 | 0.0 | 0.0 |
| cooldown | 0 | 20.3 | 23.3 | 62.9 | 64.1 | 1.3 | 1.6 | 28.0 | 33.3 | 0.0 | 0.0 | 0.0 | 0.0 |

### gitlab-runner manager (namespace gitlab-runner, pods gitlab-runner-.*)

| phase | users | CPU (millicores) avg | CPU (millicores) peak | RAM (MiB) avg | RAM (MiB) peak | Network in (KiB/s) avg | Network in (KiB/s) peak | Network out (KiB/s) avg | Network out (KiB/s) peak | Disk read (KiB/s) avg | Disk read (KiB/s) peak | Disk write (KiB/s) avg | Disk write (KiB/s) peak |
|---|---|---|---|---|---|---|---|---|---|---|---|---|---|
| idle | 0 | 11.2 | 17.9 | 96.1 | 96.1 | 0.2 | 0.3 | 0.1 | 0.2 | 0.0 | 0.0 | 0.0 | 0.0 |
| users-100 | 100 | 11.3 | 18.2 | 96.2 | 96.2 | 0.2 | 0.3 | 0.1 | 0.1 | 0.0 | 0.0 | 0.0 | 0.0 |
| users-500 | 500 | 14.2 | 26.0 | 96.3 | 96.3 | 0.2 | 0.5 | 0.1 | 0.3 | 0.0 | 0.0 | 0.0 | 0.0 |
| users-1000 | 1000 | 11.5 | 19.9 | 96.3 | 96.3 | 0.2 | 0.4 | 0.1 | 0.2 | 0.0 | 0.0 | 0.0 | 0.0 |
| cooldown | 0 | 13.0 | 22.6 | 96.3 | 96.5 | 0.2 | 0.4 | 0.1 | 0.2 | 0.0 | 0.0 | 0.0 | 0.0 |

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
| idle | 0 | 33.5 | 87.2 | 235.3 | 253.9 | 16.6 | 77.4 | 2.0 | 4.8 | 0.0 | 0.0 | 0.0 | 0.0 |
| users-100 | 100 | 23.1 | 29.1 | 222.4 | 225.2 | 2.5 | 4.5 | 1.2 | 2.2 | 0.0 | 0.0 | 0.0 | 0.0 |
| users-500 | 500 | 37.3 | 88.2 | 244.3 | 254.4 | 21.1 | 107.9 | 2.2 | 5.6 | 0.1 | 0.8 | 0.0 | 0.0 |
| users-1000 | 1000 | 21.7 | 22.2 | 220.4 | 220.4 | 2.1 | 2.8 | 1.1 | 1.5 | 0.0 | 0.0 | 0.0 | 0.0 |
| cooldown | 0 | 33.4 | 90.0 | 228.7 | 251.8 | 16.1 | 116.1 | 1.8 | 6.5 | 0.0 | 0.0 | 0.0 | 0.0 |

### coredns (namespace kube-system, pods coredns-.*)

| phase | users | CPU (millicores) avg | CPU (millicores) peak | RAM (MiB) avg | RAM (MiB) peak | Network in (KiB/s) avg | Network in (KiB/s) peak | Network out (KiB/s) avg | Network out (KiB/s) peak | Disk read (KiB/s) avg | Disk read (KiB/s) peak | Disk write (KiB/s) avg | Disk write (KiB/s) peak |
|---|---|---|---|---|---|---|---|---|---|---|---|---|---|
| idle | 0 | 6.8 | 7.2 | 25.1 | 25.4 | 0.4 | 0.4 | 0.7 | 0.8 | 0.0 | 0.0 | 0.0 | 0.0 |
| users-100 | 100 | 7.0 | 7.5 | 25.3 | 26.1 | 0.4 | 0.4 | 0.7 | 0.8 | 0.0 | 0.0 | 0.0 | 0.0 |
| users-500 | 500 | 11.7 | 15.0 | 24.3 | 25.9 | 0.9 | 1.1 | 1.6 | 2.0 | 0.0 | 0.0 | 0.0 | 0.0 |
| users-1000 | 1000 | 7.8 | 8.2 | 22.8 | 22.8 | 0.5 | 0.5 | 0.9 | 1.0 | 0.0 | 0.0 | 0.0 | 0.0 |
| cooldown | 0 | 7.0 | 9.4 | 21.8 | 22.5 | 0.4 | 0.7 | 0.7 | 1.2 | 0.0 | 0.0 | 0.0 | 0.0 |

### kube-apiserver (namespace kube-system, pods kube-apiserver-.*)

| phase | users | CPU (millicores) avg | CPU (millicores) peak | RAM (MiB) avg | RAM (MiB) peak | Network in (KiB/s) avg | Network in (KiB/s) peak | Network out (KiB/s) avg | Network out (KiB/s) peak | Disk read (KiB/s) avg | Disk read (KiB/s) peak | Disk write (KiB/s) avg | Disk write (KiB/s) peak |
|---|---|---|---|---|---|---|---|---|---|---|---|---|---|
| idle | 0 | 167.5 | 197.9 | 703.5 | 707.1 | host network | host network | host network | host network | 0.1 | 0.7 | 0.0 | 0.0 |
| users-100 | 100 | 156.9 | 203.6 | 706.6 | 711.7 | host network | host network | host network | host network | 0.0 | 0.0 | 0.0 | 0.0 |
| users-500 | 500 | 168.8 | 203.9 | 715.5 | 730.0 | host network | host network | host network | host network | 0.0 | 0.0 | 0.0 | 0.0 |
| users-1000 | 1000 | 137.1 | 141.1 | 692.0 | 692.0 | host network | host network | host network | host network | 0.0 | 0.0 | 0.0 | 0.0 |
| cooldown | 0 | 165.4 | 220.6 | 700.6 | 705.8 | host network | host network | host network | host network | 0.1 | 1.4 | 0.0 | 0.0 |

### etcd (namespace kube-system, pods etcd-.*)

| phase | users | CPU (millicores) avg | CPU (millicores) peak | RAM (MiB) avg | RAM (MiB) peak | Network in (KiB/s) avg | Network in (KiB/s) peak | Network out (KiB/s) avg | Network out (KiB/s) peak | Disk read (KiB/s) avg | Disk read (KiB/s) peak | Disk write (KiB/s) avg | Disk write (KiB/s) peak |
|---|---|---|---|---|---|---|---|---|---|---|---|---|---|
| idle | 0 | 67.3 | 73.8 | 87.0 | 95.5 | host network | host network | host network | host network | 0.0 | 0.0 | 29.5 | 33.6 |
| users-100 | 100 | 67.1 | 70.8 | 87.9 | 94.8 | host network | host network | host network | host network | 0.0 | 0.0 | 30.2 | 32.8 |
| users-500 | 500 | 67.6 | 72.9 | 86.9 | 89.6 | host network | host network | host network | host network | 0.0 | 0.0 | 30.0 | 31.6 |
| users-1000 | 1000 | 64.9 | 65.7 | 88.8 | 88.8 | host network | host network | host network | host network | 0.0 | 0.0 | 27.4 | 27.8 |
| cooldown | 0 | 67.4 | 74.2 | 86.1 | 88.5 | host network | host network | host network | host network | 0.0 | 0.0 | 29.5 | 32.7 |

## Node: CPU, memory, disk, network

Node container (the Minikube node, all pods and the Kubernetes services): source node-cpu-sampler.csv of run-loadtest.sh, the container's own cgroup files every 15 s (docker exec minikube: cpu.stat, cpu.max, memory.current, memory.stat). Prometheus has no series for it: kube-prometheus-stack drops cAdvisor series without a pod, so id="/" does not exist. CPU utilisation = CPU cores / 16 cores: the node container has no CPU quota (Docker NanoCpus 0, cpu.max 'max', nr_periods 0), so it can use all 16 vCPUs of the VM. RAM = memory.current - inactive_file (the working set rule). Throttling = time the container waited because of a CPU quota; with cpu.max 'max' there is no quota (nr_periods stays 0). The VM values below come from node-exporter, which sees all CPUs of the VM.

| avg / peak | idle (0) | users-100 (100) | users-500 (500) | users-1000 (1000) | cooldown (0) |
|---|---|---|---|---|---|
| node container CPU (cores) | 1.149 / 1.207 | 1.575 / 1.595 | 3.072 / 3.248 | 3.746 / 3.746 (window < 60 s: peak = average) | 1.166 / 1.287 |
| node container RAM (MiB, memory.current - inactive_file) | 3264.7 / 3282.4 | 3268.6 / 3293.6 | 3336.2 / 3372.2 | 3290.6 / 3291.3 | 3299.8 / 3327.4 |
| node container CPU utilisation (of 16 cores) | 7.18 % / 7.55 % | 9.84 % / 9.97 % | 19.20 % / 20.30 % | 23.41 % / 23.41 % | 7.28 % / 8.04 % |
| node container throttled share of time (cpu.stat) | 0.00 % (no CPU quota: cpu.max max, nr_periods +0) | 0.00 % (no CPU quota: cpu.max max, nr_periods +0) | 0.00 % (no CPU quota: cpu.max max, nr_periods +0) | 0.00 % (no CPU quota: cpu.max max, nr_periods +0) | 0.00 % (no CPU quota: cpu.max max, nr_periods +0) |
| all containers CPU (cores) | 0.664 / 0.743 | 1.036 / 1.124 | 2.528 / 2.701 | 2.501 / 2.521 | 0.817 / 2.399 |
| VM CPU busy (cores, node-exporter, user+system+other) | 1.171 / 1.256 | 1.645 / 1.725 | 3.338 / 3.602 | 3.295 / 3.332 | 1.393 / 3.355 |
| VM CPU iowait (cores) | 0.004 / 0.005 | 0.004 / 0.005 | 0.004 / 0.005 | 0.004 / 0.004 | 0.004 / 0.005 |
| VM CPU steal (cores) | 0.002 / 0.003 | 0.002 / 0.003 | 0.003 / 0.004 | 0.018 / 0.018 | 0.003 / 0.009 |
| VM RAM used (MiB, total - available) | 4271.5 / 4293.9 | 4288.9 / 4311.7 | 4375.3 / 4418.3 | 4419.9 / 4433.5 | 4356.6 / 4389.0 |
| CPU pressure (share of time waiting) | 0.012 / 0.013 | 0.013 / 0.013 | 0.016 / 0.018 | 0.015 / 0.015 | 0.012 / 0.016 |
| memory pressure (share of time waiting) | 0.000 / 0.000 | 0.000 / 0.000 | 0.000 / 0.000 | 0.000 / 0.000 | 0.000 / 0.000 |
| I/O pressure (share of time waiting) | 0.000 / 0.000 | 0.000 / 0.000 | 0.000 / 0.000 | 0.000 / 0.000 | 0.000 / 0.000 |
| VM CPUs seen by node-exporter | 16 | 16 | 16 | 16 | 16 |

Disk per device (avg / peak):

| device | value | idle | users-100 | users-500 | users-1000 | cooldown |
|---|---|---|---|---|---|---|
| sda | read (KiB/s) | 1.1 / 3.3 | 1.7 / 4.4 | 0.9 / 4.0 | 0.8 / 1.5 | 0.0 / 0.3 |
| sda | write (KiB/s) | 149.4 / 296.4 | 146.5 / 175.4 | 237.9 / 301.6 | 263.6 / 267.0 | 132.7 / 241.4 |
| sda | read operations/s | 0.025 / 0.067 | 0.053 / 0.178 | 0.013 / 0.044 | 0.011 / 0.022 | 0.001 / 0.022 |
| sda | write operations/s | 16.619 / 17.600 | 16.391 / 17.622 | 14.616 / 15.578 | 15.167 / 15.667 | 15.524 / 17.200 |
| sda | busy (share of time) | 0.016 / 0.017 | 0.016 / 0.017 | 0.017 / 0.018 | 0.018 / 0.018 | 0.016 / 0.017 |
| sr0 | read (KiB/s) | 0.0 / 0.0 | 0.0 / 0.0 | 0.0 / 0.0 | 0.0 / 0.0 | 0.0 / 0.0 |
| sr0 | write (KiB/s) | 0.0 / 0.0 | 0.0 / 0.0 | 0.0 / 0.0 | 0.0 / 0.0 | 0.0 / 0.0 |
| sr0 | read operations/s | 0.000 / 0.000 | 0.000 / 0.000 | 0.000 / 0.000 | 0.000 / 0.000 | 0.000 / 0.000 |
| sr0 | write operations/s | 0.000 / 0.000 | 0.000 / 0.000 | 0.000 / 0.000 | 0.000 / 0.000 | 0.000 / 0.000 |
| sr0 | busy (share of time) | 0.000 / 0.000 | 0.000 / 0.000 | 0.000 / 0.000 | 0.000 / 0.000 | 0.000 / 0.000 |

Node network per device (avg / peak, KiB/s):

| device | value | idle | users-100 | users-500 | users-1000 | cooldown |
|---|---|---|---|---|---|---|
| eth0 | received (KiB/s) | 1.6 / 1.9 | 16.1 / 16.8 | 66.4 / 73.8 | 71.2 / 71.9 | 8.9 / 74.3 |
| eth0 | sent (KiB/s) | 2.6 / 2.7 | 127.1 / 173.4 | 483.5 / 660.2 | 753.1 / 803.5 | 64.3 / 633.7 |

## Database (PostgreSQL)

From the exporter (role postgres_exporter, which gets no connection from 97 used connections on) and from the database sampler of run-loadtest.sh (ps in the postgres container every 15 s: works also when all connections are used; SQL values only when a connection is still possible).

| avg / peak | idle (0) | users-100 (100) | users-500 (500) | users-1000 (1000) | cooldown (0) |
|---|---|---|---|---|---|
| transactions/s | 2.333 / 2.356 | 10.496 / 11.889 | 43.655 / 48.444 | 38.956 / 39.822 | 5.788 / 40.556 |
| latency: active time per transaction (ms) | 3.4 / 3.6 | 0.8 / 1.0 | 0.4 / 0.5 | 0.3 / 0.3 | 3.0 / 3.6 |
| connections (exporter, pg_stat_activity) | 2 / 2 | 4 / 4 | 4 / 4 | 4 / 4 | 4 / 4 |
| rows fetched/s | 101.967 / 102.200 | 109.610 / 120.511 | 378.516 / 510.733 | 183.644 / 186.533 | 112.885 / 228.044 |
| rows returned/s | 230.733 / 235.911 | 654.967 / 731.822 | 2379.837 / 2635.778 | 2139.556 / 2184.667 | 410.071 / 2221.200 |
| exporter can connect (pg_up, 1 = yes) | 1.000 / 1.000 | 1.000 / 1.000 | 1.000 / 1.000 | 1.000 / 1.000 | 1.000 / 1.000 |
| cache hit ratio (blocks) | 1.000 | 1.000 | 1.000 | 1.000 | 1.000 |
| database size at the end | 7.46 MiB | 7.46 MiB | 7.46 MiB | 7.46 MiB | 7.46 MiB |
| client connections (ps) avg / peak | 2.0 / 2 | 4.0 / 4 | 4.1 / 5 | 4.0 / 4 | 4.0 / 4 |
| backend connections (ps) avg / peak | 1.0 / 1 | 3.0 / 3 | 3.1 / 4 | 3.0 / 3 | 3.0 / 3 |
| exporter connections (ps) avg / peak | 1.0 / 1 | 1.0 / 1 | 1.0 / 1 | 1.0 / 1 | 1.0 / 1 |
| new connections/s (pg_stat_database.sessions) | 0.433 | 0.480 | 3.101 | TODO: measure | 0.433 |
| WAL bytes/s (pg_stat_wal) | 0.000 | 0.000 | 0.000 | TODO: measure | 0.000 |
| commits/s (SQL sampler) | 2.329 | 10.582 | 43.621 | TODO: measure | 2.337 |
| SQL sampler could connect (share of samples) | 100 % | 100 % | 81 % | 100 % | 100 % |

## External traffic (client <-> ingress)

Sources: (1) Locust: response body bytes of all requests (no request bytes, no headers). (2) Laptop network counters (WSL eth0): everything, incl. headers and TCP/IP; valid only while the laptop does nothing else. (3) Ingress access log (Loki, upstreams sample-app-*): $request_length = request line + headers + body; $body_bytes_sent = response body only. (4) Ingress pod counters minus the upstream side (ESTIMATE, incl. TCP/IP; formula in docs/build-log.md). Bytes in the window. Requests (Locust): idle and cooldown from the history in the server-side window; load steps from the Locust window, which is up to 5 s longer.

| phase | users | requests (Locust) | requests (access log) | response bodies (Locust) | response bodies (access log) | requests incl. headers (access log) | laptop received | laptop sent | ingress in ESTIMATE | ingress out ESTIMATE |
|---|---|---|---|---|---|---|---|---|---|---|
| idle | 0 | 230 | 228 | 932 B | 912 B | 30.95 KiB | 612.88 KiB | 341.48 KiB | 185.26 KiB | 872.94 KiB |
| users-100 | 100 | 6918 | 6748 | 27.81 MiB | 27.35 MiB | 2.35 MiB | 31.61 MiB | 4.06 MiB | 4.99 MiB | 30.27 MiB |
| users-500 | 500 | 29495 | 28856 | 113.93 MiB | 112.29 MiB | 10.25 MiB | 121.12 MiB | 17.57 MiB | 15.13 MiB | 111.58 MiB |
| users-1000 | 1000 | 4435 | 3716 | 11.46 MiB | 16.04 MiB | 1.31 MiB | 13.24 MiB | 2.66 MiB | 1.19 MiB | 18.53 MiB |
| cooldown | 0 | 285 | 286 | 1.14 KiB | 1.12 KiB | 38.82 KiB | 928.70 KiB | 505.80 KiB | 2.89 MiB | 18.61 MiB |

Peak (highest 1-minute average) of the ingress ESTIMATE, KiB/s in / out:

| phase | in peak | out peak |
|---|---|---|
| idle | 1.1 | 4.4 |
| users-100 | 63.5 | 174.5 |
| users-500 | 241.2 | 662.7 |
| users-1000 | 78.7 | 789.8 |
| cooldown | 101.5 | 649.6 |

Per route (access log): requests, bytes and server time p95 (ingress $request_time, s):

**idle**

| class | path | requests | status codes | request bytes | body bytes | p95 request_time | p95 upstream_response_time |
|---|---|---|---|---|---|---|---|
| /api/ping | /api/ping | 228 | 200: 228 | 30.95 KiB | 912 B | 0.002 | 0.002 |

**users-100**

| class | path | requests | status codes | request bytes | body bytes | p95 request_time | p95 upstream_response_time |
|---|---|---|---|---|---|---|---|
| page | / | 387 | 200: 120, 304: 267 | 105.59 KiB | 67.27 KiB | 0.002 | 0.002 |
| /api/login | /api/login | 392 | 200: 392 | 161.55 KiB | 189.68 KiB | 0.211 | 0.211 |
| /api/logout | /api/logout | 768 | 200: 768 | 201.00 KiB | 1.50 KiB | 0.002 | 0.002 |
| /api/ping | /api/ping | 234 | 200: 234 | 31.76 KiB | 936 B | 0.002 | 0.002 |
| /api/session | /api/session | 1886 | 200: 1499, 401: 387 | 1.00 MiB | 275.38 KiB | 0.003 | 0.003 |
| /config.js | /config.js | 1494 | 200: 120, 304: 1374 | 429.80 KiB | 3.52 KiB | 0.001 | 0.001 |
| /favicon.ico | /favicon.ico | 120 | 200: 120 | 31.52 KiB | 67.27 KiB | 0.001 | 0.001 |
| /manifest.json | /manifest.json | 120 | 200: 120 | 31.76 KiB | 37.15 KiB | 0.002 | 0.002 |
| page | /session | 1107 | 200: 123, 304: 984 | 316.27 KiB | 68.95 KiB | 0.002 | 0.002 |
| static | /static/css/main.9ab1826b.css | 120 | 200: 120 | 33.52 KiB | 46.41 KiB | 0.001 | 0.001 |
| static | /static/js/main.caa52fa9.js | 120 | 200: 120 | 33.28 KiB | 26.61 MiB | 0.048 | 0.049 |

**users-500**

| class | path | requests | status codes | request bytes | body bytes | p95 request_time | p95 upstream_response_time |
|---|---|---|---|---|---|---|---|
| page | / | 1651 | 200: 500, 304: 1151 | 450.82 KiB | 280.27 KiB | 0.002 | 0.002 |
| /api/login | /api/login | 1656 | 200: 1656 | 682.45 KiB | 801.36 KiB | 0.239 | 0.239 |
| /api/logout | /api/logout | 3295 | 200: 3295 | 862.36 KiB | 6.44 KiB | 0.004 | 0.004 |
| /api/ping | /api/ping | 222 | 200: 222 | 30.13 KiB | 888 B | 0.003 | 0.003 |
| /api/session | /api/session | 8336 | 200: 6716, 401: 1620 | 4.47 MiB | 1.20 MiB | 0.038 | 0.038 |
| /config.js | /config.js | 6704 | 200: 493, 304: 6211 | 1.88 MiB | 14.44 KiB | 0.002 | 0.002 |
| /favicon.ico | /favicon.ico | 472 | 200: 472 | 123.99 KiB | 264.58 KiB | 0.002 | 0.002 |
| /manifest.json | /manifest.json | 469 | 200: 469 | 124.12 KiB | 145.19 KiB | 0.002 | 0.003 |
| page | /session | 5066 | 200: 581, 304: 4485 | 1.41 MiB | 325.68 KiB | 0.002 | 0.002 |
| static | /static/css/main.9ab1826b.css | 493 | 200: 493 | 137.69 KiB | 190.65 KiB | 0.003 | 0.003 |
| static | /static/js/main.caa52fa9.js | 492 | 200: 492 | 136.45 KiB | 109.11 MiB | 0.048 | 0.049 |

**users-1000**

| class | path | requests | status codes | request bytes | body bytes | p95 request_time | p95 upstream_response_time |
|---|---|---|---|---|---|---|---|
| page | / | 165 | 200: 56, 304: 109 | 44.87 KiB | 31.39 KiB | 0.002 | 0.002 |
| /api/login | /api/login | 239 | 200: 239 | 98.49 KiB | 115.63 KiB | 0.216 | 0.216 |
| /api/logout | /api/logout | 440 | 200: 440 | 115.16 KiB | 880 B | 0.004 | 0.005 |
| /api/session | /api/session | 1083 | 200: 818, 401: 265 | 578.12 KiB | 152.60 KiB | 0.010 | 0.010 |
| /config.js | /config.js | 766 | 200: 65, 304: 701 | 220.27 KiB | 1.90 KiB | 0.002 | 0.002 |
| /favicon.ico | /favicon.ico | 162 | 200: 162 | 42.56 KiB | 90.81 KiB | 0.002 | 0.002 |
| /manifest.json | /manifest.json | 127 | 200: 127 | 33.61 KiB | 39.32 KiB | 0.003 | 0.002 |
| page | /session | 594 | 200: 119, 304: 475 | 168.10 KiB | 66.71 KiB | 0.002 | 0.002 |
| static | /static/css/main.9ab1826b.css | 70 | 200: 70 | 19.55 KiB | 27.07 KiB | 0.002 | 0.002 |
| static | /static/js/main.caa52fa9.js | 70 | 200: 70 | 19.41 KiB | 15.52 MiB | 0.048 | 0.049 |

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
| idle | loki in (all) | 1.0 | - |
| idle | prometheus in (scrapes) | 66.0 | - |
| idle | coredns in / out | 1.1 | - |
| users-100 | ingress -> frontend | 9.9 | 363 |
| users-100 | frontend -> ingress | 114.9 | 4233 |
| users-100 | ingress -> backend | 10.8 | 397 |
| users-100 | backend -> ingress | 6.1 | 226 |
| users-100 | backend -> postgres | 1.5 | 56 |
| users-100 | postgres -> backend | 3.1 | 116 |
| users-100 | postgres <-> exporter (idle rate, in + out) | 4.1 | 150 |
| users-100 | alloy -> loki (alloy out) | 4.4 | 162 |
| users-100 | loki in (all) | 3.9 | 145 |
| users-100 | prometheus in (scrapes) | 66.8 | 2461 |
| users-100 | coredns in / out | 1.1 | 41 |
| users-500 | ingress -> frontend | 42.6 | 358 |
| users-500 | frontend -> ingress | 450.2 | 3788 |
| users-500 | ingress -> backend | 46.2 | 389 |
| users-500 | backend -> ingress | 26.3 | 221 |
| users-500 | backend -> postgres | 8.7 | 73 |
| users-500 | postgres -> backend | 17.6 | 148 |
| users-500 | postgres <-> exporter (idle rate, in + out) | 4.1 | 34 |
| users-500 | alloy -> loki (alloy out) | 12.2 | 103 |
| users-500 | loki in (all) | 11.9 | 100 |
| users-500 | prometheus in (scrapes) | 67.3 | 566 |
| users-500 | coredns in / out | 2.5 | 21 |
| users-1000 | ingress -> frontend | 44.0 | 306 |
| users-1000 | frontend -> ingress | 740.3 | 5153 |
| users-1000 | ingress -> backend | 46.5 | 324 |
| users-1000 | backend -> ingress | 27.1 | 189 |
| users-1000 | backend -> postgres | 7.0 | 48 |
| users-1000 | postgres -> backend | 15.7 | 109 |
| users-1000 | postgres <-> exporter (idle rate, in + out) | 4.1 | 28 |
| users-1000 | alloy -> loki (alloy out) | 12.6 | 88 |
| users-1000 | loki in (all) | 12.1 | 84 |
| users-1000 | prometheus in (scrapes) | 60.2 | 419 |
| users-1000 | coredns in / out | 1.4 | 10 |
| cooldown | ingress -> frontend | 4.6 | - |
| cooldown | frontend -> ingress | 56.5 | - |
| cooldown | ingress -> backend | 4.5 | - |
| cooldown | backend -> ingress | 2.7 | - |
| cooldown | backend -> postgres | 0.6 | - |
| cooldown | postgres -> backend | 1.4 | - |
| cooldown | postgres <-> exporter (idle rate, in + out) | 4.1 | - |
| cooldown | alloy -> loki (alloy out) | 2.2 | - |
| cooldown | loki in (all) | 2.1 | - |
| cooldown | prometheus in (scrapes) | 67.4 | - |
| cooldown | coredns in / out | 1.1 | - |

## Proof that the laptop and the network were not the limit

Laptop: CPU of all cores and of each Locust process (sampler every 5 s). Client time against server time: Locust p95 against the ingress $request_time p95 of the same path; the difference is network plus client time. Flag: the canary difference grows above 2 x its idle value + 50 ms.

- Locust CPU warning in locust-log.txt: none.
| phase | users | laptop CPU peak (all cores) | busiest core | busiest Locust process | RAM available min | p95 client (incl. Wi-Fi) / server request_time ms | flag |
|---|---|---|---|---|---|---|---|
| idle | 0 | 21 % | 47 % | 0 % | 3.93 GiB | api ping (canary): 110.0 / 2.0 ; api login: TODO: measure / TODO: measure ; page /: TODO: measure / TODO: measure ; config.js: TODO: measure / TODO: measure |  |
| users-100 | 100 | 1 % | 4 % | 1 % | 3.90 GiB | api ping (canary): 520.0 / 2.0 ; api login: 830.0 / 211.0 ; page /: 430.0 / 2.0 ; config.js: 86.0 / 1.0 | FLAG: client or network delay grows |
| users-500 | 500 | 2 % | 7 % | 3 % | 3.81 GiB | api ping (canary): 1300.0 / 3.0 ; api login: 1300.0 / 239.0 ; page /: 1400.0 / 2.0 ; config.js: 1200.0 / 2.0 | FLAG: client or network delay grows |
| users-1000 | 1000 | 4 % | 10 % | 4 % | 3.77 GiB | api ping (canary): TODO: measure / TODO: measure ; api login: 7200.0 / 216.2 ; page /: 6000.0 / 2.0 ; config.js: 4100.0 / 2.0 |  |
| cooldown | 0 | 6 % | 13 % | 1 % | 3.79 GiB | api ping (canary): 160.0 / 2.0 ; api login: TODO: measure / TODO: measure ; page /: TODO: measure / TODO: measure ; config.js: TODO: measure / TODO: measure |  |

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
| 100 | 27.796 | 146 | 337 | 4391 | 40.589 | 3046 | 0.000 |
| 500 | 121.712 | 144 | 324 | 4117 | 35.019 | 3044 | 0.000 |
| 1000 | 147.113 | 144 | 322 | 4572 | 21.126 | 3040 | TODO: measure |

**Daily profile** (8 h at 1000 users, 16 h at 100 users; 24 h per day)
| ESTIMATE per | per day: calculation | per day | per month (730 h) | kept (retention) |
|---|---|---|---|---|
| user requests | 8 h x 3600 x 147.113 + 16 h x 3600 x 27.796 = 5837904 | 5837904 | 5837904 x 30.4167 = 177569580 |  |
| logins | 8 h x 3600 x 9.918 + 16 h x 3600 x 1.648 = 380563 | 380563 | 380563 x 30.4167 = 11575464 |  |
| external out, response bodies (access log) | 8 h x 3600 x 672,657.280 + 16 h x 3600 x 122,044.813 = 24.59 GiB | 24.59 GiB | 24.59 GiB x 30.4167 = 747.92 GiB |  |
| external in, requests incl. headers (access log) | 8 h x 3600 x 54,892.360 + 16 h x 3600 x 10,477.723 = 2.03 GiB | 2.03 GiB | 2.03 GiB x 30.4167 = 61.88 GiB |  |
| logs sample-app (uncompressed) | 8 h x 3600 x 21,125.600 + 16 h x 3600 x 4,058.889 = 803.19 MiB | 803.19 MiB | 803.19 MiB x 30.4167 = 23.86 GiB | 286.29 GiB (365 days) |
| logs other namespaces (uncompressed) | 8 h x 3600 x 47,346.960 + 16 h x 3600 x 9,364.038 = 1.77 GiB | 1.77 GiB | 1.77 GiB x 30.4167 = 53.91 GiB | 53.17 GiB (30 days) |
| Loki received, all logs (uncompressed) | 8 h x 3600 x 57,626.678 + 16 h x 3600 x 13,408.514 = 2.26 GiB | 2.26 GiB | 2.26 GiB x 30.4167 = 68.89 GiB |  |
| Prometheus samples | 8 h x 3600 x 3,039.722 + 16 h x 3600 x 3,046.476 = 263020992 | 263020992 | 263020992 x 30.4167 = 8000221840 | 6.39 GiB (30 days x 0.87 B/sample) |
| PostgreSQL WAL | TODO: measure (wal at 1000 users: no measured phase users-1000) |  |  |  |

**Upper bound** (24 h at 1000 users; 24 h per day)
| ESTIMATE per | per day: calculation | per day | per month (730 h) | kept (retention) |
|---|---|---|---|---|
| user requests | 24 h x 3600 x 147.113 = 12710563 | 12710563 | 12710563 x 30.4167 = 386612964 |  |
| logins | 24 h x 3600 x 9.918 = 856915 | 856915 | 856915 x 30.4167 = 26064504 |  |
| external out, response bodies (access log) | 24 h x 3600 x 672,657.280 = 54.13 GiB | 54.13 GiB | 54.13 GiB x 30.4167 = 1646.34 GiB |  |
| external in, requests incl. headers (access log) | 24 h x 3600 x 54,892.360 = 4.42 GiB | 4.42 GiB | 4.42 GiB x 30.4167 = 134.35 GiB |  |
| logs sample-app (uncompressed) | 24 h x 3600 x 21,125.600 = 1.70 GiB | 1.70 GiB | 1.70 GiB x 30.4167 = 51.71 GiB | 620.46 GiB (365 days) |
| logs other namespaces (uncompressed) | 24 h x 3600 x 47,346.960 = 3.81 GiB | 3.81 GiB | 3.81 GiB x 30.4167 = 115.88 GiB | 114.29 GiB (30 days) |
| Loki received, all logs (uncompressed) | 24 h x 3600 x 57,626.678 = 4.64 GiB | 4.64 GiB | 4.64 GiB x 30.4167 = 141.04 GiB |  |
| Prometheus samples | 24 h x 3600 x 3,039.722 = 262632000 | 262632000 | 262632000 x 30.4167 = 7988390000 | 6.38 GiB (30 days x 0.87 B/sample) |
| PostgreSQL WAL | TODO: measure (wal at 1000 users: no measured phase users-1000) |  |  |  |

- Loki stored / received: TODO: measure - run `bash scripts/run-loadtest.sh --disk-later <run dir>` at least 2 h after the run, then collect again.
- Database growth per account (ESTIMATE, loadtest-accounts-20261227T092948Z.json): row 144.0 B + 4 B line pointer = 148.0 B; primary key entry 16 + 4 = 20 B; email index entry 8 + 24 + 4 = 36 B; total 204.0 B. Page and fill overhead are not included.
- Database growth per month (ESTIMATE): 5000 accounts x 204.0 B = 996.09 KiB; per year 11.67 MiB.

## TODO: missing values

- TODO: measure - database: new connections/s (pg_stat_database.sessions) in users-1000 (no SQL sample (no free connection, or sampler off); at 2026-12-27 18:16:24 UTC). Query: `db-sampler.csv (psql)`
- TODO: measure - database: WAL bytes/s (pg_stat_wal) in users-1000 (no SQL sample (no free connection, or sampler off); at 2026-12-27 18:16:24 UTC). Query: `db-sampler.csv (psql)`
- TODO: measure - database: commits/s (SQL sampler) in users-1000 (no SQL sample (no free connection, or sampler off); at 2026-12-27 18:16:24 UTC). Query: `db-sampler.csv (psql)`
- TODO: measure - Loki compression ratio (disk-later.txt missing; at after the run UTC). Query: `sum(increase(loki_distributor_bytes_received_total[1505s]))`
