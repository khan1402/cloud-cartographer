#!/usr/bin/env python3
"""loadtest-create-accounts.py - create the fixed set of load test accounts, in small
batches, and record the database connection leak of /api/register as evidence.

Runs on the WSL laptop (needs kubectl for the cluster):
  python3 scripts/loadtest-create-accounts.py
  Other values:  APP_URL=http://host ACCOUNTS=50 BATCH=10 python3 scripts/loadtest-create-accounts.py

Why batches and restarts: every register request leaks one database connection in
the school's backend (the query result is never closed). PostgreSQL allows 100.
After each batch of 10 the backend pod is restarted, which gives the connections
back. A restart deletes only the pod; nothing in Git changes, so ArgoCD does not
undo it.

What it writes:
  loadtest/test-accounts.secret   email,password (file mode 600, ignored by Git through
                                  "*.secret"). Each password is random. All passwords are
                                  written to the file BEFORE the first request, so a crash
                                  never loses one. Passwords are never printed.
  docs/measurements/loadtest-accounts-<UTC>.txt and .json
                                  connection count before and after each batch,
                                  one register with an existing email, and the size
                                  of the users rows (input for the growth ESTIMATE).

Connections are counted with "ps" inside the postgres container: PostgreSQL runs one
process per client connection, so the count works even when all connections are used.

Safe to run again: accounts in the file that can already log in are kept. Only the
missing ones are created. With all accounts present it only checks them and stops.
"""

import csv
import datetime as dt
import json
import os
import re
import secrets
import subprocess
import sys
import time
import urllib.error
import urllib.request

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
APP_URL = os.environ.get("APP_URL", "http://app.192.168.0.122.nip.io").rstrip("/")
TOTAL = int(os.environ.get("ACCOUNTS", "50"))
BATCH = int(os.environ.get("BATCH", "10"))
ACCOUNTS_FILE = os.path.join(ROOT, "loadtest", "test-accounts.secret")
OUT_DIR = os.path.join(ROOT, "docs", "measurements")
NS = "sample-app"
EMAIL_FMT = "loadtest-{:02d}@example.com"          # example.com is reserved for examples
EMAIL_RE = r"^loadtest-[0-9]{2}@example\.com$"
# Title of a client connection process: "postgres: <user> <database> <host>(<port>) <activity>"
PS_RE = re.compile(r"^postgres: (\S+) (\S+) (\S+\(\d+\)|\[local\]) (.+)$")


def die(msg):
    print(f"ERROR: {msg}", file=sys.stderr)
    sys.exit(1)


def utc(ts=None):
    return dt.datetime.fromtimestamp(ts or time.time(), dt.timezone.utc).strftime("%Y-%m-%d %H:%M:%S UTC")


def kubectl(*args, stdin=None, check=True):
    r = subprocess.run(["kubectl", *args], input=stdin, capture_output=True, text=True)
    if check and r.returncode != 0:
        die(f"kubectl {' '.join(args[:3])} ...: {r.stderr.strip()[:300]}")
    return r


def pg_clients():
    """Client connections of PostgreSQL right now: total, per user, per activity."""
    out = kubectl("exec", "-n", NS, "postgres-0", "-c", "postgres", "--", "ps", "-o", "args").stdout
    per_user, per_activity, total = {}, {}, 0
    for line in out.splitlines():
        m = PS_RE.match(line.strip())
        if not m:
            continue
        total += 1
        per_user[m.group(1)] = per_user.get(m.group(1), 0) + 1
        act = m.group(4).split()[0] if not m.group(4).startswith("idle in transaction") else "idle in transaction"
        per_activity[act] = per_activity.get(act, 0) + 1
    return {"total": total, "per_user": per_user, "per_activity": per_activity}


