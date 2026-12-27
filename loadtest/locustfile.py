"""locustfile.py - load test of the Sample application: browser-like users, load steps,
phase records, stop rules and a sampler of the load generator.

Runs on carto-vm, outside the Minikube container, in tmux (scripts/loadtest-vm.sh start).
Started by scripts/run-loadtest.sh, which sets the environment
variables below and the Locust options. Manually (same result):
  LOADTEST_RUN_DIR=docs/measurements/loadtest-<UTC>-<label> LOADTEST_PROFILE=short \\
  loadtest/.venv/bin/locust -f loadtest/locustfile.py --headless --processes 4 \\
      --host http://app.192.168.0.122.nip.io --only-summary --csv <run dir>/locust

What one simulated user does (assumptions, also in docs/build-log.md):
  A user is one browser. It repeats "visits". After every action it waits a think
  time of 5 to 15 s (uniform, average 10 s). One visit:
    A. arrival on "/": index.html and config.js. A new visitor (30 % of the visits)
       has an empty cache and also loads every /static/ file named in index.html,
       manifest.json and favicon.ico. Then GET /api/session without a token (the real
       page sends "Authorization: undefined", the 401 answer is EXPECTED) and
       GET /api/logout, as the page does after that 401.
    B. login: POST /api/login, then GET /api/session with the token.
    C. 3 reloads of /session: index.html and config.js as conditional requests
       (If-None-Match, answer 304 when unchanged), then GET /api/session.
    D. logout: GET /api/logout.
  /static/ files are cached by the browser for 1 year (nginx "expires 1y"), so a
  returning visitor does not request them again.
  One extra "canary" user calls /api/ping once per second in every phase (also idle),
  to show the network delay without database work.

Checks (a wrong answer counts as a FAILURE, even with HTTP 200):
  - No complete HTTP answer (connection refused or reset, timeout, broken answer) is
    reported as "connection error: <type>: <text>". Every other failure is an answer of
    the server: an HTTP error code or a wrong content. The collection script counts the
    two groups apart.
  - /api/session with a token passes only if user.email is the account's email.
    The backend returns 200 with an empty user when the database fails.
  - /api/login of a known account must return success and a token. The backend
    returns 401 also when the database fails.

Environment variables:
  LOADTEST_RUN_DIR     result directory (required): phases.csv, phase-stats.csv,
                       phase-failures.csv, loadgen-sampler.csv, status.txt
  LOADTEST_PROFILE     "short" (default, about 39 min), "full" (about 1 h 45 min) or
                       "trial" (about 6 min, never for the report)
  LOADTEST_ACCOUNTS    accounts file (default loadtest/test-accounts.secret)
  LOADTEST_DB_SAMPLER  db-sampler.csv of run-loadtest.sh (for the status line)
  LOADTEST_TIME_SCALE  OFFLINE TESTS ONLY: divides all durations. Real runs use 1;
                       run-loadtest.sh refuses any other value.
Passwords are read from the accounts file and never printed or logged.
"""

import csv
import datetime as dt
import json
import os
import random
import re
import time
from collections import deque

import gevent
import psutil
from locust import FastHttpUser, LoadTestShape, constant, constant_pacing, events, task
from locust.contrib.fasthttp import LocustBadStatusCode
from locust.runners import WorkerRunner
from locust.stats import calculate_response_time_percentile, diff_response_time_dicts

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))

# --- user model (the assumptions above; change them here only) ----------------------------
THINK_MIN_S = 5.0
THINK_MAX_S = 15.0
RELOADS_PER_VISIT = 3
NEW_VISITOR_SHARE = 0.30
# Browser-like headers. geventhttpclient (FastHttpUser) can decode gzip, deflate and br
# (brotli is installed with it), so the same encodings as a browser are offered.
BROWSER_HEADERS = {
    "User-Agent": "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 (KHTML, like Gecko) "
                  "Chrome/131.0 Safari/537.36 cloud-cartographer-loadtest",
    "Accept-Encoding": "gzip, deflate, br",
    "Accept-Language": "en-US,en;q=0.9",
}

