#!/usr/bin/env python3
"""collect-loadtest-results.py - read Prometheus, Loki and the files of one load test run
and write its summary: average and peak per component and phase, node, database,
external and internal traffic, the load generator, bottlenecks and the growth ESTIMATE.

Runs on the WSL laptop, AFTER the run, so its own queries are not in the measurement:
  python3 scripts/collect-loadtest-results.py run docs/measurements/loadtest-<UTC>-<label>
  python3 scripts/collect-loadtest-results.py ci-jobs [--cold-durations L,B,F,U]
      CPU and RAM of the CI job pods of the two measured pipeline runs (2026-12-26),
      from the data Prometheus still keeps (30 days). L,B,F,U = durations in seconds of
      lint-chart, build-backend, build-frontend, update-image-tags of the cold run.
Loki has no Ingress, so a temporary "kubectl port-forward" is started and stopped.
Other addresses: PROM_URL=http://... LOKI_URL=http://... (LOKI_URL set = no port-forward).

Where the load came from (run-info.json "load_generator"; old runs have no such key):
  - carto-vm (new runs): Locust on the VM itself, outside the Minikube container
  - the WSL laptop over Wi-Fi (old runs): the texts of the summary say so
PASS/FAIL of a load step, on the server times (the client times never decide):
  - p95 of upstream_response_time per path in the ingress access log: /api/login at most
    2 s, every other path at most 1 s (p95 request_time is shown next to it)
  - failures below 1 %: on carto-vm HTTP errors and connection errors together (there is
    no Wi-Fi in between); on the laptop only HTTP errors (connection errors can be the
    Wi-Fi there). Both kinds are always shown apart and compared with the server logs.
Runs in NOT_FOR_REPORT get their banner on every collection.

Definitions (written into the summary as well):
  window   one phase, from window_start (target users reached + 60 s warm-up) to its end
  average  avg_over_time((Q)[W:15s]) with Q = rate(...[1m]): the mean of the 1-minute
           rates, sampled every 15 s (the scrape interval) in the window
  peak     max_over_time((Q)[W:15s]): the highest 1-minute average in the window
  RAM      working set: average and highest of the values sampled every 15 s
Missing values are written as "TODO: measure" with the query, never as 0.
Growth values use loadtest/growth-inputs.toml and are marked ESTIMATE.
Safe to run again: the summary is rewritten from the same inputs.
"""

import argparse
import bisect
import csv
import datetime as dt
import glob
import importlib.util
import json
import math
import os
import re
import subprocess
import sys
import time
import tomllib
import urllib.parse
import urllib.request

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
MEAS = os.path.join(ROOT, "docs", "measurements")
PROM_URL = os.environ.get("PROM_URL", "http://prometheus.192.168.0.122.nip.io").rstrip("/")
LOKI_URL = os.environ.get("LOKI_URL", "").rstrip("/")
LOKI_PORT = 13101
GROWTH_FILE = os.path.join(ROOT, "loadtest", "growth-inputs.toml")
STEP = 15                    # scrape interval and subquery step (s)
# CPU basis: the node container has no CPU quota (Docker NanoCpus 0, cpu.max "max",
# nr_periods 0), so it can use all 16 vCPUs of the VM. Used when run-info.json has no value.
DEFAULT_NODE_CPUS = 16.0
# Phase borders. The times in phases.csv are whole seconds, the VM clock differs from the
# laptop by a fraction of a second, and Locust starts the first users of a ramp in one
# batch. So the server-side window of every phase ends BORDER_END_S before the next phase
# starts. Locust workers report every 3 s, so requests of the last load step are counted
# after the cooldown has started: the cooldown window starts COOLDOWN_SETTLE_S after its
# hold (the same value as in loadtest/locustfile.py).
BORDER_END_S = 5
COOLDOWN_SETTLE_S = 10
MIN_WINDOW_S = 20            # shorter windows are skipped (only possible in the trial profile)
TODO_QUERY_CHARS = 150       # the TODO list shows queries up to this length; collected-queries.json has all
NO_JOB = "CI job pods"       # a component that exists only while a CI job runs

# Success rules (decided before the test)
SUCCESS_FAIL_PCT = 1.0
P95_LOGIN_MS = 2000
P95_OTHER_MS = 1000
ONSET_SUSTAIN_S = 30         # a limit must be crossed for 30 s in a row to count as the onset
ONSET_STEP_S = 10            # server p95 onset: one value every 10 s, each over the last 30 s
LOGIN_PATH = "/api/login"
# Locust failure texts without a complete HTTP answer. loadtest/locustfile.py writes
# "connection error: ..."; the exception names cover requests without that prefix.
CONN_RE = re.compile(r"connection error:|ConnectionRefused|ConnectionReset|ConnectionAborted|BrokenPipe|"
                     r"RemoteDisconnected|HTTPConnectionClosed|HTTPParseError|timed out|Timeout|SSLError|"
                     r"gaierror|socket\.|\bHTTP 0\b", re.I)
CANARY = "api ping (canary)"
MIB = 1048576.0


def die(msg):
    print(f"ERROR: {msg}", file=sys.stderr)
    sys.exit(1)


def utc(ts):
    return dt.datetime.fromtimestamp(ts, dt.timezone.utc).strftime("%Y-%m-%d %H:%M:%S")


def parse_utc(text):
    return dt.datetime.strptime(text, "%Y-%m-%d %H:%M:%S").replace(tzinfo=dt.timezone.utc).timestamp()


def finite(v):
    return v is not None and isinstance(v, (int, float)) and math.isfinite(v)


def load_dashboards():
    """The dashboard generator holds the component list and the queries: one source."""
    spec = importlib.util.spec_from_file_location("build_dashboards", os.path.join(ROOT, "scripts", "build-dashboards.py"))
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


BD = load_dashboards()
EXTRA_COMPONENTS = [
    ("coredns", "kube-system", "coredns-.*"),             # DNS: the backend resolves "postgres" per new connection
    ("kube-apiserver", "kube-system", "kube-apiserver-.*"),
    ("etcd", "kube-system", "etcd-.*"),
]
COMPONENTS = list(BD.COMPONENTS) + EXTRA_COMPONENTS
NO_NET = {"kube-apiserver", "etcd"}  # host network: their counters are the node's, not their own


# --- query clients ---------------------------------------------------------------------
class Sources:
    """Prometheus and Loki instant queries. Every query and its result is kept for the raw file."""

    def __init__(self, loki_url):
        self.loki_url = loki_url
        self.log = []

    def _get(self, url):
        try:
            with urllib.request.urlopen(url, timeout=120) as r:
                body = json.load(r)
        except (OSError, ValueError) as e:
            return None, str(e)[:200]
        if body.get("status") != "success":
            return None, str(body.get("error", "status not success"))[:200]
        return body["data"], None

    def prom(self, expr, at):
        """Instant query -> list of (labels, value or matrix), or None when the query failed."""
        url = PROM_URL + "/api/v1/query?" + urllib.parse.urlencode({"query": expr, "time": f"{at:.3f}"})
        data, err = self._get(url)
        out = None
        if data is not None:
            out = []
            for s in data.get("result", []):
                if "value" in s:
                    out.append((s.get("metric", {}), float(s["value"][1])))
                else:
                    out.append((s.get("metric", {}), [(float(t), float(v)) for t, v in s.get("values", [])]))
        self.log.append({"source": "prometheus", "time": utc(at), "query": expr, "error": err,
                         "result": None if out is None else [[lab, val] for lab, val in out]})
        return out

    def loki_range(self, expr, start, end, step):
        """Range query -> list of (labels, [(t, value)]), or None when the query failed."""
        if not self.loki_url:
            return None
        url = self.loki_url + "/loki/api/v1/query_range?" + urllib.parse.urlencode(
            {"query": expr, "start": str(int(start * 1e9)), "end": str(int(end * 1e9)), "step": f"{step}s"})
        data, err = self._get(url)
        out = None
        if data is not None:
            out = [(s.get("metric", {}), [(float(t), float(v)) for t, v in s.get("values", [])])
                   for s in data.get("result", [])]
        self.log.append({"source": "loki", "time": f"{utc(start)} to {utc(end)} step {step}s", "query": expr,
                         "error": err, "result": None if out is None else [[lab, val] for lab, val in out]})
        return out

    def loki(self, expr, at):
        if not self.loki_url:
            return None
        url = self.loki_url + "/loki/api/v1/query?" + urllib.parse.urlencode({"query": expr, "time": str(int(at * 1e9))})
        data, err = self._get(url)
        out = None
        if data is not None:
            out = [(s.get("metric", {}), float(s["value"][1])) for s in data.get("result", []) if "value" in s]
        self.log.append({"source": "loki", "time": utc(at), "query": expr, "error": err,
                         "result": None if out is None else [[lab, val] for lab, val in out]})
        return out


class Missing:
    """Collects every missing value with its query, for the TODO list of the summary."""

    def __init__(self):
        self.items = []

    def add(self, what, query, when, why):
        self.items.append((what, query, when, why))
        return None


def scalar(res):
    """Sum of an instant vector, None when empty, failed or not finite."""
    if not res:
        return None
    vals = [v for _, v in res if isinstance(v, float)]
    total = sum(vals) if vals else None
    return total if finite(total) else None


# --- formatting --------------------------------------------------------------------------
def fmt(v, kind):
    if not finite(v):
        return "TODO: measure"
    if kind == "mcores":
        return f"{v * 1000:.1f}"
    if kind == "cores":
        return f"{v:.3f}"
    if kind == "mib":
        return f"{v / MIB:.1f}"
    if kind == "kibs":
        return f"{v / 1024:.1f}"
    if kind == "bytes":
        for unit, div in (("GiB", MIB * 1024), ("MiB", MIB), ("KiB", 1024)):
            if abs(v) >= div:
                return f"{v / div:.2f} {unit}"
        return f"{v:.0f} B"
    if kind == "pct":
        return f"{v:.2f} %"
    if kind == "ms":
        return f"{v:.1f}"
    if kind == "int":
        return f"{v:.0f}"
    return f"{v:.3f}"


def table(header, rows):
    out = ["| " + " | ".join(header) + " |", "|" + "|".join("---" for _ in header) + "|"]
    out += ["| " + " | ".join(str(c) for c in r) + " |" for r in rows]
    return out


# --- run files ---------------------------------------------------------------------------
def read_csv(path):
    if not os.path.exists(path):
        return []
    with open(path, newline="") as f:
        return list(csv.DictReader(f))


def num(text):
    try:
        v = float(text)
    except (TypeError, ValueError):
        return None
    return v if math.isfinite(v) else None


def windows_from_phases(rows, warmup_note):
    """Measured windows: from window_start (or, for a stopped or interrupted phase, from
    the hold or ramp start, marked partial) to the phase end."""
    out = []
    for r in rows:
        if not r.get("end_utc"):
            continue
        partial = not r.get("window_start_utc")
        start_text = r.get("window_start_utc") or r.get("hold_start_utc") or r.get("ramp_start_utc")
        start, phase_end = parse_utc(start_text), parse_utc(r["end_utc"])
        if r["kind"] == "cooldown" and r.get("hold_start_utc"):
            start = max(start, parse_utc(r["hold_start_utc"]) + COOLDOWN_SETTLE_S)
        end = phase_end - BORDER_END_S
        if end - start < MIN_WINDOW_S:
            continue
        out.append({"name": r["phase"], "kind": r["kind"], "users": int(r["users"]), "start": start, "end": end,
                    "seconds": end - start, "phase_end": phase_end,
                    "locust_start": parse_utc(r["window_start_utc"]) if r.get("window_start_utc") else start, "partial": partial, "status": r["status"], "note": r.get("note", ""),
                    "from": "window" if not partial else ("hold" if r.get("hold_start_utc") else "ramp"),
                    "ramp_start": parse_utc(r["ramp_start_utc"]) if r.get("ramp_start_utc") else start})
    return out


def rows_in(rows, start, end, key="utc"):
    """Sampler rows with start <= time < end. Half-open, so a row at a phase boundary
    is counted in one phase only (the next one)."""
    out = []
    for r in rows:
        try:
            t = parse_utc(r[key])
        except (KeyError, ValueError):
            continue
        if start <= t < end:
            out.append((t, r))
    return out


def delta_rate(samples, field, scale=1.0):
    """(last - first) / seconds of a counter column in sampler rows [(t, row)]."""
    pts = [(t, num(r.get(field))) for t, r in samples if num(r.get(field)) is not None]
    if len(pts) < 2 or pts[-1][0] <= pts[0][0]:
        return None
    return (pts[-1][1] - pts[0][1]) / (pts[-1][0] - pts[0][0]) / scale