def http(method, path, body=None):
    data = json.dumps(body).encode() if body is not None else None
    req = urllib.request.Request(APP_URL + path, data=data, method=method,
                                 headers={"Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=15) as r:
            return r.status, r.read().decode(errors="replace")
    except urllib.error.HTTPError as e:
        return e.code, e.read().decode(errors="replace")
    except OSError as e:
        return 0, str(e)


def can_login(email, password):
    status, text = http("POST", "/api/login", {"email": email, "password": password})
    try:
        return status == 200 and json.loads(text).get("success") is True
    except ValueError:
        return False


def restart_backend():
    """Delete the backend pod (its leaked connections close with it) and wait until it answers."""
    kubectl("delete", "pod", "-n", NS, "-l", "app.kubernetes.io/name=backend", "--wait=true")
    kubectl("rollout", "status", "deployment/backend", "-n", NS, "--timeout=180s")
    for _ in range(60):
        status, text = http("GET", "/api/ping")
        if status == 200 and text.strip() == "pong":
            break
        time.sleep(2)
    else:
        die("backend does not answer /api/ping after the restart")
    time.sleep(5)            # the backend opens its first connection at start (migrations)


def read_accounts():
    if not os.path.exists(ACCOUNTS_FILE):
        return []
    if os.stat(ACCOUNTS_FILE).st_mode & 0o077:
        os.chmod(ACCOUNTS_FILE, 0o600)
    with open(ACCOUNTS_FILE, newline="") as f:
        return [(r["email"], r["password"]) for r in csv.DictReader(f)]


def write_accounts(rows):
    """The whole file, mode 600 from the start (os.open), never readable by others."""
    tmp = ACCOUNTS_FILE + ".tmp"
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w", newline="") as f:
        w = csv.writer(f)
        w.writerow(["email", "password"])
        w.writerows(rows)
        f.flush()
        os.fsync(f.fileno())
    os.replace(tmp, ACCOUNTS_FILE)


def users_table_sizes():
    """Row and table sizes of the users table (input for the database growth ESTIMATE)."""
    sql = (
        "SELECT count(*), round(avg(pg_column_size(u.*)), 1), round(avg(pg_column_size(u.email)), 1),"
        f" (SELECT count(*) FROM users), pg_relation_size('users'), pg_indexes_size('users'),"
        f" pg_total_relation_size('users') FROM users u WHERE u.email ~ '{EMAIL_RE}';\n")
    r = kubectl("exec", "-i", "-n", NS, "postgres-0", "-c", "postgres", "--", "sh", "-c",
                'psql -q -tA -F, -v ON_ERROR_STOP=1 -U "$POSTGRES_USER" -d "$POSTGRES_DB"', stdin=sql)
    vals = r.stdout.strip().split(",")
    keys = ["test_rows", "avg_row_bytes", "avg_email_bytes", "all_rows", "heap_bytes", "index_bytes", "total_bytes"]
    return dict(zip(keys, [float(v) if v else None for v in vals]))


def main():
    for tool in ("kubectl",):
        if subprocess.run(["which", tool], capture_output=True).returncode != 0:
            die(f"{tool} not found")
    if TOTAL > 99 or BATCH > 20:
        die("ACCOUNTS must be at most 99 and BATCH at most 20 (connection leak)")
    status, text = http("GET", "/api/ping")
    if status != 200:
        die(f"{APP_URL}/api/ping answers HTTP {status}: {text[:120]}")

    rows = read_accounts()
    print(f"Accounts file: {os.path.relpath(ACCOUNTS_FILE, ROOT)} ({len(rows)} accounts)")
    ok = [r for r in rows if can_login(*r)]
    missing = [r for r in rows if r not in ok]
    print(f"Login check: {len(ok)} of {len(rows)} accounts log in")
    used = {e for e, _ in rows}
    n = 1
    while len(rows) < TOTAL:
        email = EMAIL_FMT.format(n)
        if email not in used:
            pw = secrets.token_urlsafe(18)
            rows.append((email, pw))
            missing.append((email, pw))
            used.add(email)
        n += 1
    if not missing:
        print("All accounts exist and log in. Nothing to do.")
        return
    # Every password is in the file before the first request is sent.
    write_accounts(rows)

    lines = [f"Load test accounts and register connection leak - {utc()}",
             f"App: {APP_URL}. Users: 0 (no load test). Accounts to create: {len(missing)}, batch size {BATCH}.",
             "Connections = client processes of PostgreSQL (ps -o args in the postgres container),",
             "per user. 'postgres' = the backend (it logs in as the superuser), 'postgres_exporter' =",
             "the exporter.", ""]
    evidence = {"date": utc(), "app": APP_URL, "batches": []}
    print("Restarting the backend for a clean start ...")
    restart_backend()
    for b in range(0, len(missing), BATCH):
        batch = missing[b:b + BATCH]
        before = pg_clients()
        statuses = {}
        for email, pw in batch:
            st, text = http("POST", "/api/register", {"email": email, "password": pw,
                                                      "name": "Load Test " + email[9:11]})
            statuses[st] = statuses.get(st, 0) + 1
            if st != 200:
                print(f"  {email}: HTTP {st} {text[:120]}")
        time.sleep(2)
        after = pg_clients()
        app_before = before["per_user"].get("postgres", 0)
        app_after = after["per_user"].get("postgres", 0)
        restart_backend()
        restarted = pg_clients()
        rec = {"batch": b // BATCH + 1, "registers": len(batch), "http_status": statuses, "before": before,
               "after": after, "after_restart": restarted, "backend_delta": app_after - app_before}
        evidence["batches"].append(rec)
        line = (f"Batch {rec['batch']}: {len(batch)} new accounts, HTTP {statuses}. Backend connections "
                f"{app_before} -> {app_after} (+{app_after - app_before}); after the restart "
                f"{restarted['per_user'].get('postgres', 0)}. Activities after the batch: {after['per_activity']}")
        print(line)
        lines.append(line)

    # The same leak with an email that already exists (the SELECT of UserExists is never closed).
    before = pg_clients()
    st, text = http("POST", "/api/register", {"email": rows[0][0], "password": "not-used-x", "name": "Dup"})
    time.sleep(2)
    after = pg_clients()
    delta = after["per_user"].get("postgres", 0) - before["per_user"].get("postgres", 0)
    line = (f"Existing email: HTTP {st} ({text.strip()[:60]}). Backend connections "
            f"{before['per_user'].get('postgres', 0)} -> {after['per_user'].get('postgres', 0)} (+{delta}).")
    print(line)
    lines.append(line)
    evidence["existing_email"] = {"http_status": st, "before": before, "after": after, "backend_delta": delta}
    restart_backend()
    final = pg_clients()
    evidence["final_after_restart"] = final

    good = sum(1 for r in rows if can_login(*r))
    sizes = users_table_sizes()
    evidence["login_check"] = {"accounts": len(rows), "log_in": good}
    evidence["users_table"] = sizes
    lines += ["", f"Final restart: backend connections {final['per_user'].get('postgres', 0)}.",
              f"Login check: {good} of {len(rows)} accounts log in.",
              "users table (SQL: pg_column_size, pg_relation_size, pg_indexes_size, pg_total_relation_size):",
              f"  {json.dumps(sizes)}",
              "  avg_row_bytes = pg_column_size of the whole row of the test accounts (row value incl. header)."]
    stamp = dt.datetime.now(dt.timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    os.makedirs(OUT_DIR, exist_ok=True)
    base = os.path.join(OUT_DIR, f"loadtest-accounts-{stamp}")
    with open(base + ".txt", "w") as f:
        f.write("\n".join(lines) + "\n")
    with open(base + ".json", "w") as f:
        json.dump(evidence, f, indent=2)
    print(f"Written: {os.path.relpath(base, ROOT)}.txt and .json")
    if good != len(rows):
        die(f"only {good} of {len(rows)} accounts log in")


if __name__ == "__main__":
    main()