# --- load profiles ----------------------------------------------------------------------------
# (phase name, kind, browser users, hold seconds). kind: idle | load | cooldown.
# The measured window of a phase starts WARMUP seconds after the target user count is
# reached (ramp and warm-up are left out). The cooldown is measured from COOLDOWN_SETTLE_S
# after its start (see there).
PROFILES = {
    # One short run, the load generator on carto-vm.
    "short": {"warmup_s": 60, "phases": [
        ("idle", "idle", 0, 300),
        ("users-100", "load", 100, 300),
        ("users-500", "load", 500, 300),
        ("users-1000", "load", 1000, 900),
        ("cooldown", "cooldown", 0, 300),
    ]},
    "full": {"warmup_s": 60, "phases": [
        ("idle", "idle", 0, 900),
        ("users-100", "load", 100, 900),
        ("users-250", "load", 250, 600),
        ("users-500", "load", 500, 600),
        ("users-750", "load", 750, 600),
        ("users-1000", "load", 1000, 1800),
        ("cooldown", "cooldown", 0, 600),
    ]},
    # Tests the whole chain in about 6 minutes. Its results are never used in the report.
    "trial": {"warmup_s": 30, "phases": [
        ("idle", "idle", 0, 60),
        ("users-10", "load", 10, 120),
        ("users-100", "load", 100, 120),
        ("cooldown", "cooldown", 0, 60),
    ]},
}
SPAWN_RATE_UP = 5.0          # new users per second
SPAWN_RATE_DOWN = 50.0       # stopping users is cheap, so the way down is faster
RAMP_GRACE_S = 60            # the hold starts at the latest this long after the planned ramp
# Locust workers send their statistics to the master every 3 s. Requests that ended in
# the last seconds of the last load step arrive after the cooldown has started, so the
# cooldown window starts 10 s (more than 3 reports) after its hold.
COOLDOWN_SETTLE_S = 10

# --- stop rules (checked every 10 s during load phases) --------------------------------------
STOP_FAIL_RATIO = 0.10       # more than 10 % failures ...
STOP_P95_MS = 10_000         # ... or p95 above 10 s ...
STOP_LOCUST_CPU_PCT = 90.0   # ... or the busiest Locust process above 90 % of one core ...
STOP_SUSTAIN_S = 120         # ... for 2 minutes without a break
CHECK_INTERVAL_S = 10
STATUS_INTERVAL_S = 60
SAMPLER_INTERVAL_S = 5

# Client timeouts: a request that takes longer is a failure. Both are far above the
# stop limit for p95, so they do not change the result.
NETWORK_TIMEOUT_S = 30.0
CONNECT_TIMEOUT_S = 10.0

TIME_SCALE = float(os.environ.get("LOADTEST_TIME_SCALE", "1"))
PROFILE_NAME = os.environ.get("LOADTEST_PROFILE", "short")
RUN_DIR = os.environ.get("LOADTEST_RUN_DIR", "")
ACCOUNTS_FILE = os.environ.get("LOADTEST_ACCOUNTS", os.path.join(ROOT, "loadtest", "test-accounts.secret"))
DB_SAMPLER_FILE = os.environ.get("LOADTEST_DB_SAMPLER", "")

STATIC_RE = re.compile(r'(?:src|href)="(/static/[^"?#]+)"')


def utc(ts):
    return dt.datetime.fromtimestamp(ts, dt.timezone.utc).strftime("%Y-%m-%d %H:%M:%S")


def scaled(seconds):
    return seconds / TIME_SCALE


def connection_failed(r):
    """True (and the failure is reported) when there was no complete HTTP answer.
    FastHttpUser sets r.error also for an HTTP error code (LocustBadStatusCode, with the
    real status code): that is an answer of the server, handled by the caller."""
    err = getattr(r, "error", None)
    if r.status_code != 0 and (err is None or isinstance(err, LocustBadStatusCode)):
        return False
    r.failure(f"connection error: {type(err).__name__ if err else 'no answer'}: {err}")
    return True


def load_accounts(path):
    """email,password rows. The file is written by scripts/loadtest-create-accounts.py."""
    with open(path, newline="") as f:
        rows = [r for r in csv.DictReader(f) if r.get("email") and r.get("password")]
    if not rows:
        raise SystemExit(f"no accounts in {path}")
    return [(r["email"], r["password"]) for r in rows]