def node_cgroup(cpus, w):
    """Node container from node-cpu-sampler.csv (its cgroup files, every 15 s) in window w.
    CPU: average = (last - first usage_usec) / time; peak = the highest average over a span
    of at least 60 s (from each sample to the nearest sample 60 s later or earlier). RAM = memory_current -
    inactive_file, average and highest of the samples."""
    s = rows_in(cpus, w["start"], w["end"])
    pts = [(t, num(r.get("usage_usec"))) for t, r in s if num(r.get("usage_usec")) is not None]
    out = {"cpu_avg": None, "cpu_peak": None, "peak_note": "", "thr": None, "periods": None, "cpu_max": "",
           "ram_avg": None, "ram_peak": None, "samples": len(s)}
    if len(pts) >= 2 and pts[-1][0] > pts[0][0]:
        out["cpu_avg"] = (pts[-1][1] - pts[0][1]) / (pts[-1][0] - pts[0][0]) / 1e6
        # Spans of at least 60 s, forwards from every sample and backwards from every sample,
        # so the end of the window is covered as well as its start.
        rates = []
        for i, (t, u) in enumerate(pts):
            j = next((k for k in range(i + 1, len(pts)) if pts[k][0] - t >= 60), None)
            if j is not None:
                rates.append((pts[j][1] - u) / (pts[j][0] - t) / 1e6)
            j = next((k for k in range(i - 1, -1, -1) if t - pts[k][0] >= 60), None)
            if j is not None:
                rates.append((u - pts[j][1]) / (t - pts[j][0]) / 1e6)
        if rates:
            out["cpu_peak"] = max(rates + [out["cpu_avg"]])
        else:
            out["cpu_peak"], out["peak_note"] = out["cpu_avg"], "window < 60 s: peak = average"
    out["thr"] = delta_rate(s, "throttled_usec", 1e6)
    out["periods"] = delta_rate(s, "nr_periods")
    out["cpu_max"] = next((r.get("cpu_max") for _, r in s if r.get("cpu_max")), "")
    ram = [num(r.get("memory_current")) - num(r.get("inactive_file")) for _, r in s
           if num(r.get("memory_current")) is not None and num(r.get("inactive_file")) is not None]
    if ram:
        out["ram_avg"], out["ram_peak"] = sum(ram) / len(ram), max(ram)
    return out


def history_count(history, start, end):
    """Locust requests and failures (all requests, incl. the canary) completed between
    start and end, from the cumulative totals of locust_stats_history.csv (Aggregated)."""
    def total_at(t, col):
        vals = [num(r.get(col)) for r in history if r.get("Name") == "Aggregated"
                and num(r.get("Timestamp")) is not None and num(r["Timestamp"]) <= t and num(r.get(col)) is not None]
        return max(vals) if vals else None
    a, b = total_at(start, "Total Request Count"), total_at(end, "Total Request Count")
    fa, fb = total_at(start, "Total Failure Count"), total_at(end, "Total Failure Count")
    if a is None or b is None:
        return None, None
    return b - a, (fb - fa if fa is not None and fb is not None else None)


def parse_disk(path):
    """disk-*.txt of run-loadtest.sh -> {"vm_used": bytes, "volumes": {path: bytes}}."""
    if not os.path.exists(path):
        return None
    out = {"vm_used": None, "volumes": {}}
    lines = open(path).read().splitlines()
    for i, line in enumerate(lines):
        if line.startswith("# df") and i + 1 < len(lines):
            parts = lines[i + 1].split()
            out["vm_used"] = num(parts[0]) if parts else None
        m = re.match(r"^(\d+)\s+(/tmp/hostpath-provisioner/\S+)$", line.strip())
        if m:
            out["volumes"][m.group(2)] = float(m.group(1))
    return out


# --- Prometheus parts ----------------------------------------------------------------------
def union(metric):
    """All components in one query, each with a "component" label (like the dashboard)."""
    template = BD.USAGE[metric][0]
    parts = []
    for name, ns, pods in COMPONENTS:
        if metric.startswith("net_"):
            if name in NO_NET:
                continue
            pods = BD.NET_EXCLUDE.get(name, pods)
        inner = template.replace("SEL", BD.sel(ns, pods))
        parts.append(f'label_replace({inner}, "component", "{name}", "", "")')
    return " or ".join(parts)


def avg_peak(src, expr, w, by=None):
    """(average, peak) of a rate or gauge expression in window w; per label `by` when given."""
    secs = int(round(w["seconds"]))
    res = {}
    for kind, fn in (("avg", "avg_over_time"), ("peak", "max_over_time")):
        q = f"{fn}(({expr})[{secs}s:{STEP}s])"
        r = src.prom(q, w["end"])
        if by is None:
            res[kind] = scalar(r) if r is not None else None
            res[kind + "_status"] = "failed" if r is None else ("empty" if not r else "ok")
            res[kind + "_query"] = q
        else:
            res[kind] = {lab.get(by, "?"): v for lab, v in (r or []) if finite(v)}
            res[kind + "_status"] = "failed" if r is None else "ok"
            res[kind + "_query"] = q
    return res


def increase(src, expr, w):
    secs = int(round(w["seconds"]))
    q = f"sum(increase({expr}[{secs}s]))"
    r = src.prom(q, w["end"])
    return (scalar(r) if r else None), q, ("failed" if r is None else "empty" if not r else "ok")


USAGE_KINDS = [("cpu", "mcores", "CPU (millicores)"), ("ram", "mib", "RAM (MiB)"),
               ("net_in", "kibs", "Network in (KiB/s)"), ("net_out", "kibs", "Network out (KiB/s)"),
               ("disk_read", "kibs", "Disk read (KiB/s)"), ("disk_write", "kibs", "Disk write (KiB/s)")]

NODE_Q = [
    ("all containers CPU (cores)", 'sum(rate(container_cpu_usage_seconds_total{container!="",container!="POD"}[1m]))', "cores"),
    ("VM CPU busy (cores, node-exporter, user+system+other)", 'sum(rate(node_cpu_seconds_total{mode!~"idle|iowait|steal"}[1m]))', "cores"),
    ("VM CPU iowait (cores)", 'sum(rate(node_cpu_seconds_total{mode="iowait"}[1m]))', "cores"),
    ("VM CPU steal (cores)", 'sum(rate(node_cpu_seconds_total{mode="steal"}[1m]))', "cores"),
    ("VM RAM used (MiB, total - available)", "sum(node_memory_MemTotal_bytes - node_memory_MemAvailable_bytes)", "mib"),
    ("CPU pressure (share of time waiting)", "sum(rate(node_pressure_cpu_waiting_seconds_total[1m]))", "ratio"),
    ("memory pressure (share of time waiting)", "sum(rate(node_pressure_memory_waiting_seconds_total[1m]))", "ratio"),
    ("I/O pressure (share of time waiting)", "sum(rate(node_pressure_io_waiting_seconds_total[1m]))", "ratio"),
]
DISK_Q = [
    ("read (KiB/s)", "sum by (device) (rate(node_disk_read_bytes_total[1m]))", "kibs"),
    ("write (KiB/s)", "sum by (device) (rate(node_disk_written_bytes_total[1m]))", "kibs"),
    ("read operations/s", "sum by (device) (rate(node_disk_reads_completed_total[1m]))", "ratio"),
    ("write operations/s", "sum by (device) (rate(node_disk_writes_completed_total[1m]))", "ratio"),
    ("busy (share of time)", "sum by (device) (rate(node_disk_io_time_seconds_total[1m]))", "ratio"),
]
NODE_NET_Q = [
    ("received (KiB/s)", f"sum by (device) (rate(node_network_receive_bytes_total{{{BD.NET}}}[1m]))"),
    ("sent (KiB/s)", f"sum by (device) (rate(node_network_transmit_bytes_total{{{BD.NET}}}[1m]))"),
]
DB_Q = [
    ("transactions/s", BD.TPS, "ratio"),
    ("latency: active time per transaction (ms)", f"1000 * ({BD.ACTIVE_PER_TX})", "ms"),
    ("connections (exporter, pg_stat_activity)", BD.CONN, "int"),
    ("rows fetched/s", f"sum(rate(pg_stat_database_tup_fetched{{{BD.DB}}}[1m]))", "ratio"),
    ("rows returned/s", f"sum(rate(pg_stat_database_tup_returned{{{BD.DB}}}[1m]))", "ratio"),
    ("exporter can connect (pg_up, 1 = yes)", "min(pg_up)", "ratio"),
]
MON_Q = [
    ("Prometheus samples appended/s", "sum(rate(prometheus_tsdb_head_samples_appended_total[1m]))", "ratio"),
    ("Prometheus head series", "sum(prometheus_tsdb_head_series)", "int"),
    ("Loki bytes received/s (uncompressed)", "sum(rate(loki_distributor_bytes_received_total[1m]))", "kibs"),
    ("Loki lines received/s", "sum(rate(loki_distributor_lines_received_total[1m]))", "ratio"),
    ("Alloy bytes sent to Loki/s", "sum(rate(loki_write_sent_bytes_total[1m]))", "kibs"),
]
MON_INC = [
    ("Prometheus compactions", "prometheus_tsdb_compactions_total"),
    ("Loki discarded samples (rejected logs)", "loki_discarded_samples_total"),
    ("Alloy dropped log entries", "loki_write_dropped_entries_total"),
]


# --- Loki parts ----------------------------------------------------------------------------
def loki_by(src, expr_tpl, w, by):
    secs = int(round(w["seconds"]))
    q = expr_tpl.replace("[W]", f"[{secs}s]")
    r = src.loki(q, w["end"])
    if r is None:
        return None, q
    out = {}
    for lab, v in r:
        key = tuple(lab.get(b, "") for b in by) if isinstance(by, tuple) else lab.get(by, "")
        out[key] = out.get(key, 0.0) + v
    return out, q


ACCESS_APP = f"{BD.ACCESS} {BD.APP_UP}"
LOKI_Q = {
    "count": f'sum by (path, status) (count_over_time({ACCESS_APP} | __error__="" [W]))',
    "request_length": f'sum by (path) (sum_over_time({ACCESS_APP} | unwrap request_length | __error__="" [W]))',
    "body_bytes_sent": f'sum by (path) (sum_over_time({ACCESS_APP} | unwrap body_bytes_sent | __error__="" [W]))',
    "p95_request_time": f'quantile_over_time(0.95, {ACCESS_APP} | unwrap request_time | __error__="" [W]) by (path)',
    "p95_upstream_time": f'quantile_over_time(0.95, {ACCESS_APP} | unwrap upstream_response_time | __error__="" [W]) by (path)',
    "other_upstreams": f'sum by (upstream) (count_over_time({BD.ACCESS} | upstream!~"sample-app-.*" | upstream!="" | __error__="" [W]))',
    "log_bytes": 'sum by (namespace) (bytes_over_time({namespace=~".+"}[W]))',
    "log_lines": 'sum by (namespace) (count_over_time({namespace=~".+"}[W]))',
    "pg_too_many": 'sum(count_over_time({namespace="sample-app", container="postgres"} |= "too many clients" [W]))',
    "fe_worker_conn": 'sum(count_over_time({namespace="sample-app", container="frontend"} |= "worker_connections" [W]))',
    "ingress_errors": 'sum(count_over_time({namespace="ingress-nginx", container="controller"} |= "[error]" [W]))',
    "fe_errors": 'sum(count_over_time({namespace="sample-app", container="frontend"} |= "[error]" [W]))',
}
SCALAR_LOKI = ("pg_too_many", "fe_worker_conn", "ingress_errors", "fe_errors")
# Locust request name -> access log path, for the client time against the server time
CLIENT_SERVER = [(CANARY, "/api/ping"), ("api login", "/api/login"), ("page /", "/"), ("config.js", "/config.js")]


def route_class(path):
    if path.startswith("/static/"):
        return "static"
    if path.startswith("/api/"):
        return path
    if path in ("/config.js", "/manifest.json", "/favicon.ico"):
        return path
    return "page"


