#!/usr/bin/env python3
"""measure-cicd-traffic.py - network traffic of ONE pipeline run and ONE deployment.

Runs on the WSL laptop (needs kubectl and the Prometheus Ingress; mode
"code-change-estimate" also needs ssh to carto-vm and crane):

  python3 scripts/measure-cicd-traffic.py run LABEL
      1. Notes the start time.
      2. You start the run (push or "Run pipeline" in GitLab, or the kubectl
         apply that turns on automated sync). Keep the ArgoCD UI closed: its
         traffic goes through the VM and would be counted. The GitLab UI
         talks to gitlab.com only, so it is not in the VM counters.
      3. You press Enter when "kubectl wait" reports the Application
         Synced and Healthy (or when the pipeline is finished, if nothing
         deploys). The wait commands are in docs/build-log.md.
      4. Prints the result and writes docs/measurements/cicd-traffic-<time>-<LABEL>.txt
      LABEL examples: cold-pipeline, cold-deploy, warm-redeploy

  python3 scripts/measure-cicd-traffic.py code-change-estimate
      ESTIMATE of a normal code change, from the image manifests on the node:
      the compressed size of only the layers that a code change replaces.
      Writes docs/measurements/code-change-estimate-<time>.txt

During a run, keep Grafana, Prometheus and the ArgoCD UI closed: they pass
through the node's network and would mix into the node numbers. The script
itself talks to Prometheus and kubectl only after the run.

How a window is measured: Prometheus stores one sample every scrape
interval (15 s). A short window (a 14 s sync) can lie between two samples,
so an instant query at its start and end reads the SAME sample and shows 0.
This script reads the raw samples instead and uses, per series, the last
sample at or before the start and the first sample at or after the end. The
printed "real window" is the time between these samples: it is always a bit
longer than the event and contains it completely.
Pipeline part and deployment part share one boundary sample (the last one
before the sync start), so no byte is counted in both parts. If a job pod
was still running after that sample, the output says that the two parts
cannot be separated safely.

Sources (and what each one includes) are written into the result file.
Nothing is guessed: a missing value is printed as "TODO: measure", never 0.
Safe to run again: every run writes a new file.
"""

import datetime as dt
import json
import os
import re
import shutil
import subprocess
import sys
import time
import urllib.parse
import urllib.request

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
OUT_DIR = os.path.join(ROOT, "docs", "measurements")
PROM_URL = os.environ.get("PROM_URL", "http://prometheus.192.168.0.122.nip.io")
# Network device of the Minikube node as node-exporter reports it (check with
# the query in the error message if it differs)
NODE_DEVICE = os.environ.get("NODE_DEVICE", "eth0")
BASELINE_MIN = 10          # baseline = average rate in the 10 minutes before the start
# Quiet check before the start: the 10 min rate is compared with the 5 min and
# 2 min rates. "Not quiet" = the highest is more than 2 x the lowest AND more
# than 2 KiB/s above it (the idle node sends and receives about 1 KiB/s).
QUIET_RATIO = 2.0
QUIET_ABS_BPS = 2048
SAMPLE_PAD_S = 300         # how far before the start to look for the last sample
SCRAPE_GRACE_S = int(os.environ.get("SCRAPE_GRACE_S", "45"))  # wait for the last scrape (15 s) and cAdvisor's update
VM = "carto-vm"
JOB_NS = "gitlab-runner-jobs"
RUNNER_NS = "gitlab-runner"
ARGOCD_NS = "argocd"
APP_NS = "sample-app"
PULL_NAMESPACES = (JOB_NS, RUNNER_NS, ARGOCD_NS, APP_NS)


# --- helpers ---------------------------------------------------------------------------
def die(msg):
    print(f"ERROR: {msg}", file=sys.stderr)
    sys.exit(1)


def utc(ts):
    return dt.datetime.fromtimestamp(ts, dt.timezone.utc).strftime("%Y-%m-%d %H:%M:%S UTC")