# --- users ------------------------------------------------------------------------------------
class BrowserUser(FastHttpUser):
    """One browser that repeats visits (see the header)."""
    wait_time = constant(0)          # think times are inside the visit
    network_timeout = NETWORK_TIMEOUT_S
    connection_timeout = CONNECT_TIMEOUT_S
    default_headers = BROWSER_HEADERS
    accounts = None

    def on_start(self):
        if BrowserUser.accounts is None:
            BrowserUser.accounts = load_accounts(ACCOUNTS_FILE)
        self.validators = {}         # path -> ETag of the cached copy (browser cache)
        self.static_paths = []       # /static/ files named in the last index.html
        self.static_cached = False

    def think(self):
        gevent.sleep(random.uniform(scaled(THINK_MIN_S), scaled(THINK_MAX_S)))

    # A conditional GET, as a browser does for a cached page without max-age.
    def get_cached(self, path, name, parse_static=False):
        headers = {}
        if path in self.validators:
            headers["If-None-Match"] = self.validators[path]
        with self.client.get(path, name=name, headers=headers, catch_response=True) as r:
            if connection_failed(r):
                return
            if r.status_code == 304 and headers:
                r.success()
            elif r.status_code == 200:
                etag = r.headers.get("ETag") or r.headers.get("etag")
                if etag:
                    self.validators[path] = etag
                if parse_static:
                    found = sorted(set(STATIC_RE.findall(r.text or "")))
                    if not found:
                        r.failure("index.html without /static/ files")
                        return
                    if found != self.static_paths:
                        self.static_paths, self.static_cached = found, False
                r.success()
            else:
                r.failure(f"HTTP {r.status_code}")

    def page_load(self, path, new_visitor):
        if new_visitor:
            self.validators.clear()
            self.static_cached = False
        self.get_cached(path, f"page {path}", parse_static=True)
        self.get_cached("/config.js", "config.js")
        if not self.static_cached and self.static_paths:
            for p in self.static_paths:
                kind = "static js" if p.endswith(".js") else "static css" if p.endswith(".css") else "static other"
                with self.client.get(p, name=kind, catch_response=True) as r:
                    if connection_failed(r):
                        continue
                    if r.status_code == 200:
                        r.success()
                    else:
                        r.failure(f"HTTP {r.status_code}")
            for p in ("/manifest.json", "/favicon.ico"):
                with self.client.get(p, name=p.lstrip("/"), catch_response=True) as r:
                    if connection_failed(r):
                        continue
                    if r.status_code == 200:
                        r.success()
                    else:
                        r.failure(f"HTTP {r.status_code}")
            self.static_cached = True

    def session_without_token(self):
        # The page sends the header value "undefined" when there is no token cookie.
        with self.client.get("/api/session", name="api session (no token, 401 expected)",
                             headers={"Authorization": "undefined", "Accept": "application/json"},
                             catch_response=True) as r:
            if connection_failed(r):
                return
            if r.status_code == 401:
                r.success()
            else:
                r.failure(f"expected 401, got HTTP {r.status_code}")

    def logout(self, name):
        with self.client.get("/api/logout", name=name, catch_response=True) as r:
            if connection_failed(r):
                return
            if r.status_code == 200:
                r.success()
            else:
                r.failure(f"HTTP {r.status_code}")

    def login(self, email, password):
        with self.client.post("/api/login", name="api login", json={"email": email, "password": password},
                              headers={"Content-Type": "application/json"}, catch_response=True) as r:
            if connection_failed(r):
                return None
            if r.status_code == 401:
                r.failure("login 401 for a known account (wrong account file, or database failure)")
                return None
            if r.status_code != 200:
                r.failure(f"HTTP {r.status_code}")
                return None
            try:
                body = r.json()
            except ValueError:
                r.failure("login answer is not JSON")
                return None
            token = body.get("token") if isinstance(body, dict) else None
            if not (body.get("success") and isinstance(token, str) and token):
                r.failure("login 200 without success and token")
                return None
            r.success()
            return token

    def session(self, token, email):
        with self.client.get("/api/session", name="api session",
                             headers={"Authorization": token, "Accept": "application/json"},
                             catch_response=True) as r:
            if connection_failed(r):
                return
            if r.status_code != 200:
                r.failure(f"HTTP {r.status_code}")
                return
            try:
                user = (r.json() or {}).get("user") or {}
            except (ValueError, AttributeError):
                r.failure("session answer is not JSON")
                return
            if not user.get("email"):
                r.failure("session 200 with empty user (database failure)")
            elif user.get("email") != email:
                r.failure("session 200 with another user's email")
            else:
                r.success()

    @task
    def visit(self):
        new_visitor = random.random() < NEW_VISITOR_SHARE
        email, password = random.choice(BrowserUser.accounts)
        # A. arrival
        self.page_load("/", new_visitor)
        self.session_without_token()
        self.logout("api logout (after arrival)")
        self.think()
        # B. login
        token = self.login(email, password)
        if token:
            self.session(token, email)
        self.think()
        # C. reloads of the session page
        for _ in range(RELOADS_PER_VISIT):
            self.page_load("/session", False)
            if token:
                self.session(token, email)
            self.think()
        # D. logout
        self.logout("api logout")
        self.think()


