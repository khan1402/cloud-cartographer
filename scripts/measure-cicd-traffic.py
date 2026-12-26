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

Sources (and what each one includes) are written into the result file.
Nothing is guessed: a missing value is printed as "TODO: measure".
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


def delta(query, start, end):
    """Counter value at the end minus at the start (exact counter difference)."""
    a, b = prom_scalar(query, start), prom_scalar(query, end)
    if a is None or b is None:
        return None
    return b - a


# --- traffic sources -------------------------------------------------------------------
def node_query(direction):
    metric = "node_network_receive_bytes_total" if direction == "rx" else "node_network_transmit_bytes_total"
    return f'sum({metric}{{device="{NODE_DEVICE}"}})'


def pod_net_query(direction, namespace, pod_re=".*"):
    metric = ("container_network_receive_bytes_total" if direction == "rx"
              else "container_network_transmit_bytes_total")
    # max by (pod, interface): one series per pod and interface (same as the dashboards)
    return (f'sum(max by (pod, interface) ({metric}{{namespace="{namespace}",'
            f'pod=~"{pod_re}",interface!="lo"}}))')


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
    """kubelet "Pulled" events in the window. Kubernetes keeps events for 1 hour."""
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
def window_report(name, start, end, baseline):
    secs = end - start
    lines = [f"--- {name}: {utc(start)} -> {utc(end)} ({secs:.0f} s)"]
    for d in ("rx", "tx"):
        word = "received" if d == "rx" else "sent"
        node = delta(node_query(d), start, end)
        base = baseline[d] * secs if baseline[d] is not None else None
        est = node - base if node is not None and base is not None else None
        lines.append(f"  node {NODE_DEVICE} {word}: {human(node)}"
                     f"   (counter difference, query: {node_query(d)})")
        lines.append(f"    ESTIMATE without baseline: {human(node)} - {human(base)}"
                     f" ({baseline[d] if baseline[d] is None else round(baseline[d], 1)} B/s x {secs:.0f} s)"
                     f" = {human(est)}")
    for label, ns, pod_re in (("runner manager", RUNNER_NS, "gitlab-runner-.*"),
                              ("ArgoCD (all pods)", ARGOCD_NS, ".*"),
                              ("ArgoCD repo-server", ARGOCD_NS, "argocd-repo-server-.*")):
        rx = delta(pod_net_query("rx", ns, pod_re), start, end)
        tx = delta(pod_net_query("tx", ns, pod_re), start, end)
        lines.append(f"  {label}: received {human(rx)}, sent {human(tx)}")
    return lines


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

    dep = deploy_window(t0, t1)
    out = [
        f"CI/CD traffic measurement - label: {label}",
        f"Date: {utc(t0)} to {utc(t1)} (duration {t1 - t0:.0f} s)",
        "Users: 0 (no load test during the measurement)",
        f"Prometheus: {PROM_URL}, node device: {NODE_DEVICE}",
        f"Baseline (average rate in the {BASELINE_MIN} min before the start, query "
        f"sum(rate(node_network_*_bytes_total{{device=\"{NODE_DEVICE}\"}}[{BASELINE_MIN}m]))): "
        f"received {baseline['rx']} B/s, sent {baseline['tx']} B/s",
        "",
    ]
    if dep:
        td0, td1, phase, rev = dep
        out.append(f"ArgoCD sync: started {utc(td0)}, phase {phase}, revision {rev}")
        out += window_report("Pipeline part (start -> ArgoCD sync start)", t0, td0, baseline)
        out += window_report("Deployment part (sync start -> new pods Ready)", td0, td1, baseline)
    else:
        out.append("ArgoCD: no sync started in this window (pipeline only).")
        out += window_report("Pipeline (whole window)", t0, t1, baseline)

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
            "    compressed size of the WHOLE image, so it is an upper limit of the bytes pulled)"]
    rows = pull_events(t0, t1)
    if not rows:
        out.append("  no Pulled event in the window (events are kept for 1 hour)")
    for ns, image, size, took in rows:
        out.append(f"  {ns}: {image}: {human(size)} ({took})")
    if rows:
        out.append(f"  sum (upper limit): {human(sum(r[2] for r in rows))}")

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
        "    rate of the 10 minutes before the start.",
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
        "changed build-stage layers comes on top; it cannot be read without registry",
        "access (TODO: measure with a real code change).",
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