def parse_time(text):
    """Kubernetes / ArgoCD time (RFC 3339) -> unix seconds."""
    return dt.datetime.fromisoformat(text.replace("Z", "+00:00")).timestamp()


def human(n):
    if n is None:
        return "TODO: measure"
    sign = "-" if n < 0 else ""
    v = abs(float(n))
    for unit in ("B", "KiB", "MiB", "GiB"):
        if v < 1024 or unit == "GiB":
            return f"{sign}{v:.1f} {unit}" if unit != "B" else f"{sign}{v:.0f} B"
        v /= 1024
    return f"{n} B"


def prom(query, at):
    """Instant query at a given time. Returns the result list, or None on an error."""
    url = PROM_URL + "/api/v1/query?" + urllib.parse.urlencode({"query": query, "time": f"{at:.3f}"})
    try:
        with urllib.request.urlopen(url, timeout=30) as r:
            body = json.load(r)
    except (OSError, ValueError):
        return None
    if body.get("status") != "success":
        return None
    return body["data"]["result"]


def prom_scalar(query, at):
    """One number (sum of the result), or None when there is no data."""
    res = prom(query, at)
    if not res:
        return None
    try:
        return sum(float(s["value"][1]) for s in res)
    except (KeyError, ValueError):
        return None


def kubectl_json(*args):
    r = subprocess.run(["kubectl", *args, "-o", "json"], capture_output=True, text=True)
    if r.returncode != 0:
        return None
    return json.loads(r.stdout)


def prom_matrix(selector, at, range_s):
    """Raw samples of every series of `selector` in (at - range_s, at].
    Returns [(labels, [(time, value), ...]), ...], or None on an error."""
    res = prom(f"{selector}[{int(range_s)}s]", at)
    if res is None:
        return None
    out = []
    for s in res:
        vals = [(float(t), float(v)) for t, v in s.get("values", [])]
        if vals:
            out.append((s.get("metric", {}), vals))
    return out


def increase(vals):
    """Bytes between the first and the last sample of `vals`. A counter that
    goes down was reset (new container), so the new value is added."""
    total = 0.0
    for (_, a), (_, b) in zip(vals, vals[1:]):
        total += b - a if b >= a else b
    return total


def pick(vals, t, side):
    """Index of the last sample at or before t (side "before") or of the first
    sample at or after t (side "after"); None if there is none."""
    if side == "before":
        idx = [i for i, (ts, _) in enumerate(vals) if ts <= t]
        return idx[-1] if idx else None
    idx = [i for i, (ts, _) in enumerate(vals) if ts >= t]
    return idx[0] if idx else None


class Measure:
    """Bytes of one counter group in one window, with the real sample times."""
    def __init__(self, value, ts_a, ts_b, notes):
        self.value, self.ts_a, self.ts_b, self.notes = value, ts_a, ts_b, notes


def measure(series, start, end, group_by, start_side="before", end_side="after"):
    """Counter increase of `series` (from prom_matrix) between the sample picked
    at `start` and the sample picked at `end`, per series. Series with the same
    `group_by` labels are duplicates (cAdvisor): the largest one counts. The
    groups are summed. Returns a Measure with value None when there is no new
    sample in the window (never 0 in that case)."""
    if series is None:
        return Measure(None, None, None, ["Prometheus query failed"])
    groups, notes, ts_a, ts_b = {}, [], [], []
    for labels, vals in series:
        name = labels.get("pod") or labels.get("instance") or "?"
        if pick(vals, start, start_side) is None:
            first = pick(vals, start, "after")
            if first is None:
                continue          # no sample after the start at all
            # The series starts inside the window (new pod): its counter started at 0.
            vals = [(vals[first][0], 0.0)] + vals[first:]
            new_series = True
        else:
            new_series = False
        i = pick(vals, start, start_side)
        j = pick(vals, end, end_side)
        if j is None:
            # No sample at or after the end: the pod is gone, or the last scrape
            # is not there yet. Use its last sample and say so.
            j = len(vals) - 1
            if vals[j][0] <= start:
                continue
            notes.append(f"{name}: no sample at or after the end (pod gone or not yet "
                         "scraped): the last seconds are missing")
        if i is None or j <= i:
            continue              # the same sample at both ends: no new sample
        if new_series:
            notes.append(f"{name}: starts inside the window, counted from 0")
        inc = increase(vals[i:j + 1])
        key = tuple(labels.get(k, "") for k in group_by)
        if key not in groups or inc > groups[key]:
            groups[key] = inc
        ts_a.append(vals[i][0])
        ts_b.append(vals[j][0])
    if not groups:
        return Measure(None, None, None, notes + ["no new sample in the window"])
    return Measure(sum(groups.values()), min(ts_a), max(ts_b), notes)