class CanaryUser(FastHttpUser):
    """One request per second to /api/ping: no database, so it shows the plain network delay."""
    fixed_count = 1
    wait_time = constant_pacing(1)
    network_timeout = NETWORK_TIMEOUT_S
    connection_timeout = CONNECT_TIMEOUT_S

    @task
    def ping(self):
        with self.client.get("/api/ping", name="api ping (canary)", catch_response=True) as r:
            if connection_failed(r):
                return
            if r.status_code == 200 and (r.text or "").strip() == "pong":
                r.success()
            else:
                r.failure(f"HTTP {r.status_code}")


# --- run control (master process only) -------------------------------------------------------
def snapshot(stats):
    """Copy of the cumulative counters, so a time window can be computed as a difference."""
    entries = {}
    for (name, method), e in list(stats.entries.items()):
        entries[(method, name)] = (e.num_requests, e.num_failures, e.total_response_time,
                                   e.total_content_length, dict(e.response_times))
    t = stats.total
    entries[("", "Aggregated")] = (t.num_requests, t.num_failures, t.total_response_time,
                                   t.total_content_length, dict(t.response_times))
    errors = {(e.method, e.name, str(e.error)): e.occurrences for e in list(stats.errors.values())}
    return {"time": time.time(), "entries": entries, "errors": errors}


def window(old, new, key):
    """Requests, failures, avg ms, p50, p95, p99, bytes of one entry between two snapshots."""
    a = old["entries"].get(key, (0, 0, 0, 0, {}))
    b = new["entries"].get(key, (0, 0, 0, 0, {}))
    req, fail = b[0] - a[0], b[1] - a[1]
    times = diff_response_time_dicts(b[4], a[4])
    n = sum(times.values())
    pct = {p: (calculate_response_time_percentile(times, n, p) if n else None) for p in (0.5, 0.95, 0.99)}
    avg = (b[2] - a[2]) / req if req else None
    return {"requests": req, "failures": fail, "avg_ms": avg, "p50_ms": pct[0.5], "p95_ms": pct[0.95],
            "p99_ms": pct[0.99], "bytes": b[3] - a[3]}