# --- mode: run -------------------------------------------------------------------------------
def start_port_forward():
    if LOKI_URL:
        return LOKI_URL, None
    proc = subprocess.Popen(["kubectl", "port-forward", "-n", "monitoring", "svc/loki", f"{LOKI_PORT}:3100"],
                            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    url = f"http://127.0.0.1:{LOKI_PORT}"
    for _ in range(30):
        try:
            with urllib.request.urlopen(url + "/ready", timeout=2) as r:
                if r.status == 200:
                    return url, proc
        except OSError:
            pass
        time.sleep(1)
    proc.terminate()
    print("WARNING: Loki port-forward did not become ready: Loki values will be TODO", file=sys.stderr)
    return "", None


def latest(pattern):
    files = sorted(glob.glob(os.path.join(MEAS, pattern)))
    return files[-1] if files else None


def growth_block(inputs, phase_rates, missing, extra_lines):
    """Per-day, per-month and retained volumes for the profile and the upper bound."""
    hours_month = inputs["assumptions"]["hours_per_month"]
    days_month = hours_month / 24.0
    out = []

    def per_day(periods, key):
        total, parts = 0.0, []
        for p in periods:
            rate = phase_rates.get(p["users"], {}).get(key)
            if not finite(rate):
                return None, f"TODO: measure ({key} at {p['users']} users: no measured phase users-{p['users']})"
            total += p["hours"] * 3600 * rate
            parts.append(f"{p['hours']} h x 3600 x {rate:,.3f}")
        return total, " + ".join(parts)

    for title, periods in (("Daily profile", inputs["assumptions"]["daily_profile"]),
                           ("Upper bound", inputs["assumptions"]["upper_bound"])):
        hsum = sum(p["hours"] for p in periods)
        out.append(f"**{title}** ({', '.join(f'{p['hours']} h at {p['users']} users' for p in periods)};"
                   f" {hsum} h per day)")
        if hsum != 24:
            out.append(f"- WARNING: the hours add up to {hsum}, not 24 (growth-inputs.toml)")
        rows = []
        for key, label, unit, keep_days in (
                ("user_rps", "user requests", "int", None),
                ("logins", "logins", "int", None),
                ("ext_out", "external out, response bodies (access log)", "bytes", None),
                ("ext_in", "external in, requests incl. headers (access log)", "bytes", None),
                ("log_app", "logs sample-app (uncompressed)", "bytes", inputs["assumptions"]["app_log_retention_days"]),
                ("log_other", "logs other namespaces (uncompressed)", "bytes", inputs["assumptions"]["other_log_retention_days"]),
                ("loki_in", "Loki received, all logs (uncompressed)", "bytes", None),
                ("samples", "Prometheus samples", "int", None),
                ("wal", "PostgreSQL WAL", "bytes", None)):
            day, calc = per_day(periods, key)
            if day is None:
                rows.append([label, calc, "", "", ""])
                continue
            month = day * days_month
            kept = ""
            if keep_days:
                kept = f"{fmt(day * keep_days, 'bytes')} ({keep_days} days)"
            if key == "samples":
                bps = inputs["measured"]["prometheus_bytes_per_sample"]
                days = inputs["assumptions"]["metrics_retention_days"]
                kept = (f"{fmt(day * days * bps, 'bytes')} ({days} days x {bps} B/sample)")
            rows.append([label, f"{calc} = {fmt(day, unit)}", fmt(day, unit),
                         f"{fmt(day, unit)} x {days_month:.4f} = {fmt(month, unit)}", kept])
        out += table(["ESTIMATE per", "per day: calculation", "per day", "per month (730 h)", "kept (retention)"], rows)
        out.append("")
    out += extra_lines
    return out


# Runs that are kept as files but are never used in the report, with the reason. The
# banner is written on every collection of the run.
NOT_FOR_REPORT = {
    "loadtest-20261227T175636Z-run": (
        "TEST SETUP LIMITED (Wi-Fi and VM nginx) - NOT FOR THE REPORT",
        "The load generator was the WSL laptop on Wi-Fi. Up to 500 users the network was the limit: the"
        " laptop received only about 0.5 MiB/s, and the VM nginx logged no errors. During the ramp to 1000"
        " users and at 1000 users there were two limits, the network and the connections of the VM nginx"
        " (TCP forwarder): 791 lines 'worker_connections are not enough' in /var/log/nginx/error.log on"
        " carto-vm, 18:13 to 18:16 UTC (limit 768 per worker, 16 workers). The application was not the"
        " limit: no HTTP 5xx, login p95 0.216 s at 1000 users, node CPU peak 23.4 %. The 1000-user step"
        " was stopped after 30 s. Cause and evidence: docs/build-log.md."),
}


def banner_lines(name):
    if name not in NOT_FOR_REPORT:
        return []
    title, reason = NOT_FOR_REPORT[name]
    return [f"> **{title}.** {reason} The files are kept; its numbers are never used in the documents.", ""]


def load_source(info):
    """Where the load came from. Old runs (no "load_generator" in run-info.json) ran on the
    WSL laptop over Wi-Fi."""
    lg = info.get("load_generator")
    if lg:
        return {"vm": True, "client": "client side", "tag": "",
                "where": f"Locust on {lg.get('host', 'carto-vm')}: {lg.get('where', 'carto-vm')}",
                "path": lg.get("path", "")}
    return {"vm": False, "client": "client side, includes Wi-Fi", "tag": " (incl. Wi-Fi)",
            "where": "Locust on the WSL laptop, over Wi-Fi", "path": "laptop -> Wi-Fi -> carto-vm"}


LAPTOP = load_source({})


def loadgen_line(info, ls):
    """Header line about the load generator and the way to the application."""
    if not ls["vm"]:
        return network_line(info)
    of, fw = info.get("open_files") or {}, info.get("forwarder") or {}
    return (f"Load generator: {ls['where']}. Path: {ls['path']}. Open files of Locust: soft {of.get('soft', '?')},"
            f" hard {of.get('hard', '?')}. Forwarder (VM nginx): {fw.get('nginx_workers', '?')} workers,"
            f" {fw.get('usable_per_worker', '?')} connections usable per worker, {fw.get('needed', '?')} needed for"
            f" {fw.get('max_users', '?')} users.")


def network_line(info):
    net = info.get("network_to_vm") or {}
    if not finite(net.get("loss_pct")):
        return "Network laptop -> carto-vm before the run: not recorded (no ping result in run-info.json)."
    return (f"Network laptop -> carto-vm before the run ({net.get('count')} pings, {net.get('interval_s')} s apart,"
            f" target {net.get('target')}): loss {net['loss_pct']:g} %, rtt min / avg / max"
            f" {net.get('rtt_min_ms')} / {net.get('rtt_avg_ms')} / {net.get('rtt_max_ms')} ms."
            " The Locust times and the connection errors include this network.")


def mode_run(run_dir):
    run_dir = os.path.abspath(run_dir)
    if not os.path.exists(os.path.join(run_dir, "phases.csv")):
        die(f"no phases.csv in {run_dir}")
    info = json.load(open(os.path.join(run_dir, "run-info.json"))) if os.path.exists(os.path.join(run_dir, "run-info.json")) else {}
    settings = json.load(open(os.path.join(run_dir, "locust-settings.json"))) if os.path.exists(os.path.join(run_dir, "locust-settings.json")) else {}
    inputs = tomllib.load(open(GROWTH_FILE, "rb"))
    phases = read_csv(os.path.join(run_dir, "phases.csv"))
    pstats = read_csv(os.path.join(run_dir, "phase-stats.csv"))
    pfails = read_csv(os.path.join(run_dir, "phase-failures.csv"))
    ls = load_source(info)
    # New runs: loadgen-sampler.csv (carto-vm); old runs: laptop-sampler.csv.
    sampler = read_csv(os.path.join(run_dir, "loadgen-sampler.csv")) or read_csv(os.path.join(run_dir, "laptop-sampler.csv"))
    dbs = read_csv(os.path.join(run_dir, "db-sampler.csv"))
    cpus = read_csv(os.path.join(run_dir, "node-cpu-sampler.csv"))
    history = read_csv(os.path.join(run_dir, "locust_stats_history.csv"))
    log_text = open(os.path.join(run_dir, "locust-log.txt")).read() if os.path.exists(os.path.join(run_dir, "locust-log.txt")) else ""
    trial = info.get("trial") or settings.get("profile") == "trial" or os.path.basename(run_dir).endswith("-trial")
    scale = float(settings.get("time_scale", 1) or 1)
    node_cpus = num(info.get("node_cpu_basis_cores")) or DEFAULT_NODE_CPUS
    docker_limit = num(info.get("node_docker_cpu_limit_cores", info.get("node_cpu_limit_cores")))
    docker_txt = ("unknown" if docker_limit is None else "none (Docker NanoCpus 0)" if docker_limit == 0
                  else f"{docker_limit:g} cores")
    windows = windows_from_phases(phases, settings.get("phases", {}).get("warmup_s"))
    if not windows:
        die("no measured phase in phases.csv")
    missing = Missing()

    loki_url, pf = start_port_forward()
    src = Sources(loki_url)
    try:
        results = collect(src, windows, missing)
        run_start = min(w["ramp_start"] for w in windows)
        run_end = max(w["end"] for w in windows)
        loki_run_inc, loki_run_q, _ = increase(src, "loki_distributor_bytes_received_total",
                                               {"seconds": run_end - run_start, "end": run_end})
        argo = argocd_check(run_start, run_end)
        onset_p95 = onset_server_p95(src, windows, history)
    finally:
        if pf:
            pf.terminate()

    lines = []
    name = os.path.basename(run_dir)
    lines += banner_lines(name)
    if trial or scale != 1:
        lines += ["> **TRIAL RUN - NOT FOR THE REPORT.** This run only tests the chain (Locust checks,",
                  "> phases, samplers, collection). Its numbers are never used in the documents.", ""]
    first = utc(windows[0]["ramp_start"])
    last = utc(windows[-1]["end"])
    lines += [f"# Load test summary - {name}", "",
              f"- Date: {first} to {last} UTC. Profile: {settings.get('profile', info.get('profile', '?'))}."
              f" Label: {info.get('label', '?')}. Locust {info.get('locust_version', '?')}, --processes 4, FastHttpUser.",
              f"- Target: {info.get('app_url', '?')}. Accounts: {settings.get('accounts', info.get('accounts', '?'))}."
              f" Users per phase: see the phase list. Git commit {info.get('git_commit', '?')}"
              f" (uncommitted changes: {info.get('git_dirty', '?')}).",
              f"- User model: think time {settings.get('think_s')} s, {settings.get('reloads_per_visit')} reloads per"
              f" visit, {100 * (settings.get('new_visitor_share') or 0):.0f} % new visitors, 1 canary user (/api/ping 1/s).",
              f"- Node CPU basis: {node_cpus:g} cores. The node container has no CPU quota (Docker CPU limit:"
              f" {docker_txt}; cpu.max 'max', nr_periods 0), so it can use all {node_cpus:g} vCPUs of the VM;"
              " 'minikube start --cpus=14' is not applied as a limit. "
              + ("Locust and the cluster use the clock of carto-vm (no offset)." if ls["vm"] else
                 f"Clock offset laptop - VM (incl. the ssh delay) at the start: {info.get('clock_offset_s', '?')} s.")
              + f" Backend connections at the start: {info.get('backend_connections_at_start') or 'unknown'}.",
              "- " + loadgen_line(info, ls),
              "- Method limits: one short run; "
              + ("Locust runs on carto-vm, so it shares the CPU, the RAM and the VM nginx with the application"
                 " (its own CPU and RAM: section 'Load generator'); PASS/FAIL uses the server times of the ingress"
                 " access log." if ls["vm"] else
                 "the load generator (laptop) is on Wi-Fi; PASS/FAIL uses the server times of the ingress access"
                 " log, so the time on the network is not in the rule."),
              "- Definitions: window = phase from window_start (target users reached + warm-up) to"
              f" {BORDER_END_S} s before its end (phase borders: whole-second times, clock offset, Locust"
              f" starts a ramp's first users in one batch); the cooldown from {COOLDOWN_SETTLE_S} s after its"
              " hold (Locust workers report every 3 s). Prometheus, Loki and the samplers use this window."
              " average = avg_over_time((rate(x[1m]))[W:15s]); peak = max_over_time(same) = the highest"
              " 1-minute average. RAM = working set, average and highest of the 15 s values.",
              "- Queries: every query with its time and raw result is in collected-queries.json in the run"
              " directory. The per-component queries are those of scripts/build-dashboards.py (USAGE).", ""]

    lines += ["## Phases", ""]
    rows = []
    for r in phases:
        rows.append([r["phase"], r["kind"], r["users"], r["ramp_start_utc"] or "-", r["window_start_utc"] or "-",
                     r["end_utc"] or "-", r["status"], r.get("note", "")])
    lines += table(["phase", "kind", "users", "ramp start", "window start", "end", "status", "note"], rows)
    for w in windows:
        if w["partial"]:
            lines.append(f"- {w['name']}: partial window (no full hold): measured from the"
                         f" {w['from']} start to the end.")
    lines.append("")

    lines += step_results(windows, pstats, pfails, history, results, missing, ls)
    lines += conn_section(windows, pstats, pfails, history, results, info, missing, ls)
    lines += bottleneck_section(windows, history, dbs, results, node_cpus, cpus, onset_p95, missing)
    lines += component_tables(windows, results, missing)
    lines += node_section(windows, results, cpus, node_cpus, missing, ls)
    lines += db_section(windows, results, dbs, missing)
    lines += external_section(windows, results, pstats, sampler, history, missing, ls)
    lines += internal_section(windows, results, pstats, missing)
    lines += loadgen_section(windows, sampler, pstats, results, log_text, missing, ls)
    lines += falsifier_section(windows, results, argo, missing)
    disk = {k: parse_disk(os.path.join(run_dir, f"disk-{k}.txt")) for k in ("start", "end", "later")}
    lines += growth_section(windows, results, pstats, dbs, inputs, disk, loki_run_inc, loki_run_q, missing)

    lines += ["## TODO: missing values", ""]
    if not missing.items:
        lines.append("None.")
    seen = set()
    for what, q, when, why in missing.items:
        key = (what, q)
        if key in seen:
            continue
        seen.add(key)
        short = q if len(q) <= TODO_QUERY_CHARS else q[:TODO_QUERY_CHARS] + " ... (full query in collected-queries.json)"
        lines.append(f"- TODO: measure - {what} ({why}; at {when} UTC). Query: `{short}`")
    text = "\n".join(lines) + "\n"
    out = run_dir.rstrip("/") + "-summary.md"
    with open(out, "w") as f:
        f.write(text)
    with open(os.path.join(run_dir, "collected-queries.json"), "w") as f:
        json.dump(src.log, f, indent=1)
    print(f"Written: {os.path.relpath(out, ROOT)}")
    print(f"Raw queries: {os.path.relpath(os.path.join(run_dir, 'collected-queries.json'), ROOT)}"
          f" ({len(src.log)} queries, {sum(1 for q in src.log if q['error'])} failed)")
    print(f"Missing values: {len(seen)} (section 'TODO: missing values')")


def collect(src, windows, missing):
    """All Prometheus and Loki values per window."""
    res = {}
    for w in windows:
        r = res[w["name"]] = {"usage": {}, "node": {}, "disk": {}, "nodenet": {}, "db": {}, "mon": {}, "inc": {},
                              "loki": {}, "ext": {}, "net": {}}
        for metric, _, _ in USAGE_KINDS:
            r["usage"][metric] = avg_peak(src, union(metric), w, by="component")
        for label, q, _ in NODE_Q:
            r["node"][label] = avg_peak(src, q, w)
        r["node_vm_cpus"] = scalar(src.prom('count(node_cpu_seconds_total{mode="idle"})', w["end"]) or [])
        for label, q, _ in DISK_Q:
            r["disk"][label] = avg_peak(src, q, w, by="device")
        for label, q in NODE_NET_Q:
            r["nodenet"][label] = avg_peak(src, q, w, by="device")
        for label, q, _ in DB_Q:
            r["db"][label] = avg_peak(src, q, w)
        r["db_size_start"] = scalar(src.prom(f"max(pg_database_size_bytes{{{BD.DB}}})", w["start"]) or [])
        r["db_size_end"] = scalar(src.prom(f"max(pg_database_size_bytes{{{BD.DB}}})", w["end"]) or [])
        r["db_max_conn"] = scalar(src.prom("max(pg_settings_max_connections)", w["end"]) or [])
        hit, _, _ = increase(src, f"pg_stat_database_blks_hit{{{BD.DB}}}", w)
        read, _, _ = increase(src, f"pg_stat_database_blks_read{{{BD.DB}}}", w)
        r["db_hit_ratio"] = hit / (hit + read) if finite(hit) and finite(read) and hit + read > 0 else None
        for label, q, _ in MON_Q:
            r["mon"][label] = avg_peak(src, q, w)
        for label, metric in MON_INC:
            r["inc"][label] = increase(src, metric, w)
        secs = int(round(w["seconds"]))
        down = src.prom(f"min_over_time(up[{secs}s]) == 0", w["end"])
        r["scrape_down"] = None if down is None else sorted({lab.get("job", "?") for lab, _ in down})
        jobs = src.prom(f'count(max_over_time(kube_pod_info{{namespace="gitlab-runner-jobs"}}[{secs}s]))', w["end"])
        r["ci_pods"] = None if jobs is None else (scalar(jobs) or 0.0)
        for key in ("ext_in", "ext_out"):
            expr = BD.EXT_IN_EST if key == "ext_in" else BD.EXT_OUT_EST
            r["ext"][key] = avg_peak(src, expr, w)
        for key, tpl in LOKI_Q.items():
            by = {"count": ("path", "status"), "other_upstreams": "upstream", "log_bytes": "namespace",
                  "log_lines": "namespace"}.get(key, "path")
            if key in SCALAR_LOKI:
                q = tpl.replace("[W]", f"[{secs}s]")
                v = src.loki(q, w["end"])
                r["loki"][key] = (None if v is None else (scalar(v) or 0.0), q)
            else:
                r["loki"][key] = loki_by(src, tpl, w, by)
        print(f"  collected {w['name']}", file=sys.stderr)
    return res


def argocd_check(start, end):
    """ArgoCD keeps only its last operation. A start time before the run means: no sync in the run."""
    try:
        r = subprocess.run(["kubectl", "get", "application", "sample-app", "-n", "argocd", "-o",
                            "jsonpath={.status.operationState.startedAt}"], capture_output=True, text=True, timeout=30)
    except (OSError, subprocess.TimeoutExpired):
        return None
    if r.returncode != 0 or not r.stdout.strip():
        return None
    t = dt.datetime.fromisoformat(r.stdout.strip().replace("Z", "+00:00")).timestamp()
    return {"last_started": utc(t), "in_run": start <= t <= end}


def stat_rows(pstats, phase):
    return {r["name"]: r for r in pstats if r["phase"] == phase}


def failure_kind(error):
    """'connection' = no complete HTTP answer (can be the Wi-Fi); 'http' = the server answered
    with an error code or a wrong content."""
    return "connection" if CONN_RE.search(error or "") else "http"


def failure_split(pstats, pfails, phase):
    """Locust requests and failures of a phase window, split by failure_kind. Failures
    without an error row (not expected) count as HTTP errors, so they still decide."""
    agg = stat_rows(pstats, phase).get("Aggregated")
    if not agg:
        return None
    out = {"requests": num(agg["requests"]) or 0.0, "failures": num(agg["failures"]) or 0.0, "http": 0.0, "conn": 0.0}
    for r in pfails:
        if r["phase"] == phase:
            out["conn" if failure_kind(r["error"]) == "connection" else "http"] += num(r["count"]) or 0.0
    out["unsplit"] = max(out["failures"] - out["http"] - out["conn"], 0.0)
    out["http"] += out["unsplit"]
    return out


def pct_of(n, total):
    return 100.0 * n / total if total else 0.0


def path_limit_s(path):
    return (P95_LOGIN_MS if path == LOGIN_PATH else P95_OTHER_MS) / 1000.0


def server_times(r):
    """Per path of the access log: requests, p95 upstream_response_time and p95 request_time
    (seconds), limit. None when the Loki queries failed."""
    counts, up, rt = r["loki"]["count"][0], r["loki"]["p95_upstream_time"][0], r["loki"]["p95_request_time"][0]
    if counts is None or up is None:
        return None
    rows = []
    for path in sorted({p for p, _ in counts}):
        n = sum(v for (pp, _), v in counts.items() if pp == path)
        rows.append({"path": path, "requests": n, "up": up.get(path), "rt": (rt or {}).get(path),
                     "limit": path_limit_s(path)})
    return rows


def step_results(windows, pstats, pfails, history, results, missing, ls=LAPTOP):
    rule = (f"HTTP errors and connection errors together below {SUCCESS_FAIL_PCT:g} % of the requests" if ls["vm"]
            else f"HTTP errors below {SUCCESS_FAIL_PCT:g} % of the requests")
    why = ("Locust runs on carto-vm, so there is no Wi-Fi between Locust and the ingress: connection errors count"
           " in the rule. The Locust times are shown below; they do not decide, because the server times measure"
           " the application without Locust's own waiting." if ls["vm"] else
           "The load generator is on Wi-Fi, so the Locust times include the network and do not decide; they are"
           " shown below, marked 'includes Wi-Fi'. Connection errors can be the Wi-Fi: they are shown and compared"
           " with the server logs (section 'Connection errors'), but do not decide.")
    out = ["## Results per step (server times from the ingress access log)", "",
           f"PASS/FAIL rule of a load step: p95 of upstream_response_time per path (ingress access log, Loki) at"
           f" most {P95_LOGIN_MS / 1000:g} s for {LOGIN_PATH} and at most {P95_OTHER_MS / 1000:g} s for every other"
           f" path, and {rule}. {why} Failures are split: HTTP errors = the server answered with an error code or"
           " a wrong content; connection errors = no complete answer (refused, reset, timeout)."
           " Requests/s: load steps from the Locust window (phase-stats.csv); idle and cooldown from"
           " locust_stats_history.csv in the server-side window (without the border requests). Failure shares:"
           " Locust window (phase-failures.csv). The canary is part of the totals.", ""]
    verdict_rows = []
    for w in windows:
        st = stat_rows(pstats, w["name"])
        agg = st.get("Aggregated")
        split = failure_split(pstats, pfails, w["name"])
        srv = server_times(results[w["name"]])
        if not agg:
            verdict_rows.append([w["name"], w["users"], "TODO: measure", "", "", "", "no Locust stats for this window"])
            continue
        http_pct, conn_pct = pct_of(split["http"], split["requests"]), pct_of(split["conn"], split["requests"])
        worst = "TODO: measure"
        reasons = []
        if srv is not None:
            timed = [x for x in srv if finite(x["up"])]
            worst = "no access log lines" if not srv else "no upstream time"
            if timed:
                x = max(timed, key=lambda y: y["up"] / y["limit"])
                worst = f"{x['path']} {x['up']:.3f} s (limit {x['limit']:g} s)"
            for x in srv:
                if finite(x["up"]) and x["up"] > x["limit"]:
                    reasons.append(f"p95 upstream {x['path']} {x['up']:.3f} s > {x['limit']:g} s")
        if w["kind"] != "load":
            verdict = "-"
        elif srv is None:
            verdict = "TODO: measure (no server times: the Loki query failed)"
            missing.add(f"server p95 per path in {w['name']}", results[w["name"]]["loki"]["p95_upstream_time"][1],
                        utc(w["end"]), "Loki query failed")
        else:
            if ls["vm"] and http_pct + conn_pct >= SUCCESS_FAIL_PCT:
                reasons.insert(0, f"failures {http_pct + conn_pct:.2f} % (HTTP errors {http_pct:.2f} %,"
                                  f" connection errors {conn_pct:.2f} %)")
            elif not ls["vm"] and http_pct >= SUCCESS_FAIL_PCT:
                reasons.insert(0, f"HTTP errors {http_pct:.2f} %")
            verdict = "PASS" if not reasons else "FAIL: " + "; ".join(reasons)
        if w["kind"] == "load" and w["partial"]:
            verdict += " (partial window)"
        if w["kind"] == "load" and not ls["vm"] and conn_pct >= SUCCESS_FAIL_PCT:
            verdict += f"; connection errors {conn_pct:.2f} % (not part of the rule, see 'Connection errors')"
        if split["unsplit"]:
            verdict += f"; {split['unsplit']:.0f} failures without an error text, counted as HTTP errors"
        rps_txt = f"{num(agg['rps']) or 0:.1f}"
        if w["kind"] != "load":
            n_req, _ = history_count(history, w["start"], w["end"])
            if n_req is not None:
                rps_txt = f"{n_req / w['seconds']:.2f} ({n_req:.0f} requests)"
        verdict_rows.append([w["name"], w["users"], rps_txt,
                             f"{http_pct:.3f} % ({split['http']:.0f})", f"{conn_pct:.3f} % ({split['conn']:.0f})",
                             worst, verdict])
    out += table(["phase", "users", "requests/s (Locust)", "HTTP errors (server answered)",
                  "connection errors (no answer)", "highest p95 upstream_response_time (path, against its limit)",
                  "result"], verdict_rows)
    out.append("")
    for w in windows:
        st = stat_rows(pstats, w["name"])
        srv = server_times(results[w["name"]])
        out += [f"**{w['name']}** ({w['users']} users)", ""]
        out += [f"Server times, ingress access log, window {utc(w['start'])} to {utc(w['end'])} UTC (seconds):", ""]
        if srv is None:
            out += ["TODO: measure - the Loki query failed (query: "
                    f"`{results[w['name']]['loki']['p95_upstream_time'][1]}`)", ""]
        else:
            rows = []
            for x in srv:
                # A path can have lines without an upstream time (e.g. 499: the client closed the
                # connection first). The query worked, so this is not a missing measurement.
                ok = ("no upstream time in these lines (e.g. 499)" if not finite(x["up"])
                      else "yes" if x["up"] <= x["limit"] else "NO")
                rows.append([x["path"], f"{x['requests']:.0f}", fmt(x["up"], "ratio") if finite(x["up"]) else "none",
                             fmt(x["rt"], "ratio"),
                             f"{x['limit']:g}", ok])
            out += table(["path", "requests", "p95 upstream_response_time", "p95 request_time", "limit",
                          "within limit"], rows) if rows else ["No access log lines of the application."]
            out.append("")
        if st:
            out += [f"Locust, {ls['client']} (not part of the rule), Locust window"
                    f" {utc(w['locust_start'])} to {utc(w['phase_end'])} UTC:", ""]
            rows = []
            for n in sorted(st, key=lambda k: (k == "Aggregated", k)):
                r = st[n]
                rows.append([n, r["requests"], r["rps"], r["failure_pct"], r["avg_ms"], r["p50_ms"], r["p95_ms"],
                             r["p99_ms"], r["avg_bytes"]])
            t = ls["tag"]
            out += table(["request", "requests", "req/s", "failures %", f"avg ms{t}", f"p50 ms{t}", f"p95 ms{t}",
                          f"p99 ms{t}", "avg body bytes"], rows)
        f = [r for r in pfails if r["phase"] == w["name"]]
        if f:
            out += ["", "Failures (Locust):", ""]
            out += table(["group", "method", "request", "error", "count"],
                         [["connection error" if failure_kind(r["error"]) == "connection" else "HTTP error",
                           r["method"], r["name"], r["error"], r["count"]] for r in f])
        out.append("")
    return out


def conn_section(windows, pstats, pfails, history, results, info, missing, ls=LAPTOP):
    """Connection errors of Locust against what the ingress and the frontend logged."""
    net = info.get("network_to_vm") or {}
    loss = net.get("loss_pct")
    net_txt = (f"ping loss {loss:g} %, average {net.get('rtt_avg_ms')} ms, max {net.get('rtt_max_ms')} ms"
               if finite(loss) else "not recorded")
    if ls["vm"]:
        no_trace_txt = ("the request did not reach the ingress: Locust itself or the VM nginx forwarder. Its log"
                        " (/var/log/nginx/error.log on carto-vm) is not in Loki and is read before a cause is named.")
        finding_none = ("no trace in the ingress or frontend logs: read /var/log/nginx/error.log on carto-vm"
                        " (VM nginx forwarder) and locust-log.txt before naming a cause; counts in the 1 % rule")
        tail = " Locust runs on carto-vm: there is no Wi-Fi in between, and connection errors count in the 1 % rule."
    else:
        no_trace_txt = ("the request did not reach the ingress, or the answer was lost on the way back: this fits"
                        f" the Wi-Fi, but does not prove it. Network before the run (laptop -> carto-vm): {net_txt}.")
        finding_none = ("no trace in the ingress or frontend logs: the requests did not reach the ingress, or the"
                        " answer was lost on the way back; fits the Wi-Fi, the server is not shown as the cause")
        tail = ""
    out = ["## Connection errors against the server logs", "",
           "A connection error is a request without a complete HTTP answer. Before a cause is named, it is"
           " compared with the server side in the same phase: (1) requests that Locust completed (history, in the"
           " server-side window) against the lines of the ingress access log; (2) status 499 in the access log"
           " (the client closed the connection before the answer); (3) '[error]' lines of the ingress controller;"
           " (4) '[error]' and 'worker_connections' lines of the frontend nginx. No trace on the server side means"
           f" {no_trace_txt}{tail}", ""]
    rows = []
    for w in windows:
        split = failure_split(pstats, pfails, w["name"])
        r = results[w["name"]]
        conn = split["conn"] if split else None
        n_loc, _ = history_count(history, w["start"], w["end"])
        n_acc, _, _ = access_totals(r)
        counts = r["loki"]["count"][0]
        n499 = sum(v for (_, st), v in counts.items() if st == "499") if counts is not None else None
        ing, fe, fe_wc = r["loki"]["ingress_errors"][0], r["loki"]["fe_errors"][0], r["loki"]["fe_worker_conn"][0]
        trace = [n499, ing, fe, fe_wc]
        if not finite(conn):
            cause = "TODO: measure (no Locust stats)"
        elif conn == 0:
            cause = "no connection errors"
        elif not all(finite(x) for x in trace):
            cause = "TODO: measure (server logs missing: Loki query failed); no cause named"
            missing.add(f"server logs for the connection errors in {w['name']}", r["loki"]["ingress_errors"][1],
                        utc(w["end"]), "Loki query failed")
        elif sum(trace) == 0:
            cause = finding_none
        else:
            cause = (f"server-side trace: {n499:.0f} x 499, {ing:.0f} ingress [error], {fe:.0f} frontend [error],"
                     f" {fe_wc:.0f} worker_connections lines: read these lines (Grafana, Explore, Loki) before"
                     + (" naming a cause" if ls["vm"] else " naming the Wi-Fi"))
        diff = n_loc - n_acc if finite(n_loc) and finite(n_acc) else None
        rows.append([w["name"], w["users"], fmt(conn, "int"), fmt(n_loc, "int"), fmt(n_acc, "int"), fmt(diff, "int"),
                     fmt(n499, "int"), fmt(ing, "int"), fmt(fe, "int"), fmt(fe_wc, "int"), cause])
    out += table(["phase", "users", "connection errors (Locust window)", "requests completed (Locust, server window)",
                  "access log lines (application)", "Locust minus access log", "status 499 (access log)",
                  "ingress [error] lines", "frontend [error] lines", "frontend worker_connections lines", "finding"],
                 rows)
    out += ["", "- 'Locust minus access log' includes the requests of the 5 s border at the end of a load step and"
            " the clock offset; small differences in both directions are normal.", ""]
    return out


def users_at(history, t):
    """Browser users (without the canary) at time t, from the last history row at or before t."""
    best = None
    for r in history:
        ts = num(r.get("Timestamp"))
        if r.get("Name") == "Aggregated" and ts is not None and ts <= t and (best is None or ts >= best[0]):
            best = (ts, num(r.get("User Count")))
    return max(best[1] - 1, 0) if best and best[1] is not None else None


def onset_failures(windows, history):
    """First moment in a load phase where failures were above 1 % of the requests of the
    last 10 s, for 30 s in a row (Locust history: HTTP and connection errors together)."""
    loads = [w for w in windows if w["kind"] == "load"]
    if not history or not loads:
        return None
    rows = []
    for r in history:
        if r.get("Name") != "Aggregated":
            continue
        t = num(r.get("Timestamp"))
        if t is None:
            continue
        rows.append((t, num(r.get("User Count")) or 0, num(r.get("Total Request Count")) or 0,
                     num(r.get("Total Failure Count")) or 0))
    rows.sort()
    times = [r[0] for r in rows]
    run_start = None
    for t, users, req, fail in rows:
        if not any(w["ramp_start"] <= t <= w["end"] for w in loads):
            run_start = None
            continue
        j = bisect.bisect_left(times, t - 10)
        dreq, dfail = req - rows[j][2], fail - rows[j][3]
        if dreq > 0 and dfail / dreq * 100 > SUCCESS_FAIL_PCT:
            run_start = run_start if run_start is not None else (t, users)
            if t - run_start[0] >= ONSET_SUSTAIN_S:
                return run_start
        else:
            run_start = None
    return None


def onset_server_p95(src, windows, history):
    """First moment in a load phase (ramp included) where the p95 upstream_response_time of a
    path, over the last 30 s, was above its limit at every 10 s step for 30 s in a row.
    -> ("found", t, users, paths) | ("none",) | ("failed", query)."""
    q = (f'quantile_over_time(0.95, {ACCESS_APP} | unwrap upstream_response_time | __error__=""'
         f' [{ONSET_SUSTAIN_S}s]) by (path)')
    for w in sorted((w for w in windows if w["kind"] == "load"), key=lambda x: x["ramp_start"]):
        res = src.loki_range(q, w["ramp_start"], w["end"], ONSET_STEP_S)
        if res is None:
            return ("failed", q)
        bad = {}
        for lab, vals in res:
            path = lab.get("path", "")
            for t, v in vals:
                if finite(v) and v > path_limit_s(path):
                    bad.setdefault(int(round(t)), []).append(path)
        run_start = None
        t = int(round(w["ramp_start"]))
        while t <= w["end"]:
            if t in bad:
                run_start = t if run_start is None else run_start
                if t - run_start >= ONSET_SUSTAIN_S:
                    paths = sorted({p for k in range(run_start, t + 1, ONSET_STEP_S) for p in bad.get(k, [])})
                    return ("found", run_start, users_at(history, run_start), paths)
            else:
                run_start = None
            t += ONSET_STEP_S
    return ("none",)


def bottleneck_section(windows, history, dbs, results, node_cpus, cpus, onset_p95, missing):
    out = ["## Bottlenecks", "",
           f"Onset = the first moment in a load phase (ramp included) where a limit is crossed for"
           f" {ONSET_SUSTAIN_S} s in a row. Users = browser users (without the canary), from the Locust history.", ""]
    f = onset_failures(windows, history)
    if f:
        out.append(f"- Onset of the failure rate limit (Locust history, 1 s rows; failures above"
                   f" {SUCCESS_FAIL_PCT:g} % of the requests of the last 10 s; HTTP and connection errors together):"
                   f" {utc(f[0])} UTC at {max(f[1] - 1, 0):.0f} users.")
    else:
        out.append("- Onset of the failure rate limit (Locust history; HTTP and connection errors together): not"
                   " reached in this run.")
    p95_rule = (f"server times: p95 of upstream_response_time per path in the access log over the last"
                f" {ONSET_SUSTAIN_S} s, every {ONSET_STEP_S} s; {LOGIN_PATH} above {P95_LOGIN_MS / 1000:g} s or"
                f" another path above {P95_OTHER_MS / 1000:g} s")
    if onset_p95[0] == "found":
        _, t, users, paths = onset_p95
        out.append(f"- Onset of the p95 limit ({p95_rule}): {utc(t)} UTC at {fmt(users, 'int')} users"
                   f" (paths: {', '.join(paths)}).")
    elif onset_p95[0] == "none":
        out.append(f"- Onset of the p95 limit ({p95_rule}): not reached in this run.")
    else:
        out.append(f"- Onset of the p95 limit ({p95_rule}): TODO: measure (the Loki query failed).")
        missing.add("onset of the server p95 limit", onset_p95[1], utc(windows[-1]["end"]), "Loki query failed")
    out += ["", "Saturation signals per phase (peak values):", ""]
    rows = []
    for w in windows:
        r = results[w["name"]]
        cpu = node_cgroup(cpus, w)["cpu_peak"]
        conn = [num(x["clients_total"]) for _, x in rows_in(dbs, w["start"], w["end"]) if num(x["clients_total"]) is not None]
        pgup = r["db"]["exporter can connect (pg_up, 1 = yes)"]["avg"]
        codes = r["loki"]["count"][0]
        c5 = sum(v for (path, status), v in (codes or {}).items() if status.startswith("5")) if codes is not None else None
        rows.append([w["name"], w["users"],
                     f"{100 * cpu / node_cpus:.1f} %" if finite(cpu) else "TODO: measure",
                     f"{max(conn):.0f} of {fmt(r['db_max_conn'], 'int')}" if conn else "TODO: measure",
                     fmt(pgup, "ratio"), fmt(c5, "int"), fmt(r["loki"]["pg_too_many"][0], "int"),
                     fmt(r["loki"]["fe_worker_conn"][0], "int"), fmt(r["loki"]["ingress_errors"][0], "int")])
    out += table(["phase", "users", f"node CPU peak (of {node_cpus:g} cores)", "db connections peak (ps)",
                  "pg_up average", "HTTP 5xx (access log)", "'too many clients' (postgres log)",
                  "'worker_connections' (frontend log)", "ingress [error] lines"], rows)
    out.append("")
    return out


def component_tables(windows, results, missing):
    out = ["## CPU, RAM, network and disk per component", "",
           "One table per component, one row per phase. CPU in millicores (1000 = one core), RAM in MiB,"
           " network and disk in KiB/s. Disk: 'no series' = the container's cgroup did no block-device I/O"
           " (see docs/build-log.md, monitoring section), it is not a measured 0.", ""]
    for name, ns, pods in COMPONENTS:
        out += [f"### {name} (namespace {ns}, pods {pods})", ""]
        rows = []
        for w in windows:
            row = [w["name"], w["users"]]
            for metric, kind, _ in USAGE_KINDS:
                d = results[w["name"]]["usage"][metric]
                for k in ("avg", "peak"):
                    v = d[k].get(name) if isinstance(d[k], dict) else None
                    if metric.startswith("net_") and name in NO_NET:
                        row.append("host network")
                    elif v is None and name == NO_JOB and d[k + "_status"] == "ok":
                        row.append("no job running")
                    elif v is None and metric.startswith("disk_") and d[k + "_status"] == "ok":
                        row.append("no series")
                    elif v is None:
                        row.append("TODO: measure")
                        missing.add(f"{name} {metric} {k} in {w['name']}", d[k + "_query"], utc(w["end"]),
                                    "query failed" if d[k + "_status"] == "failed" else "no series")
                    else:
                        row.append(fmt(v, kind))
            rows.append(row)
        header = ["phase", "users"]
        for _, _, title in USAGE_KINDS:
            header += [f"{title} avg", f"{title} peak"]
        out += table(header, rows)
        out.append("")
    return out


def node_section(windows, results, cpus, node_cpus, missing, ls=LAPTOP):
    out = ["## Node: CPU, memory, disk, network", "",
           "Node container (the Minikube node, all pods and the Kubernetes services): source"
           " node-cpu-sampler.csv of run-loadtest.sh, the container's own cgroup files every 15 s"
           " (docker exec minikube: cpu.stat, cpu.max, memory.current, memory.stat). Prometheus has no"
           " series for it: kube-prometheus-stack drops cAdvisor series without a pod, so id=\"/\" does not"
           f" exist. CPU utilisation = CPU cores / {node_cpus:g} cores: the node container has no CPU quota"
           f" (Docker NanoCpus 0, cpu.max 'max', nr_periods 0), so it can use all {node_cpus:g} vCPUs of the VM. RAM ="
           " memory.current - inactive_file (the working set rule). Throttling = time the container waited"
           " because of a CPU quota; with cpu.max 'max' there is no quota (nr_periods stays 0)."
           " The VM values below come from node-exporter, which sees all CPUs of the VM."
           + (" Locust runs on carto-vm outside the Minikube container: the VM values (node-exporter) INCLUDE"
              " Locust; the node container values and the per-pod values do NOT (Locust's own CPU and RAM:"
              " section 'Load generator')." if ls["vm"] else ""), ""]
    rows = []
    cg = {w["name"]: node_cgroup(cpus, w) for w in windows}
    for label, key_a, key_p, kind in (("node container CPU (cores)", "cpu_avg", "cpu_peak", "cores"),
                                      ("node container RAM (MiB, memory.current - inactive_file)", "ram_avg",
                                       "ram_peak", "mib")):
        row = [label]
        for w in windows:
            c = cg[w["name"]]
            if not finite(c[key_a]):
                missing.add(f"node: {label} in {w['name']}", "node-cpu-sampler.csv (docker exec minikube sh -c"
                            " 'cat /sys/fs/cgroup/cpu.stat ...')", utc(w["end"]), f"{c['samples']} sampler rows")
            row.append(f"{fmt(c[key_a], kind)} / {fmt(c[key_p], kind)}"
                       + (f" ({c['peak_note']})" if key_a == "cpu_avg" and c["peak_note"] else ""))
        rows.append(row)
    rows.append([f"node container CPU utilisation (of {node_cpus:g} cores)"] + [
        f"{fmt(100 * cg[w['name']]['cpu_avg'] / node_cpus if finite(cg[w['name']]['cpu_avg']) else None, 'pct')} /"
        f" {fmt(100 * cg[w['name']]['cpu_peak'] / node_cpus if finite(cg[w['name']]['cpu_peak']) else None, 'pct')}"
        for w in windows])
    thr = ["node container throttled share of time (cpu.stat)"]
    for w in windows:
        c = cg[w["name"]]
        if not finite(c["thr"]):
            thr.append("TODO: measure")
            missing.add(f"node throttling in {w['name']}", "node-cpu-sampler.csv (cpu.stat throttled_usec)",
                        utc(w["end"]), "no sampler values")
        elif c["periods"] == 0:
            thr.append(f"{fmt(100 * c['thr'], 'pct')} (no CPU quota: cpu.max {c['cpu_max'] or 'not recorded'}, nr_periods +0)")
        else:
            thr.append(fmt(100 * c["thr"], "pct"))
    rows.append(thr)
    for label, q, kind in NODE_Q:
        row = [label]
        for w in windows:
            d = results[w["name"]]["node"][label]
            if not finite(d["avg"]):
                missing.add(f"node: {label} in {w['name']}", d["avg_query"], utc(w["end"]), d["avg_status"])
            row.append(f"{fmt(d['avg'], kind)} / {fmt(d['peak'], kind)}")
        rows.append(row)
    vm = ["VM CPUs seen by node-exporter"] + [fmt(results[w["name"]]["node_vm_cpus"], "int") for w in windows]
    rows.append(vm)
    out += table(["avg / peak"] + [f"{w['name']} ({w['users']})" for w in windows], rows)
    out += ["", "Disk per device (avg / peak):", ""]
    devices = sorted({dev for w in windows for d in results[w["name"]]["disk"].values() for dev in d["avg"]})
    rows = []
    for dev in devices:
        for label, _, kind in DISK_Q:
            row = [dev, label]
            for w in windows:
                d = results[w["name"]]["disk"][label]
                row.append(f"{fmt(d['avg'].get(dev), kind)} / {fmt(d['peak'].get(dev), kind)}")
            rows.append(row)
    if rows:
        out += table(["device", "value"] + [w["name"] for w in windows], rows)
    else:
        out.append("TODO: measure - no node_disk_* series (query: " + DISK_Q[0][1] + ")")
        missing.add("node disk per device", DISK_Q[0][1], utc(windows[-1]["end"]), "no series")
    out += ["", "Node network per device (avg / peak, KiB/s):", ""]
    devices = sorted({dev for w in windows for d in results[w["name"]]["nodenet"].values() for dev in d["avg"]})
    rows = []
    for dev in devices:
        for label, _ in NODE_NET_Q:
            row = [dev, label]
            for w in windows:
                d = results[w["name"]]["nodenet"][label]
                row.append(f"{fmt(d['avg'].get(dev), 'kibs')} / {fmt(d['peak'].get(dev), 'kibs')}")
            rows.append(row)
    out += table(["device", "value"] + [w["name"] for w in windows], rows) if rows else ["TODO: measure"]
    out.append("")
    return out


def db_section(windows, results, dbs, missing):
    out = ["## Database (PostgreSQL)", "",
           "From the exporter (role postgres_exporter, which gets no connection from 97 used connections on)"
           " and from the database sampler of run-loadtest.sh (ps in the postgres container every 15 s: works"
           " also when all connections are used; SQL values only when a connection is still possible).", ""]
    rows = []
    for label, _, kind in DB_Q:
        row = [label]
        for w in windows:
            d = results[w["name"]]["db"][label]
            if not finite(d["avg"]):
                missing.add(f"database: {label} in {w['name']}", d["avg_query"], utc(w["end"]), d["avg_status"])
            row.append(f"{fmt(d['avg'], kind)} / {fmt(d['peak'], kind)}")
        rows.append(row)
    rows.append(["cache hit ratio (blocks)"] + [fmt(results[w["name"]]["db_hit_ratio"], "ratio") for w in windows])
    rows.append(["database size at the end"] + [fmt(results[w["name"]]["db_size_end"], "bytes") for w in windows])
    for field, label in (("clients_total", "client connections (ps) avg / peak"),
                         ("clients_app", "backend connections (ps) avg / peak"),
                         ("clients_exporter", "exporter connections (ps) avg / peak")):
        row = [label]
        for w in windows:
            v = [num(r[field]) for _, r in rows_in(dbs, w["start"], w["end"]) if num(r.get(field)) is not None]
            row.append(f"{sum(v) / len(v):.1f} / {max(v):.0f}" if v else "TODO: measure")
        rows.append(row)
    for field, label in (("sessions", "new connections/s (pg_stat_database.sessions)"),
                         ("wal_bytes", "WAL bytes/s (pg_stat_wal)"),
                         ("xact_commit", "commits/s (SQL sampler)")):
        row = [label]
        for w in windows:
            s = [(t, r) for t, r in rows_in(dbs, w["start"], w["end"]) if r.get("psql_ok") == "1"]
            v = delta_rate(s, field)
            row.append(fmt(v, "ratio") if finite(v) else "TODO: measure")
            if not finite(v):
                missing.add(f"database: {label} in {w['name']}", "db-sampler.csv (psql)", utc(w["end"]),
                            "no SQL sample (no free connection, or sampler off)")
        rows.append(row)
    row = ["SQL sampler could connect (share of samples)"]
    for w in windows:
        s = rows_in(dbs, w["start"], w["end"])
        row.append(f"{100 * sum(1 for _, r in s if r.get('psql_ok') == '1') / len(s):.0f} %" if s else "TODO: measure")
    rows.append(row)
    out += table(["avg / peak"] + [f"{w['name']} ({w['users']})" for w in windows], rows)
    out.append("")
    return out


def access_totals(r):
    counts, _ = r["loki"]["count"]
    req_len, _ = r["loki"]["request_length"]
    body, _ = r["loki"]["body_bytes_sent"]
    n = sum(counts.values()) if counts is not None else None
    return n, (sum(req_len.values()) if req_len is not None else None), (sum(body.values()) if body is not None else None)


def user_rps(st):
    agg, can = st.get("Aggregated"), st.get(CANARY)
    if not agg:
        return None
    return (num(agg["rps"]) or 0) - (num(can["rps"]) or 0 if can else 0)


def external_section(windows, results, pstats, laptop, history, missing, ls=LAPTOP):
    src2 = ("" if ls["vm"] else " (2) Laptop network counters (WSL eth0): everything, incl. headers and TCP/IP;"
            " valid only while the laptop does nothing else.")
    out = ["## External traffic (client <-> ingress)", "",
           "Sources: (1) Locust: response body bytes of all requests (no request bytes, no headers)."
           f"{src2} (3) Ingress access log (Loki, upstreams sample-app-*): $request_length ="
           " request line + headers + body; $body_bytes_sent = response body only. (4) Ingress pod counters minus"
           " the upstream side (ESTIMATE, incl. TCP/IP; formula in docs/build-log.md). Bytes in the window."
           " Requests (Locust): idle and cooldown from the history in the server-side window; load steps"
           " from the Locust window, which is up to 5 s longer.", ""]
    rows = []
    for w in windows:
        r = results[w["name"]]
        st = stat_rows(pstats, w["name"])
        agg = st.get("Aggregated")
        loc_body = num(agg["total_bytes"]) if agg else None
        loc_req = num(agg["requests"]) if agg else None
        if w["kind"] != "load":
            loc_req = history_count(history, w["start"], w["end"])[0]
        s = rows_in(laptop, w["start"], w["end"])
        rx_key = next((k for k in (laptop[0].keys() if laptop else []) if k.startswith("net_rx")), None)
        tx_key = next((k for k in (laptop[0].keys() if laptop else []) if k.startswith("net_tx")), None)
        lap_rx = delta_rate(s, rx_key) * w["seconds"] if rx_key and finite(delta_rate(s, rx_key)) else None
        lap_tx = delta_rate(s, tx_key) * w["seconds"] if tx_key and finite(delta_rate(s, tx_key)) else None
        n, req_len, body = access_totals(r)
        ein, eout = r["ext"]["ext_in"]["avg"], r["ext"]["ext_out"]["avg"]
        row = [w["name"], w["users"], fmt(loc_req, "int"), fmt(n, "int"), fmt(loc_body, "bytes"),
               fmt(body, "bytes"), fmt(req_len, "bytes")]
        if not ls["vm"]:
            row += [fmt(lap_rx, "bytes"), fmt(lap_tx, "bytes")]
        rows.append(row + [fmt(ein * w["seconds"] if finite(ein) else None, "bytes"),
                           fmt(eout * w["seconds"] if finite(eout) else None, "bytes")])
        if n is None:
            missing.add(f"access log in {w['name']}", r["loki"]["count"][1], utc(w["end"]), "Loki query failed")
    out += table(["phase", "users", "requests (Locust)", "requests (access log)", "response bodies (Locust)",
                  "response bodies (access log)", "requests incl. headers (access log)"]
                 + ([] if ls["vm"] else ["laptop received", "laptop sent"])
                 + ["ingress in ESTIMATE", "ingress out ESTIMATE"], rows)
    out += ["", "Peak (highest 1-minute average) of the ingress ESTIMATE, KiB/s in / out:", ""]
    rows = [[w["name"], fmt(results[w["name"]]["ext"]["ext_in"]["peak"], "kibs"),
             fmt(results[w["name"]]["ext"]["ext_out"]["peak"], "kibs")] for w in windows]
    out += table(["phase", "in peak", "out peak"], rows)
    out += ["", "Per route (access log): requests, bytes and server time p95 (ingress $request_time, s):", ""]
    for w in windows:
        r = results[w["name"]]
        counts = r["loki"]["count"][0]
        if not counts:
            continue
        reql, body = r["loki"]["request_length"][0] or {}, r["loki"]["body_bytes_sent"][0] or {}
        p95, up95 = r["loki"]["p95_request_time"][0] or {}, r["loki"]["p95_upstream_time"][0] or {}
        paths = sorted({p for p, _ in counts})
        rows = []
        for p in paths:
            nreq = sum(v for (pp, _), v in counts.items() if pp == p)
            status = ", ".join(f"{s}: {v:.0f}" for (pp, s), v in sorted(counts.items()) if pp == p)
            rows.append([route_class(p), p, f"{nreq:.0f}", status, fmt(reql.get(p), "bytes"), fmt(body.get(p), "bytes"),
                         fmt(p95.get(p), "ratio"), fmt(up95.get(p), "ratio")])
        out += [f"**{w['name']}**", ""]
        out += table(["class", "path", "requests", "status codes", "request bytes", "body bytes", "p95 request_time",
                      "p95 upstream_response_time"], rows)
        out.append("")
    return out


def internal_section(windows, results, pstats, missing):
    out = ["## Internal traffic between services (for the data flow map)", "",
           "cAdvisor counts bytes per pod, not per pair. Pairs are derived (ESTIMATE): the exporter's share of"
           " the PostgreSQL traffic = the PostgreSQL rate in the idle phase; backend <-> PostgreSQL = PostgreSQL"
           " rate minus that share; ingress <-> backend = backend rate minus its PostgreSQL part. Average B/s"
           " and bytes per user request.", ""]
    idle = next((w for w in windows if w["kind"] == "idle"), None)

    def avg(w, metric, comp):
        return results[w["name"]]["usage"][metric]["avg"].get(comp) if w else None

    rows = []
    for w in windows:
        st = stat_rows(pstats, w["name"])
        rps = user_rps(st)
        pg_in0, pg_out0 = avg(idle, "net_in", "postgres"), avg(idle, "net_out", "postgres")
        pg_in, pg_out = avg(w, "net_in", "postgres"), avg(w, "net_out", "postgres")
        be_in, be_out = avg(w, "net_in", "backend"), avg(w, "net_out", "backend")
        b2p = pg_in - pg_in0 if finite(pg_in) and finite(pg_in0) else None
        p2b = pg_out - pg_out0 if finite(pg_out) and finite(pg_out0) else None
        pairs = [
            ("ingress -> frontend", avg(w, "net_in", "frontend")),
            ("frontend -> ingress", avg(w, "net_out", "frontend")),
            ("ingress -> backend", be_in - p2b if finite(be_in) and finite(p2b) else None),
            ("backend -> ingress", be_out - b2p if finite(be_out) and finite(b2p) else None),
            ("backend -> postgres", b2p),
            ("postgres -> backend", p2b),
            ("postgres <-> exporter (idle rate, in + out)", pg_in0 + pg_out0 if finite(pg_in0) and finite(pg_out0) else None),
            ("alloy -> loki (alloy out)", avg(w, "net_out", "alloy")),
            ("loki in (all)", avg(w, "net_in", "loki")),
            ("prometheus in (scrapes)", avg(w, "net_in", "prometheus")),
            ("coredns in / out", (avg(w, "net_in", "coredns") or 0) + (avg(w, "net_out", "coredns") or 0)
             if finite(avg(w, "net_in", "coredns")) else None),
        ]
        for label, v in pairs:
            per = v / rps if finite(v) and finite(rps) and rps > 0 else None
            rows.append([w["name"], label, fmt(v, "kibs"), fmt(per, "int") if w["kind"] == "load" else "-"])
    out += table(["phase", "flow", "avg KiB/s (ESTIMATE where derived)", "bytes per user request"], rows)
    out.append("")
    return out


def laptop_section(windows, laptop, pstats, results, log_text, missing):
    out = ["## Proof that the laptop and the network were not the limit", "",
           "Laptop: CPU of all cores and of each Locust process (sampler every 5 s). Client time against server"
           " time: Locust p95 against the ingress $request_time p95 of the same path; the difference is network"
           " plus client time. Flag: the canary difference grows above 2 x its idle value + 50 ms.", ""]
    warn = "CPU usage above" in log_text or "CPU usage threshold was exceeded" in log_text
    out.append(f"- Locust CPU warning in locust-log.txt: {'YES - the affected steps are not valid' if warn else 'none'}.")
    rows = []
    idle_diff = None
    for w in windows:
        s = [r for _, r in rows_in(laptop, w["start"], w["end"])]
        cpu = [num(r["cpu_total_pct"]) for r in s if num(r["cpu_total_pct"]) is not None]
        core = [num(r["cpu_max_core_pct"]) for r in s if num(r["cpu_max_core_pct"]) is not None]
        proc = [num(r["locust_proc_cpu_max_pct"]) for r in s if num(r["locust_proc_cpu_max_pct"]) is not None]
        mem = [num(r["mem_available_bytes"]) for r in s if num(r["mem_available_bytes"]) is not None]
        st = stat_rows(pstats, w["name"])
        p95s = results[w["name"]]["loki"]["p95_request_time"][0] or {}
        diffs = []
        for name, path in CLIENT_SERVER:
            c = num(st[name]["p95_ms"]) if name in st else None
            srv = p95s.get(path)
            diffs.append((name, c, srv * 1000 if finite(srv) else None))
        can = diffs[0]
        cdiff = can[1] - can[2] if finite(can[1]) and finite(can[2]) else None
        if w["kind"] == "idle":
            idle_diff = cdiff
        flag = ""
        if finite(cdiff) and finite(idle_diff) and w["kind"] == "load" and cdiff > max(2 * idle_diff, idle_diff + 50):
            flag = "FLAG: client or network delay grows"
        rows.append([w["name"], w["users"], f"{max(cpu):.0f} %" if cpu else "TODO: measure",
                     f"{max(core):.0f} %" if core else "TODO", f"{max(proc):.0f} %" if proc else "TODO",
                     fmt(min(mem), "bytes") if mem else "TODO",
                     " ; ".join(f"{n}: {fmt(c, 'ms')} / {fmt(sv, 'ms')}" for n, c, sv in diffs), flag])
    out += table(["phase", "users", "laptop CPU peak (all cores)", "busiest core", "busiest Locust process",
                  "RAM available min", "p95 client (incl. Wi-Fi) / server request_time ms", "flag"], rows)
    out.append("")
    return out


def avg_max(vals):
    vals = [v for v in vals if v is not None]
    return (sum(vals) / len(vals), max(vals)) if vals else (None, None)


def loadgen_section(windows, sampler, pstats, results, log_text, missing, ls=LAPTOP):
    """Old runs: the laptop proof. Runs on carto-vm: CPU and RAM of all Locust processes."""
    if not ls["vm"]:
        return laptop_section(windows, sampler, pstats, results, log_text, missing)
    out = ["## Load generator (Locust on carto-vm)", "",
           "Locust runs on carto-vm as user devops, outside the Minikube container (4 worker processes and the"
           " master). Its CPU and RAM are INCLUDED in the VM values of node-exporter (section 'Node': VM CPU busy,"
           " VM RAM used), and NOT included in the per-pod values or in the node container's cgroup values."
           " Source: loadgen-sampler.csv, every 5 s (psutil). CPU in cores (1.000 = one full core); the busiest"
           " process in % of one core (a Locust process uses one core at most; the stop rule is above 90 % for"
           " 2 min). RAM = resident memory (RSS). Average and peak of the 5 s samples (the peak is one 5 s value,"
           " not a 1-minute average). Client time against server time: Locust p95 against the ingress"
           " $request_time p95 of the same path; the difference is the time in Locust and the VM nginx forwarder."
           " Flag: the canary difference grows above 2 x its idle value + 50 ms.", ""]
    warn = "CPU usage above" in log_text or "CPU usage threshold was exceeded" in log_text
    out.append(f"- Locust CPU warning in locust-log.txt: {'YES - the affected steps are not valid' if warn else 'none'}.")
    rows, idle_diff = [], None
    for w in windows:
        s = [r for _, r in rows_in(sampler, w["start"], w["end"])]
        if not s:
            missing.add(f"Locust processes in {w['name']}", "loadgen-sampler.csv", utc(w["end"]), "no sampler rows")
        procs = [num(r.get("locust_procs")) for r in s]
        cpu_a, cpu_p = avg_max([num(r.get("locust_cpu_sum_pct")) for r in s])
        _, busy_p = avg_max([num(r.get("locust_cpu_max_pct")) for r in s])
        rss_a, rss_p = avg_max([num(r.get("locust_rss_sum_bytes")) for r in s])
        _, rss1_p = avg_max([num(r.get("locust_rss_max_bytes")) for r in s])
        host_a, host_p = avg_max([num(r.get("host_cpu_total_pct")) for r in s])
        diffs, flag, cdiff = client_server(w, pstats, results), "", None
        can = diffs[0]
        cdiff = can[1] - can[2] if finite(can[1]) and finite(can[2]) else None
        if w["kind"] == "idle":
            idle_diff = cdiff
        if finite(cdiff) and finite(idle_diff) and w["kind"] == "load" and cdiff > max(2 * idle_diff, idle_diff + 50):
            flag = "FLAG: Locust or forwarder delay grows"
        rows.append([w["name"], w["users"], fmt(max((p for p in procs if p is not None), default=None), "int"),
                     f"{fmt(cpu_a / 100 if finite(cpu_a) else None, 'cores')} / {fmt(cpu_p / 100 if finite(cpu_p) else None, 'cores')}",
                     f"{fmt(busy_p, 'int')} %" if finite(busy_p) else "TODO: measure",
                     f"{fmt(rss_a, 'mib')} / {fmt(rss_p, 'mib')}", fmt(rss1_p, "mib"),
                     f"{fmt(host_a, 'int')} / {fmt(host_p, 'int')} %" if finite(host_a) else "TODO: measure",
                     " ; ".join(f"{n}: {fmt(c, 'ms')} / {fmt(sv, 'ms')}" for n, c, sv in diffs), flag])
    out += table(["phase", "users", "Locust processes", "CPU all Locust processes avg / peak (cores)",
                  "busiest Locust process peak (% of one core)", "RSS all Locust processes avg / peak (MiB)",
                  "busiest process RSS peak (MiB)", "VM CPU all cores avg / peak (incl. app and Locust)",
                  "p95 client / server request_time ms", "flag"], rows)
    out.append("")
    return out


def client_server(w, pstats, results):
    """[(Locust name, client p95 ms, server request_time p95 ms)] for the paths in CLIENT_SERVER."""
    st = stat_rows(pstats, w["name"])
    p95s = results[w["name"]]["loki"]["p95_request_time"][0] or {}
    out = []
    for name, path in CLIENT_SERVER:
        c = num(st[name]["p95_ms"]) if name in st else None
        srv = p95s.get(path)
        out.append((name, c, srv * 1000 if finite(srv) else None))
    return out


def falsifier_section(windows, results, argo, missing):
    out = ["## Checks: what could falsify the result", ""]
    rows = []
    for w in windows:
        r = results[w["name"]]
        other, q = r["loki"]["other_upstreams"]
        other_txt = "TODO: measure" if other is None else (", ".join(f"{k}: {v:.0f}" for k, v in sorted(other.items())) or "0")
        inc = r["inc"]
        rows.append([w["name"], other_txt,
                     "TODO: measure" if r["ci_pods"] is None else f"{r['ci_pods']:.0f}",
                     ", ".join(r["scrape_down"]) if r["scrape_down"] else ("TODO: measure" if r["scrape_down"] is None else "none"),
                     fmt(inc["Prometheus compactions"][0], "int"),
                     fmt(inc["Loki discarded samples (rejected logs)"][0], "int"),
                     fmt(inc["Alloy dropped log entries"][0], "int")])
    out += table(["phase", "access log lines of other upstreams (browser use of Grafana, Prometheus, ArgoCD)",
                  "CI job pods", "scrape targets down at some time", "Prometheus compactions",
                  "Loki rejected samples", "Alloy dropped entries"], rows)
    if argo is None:
        out.append("\n- ArgoCD sync during the run: TODO: measure (kubectl get application sample-app -n argocd"
                   " -o jsonpath='{.status.operationState.startedAt}')")
    else:
        out.append(f"\n- ArgoCD last operation started {argo['last_started']} UTC:"
                   f" {'INSIDE the run - check the affected phase' if argo['in_run'] else 'before the run, so no sync during the run'}.")
    out.append("- 'TODO: measure' for Loki rejected samples or Alloy dropped entries means: the counter has no"
               " series yet (nothing was ever rejected or dropped), or the query failed (see collected-queries.json).")
    out.append("")
    return out


def growth_section(windows, results, pstats, dbs, inputs, disk, loki_run_inc, loki_run_q, missing):
    out = ["## Growth rates and monthly volumes (ESTIMATE)", "",
           "Measured rates of the load steps, scaled with the assumptions in loadtest/growth-inputs.toml"
           " (marked ESTIMATE). Rates are averages over the phase window. Uncompressed log bytes ="
           " Loki bytes_over_time (the log line text).", ""]
    rates = {}
    for w in windows:
        if w["kind"] != "load" or w["partial"]:
            continue
        r = results[w["name"]]
        st = stat_rows(pstats, w["name"])
        secs = w["seconds"]
        lb = r["loki"]["log_bytes"][0]
        n, req_len, body = access_totals(r)
        s = [(t, x) for t, x in rows_in(dbs, w["start"], w["end"]) if x.get("psql_ok") == "1"]
        login = st.get("api login")
        rates[w["users"]] = {
            "user_rps": user_rps(st),
            "logins": num(login["rps"]) if login else None,
            "ext_out": body / secs if finite(body) else None,
            "ext_in": req_len / secs if finite(req_len) else None,
            "log_app": (lb or {}).get("sample-app", None) / secs if lb and finite(lb.get("sample-app")) else None,
            "log_other": sum(v for k, v in lb.items() if k != "sample-app") / secs if lb else None,
            "loki_in": r["mon"]["Loki bytes received/s (uncompressed)"]["avg"],
            "samples": r["mon"]["Prometheus samples appended/s"]["avg"],
            "wal": delta_rate(s, "wal_bytes"),
        }
    rows = []
    for users, v in sorted(rates.items()):
        rps = v["user_rps"]
        rows.append([users, fmt(rps, "ratio"),
                     fmt(v["log_app"] / rps if finite(v["log_app"]) and finite(rps) and rps else None, "int"),
                     fmt(v["log_other"] / rps if finite(v["log_other"]) and finite(rps) and rps else None, "int"),
                     fmt(v["ext_out"] / rps if finite(v["ext_out"]) and finite(rps) and rps else None, "int"),
                     fmt(v["log_app"] / users if finite(v["log_app"]) else None, "ratio"),
                     fmt(v["samples"], "int"), fmt(v["wal"], "ratio")])
    out += ["Measured per step:", ""]
    out += table(["users", "user requests/s", "sample-app log bytes per request", "other log bytes per request",
                  "response body bytes per request", "sample-app log bytes/s per user", "Prometheus samples/s",
                  "WAL bytes/s"], rows)
    out.append("")
    extra = []
    # Loki compression: stored bytes (volume growth after the flush) / received bytes in the run
    def loki_vol(d):
        if not d:
            return None
        vals = [v for p, v in d["volumes"].items() if "loki" in p]
        return sum(vals) if vals else None
    v0, v2 = loki_vol(disk.get("start")), loki_vol(disk.get("later"))
    if finite(v0) and finite(v2) and finite(loki_run_inc) and loki_run_inc > 0:
        ratio = (v2 - v0) / loki_run_inc
        extra.append(f"- Loki stored / received (ESTIMATE): ({fmt(v2, 'bytes')} - {fmt(v0, 'bytes')}) /"
                     f" {fmt(loki_run_inc, 'bytes')} = {ratio:.3f}. Multiply the uncompressed log volumes above"
                     " by this ratio for the stored size.")
    else:
        extra.append("- Loki stored / received: TODO: measure - run `bash scripts/run-loadtest.sh --disk-later"
                     " <run dir>` at least 2 h after the run, then collect again.")
        missing.add("Loki compression ratio", loki_run_q, "after the run", "disk-later.txt missing")
    acc_file = latest("loadtest-accounts-*.json")
    if acc_file:
        sizes = json.load(open(acc_file)).get("users_table", {})
        row, email = sizes.get("avg_row_bytes"), sizes.get("avg_email_bytes")
        if finite(row) and finite(email):
            heap = row + 4
            pkey = 16 + 4
            ekey = 8 + 8 * math.ceil(email / 8) + 4
            per = heap + pkey + ekey
            n_month = inputs["assumptions"]["new_accounts_per_month"]
            extra.append(f"- Database growth per account (ESTIMATE, {os.path.basename(acc_file)}): row {row:.1f} B"
                         f" + 4 B line pointer = {heap:.1f} B; primary key entry 16 + 4 = {pkey} B; email index entry"
                         f" 8 + {8 * math.ceil(email / 8)} + 4 = {ekey} B; total {per:.1f} B. Page and fill overhead"
                         " are not included.")
            extra.append(f"- Database growth per month (ESTIMATE): {n_month} accounts x {per:.1f} B ="
                         f" {fmt(n_month * per, 'bytes')}; per year {fmt(12 * n_month * per, 'bytes')}.")
        else:
            extra.append("- Database growth per account: TODO: measure (no users_table sizes in " + os.path.basename(acc_file) + ")")
    else:
        extra.append("- Database growth per account: TODO: measure (run scripts/loadtest-create-accounts.py)")
    out += growth_block(inputs, rates, missing, extra)
    out.append("")
    return out


# --- mode: ci-jobs ----------------------------------------------------------------------------
# The two measured pipeline runs (docs/measurements/cicd-traffic-*.txt) and the pod of each
# job, matched by value in the "Correction" sections of those files.
CI_RUNS = [
    ("cold", "2026-12-26 10:56:34", "2026-12-26 11:04:13", "cicd-traffic-20261226T105634Z-cold-pipeline.txt",
     {"8thvhgvx": "lint-chart", "ozaqbpbn": "build-backend", "nesk441s": "build-frontend", "kvlh4qr7": "update-image-tags"}),
    ("warm", "2026-12-26 20:10:58", "2026-12-26 20:16:00", "cicd-traffic-20261226T201058Z-warm-redeploy.txt",
     {"k32qj5ta": "lint-chart", "47eh6zfu": "build-backend", "dbbb8ulm": "build-frontend", "v68lbeom": "update-image-tags"}),
]
JOB_ORDER = ["lint-chart", "build-backend", "build-frontend", "update-image-tags"]
WARM_DURATIONS = [19, 23, 19, 12]       # runner page, in start order (docs/build-log.md)


def mode_ci_jobs(cold_durations):
    src = Sources("")
    lines = ["CI job pods - CPU and RAM per job, from Prometheus (data of 2026-12-26, retention 30 days)",
             f"Collected: {utc(time.time())} UTC. Users: 0 (no load test). Namespace gitlab-runner-jobs.",
             "Method: raw samples (every 15 s) of container_cpu_usage_seconds_total and",
             "container_memory_working_set_bytes per pod and container. The CPU counter of a new",
             "container starts at 0, so its last sample = CPU seconds used up to that sample (the last",
             "seconds after it are missing: a lower limit). Average cores = CPU seconds / job duration",
             "(GitLab). Peak cores = the highest rate between two samples (needs 2 samples).", ""]
    durations = {"warm": dict(zip(JOB_ORDER, WARM_DURATIONS)),
                 "cold": dict(zip(JOB_ORDER, cold_durations)) if cold_durations else {}}
    for label, start_t, end_t, source, pods in CI_RUNS:
        start, end = parse_utc(start_t), parse_utc(end_t)
        at = end + 120
        rng = int(at - start) + 60
        sel = 'namespace="gitlab-runner-jobs",container!="",container!="POD"'
        cpu = src.prom(f"container_cpu_usage_seconds_total{{{sel}}}[{rng}s]", at)
        mem = src.prom(f"container_memory_working_set_bytes{{{sel}}}[{rng}s]", at)
        lines += [f"=== {label} run {start_t} -> {end_t} UTC (source {source})"]
        if cpu is None or mem is None:
            lines.append("  TODO: measure - Prometheus query failed (see the error above), query: "
                         f"container_cpu_usage_seconds_total{{{sel}}}[{rng}s] at {utc(at)}")
            continue
        per = {}
        for lab, vals in cpu:
            key = (lab.get("pod", "?"), lab.get("container", "?"))
            if vals and (key not in per or len(vals) > len(per[key]["cpu"])):
                per.setdefault(key, {})["cpu"] = vals
        for lab, vals in mem:
            key = (lab.get("pod", "?"), lab.get("container", "?"))
            if vals:
                per.setdefault(key, {})["mem"] = vals
        if not per:
            lines.append("  TODO: measure - no samples (Prometheus keeps 30 days; is the data still there?)")
            continue
        jobs = {}
        for (pod, ctr), d in sorted(per.items()):
            job = next((j for suf, j in pods.items() if pod.endswith(suf)), f"unknown pod {pod}")
            c = d.get("cpu", [])
            m = d.get("mem", [])
            cpu_s = c[-1][1] if c else None
            peak = max(((b[1] - a[1]) / (b[0] - a[0]) for a, b in zip(c, c[1:]) if b[0] > a[0]), default=None)
            mavg = sum(v for _, v in m) / len(m) if m else None
            mpeak = max((v for _, v in m), default=None)
            j = jobs.setdefault(job, {"cpu_s": 0.0, "mem_peak": 0.0, "rows": [], "first": None})
            if finite(cpu_s):
                j["cpu_s"] += cpu_s
            if finite(mpeak):
                j["mem_peak"] += mpeak
            first = c[0][0] if c else None
            j["first"] = first if j["first"] is None or (first and first < j["first"]) else j["first"]
            j["rows"].append(f"    {ctr:<10} samples {len(c):>2}  CPU {fmt(cpu_s, 'ratio')} s"
                             f"  peak {fmt(peak, 'cores') if finite(peak) else 'TODO: measure (fewer than 2 samples)'} cores"
                             f"  RAM avg {fmt(mavg, 'mib')} MiB  peak {fmt(mpeak, 'mib')} MiB")
        for job in sorted(jobs, key=lambda k: jobs[k]["first"] or 0):
            j = jobs[job]
            dur = durations[label].get(job)
            avg = f"{j['cpu_s']:.3f} s / {dur} s = {j['cpu_s'] / dur:.3f} cores" if dur else \
                "TODO: measure (job duration: read it on the GitLab job page)"
            lines.append(f"  {job}: CPU {j['cpu_s']:.3f} s (all containers); average {avg};"
                         f" RAM peak (sum of the containers' peaks) {fmt(j['mem_peak'], 'mib')} MiB")
            lines += j["rows"]
        lines.append("")
    stamp = dt.datetime.now(dt.timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    path = os.path.join(MEAS, f"ci-job-usage-{stamp}.txt")
    os.makedirs(MEAS, exist_ok=True)
    with open(path, "w") as f:
        f.write("\n".join(lines) + "\n")
    print("\n".join(lines))
    print(f"Written: {os.path.relpath(path, ROOT)}")


def main():
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    sub = ap.add_subparsers(dest="mode", required=True)
    r = sub.add_parser("run")
    r.add_argument("run_dir")
    c = sub.add_parser("ci-jobs")
    c.add_argument("--cold-durations", default="", help="L,B,F,U seconds of the cold run's jobs")
    a = ap.parse_args()
    if a.mode == "run":
        mode_run(a.run_dir)
    else:
        cold = [int(x) for x in a.cold_durations.split(",")] if a.cold_durations else []
        if cold and len(cold) != 4:
            die("--cold-durations needs 4 values: lint-chart,build-backend,build-frontend,update-image-tags")
        mode_ci_jobs(cold)


if __name__ == "__main__":
    main()