def scrape_interval(series):
    """Median time between two samples of the first series (measured, not assumed)."""
    for _, vals in series or []:
        gaps = sorted(b[0] - a[0] for a, b in zip(vals, vals[1:]))
        if gaps:
            return gaps[len(gaps) // 2]
    return None


# --- traffic sources -------------------------------------------------------------------
def node_query(direction):
    metric = "node_network_receive_bytes_total" if direction == "rx" else "node_network_transmit_bytes_total"
    return f'sum({metric}{{device="{NODE_DEVICE}"}})'


def job_pods(start, end):
    """Last scraped counter of every job pod that existed in the window.
    A job pod's counters start at 0, so the last value is its total (minus the
    last seconds after the last scrape)."""
    rng = int(end - start) + 1
    out = {}
    for d, metric in (("rx", "container_network_receive_bytes_total"),
                      ("tx", "container_network_transmit_bytes_total")):
        q = (f'max by (pod) (max_over_time({metric}{{namespace="{JOB_NS}",'
             f'interface!="lo"}}[{rng}s]))')
        for s in prom(q, end) or []:
            out.setdefault(s["metric"].get("pod", "?"), {})[d] = float(s["value"][1])
    return out


PULLED_RE = re.compile(r'Successfully pulled image "([^"]+)" in (.+?)\. Image size: (\d+) bytes')
PRESENT_RE = re.compile(r'image "([^"]+)" already present on machine', re.IGNORECASE)


def pull_events(start, end):
    """kubelet "Pulled" events in the window, one row per event.
    Kubernetes keeps events for 1 hour."""
    ev = kubectl_json("get", "events", "-A", "--field-selector", "reason=Pulled")
    rows = []
    for e in (ev or {}).get("items", []):
        ns = e["metadata"].get("namespace")
        if ns not in PULL_NAMESPACES:
            continue
        stamp = e.get("lastTimestamp") or e.get("eventTime") or e["metadata"].get("creationTimestamp")
        if not stamp or not (start - 5 <= parse_time(stamp) <= end + 5):
            continue
        msg = e.get("message", "")
        m = PULLED_RE.search(msg)
        if m:
            rows.append((ns, m.group(1), int(m.group(3)), m.group(2)))
            continue
        m = PRESENT_RE.search(msg)
        if m:
            rows.append((ns, m.group(1), 0, "already present on the node"))
    return rows


def pulls_per_image(rows):
    """Each image is counted ONCE. After the first pull its layers stay in
    containerd's store on the single node; a later "Successfully pulled" of the
    same image (about 1 s) only fetches the manifest again.
    Returns [(image, size, events, pulled, present, namespaces, durations)]."""
    per = {}
    for ns, image, size, took in rows:
        e = per.setdefault(image, {"size": 0, "events": 0, "pulled": 0, "present": 0,
                                   "ns": set(), "took": []})
        e["events"] += 1
        e["ns"].add(ns)
        if size > 0:
            e["pulled"] += 1
            e["size"] = max(e["size"], size)
            e["took"].append(took.split(" (")[0])
        else:
            e["present"] += 1
    return [(img, e["size"], e["events"], e["pulled"], e["present"], sorted(e["ns"]), e["took"])
            for img, e in sorted(per.items())]


def deploy_window(t0, t1):
    """Start and end of the ArgoCD deployment inside [t0, t1], or None.
    Start: the sync operation's startedAt. End: the last new backend/frontend
    pod that became Ready (or the operation's finishedAt)."""
    app = kubectl_json("get", "application", "sample-app", "-n", ARGOCD_NS)
    op = ((app or {}).get("status") or {}).get("operationState") or {}
    if not op.get("startedAt"):
        return None
    td0 = parse_time(op["startedAt"])
    if not (t0 <= td0 <= t1):
        return None
    td1 = parse_time(op["finishedAt"]) if op.get("finishedAt") else t1
    pods = kubectl_json("get", "pods", "-n", APP_NS) or {}
    for p in pods.get("items", []):
        if p["metadata"].get("labels", {}).get("app.kubernetes.io/name") not in ("backend", "frontend"):
            continue
        if parse_time(p["metadata"]["creationTimestamp"]) < td0:
            continue
        for c in (p.get("status") or {}).get("conditions", []):
            if c.get("type") == "Ready" and c.get("status") == "True":
                td1 = max(td1, parse_time(c["lastTransitionTime"]))
    return td0, min(td1, t1), op.get("phase"), (op.get("syncResult") or {}).get("revision")


# --- mode: run -------------------------------------------------------------------------
NODE_GROUP = ("instance", "device")
POD_GROUP = ("pod", "interface")
POD_SOURCES = (("runner manager", RUNNER_NS, "gitlab-runner-.*"),
               ("ArgoCD (all pods)", ARGOCD_NS, ".*"),
               ("ArgoCD repo-server", ARGOCD_NS, "argocd-repo-server-.*"))


def node_selector(direction):
    metric = "node_network_receive_bytes_total" if direction == "rx" else "node_network_transmit_bytes_total"
    return f'{metric}{{device="{NODE_DEVICE}"}}'


def pod_selector(direction, namespace, pod_re):
    metric = ("container_network_receive_bytes_total" if direction == "rx"
              else "container_network_transmit_bytes_total")
    return f'{metric}{{namespace="{namespace}",pod=~"{pod_re}",interface!="lo"}}'


def fetch_all(read_at, t0):
    """All raw samples needed, read once after the run."""
    rng = read_at - t0 + SAMPLE_PAD_S
    data = {}
    for d in ("rx", "tx"):
        data[("node", d)] = prom_matrix(node_selector(d), read_at, rng)
        for label, ns, pod_re in POD_SOURCES:
            data[(label, d)] = prom_matrix(pod_selector(d, ns, pod_re), read_at, rng)
    data["jobs"] = prom_matrix(f'container_network_receive_bytes_total{{namespace="{JOB_NS}",'
                               'interface!="lo"}', read_at, rng)
    return data


def fmt_window(m):
    if m.ts_a is None:
        return "no samples"
    return f"{utc(m.ts_a)} -> {utc(m.ts_b)} ({m.ts_b - m.ts_a:.0f} s between the samples)"


def window_report(name, start, end, baseline, data, start_side="before", end_side="after"):
    lines = [f"--- {name}: event {utc(start)} -> {utc(end)} ({end - start:.0f} s)"]
    for d in ("rx", "tx"):
        word = "received" if d == "rx" else "sent"
        m = measure(data[("node", d)], start, end, NODE_GROUP, start_side, end_side)
        if d == "rx":
            lines.append(f"  real window (node samples): {fmt_window(m)}")
        lines.append(f"  node {NODE_DEVICE} {word}: {human(m.value)}"
                     f"   (counter increase between the samples, series: {node_selector(d)})")
        for n in m.notes:
            lines.append(f"    note: {n}")
        if m.value is not None and baseline[d] is not None:
            secs = m.ts_b - m.ts_a
            base = baseline[d] * secs
            lines.append(f"    ESTIMATE without baseline: {human(m.value)} - {human(base)}"
                         f" ({baseline[d]:.1f} B/s x {secs:.0f} s) = {human(m.value - base)}")
        else:
            lines.append("    ESTIMATE without baseline: TODO: measure (no node value or no baseline)")
    for label, ns, pod_re in POD_SOURCES:
        rx = measure(data[(label, "rx")], start, end, POD_GROUP, start_side, end_side)
        tx = measure(data[(label, "tx")], start, end, POD_GROUP, start_side, end_side)
        lines.append(f"  {label}: received {human(rx.value)}, sent {human(tx.value)}"
                     f"   (real window {fmt_window(rx)})")
        for n in sorted(set(rx.notes + tx.notes)):
            lines.append(f"    note: {n}")
    return lines


def boundary_check(data, td0, interval):
    """The split sample is each series' last sample at or before the sync start.
    Pipeline traffic after it would land in the deployment part. A job pod
    whose last sample is less than one scrape interval before the split sample
    (or after it) may have sent traffic after the split."""
    node = data[("node", "rx")] or []
    split = [vals[pick(vals, td0, "before")][0] for _, vals in node
             if pick(vals, td0, "before") is not None]
    if not split or interval is None:
        return ["  Separation: cannot be checked (no node sample before the sync start)."
                " The two parts may overlap."]
    split_ts = min(split)
    late = []
    for labels, vals in data["jobs"] or []:
        last = vals[-1][0]
        if last + interval > split_ts:
            late.append(f"{labels.get('pod', '?')} (last sample {utc(last)})")
    lines = [f"  Split sample: {utc(split_ts)} (last node sample at or before the sync start;"
             f" scrape interval {interval:.0f} s)."]
    if late:
        lines.append("  Separation NOT SAFE: these job pods were still running within one scrape")
        lines.append("  interval of the split sample, so part of their traffic can be in the")
        lines.append("  deployment part: " + ", ".join(sorted(set(late))))
        lines.append("  Use the sum of both parts, or the exact NETWORK-COUNTERS lines of the jobs.")
    else:
        lines.append("  Separation safe: no job pod was running after the split sample.")
    return lines


def quiet_check(now):
    """Rates in the last 10, 5 and 2 minutes before the start, and a warning text
    (None when quiet)."""
    rates = {}
    for d in ("rx", "tx"):
        metric = "node_network_receive_bytes_total" if d == "rx" else "node_network_transmit_bytes_total"
        for mins in (BASELINE_MIN, 5, 2):
            rates[(d, mins)] = prom_scalar(f'sum(rate({metric}{{device="{NODE_DEVICE}"}}[{mins}m]))', now)
    problems = []
    for d in ("rx", "tx"):
        vals = [rates[(d, m)] for m in (BASELINE_MIN, 5, 2)]
        if None in vals:
            problems.append(f"{d}: a rate is missing (TODO: measure)")
            continue
        hi, lo = max(vals), min(vals)
        if hi > QUIET_RATIO * max(lo, 1.0) and hi - lo > QUIET_ABS_BPS:
            problems.append(f"{d}: {BASELINE_MIN} min {vals[0]:.1f} B/s, 5 min {vals[1]:.1f} B/s,"
                            f" 2 min {vals[2]:.1f} B/s")
    return rates, problems


def mode_run(label):
    if not re.fullmatch(r"[A-Za-z0-9_-]{1,40}", label):
        die("LABEL: letters, digits, '_' and '-' only")
    if shutil.which("kubectl") is None:
        die("kubectl not found")
    now = time.time()
    if prom_scalar("vector(1)", now) is None:
        die(f"Prometheus does not answer at {PROM_URL}")
    if prom_scalar(node_query("rx"), now) is None:
        die(f'no series {node_query("rx")}. Devices: run the query '
            'count by (device) (node_network_receive_bytes_total) and set NODE_DEVICE')

    rates, problems = quiet_check(time.time())
    if problems:
        print(f"WARNING: the last {BASELINE_MIN} minutes were NOT quiet, so the baseline is wrong:")
        for p in problems:
            print(f"  {p}")
        print("Wait until the 2 min and 5 min rates are near the idle rate, then run again.")
        input("Press Enter to start anyway (the warning is written into the result), or Ctrl+C ... ")

    t0 = time.time()
    print(f"Start: {utc(t0)}")
    print("Now start the run in GitLab (push or Build > Pipelines > Run pipeline),")
    print("or the kubectl apply that turns on automated sync. Keep Grafana, Prometheus and the ArgoCD UI closed.")
    input("Press Enter when the pipeline is finished and kubectl wait reports Synced and Healthy ... ")
    t1 = time.time()
    print(f"End: {utc(t1)}. Waiting {SCRAPE_GRACE_S} s for the last scrapes ...")
    time.sleep(SCRAPE_GRACE_S)
    t_read = t1 + SCRAPE_GRACE_S

    baseline = {}
    for d in ("rx", "tx"):
        metric = "node_network_receive_bytes_total" if d == "rx" else "node_network_transmit_bytes_total"
        baseline[d] = prom_scalar(f'sum(rate({metric}{{device="{NODE_DEVICE}"}}[{BASELINE_MIN}m]))', t0)

    data = fetch_all(t_read, t0)
    interval = scrape_interval(data[("node", "rx")])
    dep = deploy_window(t0, t1)
    out = [
        f"CI/CD traffic measurement - label: {label}",
        f"Date: {utc(t0)} to {utc(t1)} (duration {t1 - t0:.0f} s)",
        "Users: 0 (no load test during the measurement)",
        f"Prometheus: {PROM_URL}, node device: {NODE_DEVICE}",
        f"Baseline (average rate in the {BASELINE_MIN} min before the start, query "
        f"sum(rate(node_network_*_bytes_total{{device=\"{NODE_DEVICE}\"}}[{BASELINE_MIN}m]))): "
        f"received {baseline['rx']} B/s, sent {baseline['tx']} B/s",
        "Quiet check before the start (rate in the last 10 / 5 / 2 min, B/s): "
        + ", ".join(f"{'received' if d == 'rx' else 'sent'} "
                    + " / ".join("TODO" if rates[(d, m)] is None else f"{rates[(d, m)]:.1f}"
                                 for m in (BASELINE_MIN, 5, 2))
                    for d in ("rx", "tx")),
        ("WARNING: baseline NOT quiet (" + "; ".join(problems) + "). The ESTIMATE values "
         "below subtract a wrong baseline." if problems else "Baseline quiet."),
        f"Scrape interval (median gap of the node samples): "
        f"{'TODO: measure' if interval is None else f'{interval:.0f} s'}",
        "",
    ]
    if dep:
        td0, td1, phase, rev = dep
        out.append(f"ArgoCD sync: started {utc(td0)}, phase {phase}, revision {rev}")
        out += boundary_check(data, td0, interval)
        # Both parts use the same split sample (side "before" at td0): no overlap.
        out += window_report("Pipeline part (start -> ArgoCD sync start)", t0, td0, baseline, data,
                             end_side="before")
        out += window_report("Deployment part (sync start -> new pods Ready)", td0, td1, baseline, data)
        out += window_report("Whole run (both parts, plus the time from Ready to Enter)",
                             t0, t1, baseline, data)
    else:
        out.append("ArgoCD: no sync started in this window (pipeline only).")
        out += window_report("Pipeline (whole window)", t0, t1, baseline, data)

    out += ["", f"--- Job pods in {JOB_NS} (Prometheus, last scraped value per pod; query "
            "max by (pod) (max_over_time(container_network_*_bytes_total{namespace=\""
            f"{JOB_NS}\",interface!=\"lo\"}}[window])))"]
    pods = job_pods(t0, t_read)
    if not pods:
        out.append("  no job pod found (TODO: measure - was a job running in the window?)")
    total_rx = total_tx = 0.0
    for pod, v in sorted(pods.items()):
        total_rx += v.get("rx", 0.0)
        total_tx += v.get("tx", 0.0)
        out.append(f"  {pod}: received {human(v.get('rx'))}, sent {human(v.get('tx'))}")
    if pods:
        out.append(f"  sum of job pods: received {human(total_rx)}, sent {human(total_tx)}")

    out += ["", "--- Image pulls by containerd (kubelet 'Pulled' events; 'Image size' is the",
            "    compressed size of the WHOLE image, also when its layers were already on the",
            "    node before this window: pulled earlier, built locally, or shared with another",
            "    image. Then the real bytes are much lower. A pull of about 1 s is a sign of",
            "    that. Use the node counters for the real bytes).",
            "    Each image is counted ONCE: after the first pull its layers stay on the node,",
            "    and a repeated pull (about 1 s) only fetches the manifest."]
    rows = pull_events(t0, t1)
    if not rows:
        out.append("  no Pulled event in the window (events are kept for 1 hour)")
    images = pulls_per_image(rows)
    for image, size, events, pulled, present, nss, took in images:
        out.append(f"  {image}: counted {human(size)}"
                   f" ({', '.join(nss)}; {events} events: {pulled} 'Successfully pulled'"
                   f"{' in ' + ', '.join(took) if took else ''}, {present} 'already present')")
    if rows:
        out.append(f"  sum, each image once: {human(sum(i[1] for i in images))} - upper limit only for a node")
        out.append("    that has none of these layers yet (a new node). NOT the bytes of this run when")
        out.append("    the layers were already on the node.")

    out += [
        "",
        "--- Exact job pod counters (TODO: paste the NETWORK-COUNTERS line of each job log here)",
        "  Each job prints its pod's eth0 counters in after_script. They are exact for the",
        "  pod up to that moment, also for pods shorter than the 15 s scrape interval.",
        "",
        "--- What the numbers include",
        "  node: ALL traffic between the Minikube node and the outside (internet and home",
        "    network): job pods, image pulls by containerd, ArgoCD, the runner, and the",
        "    normal background (polling, browsers). The ESTIMATE subtracts the background",
        "    rate of the 10 minutes before the start, over the real window.",
        "  job pods: git clone, base images pulled by BuildKit, go/yarn/apk downloads,",
        "    layer push, build cache import and export, and the tag commit push. Not",
        "    included: the job log (sent by the runner manager) and the last seconds",
        "    after the last scrape.",
        "  runner manager: polling GitLab for jobs, streaming the job logs, and its",
        "    Kubernetes API calls (internal; cannot be separated).",
        "  ArgoCD: git fetches from GitLab (also the normal polling every 30 s) and its",
        "    Kubernetes API calls.",
        "  Not included anywhere: the laptop's own git push and the GitLab web UI (they do",
        "    not pass through the cluster), and work done inside GitLab.com.",
    ]
    text = "\n".join(out) + "\n"
    print("\n" + text)
    os.makedirs(OUT_DIR, exist_ok=True)
    path = os.path.join(OUT_DIR, f"cicd-traffic-{dt.datetime.fromtimestamp(t0, dt.timezone.utc):%Y%m%dT%H%M%SZ}-{label}.txt")
    with open(path, "w") as f:
        f.write(text)
    print(f"Written: {os.path.relpath(path, ROOT)}")


# --- mode: code-change-estimate ----------------------------------------------------------
def on_node(cmd):
    """Run a command on the Minikube node (through carto-vm). Output without CR."""
    r = subprocess.run(["ssh", "-o", "BatchMode=yes", VM, f"minikube ssh -- {cmd}"],
                       capture_output=True, text=True)
    if r.returncode != 0:
        die(f"on the node: {cmd}: {r.stderr.strip()[:300]}")
    return r.stdout.replace("\r", "")


def node_manifest(image):
    """Image manifest (linux/amd64) of an image on the node, from containerd's content store."""
    info = json.loads(on_node(f"sudo crictl inspecti -o json {image}"))
    digests = info["status"].get("repoDigests") or []
    if not digests:
        die(f"no repo digest for {image} on the node")
    digest = digests[0].split("@", 1)[1]
    doc = json.loads(on_node(f"sudo ctr -n k8s.io content get {digest}"))
    if "manifests" in doc:   # an index: pick linux/amd64
        for m in doc["manifests"]:
            p = m.get("platform") or {}
            if p.get("os") == "linux" and p.get("architecture") == "amd64":
                doc = json.loads(on_node(f"sudo ctr -n k8s.io content get {m['digest']}"))
                break
        else:
            die(f"no linux/amd64 manifest for {image}")
    return doc


def base_image(component):
    """The image of the last FROM line of the school's Dockerfile (the final stage)."""
    with open(os.path.join(ROOT, "app", component, "Dockerfile")) as f:
        froms = [ln.split()[1] for ln in f if ln.strip().upper().startswith("FROM ")]
    img = froms[-1]
    return img if "/" in img else f"docker.io/library/{img}"


def mode_code_change():
    for tool in ("kubectl", "ssh", "crane"):
        if shutil.which(tool) is None:
            die(f"{tool} not found")
    now = time.time()
    out = [
        "Code change ESTIMATE - bytes for one normal code change (backend binary, frontend build)",
        f"Date: {utc(now)}",
        "Users: 0. Source: the image manifests of the running images on the node",
        "(crictl inspecti + ctr content get) and the public base image manifests (crane).",
        "Method: the layers of the image that are NOT layers of its base image are the layers",
        "the Dockerfile adds. A code change replaces them; the base layers stay cached.",
        "",
    ]
    total = 0
    for comp in ("backend", "frontend"):
        dep = kubectl_json("get", "deployment", comp, "-n", APP_NS)
        if not dep:
            die(f"deployment {comp} not found in {APP_NS}")
        image = dep["spec"]["template"]["spec"]["containers"][0]["image"]
        man = node_manifest(image)
        base = base_image(comp)
        r = subprocess.run(["crane", "manifest", "--platform", "linux/amd64", base],
                           capture_output=True, text=True)
        if r.returncode != 0:
            die(f"crane manifest {base}: {r.stderr.strip()[:300]}")
        base_layers = {ly["digest"] for ly in json.loads(r.stdout).get("layers", [])}
        added = [ly for ly in man["layers"] if ly["digest"] not in base_layers]
        cfg = man["config"]["size"]
        man_size = len(json.dumps(man))  # about the manifest size (re-serialised JSON)
        size = sum(ly["size"] for ly in added) + cfg + man_size
        total += size
        out.append(f"{comp}: image {image}, base {base}")
        out.append(f"  layers: {len(man['layers'])} in the image, {len(base_layers)} in the base, "
                   f"{len(added)} added by the Dockerfile")
        for ly in added:
            out.append(f"    {ly['digest'][:19]}  {ly['size']} B")
        out.append(f"  ESTIMATE pull per code change = {' + '.join(str(ly['size']) for ly in added)}"
                   f" (added layers) + {cfg} (config) + ~{man_size} (manifest) = {size} B ({human(size)})")
    out += [
        "",
        f"ESTIMATE total per code change (deployment pull, both images): {total} B ({human(total)})",
        "Upper side: every added layer is counted, also the small ones that a code change",
        "usually keeps (backend .env and migrations, frontend nginx.conf).",
        "Pipeline side: the push is at least the same bytes. The build cache export of the",
        "changed build-stage layers comes on top. Not measured: app/ stays unchanged, so",
        "there is no real code change. Documented limit: the pipeline traffic of a code",
        "change lies between the warm run (build cache hit) and the cold run (empty cache).",
    ]
    text = "\n".join(out) + "\n"
    print(text)
    os.makedirs(OUT_DIR, exist_ok=True)
    path = os.path.join(OUT_DIR, f"code-change-estimate-{dt.datetime.fromtimestamp(now, dt.timezone.utc):%Y%m%dT%H%M%SZ}.txt")
    with open(path, "w") as f:
        f.write(text)
    print(f"Written: {os.path.relpath(path, ROOT)}")


def main():
    if len(sys.argv) == 3 and sys.argv[1] == "run":
        mode_run(sys.argv[2])
    elif len(sys.argv) == 2 and sys.argv[1] == "code-change-estimate":
        mode_code_change()
    else:
        print(__doc__)
        sys.exit(1)


if __name__ == "__main__":
    main()