class Controller:
    """Phases, phase records, stop rules, status lines. Lives only in the master process."""

    def __init__(self, environment):
        self.env = environment
        prof = PROFILES[PROFILE_NAME]
        self.warmup = scaled(prof["warmup_s"])
        self.phases = [dict(name=n, kind=k, users=u, hold=scaled(h)) for n, k, u, h in prof["phases"]]
        self.i = -1
        self.state = None
        self.stop_reason = None
        self.bad_since = None
        self.snaps = deque(maxlen=int(STATUS_INTERVAL_S / CHECK_INTERVAL_S) + 2)
        self.locust_cpu_max = None
        self.done = False
        os.makedirs(RUN_DIR, exist_ok=True)
        self.write_phases()
        for name, header in (("phase-stats.csv", ["phase", "method", "name", "window_start_utc", "window_end_utc",
                                                    "seconds", "requests", "failures", "failure_pct", "rps",
                                                    "avg_ms", "p50_ms", "p95_ms", "p99_ms", "avg_bytes",
                                                    "total_bytes"]),
                             ("phase-failures.csv", ["phase", "method", "name", "error", "count"])):
            with open(os.path.join(RUN_DIR, name), "w", newline="") as f:
                csv.writer(f).writerow(header)

    # phases.csv is rewritten after every change, so it is complete at any moment:
    # finished phases with their status, the running one, skipped ones ("not run")
    # and the ones still to come ("planned").
    def write_phases(self, final=False):
        rows = []
        for j, p in enumerate(self.phases):
            if "row" in p:
                rows.append(p["row"])
            elif j == self.i and not self.done:
                rows.append([p["name"], p["kind"], p["users"], utc(p["ramp_start"]),
                             utc(p["hold_start"]) if p.get("hold_start") else "",
                             utc(p["window_start"]) if p.get("window_start") else "", "", "running", ""])
            elif p.get("skipped"):
                rows.append([p["name"], p["kind"], p["users"], "", "", "", "", "not run", p["skipped"]])
            else:
                rows.append([p["name"], p["kind"], p["users"], "", "", "", "",
                             "not run" if final else "planned", ""])
        with open(os.path.join(RUN_DIR, "phases.csv"), "w", newline="") as f:
            w = csv.writer(f)
            w.writerow(["phase", "kind", "users", "ramp_start_utc", "hold_start_utc", "window_start_utc",
                        "end_utc", "status", "note"])
            w.writerows(rows)

    def start_phase(self, i, now):
        self.i = i
        p = self.phases[i]
        p["ramp_start"] = now
        p["ramp_snap"] = snapshot(self.env.runner.stats)
        prev = max(self.env.runner.user_count - 1, 0)      # browser users now (without the canary)
        rate = SPAWN_RATE_UP if p["users"] >= prev else SPAWN_RATE_DOWN
        p["rate"] = rate
        p["ramp_planned"] = abs(p["users"] - prev) / rate
        self.state = "ramp"
        self.write_phases()

    def finish_phase(self, now, status, note=""):
        p = self.phases[self.i]
        start_snap = p.get("snap") or p.get("hold_snap") or p.get("ramp_snap")
        end_snap = snapshot(self.env.runner.stats)
        if start_snap:
            self.write_stats(p, start_snap, end_snap)
        p["row"] = [p["name"], p["kind"], p["users"], utc(p["ramp_start"]),
                    utc(p["hold_start"]) if p.get("hold_start") else "",
                    utc(p["window_start"]) if p.get("window_start") and p.get("snap") else "",
                    utc(now), status, note]

    def write_stats(self, p, a, b):
        secs = b["time"] - a["time"]
        with open(os.path.join(RUN_DIR, "phase-stats.csv"), "a", newline="") as f:
            w = csv.writer(f)
            for key in sorted(set(a["entries"]) | set(b["entries"])):
                s = window(a, b, key)
                if not s["requests"]:
                    continue
                w.writerow([p["name"], key[0], key[1], utc(a["time"]), utc(b["time"]), round(secs, 1),
                            s["requests"], s["failures"], round(100 * s["failures"] / s["requests"], 3),
                            round(s["requests"] / secs, 3) if secs > 0 else "",
                            "" if s["avg_ms"] is None else round(s["avg_ms"], 1),
                            s["p50_ms"], s["p95_ms"], s["p99_ms"],
                            round(s["bytes"] / s["requests"], 1), s["bytes"]])
        with open(os.path.join(RUN_DIR, "phase-failures.csv"), "a", newline="") as f:
            w = csv.writer(f)
            for k in sorted(b["errors"]):
                n = b["errors"][k] - a["errors"].get(k, 0)
                if n > 0:
                    w.writerow([p["name"], k[0], k[1], k[2], n])

    def jump_to_cooldown(self, now, reason):
        """Automatic stop: close the load phase, skip the rest, run the cooldown anyway."""
        self.finish_phase(now, "stopped", reason)
        cool = len(self.phases) - 1
        for p in self.phases[self.i + 1:cool]:
            p["skipped"] = "skipped after the automatic stop"
        self.start_phase(cool, now)

    def tick(self):
        now = time.time()
        if self.done:
            return None
        if self.i < 0:
            self.start_phase(0, now)
        p = self.phases[self.i]
        if self.stop_reason and p["kind"] == "load":
            self.jump_to_cooldown(now, self.stop_reason)
            p = self.phases[self.i]
        runner = self.env.runner
        target = p["users"] + 1                      # + the canary user
        if self.state == "ramp":
            reached = runner.user_count == target
            if reached or now - p["ramp_start"] > p["ramp_planned"] + RAMP_GRACE_S:
                p["hold_start"] = now
                p["hold_snap"] = snapshot(runner.stats)
                p["window_start"] = now + (scaled(COOLDOWN_SETTLE_S) if p["kind"] == "cooldown" else self.warmup)
                self.state = "hold"
                self.write_phases()
        if self.state == "hold":
            if "snap" not in p and now >= p["window_start"]:
                p["snap"] = snapshot(runner.stats)
            if now >= p["hold_start"] + p["hold"]:
                self.finish_phase(now, "done")
                if self.i + 1 >= len(self.phases):
                    self.done = True
                    self.write_phases()
                    self.status_line(force_text="END all phases done")
                    return None
                self.start_phase(self.i + 1, now)
                p = self.phases[self.i]
                target = p["users"] + 1
        return target, p["rate"]

    # Stop rules and the status line use the same 10 s snapshots of the totals.
    def watch(self):
        last_status = time.time()
        while not self.done:
            gevent.sleep(CHECK_INTERVAL_S)
            stats = self.env.runner.stats
            self.snaps.append(snapshot(stats))
            if len(self.snaps) < 2 or self.i < 0:
                continue
            p = self.phases[self.i]
            s = window(self.snaps[-2], self.snaps[-1], ("", "Aggregated"))
            if p["kind"] == "load" and not self.stop_reason:
                reasons = []
                if s["requests"] == 0 and self.env.runner.user_count > 1:
                    reasons.append("no completed request in 10 s")
                elif s["requests"] and s["failures"] / s["requests"] > STOP_FAIL_RATIO:
                    reasons.append(f"failures {100 * s['failures'] / s['requests']:.1f} % > {100 * STOP_FAIL_RATIO:.0f} %")
                if s["p95_ms"] is not None and s["p95_ms"] > STOP_P95_MS:
                    reasons.append(f"p95 {s['p95_ms']} ms > {STOP_P95_MS} ms")
                if self.locust_cpu_max is not None and self.locust_cpu_max > STOP_LOCUST_CPU_PCT:
                    reasons.append(f"busiest Locust process CPU {self.locust_cpu_max:.0f} % > {STOP_LOCUST_CPU_PCT:.0f} %")
                now = time.time()
                if reasons:
                    self.bad_since = self.bad_since or now
                    if now - self.bad_since >= scaled(STOP_SUSTAIN_S):
                        self.stop_reason = (f"automatic stop at {utc(now)} UTC: " + "; ".join(reasons)
                                            + f" for {scaled(STOP_SUSTAIN_S):.0f} s")
                        self.status_line(force_text="STOP " + self.stop_reason)
                else:
                    self.bad_since = None
            if time.time() - last_status >= scaled(STATUS_INTERVAL_S) - 1:
                last_status = time.time()
                self.status_line()

    def db_connections(self):
        """Last client connection count from run-loadtest.sh's database sampler."""
        try:
            with open(DB_SAMPLER_FILE) as f:
                last = deque(csv.DictReader(f), maxlen=1)
            return last[0]["clients_total"] if last and last[0]["clients_total"] != "" else "n/a"
        except (OSError, KeyError, IndexError):
            return "n/a"

    def status_line(self, force_text=None):
        if force_text:
            text = f"{utc(time.time())} UTC {force_text}"
        else:
            p = self.phases[self.i]
            n = min(len(self.snaps) - 1, int(STATUS_INTERVAL_S / CHECK_INTERVAL_S))
            s = window(self.snaps[-1 - n], self.snaps[-1], ("", "Aggregated"))
            secs = self.snaps[-1]["time"] - self.snaps[-1 - n]["time"]
            fail = f"{100 * s['failures'] / s['requests']:.2f} %" if s["requests"] else "n/a"
            browsers = max(self.env.runner.user_count - 1, 0)    # without the canary
            cpu = "n/a" if self.locust_cpu_max is None else f"{self.locust_cpu_max:.0f} %"
            text = (f"{utc(time.time())} UTC STATUS phase {p['name']} ({self.state}) | users {browsers}"
                    f" | {s['requests'] / secs if secs else 0:.1f} req/s | failures {fail}"
                    f" | client p95 {s['p95_ms'] if s['p95_ms'] is not None else 'n/a'} ms"
                    f" | db connections {self.db_connections()} | busiest Locust process CPU {cpu}")
        print(text, flush=True)
        with open(os.path.join(RUN_DIR, "status.txt"), "a") as f:
            f.write(text + "\n")

    def sample_loadgen(self):
        """Every 5 s: CPU and RAM of the host (carto-vm) and of every Locust process (master and
        workers). The host values include the application, so the stop rule uses the busiest
        Locust process: Locust runs on one core per process (gevent)."""
        me = psutil.Process(os.getpid())
        procs = {}
        path = os.path.join(RUN_DIR, "loadgen-sampler.csv")
        with open(path, "w", newline="") as f:
            csv.writer(f).writerow(["utc", "host_cpu_total_pct", "host_cpu_max_core_pct", "host_mem_used_bytes",
                                    "host_mem_available_bytes", "locust_procs", "locust_cpu_sum_pct",
                                    "locust_cpu_max_pct", "locust_rss_sum_bytes", "locust_rss_max_bytes"])
        psutil.cpu_percent(percpu=True)
        while not self.done:
            gevent.sleep(SAMPLER_INTERVAL_S)
            cores = psutil.cpu_percent(percpu=True)
            total = sum(cores) / len(cores) if cores else 0.0
            for c in [me] + me.children(recursive=True):
                if c.pid not in procs:
                    procs[c.pid] = c
                    c.cpu_percent()
            cpu, rss = [], []
            for pid, c in list(procs.items()):
                try:
                    cpu.append(c.cpu_percent())        # % of one core since the last sample
                    rss.append(c.memory_info().rss)
                except psutil.Error:
                    procs.pop(pid)
            self.locust_cpu_max = max(cpu) if cpu else None
            vm = psutil.virtual_memory()
            with open(path, "a", newline="") as f:
                csv.writer(f).writerow([utc(time.time()), round(total, 1), round(max(cores), 1) if cores else "",
                                        vm.used, vm.available, len(cpu), round(sum(cpu), 1) if cpu else "",
                                        round(max(cpu), 1) if cpu else "", sum(rss) if rss else "",
                                        max(rss) if rss else ""])

    def quitting(self):
        """Ctrl+C or an error: close the running phase, mark the rest as not run."""
        if not self.done:
            if 0 <= self.i < len(self.phases):
                self.finish_phase(time.time(), "interrupted", "Locust stopped before the phase ended")
                for q in self.phases[self.i + 1:]:
                    q.setdefault("skipped", "Locust stopped before this phase")
            self.done = True
            self.write_phases(final=True)


CONTROLLER = None


@events.init.add_listener
def on_init(environment, **_):
    global CONTROLLER
    if isinstance(environment.runner, WorkerRunner):
        return
    if PROFILE_NAME not in PROFILES:
        raise SystemExit(f"LOADTEST_PROFILE must be one of {sorted(PROFILES)}")
    if not RUN_DIR:
        raise SystemExit("LOADTEST_RUN_DIR is not set (run scripts/run-loadtest.sh)")
    load_accounts(ACCOUNTS_FILE)    # fail early, before any phase starts
    CONTROLLER = Controller(environment)
    with open(os.path.join(RUN_DIR, "locust-settings.json"), "w") as f:
        json.dump({"profile": PROFILE_NAME, "time_scale": TIME_SCALE, "phases": PROFILES[PROFILE_NAME],
                   "think_s": [THINK_MIN_S, THINK_MAX_S], "reloads_per_visit": RELOADS_PER_VISIT,
                   "new_visitor_share": NEW_VISITOR_SHARE, "spawn_rate_up": SPAWN_RATE_UP,
                   "spawn_rate_down": SPAWN_RATE_DOWN, "cooldown_settle_s": COOLDOWN_SETTLE_S,
                   "stop": {"fail_ratio": STOP_FAIL_RATIO, "p95_ms": STOP_P95_MS,
                            "locust_proc_cpu_pct": STOP_LOCUST_CPU_PCT, "sustain_s": STOP_SUSTAIN_S},
                   "runner": type(environment.runner).__name__,
                   "accounts": len(load_accounts(ACCOUNTS_FILE))}, f, indent=2)


@events.test_start.add_listener
def on_test_start(environment, **_):
    if CONTROLLER and not isinstance(environment.runner, WorkerRunner):
        gevent.spawn(CONTROLLER.watch)
        gevent.spawn(CONTROLLER.sample_loadgen)


@events.quitting.add_listener
def on_quitting(environment, **_):
    if CONTROLLER and not isinstance(environment.runner, WorkerRunner):
        CONTROLLER.quitting()


class Steps(LoadTestShape):
    """The load profile. All logic is in Controller (master only)."""

    def tick(self):
        if CONTROLLER is None:
            return None
        return CONTROLLER.tick()

