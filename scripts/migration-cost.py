#!/usr/bin/env python3
# migration-cost.py - calculates every number of docs/migration-cost.md (Migration Cost Analysis)
# and the cost tables of docs/risk-management.md (first-month budget, hosted runner minutes).
#
# Where it runs: on the laptop (WSL), from the repo root, with Python 3.11 or newer. It uses only
# the standard library, reads files and writes nothing. No network, no cloud account.
#
# How to run:
#   python3 scripts/migration-cost.py                    # prints all tables (Markdown)
#   python3 scripts/migration-cost.py --block summary    # prints one table
#   python3 scripts/migration-cost.py --check docs/migration-cost.md
#       compares every block between <!-- cost:NAME --> and <!-- /cost:NAME --> in the document
#       with a fresh calculation; exit code 1 on any difference or failed check.
#   python3 scripts/migration-cost.py --check docs/migration-cost.md docs/risk-management.md
#       checks both documents; each one must hold exactly its own blocks (RM_BLOCKS below).
#
# Inputs (read only):
#   docs/pricing/aws-prices.csv, azure-prices.csv, gitlab-prices.csv, other-prices.csv
#       every price; checked against the official sources by scripts/check-prices.py
#   docs/pricing/quantities.toml
#       every quantity, each with a label (MEASURED, ESTIMATE, ASSUMPTION, CALCULATED, PRICE)
#       and a source
#
# Why a script: the project rules say every total must be checked by a script, not manually.
# Each cost line is quantity x unit price = cost, rounded to cents; every total is the sum of
# the rounded lines, so all tables add up exactly.

import argparse
import csv
import os
import math
import re
import sys
import tomllib

PRICE_FILES = ("docs/pricing/aws-prices.csv", "docs/pricing/azure-prices.csv",
               "docs/pricing/gitlab-prices.csv", "docs/pricing/other-prices.csv")
QFILE = "docs/pricing/quantities.toml"
# Blocks that belong to docs/risk-management.md; all other blocks belong to docs/migration-cost.md.
RM_BLOCKS = {"budgets-first-month", "runner-minutes"}
LABELS = {"MEASURED", "ESTIMATE", "ASSUMPTION", "CALCULATED", "PRICE"}
A, Z = "AWS", "Azure"
PROVIDERS = (A, Z)                       # AWS is always first
ENVS = ("test", "prod", "shared")
CATS = ("compute", "storage", "network", "other")
TYPES = {A: ("c6i.xlarge", "m6i.large", "c6i.large"), Z: ("D4als_v6", "D2as_v6", "D2als_v6")}
GROUPS = ("main", "monitoring", "tools")
ONE_TIME_ITEMS = (
    "accounts, IAM, tags and budgets",
    "networks, NAT, endpoints, peering, DNS, VPN with DNS forwarder",
    "clusters, node groups, autoscaler, network plugin, storage classes",
    "database with HA, backups, app role, PgBouncer, migration job",
    "registry, pipeline change, ArgoCD, External Secrets, cert-manager, ExternalDNS, Traefik",
    "monitoring stack per environment",
    "testing: functions, zone and database failover, restore, cloud load test",
    "data move and cutover",
    "training and runbooks",
    "planning",
    "infrastructure as code for accounts, networks and clusters",
    "security check before go-live",
)


class Prices:
    # All price rows; get() returns the one row that matches the key, or stops the script.
    def __init__(self, files):
        self.rows = []
        for f in files:
            with open(f, newline="") as fh:
                self.rows += list(csv.DictReader(fh))
        self.used = set()

    def get(self, provider, service, item, ptype=None, term="-", tier="0"):
        hit = [r for r in self.rows if r["provider"] == provider and r["service"] == service
               and r["item"] == item and (ptype is None or r["price_type"] == ptype)
               and r["term"] == term and r["tier_min"] == tier]
        if len(hit) != 1:
            sys.exit(f"price key {(provider, service, item, ptype, term, tier)} matches {len(hit)} rows")
        self.used.add(self.rows.index(hit[0]))
        return float(hit[0]["price"]), hit[0]

    def p(self, *key, **kw):
        return self.get(*key, **kw)[0]


class Quantities:
    # Flattens the TOML sections; every entry must have a known label and a source.
    def __init__(self, path):
        with open(path, "rb") as fh:
            data = tomllib.load(fh)
        self.q, self.used = {}, set()
        for section in data.values():
            for name, e in section.items():
                if e.get("label") not in LABELS or not e.get("source"):
                    sys.exit(f"quantity {name}: label or source missing")
                if name in self.q:
                    sys.exit(f"quantity {name} is defined twice")
                self.q[name] = e

    def __call__(self, name):
        self.used.add(name)
        return self.q[name]["value"]

    def label(self, name):
        return self.q[name]["label"]

    def source(self, name):
        return self.q[name]["source"]


def ref(row):
    # How a price is named in the document: provider, service and item, never a CSV line.
    t = f'{row["provider"]} {row["service"]}: {row["item"]}'
    if row["price_type"] in ("Reserved", "Reservation", "SavingsPlan"):
        t += f' ({row["term"]})'
    if row["tier_min"] != "0":
        t += f' (tier from {row["tier_min"]})'
    return t


def money(x):
    return f"{x:,.2f}"


def num(x):
    # Quantities: up to 4 decimals, no trailing zeros, thousands separator.
    if abs(x - round(x)) < 1e-9:
        return f"{round(x):,}"
    s = f"{x:,.4f}".rstrip("0").rstrip(".")
    return s


def qty(x):
    # "730 hour", or "0.25 x 1 year" when the price unit itself starts with a number.
    q = num(round(x["qty"], 4))
    return f'{q} x {x["unit"]}' if x["unit"][:1].isdigit() else f'{q} {x["unit"]}'


def table(header, rows):
    out = ["| " + " | ".join(header) + " |", "|" + "---|" * len(header)]
    out += ["| " + " | ".join(str(c) for c in r) + " |" for r in rows]
    return "\n".join(out)


class Model:
    def __init__(self, P, Q):
        self.P, self.Q = P, Q
        self.H = Q("hours_month")
        self.days = self.H / 24
        self.gb = Q("gb_per_gib")

    # ------------------------------------------------------------ usage
    def capacity(self, users):
        # Backend pods (HPA), fixed replicas and the main nodes needed at the peak, with and
        # without the extra pods of a rolling update (maxSurge 25 %, rounded up).
        Q = self.Q
        pods = math.ceil(users * Q("backend_m_per_user") / (500 * Q("hpa_target")))
        lo, hi = Q("fixed_replicas_min_max")
        fe = min(hi, max(lo, math.ceil(Q("frontend_m_per_1000") * users / 1000 / (Q("frontend_pod")[0] * Q("hpa_target")))))
        tr = min(hi, max(lo, math.ceil(Q("traefik_m_per_1000") * users / 1000 / (Q("traefik_pod")[0] * Q("hpa_target")))))
        surge = math.ceil(pods * Q("max_surge"))
        res = {"users": users, "pods": pods, "frontend": fe, "traefik": tr, "surge": surge}
        for prov, usable, ds, cl in ((A, Q("eks_main_usable"), Q("eks_daemonsets"), (0, 0)),
                                     (Z, Q("aks_main_usable"), Q("aks_daemonsets"), Q("aks_cluster_pods"))):
            for tag, p in (("", pods), ("_roll", pods + surge)):
                cpu = p * Q("backend_pod_m") + fe * Q("frontend_pod")[0] + tr * Q("traefik_pod")[0] + cl[0]
                ram = p * Q("backend_pod_mi") + fe * Q("frontend_pod")[1] + tr * Q("traefik_pod")[1] + cl[1]
                n = max(Q("main_min_max")[0], math.ceil(cpu / (usable[0] - ds[0])), math.ceil(ram / (usable[1] - ds[1])))
                res[f"{prov}{tag}"] = n
                res[f"{prov}{tag}_cpu"] = cpu
                res[f"{prov}{tag}_ram"] = ram
                res[f"{prov}{tag}_cpu_pct"] = 100 * cpu / (n * (usable[0] - ds[0]))
                res[f"{prov}{tag}_ram_pct"] = 100 * ram / (n * (usable[1] - ds[1]))
            # pods that fit on the minimum main nodes, by CPU and by RAM
            n0 = Q("main_min_max")[0]
            fixed_cpu = fe * Q("frontend_pod")[0] + tr * Q("traefik_pod")[0] + cl[0]
            fixed_ram = fe * Q("frontend_pod")[1] + tr * Q("traefik_pod")[1] + cl[1]
            res[f"{prov}_fit_cpu"] = (n0 * (usable[0] - ds[0]) - fixed_cpu) / Q("backend_pod_m")
            res[f"{prov}_fit_ram"] = (n0 * (usable[1] - ds[1]) - fixed_ram) / Q("backend_pod_mi")
        return res

    def usage(self, users=1000, upper=False, month=12):
        Q, d = self.Q, self.days
        ph, lh = Q("hours_peak_per_day"), Q("hours_low_per_day")
        f = users / 1000
        u = {}
        if upper:
            u["egress"] = 24 * 3600 * Q("egress_1000_bps") * f * d / 1e9
            u["ingress"] = 24 * 3600 * Q("ingress_1000_bps") * f * d / 1e9
            u["xz"] = 24 * 3600 * sum(Q("flows_1000_kibps")) * f * 1024 * d / 1e9 * Q("cross_zone_share")
            other, app, writes = Q("loki_prod_upper_other_gib"), Q("loki_prod_upper_app_year_gib"), Q("loki_writes_prod_upper")
            fac = f
        else:
            in100 = Q("ingress_1000_bps") * Q("egress_100_kibps") / Q("egress_1000_kibps")
            u["egress"] = (ph * 3600 * Q("egress_1000_bps") * f + lh * 3600 * Q("egress_100_kibps") * 1024) * d / 1e9
            u["ingress"] = (ph * 3600 * Q("ingress_1000_bps") * f + lh * 3600 * in100) * d / 1e9
            u["xz"] = ((ph * 3600 * sum(Q("flows_1000_kibps")) * f + lh * 3600 * sum(Q("flows_100_kibps")))
                       * 1024 * d / 1e9 * Q("cross_zone_share"))
            base = (ph * 3600 * Q("egress_1000_bps") + lh * 3600 * Q("egress_100_kibps") * 1024) * d / 1e9
            fac = u["egress"] / base            # ESTIMATE: logs grow with the requests
            other, app, writes = Q("loki_prod_other_gib"), Q("loki_prod_app_year_gib"), Q("loki_writes_prod")
        m = min(month, 12)                      # the 1-year retention stops the growth after month 12
        u["loki"] = (other + app * m / 12) * fac
        u["loki_written"] = (other + app / 12) * fac
        u["writes"] = writes * fac
        cap = self.capacity(users)
        for prov in PROVIDERS:
            extra = (cap[prov] - Q("main_min_max")[0]) * ph * d
            roll = (cap[f"{prov}_roll"] - cap[prov]) * Q("pipelines_code_change") * Q("rollout_hours_per_extra_node")
            u[f"extra_node_hours_{prov}"] = extra + roll
        return u

    # ------------------------------------------------------------ cost lines
    def build(self, prod_res=True, test_spot=True, test_off=True, month=12, upper=False, users=1000,
              standby="high", aks_stop="full"):
        P, Q, H, d, gb = self.P, self.Q, self.H, self.days, self.gb
        L = []

        def add(prov, env, cat, name, qty, key, label, source, kind="other", hours=None, **kw):
            price, row = P.get(*key, **kw)
            L.append({"prov": prov, "env": env, "cat": cat, "name": name, "qty": qty, "unit": row["unit"],
                      "price": price, "pstr": row["price"], "ref": ref(row), "label": label, "source": source,
                      "cost": round(qty * price, 2), "kind": kind, "hours": hours, "ptype": row["price_type"]})

        def mib_gb(mib):
            return mib * 2**20 / 1e9

        u = self.usage(users, upper, month)
        test_on = Q("on_hours_per_day") * Q("working_days") if test_off else H
        tf = Q("working_days") / d if test_off else 1.0
        starts_test = Q("working_days") if test_off else Q("node_starts_per_node_month")
        egress_test = Q("egress_test_gib") * gb * tf
        in100 = Q("ingress_1000_bps") * Q("egress_100_kibps") / Q("egress_1000_kibps")
        ingress_test = in100 * Q("hours_peak_per_day") * 3600 * d * tf / 1e9
        loki_test = Q("loki_test_year_gib") * min(month, 12) / 12 * tf
        loki_test_written = Q("loki_test_year_gib") / 12 * tf
        month12 = Q("loki_prod_other_gib") + Q("loki_prod_app_year_gib")
        writes_test = Q("loki_writes_prod") * Q("loki_test_year_gib") / month12 * tf
        argocd_gb = Q("argocd_poll_kibps") * 1024 * 3600 / 1e9          # per hour
        ci_in = mib_gb(Q("pipelines_code_change") * Q("cold_pipeline_in_mib") + Q("pipelines_warm") * Q("warm_pipeline_in_mib"))
        ci_out = mib_gb(Q("pipelines_code_change") * Q("cold_pipeline_out_mib") + Q("pipelines_warm") * Q("warm_pipeline_out_mib"))
        pulls_prod = mib_gb(Q("pipelines_code_change") * Q("deploy_mib_per_node") * Q("app_nodes")[0]
                            + Q("app_nodes")[0] * Q("node_starts_per_node_month") * Q("app_image_mib_new_node"))
        pulls_test = mib_gb(Q("pipelines_code_change") * Q("deploy_mib_per_node") * Q("app_nodes")[1]
                            + Q("app_nodes")[1] * starts_test * Q("app_image_mib_new_node"))
        peer_gb = Q("peering_gib") * gb
        dns_q = lambda hours: (Q("private_dns_names") * Q("dns_record_types") * Q("coredns_pods")  # noqa: E731
                               / Q("dns_cache_s") * 3600 * hours / 1e6)
        secret_reads = lambda hours: Q("secrets") * Q("secret_refresh_per_hour") * hours  # noqa: E731
        IA, CC = "[IA] 10.5", "[CC] 5.1"

        for prov in PROVIDERS:
            aws = prov == A
            # ------------------------------------------------ prod
            e = "prod"
            if aws:
                add(prov, e, "compute", "EKS control plane, 1 cluster", H, (A, "EKS", "cluster, standard support"), "ASSUMPTION", "[CC] 4.1")
            else:
                add(prov, e, "compute", "AKS Standard tier, 1 cluster", H, (Z, "AKS", "Standard tier (Uptime SLA)"), "ASSUMPTION", "[CC] 4.1")
            for g, t, n in zip(GROUPS, TYPES[prov], Q("prod_nodes")):
                name = f"{g}, {n} x {t}" + (" (system pool)" if not aws and g == "main" else "")
                if not prod_res:
                    key = (A, "EC2", f"{t} Linux", "OnDemand") if aws else (Z, "Virtual Machines", f"{t} Linux", "Consumption")
                    add(prov, e, "compute", name, n * H, key, "ASSUMPTION", IA, hours="fixed")
                elif aws:
                    add(prov, e, "compute", name + ", reserved", n * H, (A, "EC2", f"{t} Linux", "Reserved", "1yr No Upfront standard"),
                        "ASSUMPTION", IA, hours="fixed")
                else:
                    add(prov, e, "compute", name + ", reserved", n * H / 8760, (Z, "Virtual Machines", f"{t} Linux, reservation total", "Reservation", "1 Year"),
                        "ASSUMPTION", IA, hours="fixed")
            key = (A, "EC2", "c6i.xlarge Linux", "OnDemand") if aws else (Z, "Virtual Machines", "D4als_v6 Linux", "Consumption")
            add(prov, e, "compute", "main nodes above the minimum (autoscaler, on-demand)", u[f"extra_node_hours_{prov}"], key,
                "ESTIMATE", "section 7", hours="autoscaled")
            if aws:
                db = (A, "RDS", "db.m8g.large Multi-AZ PostgreSQL")
                if prod_res:
                    add(prov, e, "compute", "RDS db.m8g.large Multi-AZ, reserved", H, db + ("Reserved", "1yr No Upfront standard"), "ASSUMPTION", "[CC] 5.2", hours="fixed")
                else:
                    add(prov, e, "compute", "RDS db.m8g.large Multi-AZ", H, db + ("OnDemand",), "ASSUMPTION", "[CC] 5.2", hours="fixed")
            else:
                vc = (Z, "PostgreSQL Flexible Server", "General Purpose Ddsv5 per vCore", "Consumption")
                vr = (Z, "PostgreSQL Flexible Server", "General Purpose Ddsv5 per vCore, reservation total", "Reservation", "1 Year")
                n = Q("azure_pg_vcores")
                if not prod_res:
                    add(prov, e, "compute", f"PostgreSQL HA, 2 x {n} vCores", 2 * n * H, vc, "ASSUMPTION", "[CC] 5.2", hours="fixed")
                elif standby == "low":
                    add(prov, e, "compute", f"PostgreSQL HA, 2 x {n} vCores, all reserved", 2 * n * H / 8760, vr, "ASSUMPTION", "[CC] 7.2", hours="fixed")
                else:
                    add(prov, e, "compute", f"PostgreSQL HA, primary {n} vCores reserved", n * H / 8760, vr, "ASSUMPTION", "[CC] 7.2", hours="fixed")
                    add(prov, e, "compute", f"PostgreSQL HA, standby {n} vCores on-demand", n * H, vc, "ASSUMPTION", "[CC] 7.2", hours="fixed")
            n_nodes = sum(Q("prod_nodes"))
            if aws:
                add(prov, e, "storage", f"OS disks, {n_nodes} x {Q('os_disk_gib')} GiB gp3", n_nodes * Q("os_disk_gib"), (A, "EBS", "gp3 storage"), "ASSUMPTION", IA)
                add(prov, e, "storage", "volumes Prometheus 35 + Loki 10 + Grafana 1 GiB, gp3", Q("volumes_prod_gib"), (A, "EBS", "gp3 storage"), "ESTIMATE", "[IA] 10.7")
                add(prov, e, "storage", f"RDS storage {Q('db_storage_aws_gib')} GiB Multi-AZ", Q("db_storage_aws_gib"), (A, "RDS", "gp3 storage Multi-AZ PostgreSQL"), "ASSUMPTION", "[CC] 5.2")
                add(prov, e, "storage", "RDS backups above the free 100 %", Q("db_backup_above_free_gib"), (A, "RDS", "backup storage above the free amount"), "ESTIMATE", "[CC] 5.2")
                add(prov, e, "storage", "S3 Loki bucket", u["loki"], (A, "S3", "Standard storage, first 50 TB"), "ESTIMATE", "[IA] 5.3")
            else:
                add(prov, e, "storage", f"OS disks, {n_nodes} x P4 (30 GiB in the 32 GiB tier)", n_nodes, (Z, "Managed Disks", "Premium SSD P4 (32 GiB) LRS"), "ASSUMPTION", IA)
                add(prov, e, "storage", "volumes Prometheus 35 + Loki 10 + Grafana 1 GiB, Premium SSD v2", Q("volumes_prod_gib") * H,
                    (Z, "Managed Disks", "Premium SSD v2 capacity"), "ESTIMATE", "[IA] 10.7")
                add(prov, e, "storage", f"PostgreSQL storage 2 x {Q('db_storage_azure_gib')} GiB (HA)", 2 * Q("db_storage_azure_gib"),
                    (Z, "PostgreSQL Flexible Server", "storage"), "ASSUMPTION", "[CC] 5.2")
                add(prov, e, "storage", "PostgreSQL backups above the free 100 %", Q("db_backup_above_free_gib"),
                    (Z, "PostgreSQL Flexible Server", "backup storage LRS above the free amount"), "ESTIMATE", "[CC] 5.2")
                add(prov, e, "storage", "Blob Hot ZRS Loki bucket", u["loki"], (Z, "Blob Storage", "Hot ZRS data stored, first 50 TB"), "ESTIMATE", "[IA] 5.3")
            self._network(add, prov, e, u["egress"], u["ingress"], u["xz"], H, H, n_nodes, Q("node_starts_per_node_month"),
                          0.0, pulls_prod, u["loki_written"], argocd_gb, peer_gb, dns_q(H), secret_reads(H), u["writes"])

            # ------------------------------------------------ test
            e = "test"
            if aws:
                add(prov, e, "compute", "EKS control plane, 1 cluster (cannot be stopped)", H, (A, "EKS", "cluster, standard support"), "ASSUMPTION", "[CC] 4.1")
                nodes = Q("test_nodes_aws")
                for g, t, n in zip(GROUPS, ("c6i.large", "c6i.large", "c6i.xlarge"), nodes):
                    if test_spot:
                        add(prov, e, "compute", f"{g}, {n} x {t}, spot", n * test_on, (A, "EC2 Spot", f"{t} Linux spot", "Spot"), "ASSUMPTION", CC, hours="spot")
                    else:
                        add(prov, e, "compute", f"{g}, {n} x {t}", n * test_on, (A, "EC2", f"{t} Linux", "OnDemand"), "ASSUMPTION", CC, hours="fixed")
                add(prov, e, "compute", "RDS db.t4g.micro Single-AZ", test_on, (A, "RDS", "db.t4g.micro Single-AZ PostgreSQL", "OnDemand"), "ASSUMPTION", "[CC] 5.2", hours="fixed")
                # Scaling a node group to 0 terminates the instances, and a root volume made at
                # launch is deleted with its instance (AWS default), so the disks exist only while
                # the nodes run (official AWS pages, section 8.3).
                disk = 2 * Q("os_disk_gib") + Q("os_disk_test_tools_gib")
                add(prov, e, "storage", "OS disks 30 + 30 + 50 GiB gp3, only while the nodes exist", disk * test_on / H, (A, "EBS", "gp3 storage"), "ASSUMPTION", IA + (", AWS EC2 and EKS pages" if test_off else ""))
                add(prov, e, "storage", "volumes Prometheus 30 + Loki 5 + Grafana 1 GiB, gp3", Q("volumes_test_gib"), (A, "EBS", "gp3 storage"), "ESTIMATE", "[IA] 10.7")
                add(prov, e, "storage", f"RDS storage {Q('db_storage_aws_gib')} GiB", Q("db_storage_aws_gib"), (A, "RDS", "gp3 storage Single-AZ PostgreSQL"), "ASSUMPTION", "[CC] 5.2")
                add(prov, e, "storage", "S3 Loki bucket", loki_test, (A, "S3", "Standard storage, first 50 TB"), "ESTIMATE", "[IA] 10.7")
                n_test = sum(nodes)
            else:
                add(prov, e, "compute", "AKS Free tier, 1 cluster", 1, (Z, "AKS", "Free tier control plane"), "ASSUMPTION", "[CC] 4.1")
                sys_hours = H if (not test_off or aks_stop == "user") else test_on
                add(prov, e, "compute", "tools, 2 x D4als_v6 (system pool, on-demand)", 2 * sys_hours, (Z, "Virtual Machines", "D4als_v6 Linux", "Consumption"),
                    "ASSUMPTION", "[CC] 4.5", hours="fixed")
                for g in ("main", "monitoring"):
                    if test_spot:
                        add(prov, e, "compute", f"{g}, 1 x D2als_v6, spot", test_on, (Z, "Virtual Machines", "D2als_v6 Linux spot", "Consumption"), "ASSUMPTION", CC, hours="spot")
                    else:
                        add(prov, e, "compute", f"{g}, 1 x D2als_v6", test_on, (Z, "Virtual Machines", "D2als_v6 Linux", "Consumption"), "ASSUMPTION", CC, hours="fixed")
                add(prov, e, "compute", f"PostgreSQL General Purpose {Q('azure_pg_vcores')} vCores", Q("azure_pg_vcores") * test_on,
                    (Z, "PostgreSQL Flexible Server", "General Purpose Ddsv5 per vCore", "Consumption"), "ASSUMPTION", "[CC] 5.2", hours="fixed")
                add(prov, e, "storage", "OS disks 2 x P4 (main, monitoring)", 2, (Z, "Managed Disks", "Premium SSD P4 (32 GiB) LRS"), "ASSUMPTION", IA)
                add(prov, e, "storage", "OS disks 2 x P6 (tools 50 GiB in the 64 GiB tier)", 2, (Z, "Managed Disks", "Premium SSD P6 (64 GiB) LRS"), "ASSUMPTION", IA)
                add(prov, e, "storage", "volumes Prometheus 30 + Loki 5 + Grafana 1 GiB, Premium SSD v2", Q("volumes_test_gib") * H,
                    (Z, "Managed Disks", "Premium SSD v2 capacity"), "ESTIMATE", "[IA] 10.7")
                add(prov, e, "storage", f"PostgreSQL storage {Q('db_storage_azure_gib')} GiB", Q("db_storage_azure_gib"), (Z, "PostgreSQL Flexible Server", "storage"), "ASSUMPTION", "[CC] 5.2")
                add(prov, e, "storage", "Blob Hot LRS Loki bucket", loki_test, (Z, "Blob Storage", "Hot LRS data stored, first 50 TB"), "ESTIMATE", "[IA] 10.7")
                n_test = sum(Q("test_nodes_azure"))
            self._network(add, prov, e, egress_test, ingress_test, 0.0, H, test_on, n_test, starts_test, ci_in,
                          pulls_test, loki_test_written, argocd_gb, peer_gb, dns_q(test_on), secret_reads(test_on), writes_test, ci_out=ci_out)
            if test_off:
                add(prov, e, "other", "GitLab hosted runner minutes for start and stop (inside the 400 free)", max(0, Q("hosted_minutes_start_stop") - 400) / 1000,
                    ("GitLab", "GitLab.com", "extra compute minutes", "page"), "ASSUMPTION", "section 8.3")

            # ------------------------------------------------ shared
            e = "shared"
            if aws:
                add(prov, e, "storage", "ECR images and build cache", Q("registry_gib"), (A, "ECR", "image storage"), "ASSUMPTION", "[CC] 5.4")
                add(prov, e, "network", "public hosted zone", 1, (A, "Route 53", "hosted zone, first 25"), "ASSUMPTION", "[CC] 8.4")
                add(prov, e, "network", "public DNS queries (alias records to the load balancer)", Q("public_dns_queries"),
                    (A, "Route 53", "queries to alias records (load balancer)", "page"), "ASSUMPTION", "section 10")
                add(prov, e, "compute", "WireGuard server t4g.nano", H, (A, "EC2", "t4g.nano Linux (WireGuard)", "OnDemand"), "ASSUMPTION", "[CC] 9.1", hours="fixed")
                add(prov, e, "network", "WireGuard public IPv4", H, (A, "VPC", "public IPv4 address in use"), "ASSUMPTION", "[CC] 9.1")
                add(prov, e, "storage", f"WireGuard disk {Q('vpn_disk_gib')} GiB gp3", Q("vpn_disk_gib"), (A, "EBS", "gp3 storage"), "ASSUMPTION", "[CC] 9.1")
                add(prov, e, "other", "CloudTrail: event history and one trail", 1, (A, "CloudTrail", "one trail of management events to S3", "page"), "ASSUMPTION", "section 10")
                add(prov, e, "network", "free 100 GB internet egress, once for the organization", -100, (A, "Data transfer", "internet out, from 0 GB"),
                    "PRICE", "[CC] 6.1", kind="transfer")
            else:
                add(prov, e, "storage", "ACR Premium (needed for private endpoints)", d, (Z, "Container Registry", "Premium registry"), "ASSUMPTION", "[CC] 5.4")
                add(prov, e, "network", "public DNS zone", 1, (Z, "Azure DNS", "public zone, first 25"), "ASSUMPTION", "[CC] 8.4")
                add(prov, e, "network", "public DNS queries", Q("public_dns_queries") / 1e6, (Z, "Azure DNS", "public queries, first 1 billion"), "ASSUMPTION", "section 10")
                add(prov, e, "compute", "WireGuard server B1ls", H, (Z, "Virtual Machines", "B1ls Linux (WireGuard)", "Consumption"), "ASSUMPTION", "[CC] 9.1", hours="fixed")
                add(prov, e, "network", "WireGuard public IP", H, (Z, "Public IP", "Standard IPv4 static"), "ASSUMPTION", "[CC] 9.1")
                add(prov, e, "storage", "WireGuard OS disk P4", 1, (Z, "Managed Disks", "Premium SSD P4 (32 GiB) LRS"), "ASSUMPTION", "[CC] 9.1")
                add(prov, e, "other", "Activity log, 90 days", 1, (Z, "Azure Monitor", "Activity log, 90 days", "page"), "ASSUMPTION", "section 10")
                add(prov, e, "network", "free 100 GB internet egress, once", -100,
                    (Z, "Bandwidth", "internet out (Microsoft network), from 100 GB"), "PRICE", "[CC] 6.1", kind="transfer", tier="100")
        return L

    def _network(self, add, prov, e, egress, ingress, xz, H, on, n_nodes, starts, ci_in, pulls, loki_written,
                 argocd_gb, peer_gb, dns_m, secret_reads, writes, ci_out=0.0):
        # Network and "other" lines of one environment. The same structure for both providers,
        # so every usage line exists on both sides.
        Q = self.Q
        aws = prov == A
        prod = e == "prod"
        T = "transfer"
        if aws:
            add(prov, e, "network", "Network Load Balancer, 2 (external, internal)", Q("load_balancers") * H, (A, "ELB", "Network Load Balancer hour"), "ASSUMPTION", "[CC] 8.3")
            add(prov, e, "network", "NLB capacity units, external (1 NLCU = 1 GB processed)", egress + ingress, (A, "ELB", "Network Load Balancer capacity unit"),
                "ESTIMATE", "section 6", kind=T)
            add(prov, e, "network", "NLB capacity units, internal (admin traffic)", Q("internal_lb_gb"), (A, "ELB", "Network Load Balancer capacity unit"), "ASSUMPTION", "section 6", kind=T)
            ips = Q("public_ips_prod_aws") if prod else Q("public_ips_test_aws")
            add(prov, e, "network", f"public IPv4 addresses, {ips}", ips * H, (A, "VPC", "public IPv4 address in use"), "ASSUMPTION", "[CC] 10")
            if prod:
                z = Q("nat_zones_prod_aws")
                add(prov, e, "network", f"regional NAT gateway, {z} active zones", z * H, (A, "VPC", "Regional NAT gateway hour (per active zone)"), "ASSUMPTION", "[CC] 8.5")
                nat_data = (A, "VPC", "Regional NAT gateway data processed")
                ez = Q("endpoint_zones_prod_aws")
            else:
                add(prov, e, "network", "NAT gateway, 1 zone", H, (A, "VPC", "NAT gateway hour"), "ASSUMPTION", "[CC] 8.5")
                nat_data = (A, "VPC", "NAT gateway data processed")
                ez = 1
            add(prov, e, "network", f"interface endpoints, {Q('endpoints')} x {ez} zone(s)", Q("endpoints") * ez * H, (A, "VPC", "interface endpoint hour (per zone)"), "ASSUMPTION", "[CC] 8.5")
        else:
            add(prov, e, "network", "Load Balancer, 2 (external, internal), first 5 rules", Q("load_balancers") * H, (Z, "Load Balancer", "Standard, first 5 rules"), "ASSUMPTION", "[CC] 8.3")
            add(prov, e, "network", "Load Balancer data processed, external (in + out)", egress + ingress, (Z, "Load Balancer", "Standard data processed"), "ESTIMATE", "section 6", kind=T)
            add(prov, e, "network", "Load Balancer data processed, internal (admin traffic)", Q("internal_lb_gb"), (Z, "Load Balancer", "Standard data processed"), "ASSUMPTION", "section 6", kind=T)
            ips = Q("public_ips_azure")
            add(prov, e, "network", f"public IPs, {ips} (load balancer, NAT)", ips * H, (Z, "Public IP", "Standard IPv4 static"), "ASSUMPTION", "[CC] 10")
            add(prov, e, "network", "NAT Gateway StandardV2 (Standard price, ASSUMPTION)", H, (Z, "NAT Gateway", "Standard gateway hour"), "ASSUMPTION", "[CC] 8.5")
            nat_data = (Z, "NAT Gateway", "Standard data processed")
            add(prov, e, "network", f"private endpoints, {Q('endpoints')}", Q("endpoints") * H, (Z, "Private Link", "private endpoint hour"), "ASSUMPTION", "[CC] 8.5")
        # NAT data: each source is its own line
        add(prov, e, "network", "NAT data: ArgoCD git polling", argocd_gb * on, nat_data, "MEASURED", "[IA] 8.3", kind=T)
        add(prov, e, "network", "NAT data: public images at node start", n_nodes * starts * Q("public_images_gb_per_node_start"), nat_data,
            "ASSUMPTION", "section 6", kind=T)
        add(prov, e, "network", "NAT data: cloud API calls without a private endpoint", Q("cloud_api_gb") * on / H, nat_data, "ASSUMPTION", "section 6", kind=T)
        if not prod:
            add(prov, e, "network", "NAT data: CI downloads (base images, packages, tools)", ci_in, nat_data, "ESTIMATE", "section 6", kind=T)
        # private endpoint data
        if aws:
            pe = (A, "VPC", "interface endpoint data processed")
            add(prov, e, "network", "endpoint data: image pulls from ECR", pulls, pe, "ESTIMATE", "section 6", kind=T)
            if not prod:
                add(prov, e, "network", "endpoint data: CI image push to ECR", ci_out, pe, "ESTIMATE", "section 6", kind=T)
        else:
            pin, pout = (Z, "Private Link", "data processed in, first 1 PB"), (Z, "Private Link", "data processed out, first 1 PB")
            add(prov, e, "network", "endpoint data out: image pulls from ACR", pulls, pout, "ESTIMATE", "section 6", kind=T)
            add(prov, e, "network", "endpoint data in: Loki writes to Blob", loki_written * self.gb, pin, "ESTIMATE", "section 6", kind=T)
            add(prov, e, "network", "endpoint data out: Loki reads from Blob", loki_written * self.gb * Q("loki_reads_per_write"), pout, "ASSUMPTION", "section 6", kind=T)
            if not prod:
                add(prov, e, "network", "endpoint data in: CI image push to ACR", ci_out, pin, "ESTIMATE", "section 6", kind=T)
        # internet egress, traffic between zones, peering
        if aws:
            add(prov, e, "network", "internet egress", egress, (A, "Data transfer", "internet out, from 0 GB"), "ESTIMATE", "[IA] 8.2" if prod else "[CC] 2", kind=T)
            if prod:
                add(prov, e, "network", "traffic between zones (each GB charged out and in)", 2 * xz,
                    (A, "Data transfer", "between zones in the region (each direction)"), "ESTIMATE", "section 6", kind=T)
            add(prov, e, "network", "peering shared <-> environment, across zones (out and in)", 2 * peer_gb * Q("cross_zone_share"),
                (A, "Data transfer", "VPC peering across zones in the region (each direction)"), "ASSUMPTION", "section 6", kind=T)
            add(prov, e, "network", "private hosted zone", 1, (A, "Route 53", "hosted zone, first 25"), "ASSUMPTION", "[CC] 8.4")
        else:
            add(prov, e, "network", "internet egress", egress, (Z, "Bandwidth", "internet out (Microsoft network), from 100 GB"), "ESTIMATE",
                "[IA] 8.2" if prod else "[CC] 2", kind=T, tier="100")
            if prod:
                add(prov, e, "network", "traffic between zones (not charged)", xz, (Z, "Bandwidth", "between availability zones (used price)", "page"),
                    "ESTIMATE", "section 6", kind=T)
            add(prov, e, "network", "peering shared <-> environment, egress side", peer_gb, (Z, "Virtual Network", "peering in the same region, egress"), "ASSUMPTION", "section 6", kind=T)
            add(prov, e, "network", "peering shared <-> environment, ingress side", peer_gb, (Z, "Virtual Network", "peering in the same region, ingress"), "ASSUMPTION", "section 6", kind=T)
            add(prov, e, "network", "private DNS zone", 1, (Z, "Azure DNS", "private zone, first 25"), "ASSUMPTION", "[CC] 8.4")
            add(prov, e, "network", "private DNS queries", dns_m, (Z, "Azure DNS", "private queries"), "ESTIMATE", "section 10")
        # other: secrets, keys, bucket requests
        if aws:
            add(prov, e, "other", f"Secrets Manager, {Q('secrets')} secrets", Q("secrets"), (A, "Secrets Manager", "secret"), "ASSUMPTION", THIS_S3)
            add(prov, e, "other", "Secrets Manager API calls (External Secrets refresh)", secret_reads, (A, "Secrets Manager", "API requests"), "ESTIMATE", "section 10")
            add(prov, e, "other", "KMS customer managed key", Q("kms_keys"), (A, "KMS", "customer managed key"), "ASSUMPTION", THIS_S3)
            add(prov, e, "other", "KMS requests above the free 20,000", max(0, secret_reads * Q("kms_requests_per_secret_read") - 20000),
                (A, "KMS", "requests"), "ESTIMATE", "section 10")
            add(prov, e, "other", "S3 PUT requests (Loki chunks)", writes, (A, "S3", "PUT, COPY, POST, LIST requests"), "ESTIMATE", "[CC] 10")
            add(prov, e, "other", "S3 GET requests (Loki reads)", writes * Q("loki_reads_per_write"), (A, "S3", "GET and other requests"), "ASSUMPTION", "section 10")
        else:
            add(prov, e, "other", "Key Vault operations (External Secrets refresh)", secret_reads / 10000, (Z, "Key Vault", "Standard operations"), "ESTIMATE", "section 10")
            red = "ZRS" if prod else "LRS"
            add(prov, e, "other", f"Blob {red} write operations (Loki chunks)", writes / 10000, (Z, "Blob Storage", f"Hot {red} write operations"), "ESTIMATE", "[CC] 10")
            add(prov, e, "other", f"Blob {red} read operations (Loki reads)", writes * Q("loki_reads_per_write") / 10000,
                (Z, "Blob Storage", f"Hot {red} read operations"), "ASSUMPTION", "section 10")


THIS_S3 = "this document, section 3"


# ---------------------------------------------------------------- helpers on line lists
def total(L, prov=None, env=None, cat=None):
    return round(sum(x["cost"] for x in L if (prov is None or x["prov"] == prov)
                     and (env is None or x["env"] == env) and (cat is None or x["cat"] == cat)), 2)


CASES = {"A": dict(prod_res=False, test_spot=False, test_off=False),
         "B": dict(prod_res=True, test_spot=True, test_off=False),
         "C": dict(prod_res=True, test_spot=True, test_off=True)}


class Report:
    def __init__(self, P, Q):
        self.P, self.Q, self.M = P, Q, Model(P, Q)
        # Hourly rate in USD: Statistics Finland labour cost (EUR) x the ECB reference rate.
        self.eur = P.p("ECB", "euro foreign exchange reference rate", "USD per EUR on 2026-12-24", "ECB")
        self.rate = P.p("Statistics Finland", "Labour cost survey (table 13u6)", "labour cost per hour worked, industry J, 2024", "StatFin") * self.eur
        self.cache = {}

    def lines(self, case="C", standby="high", aks_stop="full", **kw):
        key = (case, standby, aks_stop, tuple(sorted(kw.items())))
        if key not in self.cache:
            self.cache[key] = self.M.build(**CASES[case], standby=standby, aks_stop=aks_stop, **kw)
        return self.cache[key]

    def tot(self, prov, case="C", standby="high", aks_stop="full", **kw):
        return total(self.lines(case, standby, aks_stop, **kw), prov)

    # ------------------------------------------------ money over time
    def one_time_cloud(self, prov, case="C", standby="high", aks_stop="full", years=3):
        # Cloud items paid once (or per year for the domain), outside the monthly bill.
        P, Q = self.P, self.Q
        eur = self.eur
        dom = (P.p("Zone.eu", "domain registration", ".com registration, first year", "page")
               + P.p("Zone.eu", "domain registration", ".com renewal", "page") * (years - 1)) * eur
        credit = P.p(A, "Free Tier", "credits at sign-up", "page") if prov == A else P.p(Z, "Free account", "credit for 30 days", "page")
        parallel = Q("parallel_months") * self.tot(prov, case, standby, aks_stop, month=1)
        lt_gb = Q("load_test_hours") * 3600 * Q("egress_1000_bps") / 1e9
        lt_price = P.p(A, "Data transfer", "internet out, from 0 GB") if prov == A else \
            P.p(Z, "Bandwidth", "internet out (Microsoft network), from 100 GB", tier="100")
        items = [("parallel run, 1 month (month-1 bill)", round(parallel, 2)),
                 (f"cloud load tests, {Q('load_test_hours')} h at 1000 users: {num(round(lt_gb, 2))} GB egress", round(lt_gb * lt_price, 2)),
                 (f"domain .com at Zone.eu, {years} year(s)", round(dom, 2)),
                 ("sign-up credit", -credit)]
        return items

    def bill(self, prov, months, case="C", standby="high", aks_stop="full"):
        return round(sum(self.tot(prov, case, standby, aks_stop, month=m) for m in range(1, months + 1)), 2)

    def cloud_cost(self, prov, months, case="C", standby="high", aks_stop="full", work=False):
        years = months // 12
        c = self.bill(prov, months, case, standby, aks_stop) + sum(x[1] for x in self.one_time_cloud(prov, case, standby, aks_stop, years))
        if work:
            c += self.one_time_work()["base"] + months * self.Q("admin_hours_cloud") * self.rate
        return round(c, 2)

    def one_time_work(self):
        Q = self.Q
        h = sum(Q("one_time_hours"))
        lo, hi = Q("one_time_low_high")
        hours = {"low": h * lo, "base": h * (1 + Q("one_time_reserve")), "high": h * hi}
        return {k: round(v * self.rate, 2) for k, v in hours.items()} | {f"h_{k}": v for k, v in hours.items()} | {"h_sum": h}

    def local(self):
        P, Q = self.P, self.Q
        price = P.p("Statistics Finland", "Electricity prices (table 13rb)",
                    "household 5000-15000 kWh, energy + distribution without tax, mean 2025M10-2026M09", "StatFin")
        price_tax = P.p("Statistics Finland", "Electricity prices (table 13rb)",
                        "household 5000-15000 kWh, total price with taxes, mean 2025M10-2026M09", "StatFin")
        out = {}
        for tag, w in zip(("low", "high"), Q("power_w")):
            kwh = w * self.M.H / 1000
            out[f"kwh_{tag}"] = kwh
            out[f"whole_{tag}"] = round(kwh * price / 100 * self.eur, 2)
            out[f"whole_{tag}_tax"] = round(kwh * price_tax / 100 * self.eur, 2)
            out[f"vm_{tag}"] = round(out[f"whole_{tag}"] * Q("vm_share"), 2)
            out[f"vm_{tag}_tax"] = round(out[f"whole_{tag}_tax"] * Q("vm_share"), 2)
        out["price"], out["price_tax"] = price, price_tax
        out["admin"] = round(Q("admin_hours_local") * self.rate, 2)
        return out

    def support(self, prov, case="C", standby="high", aks_stop="full", scope=None):
        # AWS Business Support+: per account, the greater of 29 USD or 9 % of the charges of
        # that account (AWS support pricing page). The design buys it for the prod account only
        # (scope "prod"); scope "all" shows the price for all 3 accounts.
        P = self.P
        scope = scope or self.Q("support_scope")
        if prov == A:
            P.p(A, "Support", "Business Support+ fee is the greater of the minimum or the percentage", "page")
            P.p(A, "Support", "Business Support+ fees are billed per account", "page")
            pct = P.p(A, "Support", "Business Support+ percentage of charges", "page") / 100
            mn = P.p(A, "Support", "Business Support+ minimum", "page")
            L = self.lines(case, standby, aks_stop)
            envs = ENVS if scope == "all" else ("prod",)
            per = {e: round(max(mn, pct * total(L, A, e)), 2) for e in envs}
            return round(sum(per.values()), 2), per
        price = P.p(Z, "Support", f"{self.Q('azure_plan')} plan", "page")
        return price, {"all": price}

    # ------------------------------------------------ decision
    def decision(self, case, cost_weight, standby="high", aks_stop="full", scope=None, azure_delta=None):
        # azure_delta: {score index: change} for the "what if one score changes" table.
        Q = self.Q
        w = Q("weights")
        rest = [x * (1 - cost_weight) / (1 - w[0]) for x in w[1:]]
        costs = {p: self.cloud_cost(p, 36, case, standby, aks_stop) for p in PROVIDERS}
        sup = {p: self.support(p, case, standby, aks_stop, scope)[0] for p in PROVIDERS}
        res = {}
        for i, p in enumerate(PROVIDERS):
            s_cost = 5 * min(costs.values()) / costs[p]
            s_sup = 5 * min(sup.values()) / sup[p]
            scores = [s_cost, Q("score_availability")[i], Q("score_operations")[i], Q("score_limits")[i], s_sup]
            if p == Z and azure_delta:
                scores = [s + azure_delta.get(k, 0) for k, s in enumerate(scores)]
            res[p] = {"scores": scores, "total": cost_weight * scores[0] + sum(r * s for r, s in zip(rest, scores[1:])),
                      "cost": costs[p], "support": sup[p]}
        diff = res[A]["total"] - res[Z]["total"]
        res["diff"] = diff
        res["winner"] = "tie" if abs(diff) < Q("tie_margin") else (A if diff > 0 else Z)
        res["weights"] = [cost_weight] + rest
        return res


# ---------------------------------------------------------------- blocks (Markdown tables)
def blocks(R):
    P, Q, M = R.P, R.Q, R.M
    H = M.H
    out = {}

    def case_rows():
        # AWS first in every case; Azure with both standby values in B and C
        for case in "ABC":
            yield case, A, "high", case
            if case == "A":
                yield case, Z, "high", case
            else:
                yield case, Z, "low", f"{case}, standby reserved"
                yield case, Z, "high", f"{case}, standby on-demand"

    # --- summary: totals of the cases
    rows = []
    for case, desc in (("A", "on-demand, 24/7"), ("B", "chosen pricing models, 24/7"), ("C", "B + test off outside working hours")):
        rows.append([f"**{case}** {desc}", money(R.tot(A, case)), money(R.tot(Z, case, "low")), money(R.tot(Z, case, "high")),
                     A if R.tot(A, case) < R.tot(Z, case, "high") else Z])
    rows.append(["C' = C with only the AKS user pools stopped", money(R.tot(A, "C")), money(R.tot(Z, "C", "low", "user")),
                 money(R.tot(Z, "C", "high", "user")), A if R.tot(A, "C") < R.tot(Z, "C", "high", "user") else Z])
    out["summary"] = table(["case (month 12, daily profile)", "AWS", "Azure, standby reserved", "Azure, standby on-demand (used for the decision)", "cheaper"], rows)

    # --- the same in EUR, for the reader: USD / the ECB rate (all calculations stay in USD)
    eur = lambda usd: money(round(usd / R.eur, 2))  # noqa: E731
    rows = []
    for case, desc in (("A", "on-demand, 24/7"), ("B", "chosen pricing models, 24/7"), ("C", "B + test off outside working hours")):
        rows.append([f"**{case}** {desc}", eur(R.tot(A, case)), eur(R.tot(Z, case, "low")), eur(R.tot(Z, case, "high"))])
    rows.append(["C' = C with only the AKS user pools stopped", eur(R.tot(A, "C")), eur(R.tot(Z, "C", "low", "user")), eur(R.tot(Z, "C", "high", "user"))])
    out["summary-eur"] = table(["EUR per month (USD / " + num(R.eur) + ")", "AWS", "Azure, standby reserved", "Azure, standby on-demand"], rows)
    w_ = R.one_time_work()
    rows = []
    for prov, sb, name in ((A, "high", "AWS"), (Z, "high", "Azure, standby on-demand"), (Z, "low", "Azure, standby reserved")):
        for work in (False, True):
            usd = R.cloud_cost(prov, 36, "C", sb, work=work)
            rows.append([f"{name}, case C, 3 years, " + ("with work" if work else "without work"), money(usd), eur(usd)])
    for k in ("low", "base", "high"):
        rows.append([f"one-time work, {k} ({num(round(w_['h_' + k], 1))} h)", money(w_[k]), eur(w_[k])])
    out["summary-eur-3y"] = table(["total", "USD", "EUR"], rows)

    # --- environments per case
    rows = []
    for case, prov, sb, name in case_rows():
        L = R.lines(case, sb)
        rows.append([name, prov, money(total(L, prov, "test")), money(total(L, prov, "prod")), money(total(L, prov, "shared")), money(total(L, prov))])
    L = R.lines("C", "high", "user")
    rows.append(["C', standby on-demand", Z, money(total(L, Z, "test")), money(total(L, Z, "prod")), money(total(L, Z, "shared")), money(total(L, Z))])
    out["envs"] = table(["case", "provider", "test", "prod", "shared", "total"], rows)

    # --- bill of materials: one table per provider and environment, case C
    for prov in PROVIDERS:
        for env in ENVS:
            L = [x for x in R.lines("C", "high") if x["prov"] == prov and x["env"] == env]
            rows = [[x["name"], x["cat"], qty(x), x["pstr"], money(x["cost"]), x["label"], x["source"], x["ref"]] for x in L]
            rows.append(["**total**", "", "", "", f"**{money(total(L))}**", "", "", ""])
            out[f"bom-{prov.lower()}-{env}"] = table(["item", "category", "quantity", "unit price", "cost", "label", "source", "price (provider, service, item)"], rows)

    # --- lines that differ between the cases
    rows = []
    keyf = lambda x: (x["prov"], x["env"], x["name"].replace(", reserved", "").replace(", spot", ""))  # noqa: E731
    for prov in PROVIDERS:
        sets = {c: {} for c in "ABC"}
        for c in "ABC":
            for x in R.lines(c, "high"):
                if x["prov"] == prov:
                    k = keyf(x)
                    sets[c][k] = sets[c].get(k, 0) + x["cost"]
        keys = []
        for c in "ABC":
            keys += [k for k in sets[c] if k not in keys]
        for k in keys:
            vals = [round(sets[c].get(k, 0), 2) for c in "ABC"]
            if len(set(vals)) > 1:
                rows.append([prov, k[1], k[2], money(vals[0]), money(vals[1]), money(vals[2])])
    out["case-diff"] = table(["provider", "environment", "item", "A", "B", "C"], rows)

    # --- categories
    rows = []
    for prov in PROVIDERS:
        L = R.lines("C", "high")
        for env in ENVS:
            rows.append([prov, env] + [money(total(L, prov, env, c)) for c in CATS] + [money(total(L, prov, env))])
        rows.append([f"**{prov}**", "**all**"] + [f"**{money(total(L, prov, None, c))}**" for c in CATS] + [f"**{money(total(L, prov))}**"])
    out["categories"] = table(["provider", "environment"] + list(CATS) + ["total"], rows)
    rows = []
    for case, prov, sb, name in case_rows():
        L = R.lines(case, sb)
        rows.append([name, prov] + [money(total(L, prov, None, c)) for c in CATS] + [money(total(L, prov))])
    out["categories-cases"] = table(["case", "provider"] + list(CATS) + ["total"], rows)

    # --- pie charts, prod case C
    for prov in PROVIDERS:
        L = R.lines("C", "high")
        s = ["pie showData", f'    title {prov} prod, case C, USD per month (total {money(total(L, prov, "prod"))})']
        s += [f'    "{c}" : {total(L, prov, "prod", c):.2f}' for c in CATS]
        out[f"pie-{prov.lower()}"] = "```mermaid\n" + "\n".join(s) + "\n```"

    # --- data transfer
    rows = []
    for prov in PROVIDERS:
        L = [x for x in R.lines("C", "high") if x["prov"] == prov and x["kind"] == "transfer"]
        for x in L:
            rows.append([prov, x["env"], x["name"], qty(x), x["pstr"], money(x["cost"]), x["label"]])
        rows.append([f"**{prov}**", "", "**all data transfer lines**", "", "", f"**{money(round(sum(x['cost'] for x in L), 2))}**", ""])
    out["transfer"] = table(["provider", "environment", "line", "quantity", "unit price", "cost", "label"], rows)
    u = M.usage()
    out["transfer-inputs"] = table(["input (prod, daily profile)", "calculation", "value"], [
        ["internet egress", f"(8 h x 3600 s x {num(Q('egress_1000_bps'))} B/s + 16 h x 3600 s x {num(Q('egress_100_kibps'))} KiB/s) x {num(round(M.days, 4))} days",
         f"{num(round(u['egress'], 1))} GB = {num(Q('egress_prod_gib'))} GiB ([IA] 8.2)"],
        ["internet ingress", f"(8 h x 3600 s x {num(Q('ingress_1000_bps'))} B/s + 16 h x 3600 s x {num(round(Q('ingress_1000_bps') * 125.0 / 1256.0, 1))} B/s) x {num(round(M.days, 4))} days",
         f"{num(round(u['ingress'], 1))} GB"],
        ["traffic that can cross zones", f"(8 h x 3600 s x {num(sum(Q('flows_1000_kibps')))} KiB/s + 16 h x 3600 s x {num(round(sum(Q('flows_100_kibps')), 1))} KiB/s) x 1024 x {num(round(M.days, 4))} days x {Q('cross_zone_share')}",
         f"{num(round(u['xz'], 1))} GB"],
        ["ArgoCD git polling, per cluster", f"{Q('argocd_poll_kibps')} KiB/s x 1024 x 3600 s x 730 h", f"{num(round(Q('argocd_poll_kibps') * 1024 * 3600 * H / 1e9, 2))} GB"],
    ])

    # --- autoscaling
    rows = []
    for users in Q("growth_users"):
        c = M.capacity(users)
        rows.append([num(users), c["pods"], f'{c["frontend"]} / {c["traefik"]}', c["surge"],
                     f'{c[A]} ({c[A + "_cpu_pct"]:.1f} % / {c[A + "_ram_pct"]:.1f} %)', f'{c[A + "_roll"]} ({c[A + "_roll_cpu_pct"]:.1f} % / {c[A + "_roll_ram_pct"]:.1f} %)',
                     f'{c[Z]} ({c[Z + "_cpu_pct"]:.1f} % / {c[Z + "_ram_pct"]:.1f} %)', f'{c[Z + "_roll"]} ({c[Z + "_roll_cpu_pct"]:.1f} % / {c[Z + "_roll_ram_pct"]:.1f} %)'])
    out["autoscale"] = table(["users at the peak", "backend pods (HPA)", "frontend / Traefik pods", "extra pods in a rolling update",
                              "EKS main nodes (CPU / RAM requested)", "EKS main nodes during a rollout", "AKS main nodes (CPU / RAM)", "AKS main nodes during a rollout"], rows)
    c = M.capacity(1000)
    hm = Q("hpa_min_max")[1]
    hmax = f"{hm} + {math.ceil(hm * Q('max_surge'))} = {hm + math.ceil(hm * Q('max_surge'))}"
    out["autoscale-fit"] = table(["3 main nodes, fixed pods of 1000 users", "AWS EKS", "Azure AKS"], [
        ["backend pods that fit by CPU", f'{c[A + "_fit_cpu"]:.2f}', f'{c[Z + "_fit_cpu"]:.2f}'],
        ["backend pods that fit by RAM", f'{c[A + "_fit_ram"]:.1f}', f'{c[Z + "_fit_ram"]:.1f}'],
        ["pods at 1000 users, with a rollout", f'{c["pods"]} + {c["surge"]} = {c["pods"] + c["surge"]}', f'{c["pods"]} + {c["surge"]} = {c["pods"] + c["surge"]}'],
        ["pods at the HPA max, with a rollout", hmax, hmax],
    ])

    # --- growth
    rows = []
    base = {p: R.tot(p, "C") for p in PROVIDERS}
    for users in Q("growth_users"):
        uu = M.usage(users)
        vals = [num(users), num(round(uu["egress"], 1))]
        for prov in PROVIDERS:
            L = R.lines("C", "high", users=users)
            extra = [x for x in L if x["prov"] == prov and x["hours"] == "autoscaled"][0]
            vals += [f'{num(round(extra["qty"], 1))} h: {money(extra["cost"])}', money(total(L, prov)), money(total(L, prov) - base[prov])]
        rows.append(vals)
    out["growth"] = table(["users at the peak", "prod egress GB", "AWS extra main node hours", "AWS total", "AWS change", "Azure extra main node hours",
                           "Azure total", "Azure change"], rows)

    # --- pricing models: prod minimum nodes and the database
    rows = []
    for prov in PROVIDERS:
        for g, t, n in zip(GROUPS, TYPES[prov], Q("prod_nodes")):
            if prov == A:
                od = P.p(A, "EC2", f"{t} Linux", "OnDemand")
                r1 = P.p(A, "EC2", f"{t} Linux", "Reserved", "1yr No Upfront standard")
                r3 = P.p(A, "EC2", f"{t} Linux", "Reserved", "3yr No Upfront standard")
                sp1 = P.p(A, "Savings Plans", f"{t} Linux, Compute Savings Plan", "SavingsPlan", "1yr No Upfront compute")
                sp3 = P.p(A, "Savings Plans", f"{t} Linux, Compute Savings Plan", "SavingsPlan", "3yr No Upfront compute")
                spot = P.p(A, "EC2 Spot", f"{t} Linux spot", "Spot")
            else:
                od = P.p(Z, "Virtual Machines", f"{t} Linux", "Consumption")
                r1 = P.p(Z, "Virtual Machines", f"{t} Linux, reservation total", "Reservation", "1 Year") / 8760
                r3 = P.p(Z, "Virtual Machines", f"{t} Linux, reservation total", "Reservation", "3 Years") / 26280
                sp1 = P.p(Z, "Virtual Machines", f"{t} Linux, savings plan", "SavingsPlan", "1 Year")
                sp3 = P.p(Z, "Virtual Machines", f"{t} Linux, savings plan", "SavingsPlan", "3 Years")
                spot = P.p(Z, "Virtual Machines", f"{t} Linux spot", "Consumption")
            f = n * H
            rows.append([prov, f"{g} {n} x {t}", money(od * f), money(r1 * f), money(sp1 * f), money(r3 * f), money(sp3 * f),
                         money(spot * f) + " (not for prod)"])
    out["pricing-nodes"] = table(["provider", "prod node group (730 h)", "on-demand", "1-year reserved", "1-year savings plan", "3-year reserved",
                                  "3-year savings plan", "spot"], rows)
    vc = P.p(Z, "PostgreSQL Flexible Server", "General Purpose Ddsv5 per vCore", "Consumption")
    vr1 = P.p(Z, "PostgreSQL Flexible Server", "General Purpose Ddsv5 per vCore, reservation total", "Reservation", "1 Year") / 8760
    vr3 = P.p(Z, "PostgreSQL Flexible Server", "General Purpose Ddsv5 per vCore, reservation total", "Reservation", "3 Years") / 26280
    db = (A, "RDS", "db.m8g.large Multi-AZ PostgreSQL")
    out["pricing-db"] = table(["prod database (730 h)", "on-demand", "1-year reserved", "3-year reserved"], [
        ["AWS RDS db.m8g.large Multi-AZ", money(P.p(*db, "OnDemand") * H), money(P.p(*db, "Reserved", "1yr No Upfront standard") * H), money(P.p(*db, "Reserved", "3yr No Upfront standard") * H)],
        ["Azure HA, all 4 vCores reserved", money(4 * vc * H), money(4 * vr1 * H), money(4 * vr3 * H)],
        ["Azure HA, only the primary 2 vCores reserved", money(4 * vc * H), money((2 * vr1 + 2 * vc) * H), money((2 * vr3 + 2 * vc) * H)],
    ])
    # savings plan instead of reservations for the prod nodes (case C)
    rows = []
    for prov in PROVIDERS:
        res = sp = 0.0
        for t, n in zip(TYPES[prov], Q("prod_nodes")):
            if prov == A:
                res += n * H * P.p(A, "EC2", f"{t} Linux", "Reserved", "1yr No Upfront standard")
                sp += n * H * P.p(A, "Savings Plans", f"{t} Linux, Compute Savings Plan", "SavingsPlan", "1yr No Upfront compute")
            else:
                res += n * H * P.p(Z, "Virtual Machines", f"{t} Linux, reservation total", "Reservation", "1 Year") / 8760
                sp += n * H * P.p(Z, "Virtual Machines", f"{t} Linux, savings plan", "SavingsPlan", "1 Year")
        rows.append([prov, money(res), money(sp), money(sp - res)])
    out["pricing-sp"] = table(["provider", "prod minimum nodes, 1-year reserved", "the same on a 1-year savings plan", "savings plan costs more by"], rows)

    # --- scenarios: daily / upper, months
    rows = []
    for name, kw in (("daily profile (8 h at 1000, 16 h at 100 users)", {}), ("upper case (24 h at 1000 users)", {"upper": True})):
        for case in "ABC":
            rows.append([name, case, money(R.tot(A, case, **kw)), money(R.tot(Z, case, "high", **kw))])
    out["scenarios"] = table(["scenario, month 12", "case", "AWS", "Azure (standby on-demand)"], rows)
    rows = []
    for m in (1, 12, 13):
        rows.append([f"month {m}"] + [money(R.tot(p, "C", "high", month=m)) for p in PROVIDERS])
    out["months"] = table(["case C", "AWS", "Azure (standby on-demand)"], rows)
    up = M.usage(upper=True)
    out["upper-inputs"] = table(["upper case input", "value"], [
        ["internet egress", f"{num(round(up['egress'], 1))} GB = {num(Q('egress_prod_upper_gib'))} GiB ([IA] 8.2)"],
        ["internet ingress", f"{num(round(up['ingress'], 1))} GB"],
        ["traffic between zones", f"{num(round(up['xz'], 1))} GB"],
        ["Loki bucket, month 12", f"{num(round(up['loki'], 2))} GiB"],
        ["Loki chunk writes", f"{num(round(up['writes']))} per month"],
    ])

    # --- savings in a fixed order (no double counting)
    steps = [("A: everything on-demand, 24/7", dict(prod_res=False, test_spot=False, test_off=False)),
             ("1. prod minimum nodes and prod database reserved for 1 year", dict(prod_res=True, test_spot=False, test_off=False)),
             ("2. test node groups on spot (= case B)", dict(prod_res=True, test_spot=True, test_off=False)),
             ("3. test off outside working hours (= case C)", dict(prod_res=True, test_spot=True, test_off=True))]
    rows, prev = [], {}
    for name, kw in steps:
        L = M.build(**kw, standby="high")
        vals = [name]
        for prov in PROVIDERS:
            t = total(L, prov)
            vals += [money(t), money(t - prev[prov]) if prov in prev else "-"]
            prev[prov] = t
        rows.append(vals)
    out["savings"] = table(["step (each on the result of the step before)", "AWS total", "AWS change", "Azure total (standby on-demand)", "Azure change"], rows)
    std = P.p(Z, "AKS", "Standard tier (Uptime SLA)") * H
    free_aws = 100 * P.p(A, "Data transfer", "internet out, from 0 GB")
    free_az = 100 * P.p(Z, "Bandwidth", "internet out (Microsoft network), from 100 GB", tier="100")
    b1ls = P.p(Z, "Virtual Machines", "B1ls Linux (WireGuard)", "Consumption") * H
    out["savings-included"] = table(["free tier item", "AWS", "Azure", "in the totals?"], [
        ["AKS Free tier for the test cluster (instead of the Standard tier)", "-", f"{money(std)} per month", "yes, in all cases: not counted again"],
        ["free 100 GB internet egress per month", f"{money(free_aws)} per month", f"{money(free_az)} per month", "yes, once in shared: not counted again"],
        ["Azure B1s for the VPN server, months 1 to 12 (instead of B1ls)", "-", f"{money(b1ls)} per month", "no: extra saving in months 1 to 12 only"],
        ["sign-up credit", money(P.p(A, "Free Tier", "credits at sign-up", "page")) + " once", money(P.p(Z, "Free account", "credit for 30 days", "page")) + " once",
         "in the 1- and 3-year totals (section 13), not in the monthly totals"],
    ])

    # --- budgets per account (case C, month 12)
    rows = []
    step = Q("budget_round_usd")
    alerts = Q("budget_alerts")
    for prov in PROVIDERS:
        L = R.lines("C", "high")
        for env in ENVS:
            t = total(L, prov, env)
            bud = max(step, math.ceil(t * (1 + Q("budget_headroom")) / step) * step)
            rows.append([prov, env, money(t), money(bud), ", ".join(money(bud * a_ / 100) for a_ in alerts)])
    out["budgets"] = table(["provider", "account", "case C, month 12", "monthly budget", f"alerts at {', '.join(str(a_) for a_ in alerts)} %"], rows)
    # the same budgets in EUR, converted from the USD values above (the budgets stay set in USD)
    rows = []
    for prov in PROVIDERS:
        L = R.lines("C", "high")
        for env in ENVS:
            t = total(L, prov, env)
            bud = max(step, math.ceil(t * (1 + Q("budget_headroom")) / step) * step)
            rows.append([prov, env, eur(t), eur(bud), ", ".join(eur(bud * a_ / 100) for a_ in alerts)])
    out["budgets-eur"] = table(["provider", "account", "case C, month 12, EUR", "monthly budget, EUR",
                                f"alerts at {', '.join(str(a_) for a_ in alerts)} %, EUR"], rows)

    # --- JavaScript compression, ESTIMATE
    js_share = Q("js_body_mib_window") * 2**20 / Q("egress_bytes_window")
    saved = 1 - Q("js_gzip_bytes") / Q("js_file_bytes")
    rows = []
    for env, gbv in (("prod", u["egress"]), ("test, case C", Q("egress_test_gib") * M.gb * Q("working_days") / M.days)):
        js_gb = gbv * js_share
        rows.append([env, num(round(gbv, 1)), num(round(js_gb, 1)), num(round(js_gb * saved, 1)),
                     money(js_gb * saved * P.p(A, "Data transfer", "internet out, from 0 GB")),
                     money(js_gb * saved * P.p(Z, "Bandwidth", "internet out (Microsoft network), from 100 GB", tier="100"))])
    out["gzip"] = table(["environment", "egress GB per month", "JavaScript part GB", "GB saved", "AWS saving per month", "Azure saving per month"], rows)
    out["gzip-inputs"] = table(["input", "value"], [
        ["JavaScript share of the egress bytes", f"{num(Q('js_body_mib_window'))} MiB x 1,048,576 / {num(Q('egress_bytes_window'))} B = {js_share * 100:.1f} %"],
        ["bytes saved per download", f"1 - {num(Q('js_gzip_bytes'))} / {num(Q('js_file_bytes'))} = {saved * 100:.1f} %"],
        ["part of all egress saved", f"{js_share * 100:.1f} % x {saved * 100:.1f} % = {js_share * saved * 100:.1f} %"],
    ])

    # --- support (separate line)
    rows = []
    for case in "ABC":
        ta, per = R.support(A, case, "high", scope="prod")
        tall, perall = R.support(A, case, "high", scope="all")
        tz, _ = R.support(Z, case, "high")
        prod = total(R.lines(case, "high"), A, "prod")
        how = f"9 % of the prod bill {money(prod)}" if ta > P.p(A, "Support", "Business Support+ minimum", "page") else "minimum"
        rows.append([case, f"{money(ta)} ({how})", money(tz),
                     f'{money(tall)} (test {money(perall["test"])}, prod {money(perall["prod"])}, shared {money(perall["shared"])})'])
    out["support"] = table(["case", "AWS Business Support+, prod account only (used)", f"Azure {Q('azure_plan')} plan",
                            "AWS Business Support+, all 3 accounts (second view)"], rows)

    # --- hidden costs with prices
    gbl = Q("control_plane_log_gb")
    cw = gbl * (P.p(A, "CloudWatch", "Logs ingestion, Standard class (EKS control plane logs)") + P.p(A, "CloudWatch", "Logs storage"))
    la = max(0, 2 * gbl - 5) * P.p(Z, "Log Analytics", "Analytics Logs ingestion (AKS control plane logs)", tier="5") + 2 * gbl * P.p(Z, "Log Analytics", "data retention")
    LC = R.lines("C", "high")
    nat_img = {p: round(sum(x["cost"] for x in LC if x["prov"] == p and x["name"].startswith("NAT data: public images")), 2) for p in PROVIDERS}
    exit_gb = (Q("loki_prod_upper_other_gib") + Q("loki_prod_upper_app_year_gib")) * M.gb   # logs, upper case
    rows = [
        [f"Kubernetes control plane logs to the provider log service, {gbl} GB per cluster and month (ASSUMPTION), 2 clusters", money(2 * cw), money(la),
         "off in the totals; AWS CloudWatch ingestion + 1 month storage; Azure Log Analytics after the free 5 GB + 1 month retention"],
        ["extended Kubernetes support, per cluster, if 1.37 is not upgraded in time", money(P.p(A, "EKS", "extended support (extra)") * H),
         money(P.p(Z, "AKS", "Standard Long Term Support (Premium tier)") * H), "[CC] 4.1"],
        ["one zone down for 24 h: one extra node", money(P.p(A, "EC2", "c6i.large Linux", "OnDemand") * 24) + " (tools)",
         money(P.p(Z, "Virtual Machines", "D4als_v6 Linux", "Consumption") * 24) + " (main)", "[CC] 4.4"],
        ["public images through NAT at every node start (case C)", money(nat_img[A]), money(nat_img[Z]), "a pull-through cache in the private registry would move it to the endpoint price"],
        ["backups above the free 100 %, per 10 GB", money(10 * P.p(A, "RDS", "backup storage above the free amount")),
         money(10 * P.p(Z, "PostgreSQL Flexible Server", "backup storage LRS above the free amount")), "0 today ([IA] 10.6: 7.46 MiB of data)"],
        ["volume snapshots kept, per 10 GB", money(10 * P.p(A, "EBS", "snapshot storage")), money(10 * P.p(Z, "Managed Disks", "snapshot, Premium SSD LRS meter")),
         "only if snapshots are made; cleanup policy in the Risk Assessment & Management Plan"],
        ["NAT flow logs (if turned on)", "-", money(P.p(Z, "NAT Gateway", "StandardV2 flow logs enabled")), "per month"],
        ["managed DNS resolver instead of the forwarder", money(2 * P.p(A, "Route 53", "Resolver endpoint network interface") * H),
         money(P.p(Z, "Azure DNS", "Private Resolver inbound endpoint")), "[CC] 9.2"],
        ["managed VPN instead of WireGuard (base + 352 user hours)",
         money(P.p(A, "VPC", "Client VPN subnet association") * H + 352 * P.p(A, "VPC", "Client VPN connection")),
         money(P.p(Z, "VPN Gateway", "VpnGw1AZ gateway") * H + P.p(Z, "Public IP", "Standard IPv4 static") * H + 352 * P.p(Z, "VPN Gateway", "point-to-site connection")), "[CC] 9.1"],
        ["test environment in case C: billed although it runs only 220 h", money(total(LC, A, "test")), money(total(LC, Z, "test")),
         "730 h: control plane (AWS), load balancers, NAT, endpoints, IPs, disks (section 8.3)"],
        ["Loki bucket growth, month 1 to month 12 (prod)", money(R.tot(A, "C", month=12) - R.tot(A, "C", month=1)), money(R.tot(Z, "C", "high", month=12) - R.tot(Z, "C", "high", month=1)),
         "storage that accumulates ([IA] 5.3)"],
        [f"leaving the provider: logs {num(round(exit_gb, 1))} GB out at the internet price", money(exit_gb * P.p(A, "Data transfer", "internet out, from 0 GB")),
         money(exit_gb * P.p(Z, "Bandwidth", "internet out (Microsoft network), from 100 GB", tier="100")), "0 if the free egress for leaving is requested"],
    ]
    out["hidden"] = table(["hidden or extra cost", "AWS per month", "Azure per month", "note"], rows)
    # rest of the reservation term after 6 months
    remain = {}
    for prov in PROVIDERS:
        L = R.lines("C", "high")
        remain[prov] = round(6 * sum(x["cost"] for x in L if x["prov"] == prov and x["ptype"] in ("Reserved", "Reservation")), 2)
    out["exit"] = table(["reservations stopped after 6 of 12 months", "AWS", "Azure"], [
        ["remaining reservation payments (6 months)", money(remain[A]), money(remain[Z])],
        ["what can be recovered", "EC2 Standard RIs can be sold on the RI Marketplace; an RDS reservation cannot be cancelled",
         "refund or exchange (refunds up to USD 50,000 per 12 months, no early termination fee today)"],
    ])

    # --- uncertainty ([CC] 13 and 14), USD effect per month on case C
    def vm(prov, t, kind="od"):
        if prov == A:
            return P.p(A, "EC2", f"{t} Linux", "OnDemand")
        return P.p(Z, "Virtual Machines", f"{t} Linux", "Consumption") if kind == "od" else P.p(Z, "Virtual Machines", f"{t} Linux spot", "Consumption")
    test_on = Q("on_hours_per_day") * Q("working_days")
    rows = [
        ["[CC] 13, point 1: AWS test endpoints in a second zone", money(Q("endpoints") * P.p(A, "VPC", "interface endpoint hour (per zone)") * H), "-", "if needed"],
        ["[CC] 13, point 2: AKS test system pool on spot (not allowed)", "-", money(-2 * (vm(Z, "D4als_v6") - vm(Z, "D4als_v6", "spot")) * test_on), "case C hours"],
        ["[CC] 13, point 3: tools on general-purpose types (prod)", money(2 * (vm(A, "m6i.large") - vm(A, "c6i.large")) * H),
         money(2 * (vm(Z, "D2as_v6") - vm(Z, "D2als_v6")) * H), "on-demand"],
        ["[CC] 13, point 4: Azure test database on Burstable B1MS, if it can be created", "-",
         money((P.p(Z, "PostgreSQL Flexible Server", "Burstable B1MS (listed, not offered in Sweden Central)") - P.p(Z, "PostgreSQL Flexible Server", "General Purpose Ddsv5 2 vCore")) * test_on),
         "case C hours"],
        ["[CC] 13, point 5: Azure: 3 zonal NAT gateways instead of 1 (prod)", "-", money(2 * (P.p(Z, "NAT Gateway", "Standard gateway hour") + P.p(Z, "Public IP", "Standard IPv4 static")) * H), "with their IPs"],
        ["[CC] 13, point 6: no Premium SSD v2: volumes on Premium SSD tiers (prod + test)", "-",
         money(P.p(Z, "Managed Disks", "Premium SSD P6 (64 GiB) LRS") + P.p(Z, "Managed Disks", "Premium SSD P3 (16 GiB) LRS") + P.p(Z, "Managed Disks", "Premium SSD P1 (4 GiB) LRS")
               + P.p(Z, "Managed Disks", "Premium SSD P4 (32 GiB) LRS") + P.p(Z, "Managed Disks", "Premium SSD P2 (8 GiB) LRS") + P.p(Z, "Managed Disks", "Premium SSD P1 (4 GiB) LRS")
               - (Q("volumes_prod_gib") + Q("volumes_test_gib")) * H * P.p(Z, "Managed Disks", "Premium SSD v2 capacity")), "35 GiB pays 64 GiB"],
        ["[CC] 13, point 9: AKS prod on the Free tier (no SLA)", "-", money(-P.p(Z, "AKS", "Standard tier (Uptime SLA)") * H), "not recommended"],
        ["[CC] 14 NAT StandardV2 price 10 % above Standard, per environment", "-", money(0.1 * P.p(Z, "NAT Gateway", "Standard gateway hour") * H), "unknown price"],
        ["[CC] 14 StandardV2 public IP at 0.005 per hour more, per IP", "-", money(0.005 * H), "unknown price"],
        ["[CC] 14 meter FreeTierInfrastructureCost charged for the test cluster", "-",
         money(P.p(Z, "AKS", "meter FreeTierInfrastructureCost Uptime SLA (meaning not found)") * H), "meaning unknown"],
        ["[CC] 14 Azure PostgreSQL minimum storage 32 GiB larger (test + prod HA)", "-", money(3 * 32 * P.p(Z, "PostgreSQL Flexible Server", "storage")), "minimum not stated"],
        ["[CC] 14 HA standby covered by the reservation", "-", money(R.tot(Z, "C", "low") - R.tot(Z, "C", "high")), "both values shown in section 1"],
        ["[CC] 14 sign-up credit for every member account", money(-2 * P.p(A, "Free Tier", "credits at sign-up", "page")) + " once", "-", "only in the 1- and 3-year totals"],
        ["[CC] 14 GB = GiB in data transfer (prod egress)", money(-(u["egress"] - u["egress"] / M.gb) * P.p(A, "Data transfer", "internet out, from 0 GB")),
         money(-(u["egress"] - u["egress"] / M.gb) * P.p(Z, "Bandwidth", "internet out (Microsoft network), from 100 GB", tier="100")), "the totals use the larger amount"],
        ["[CC] 14 c7i.xlarge instead of c6i.xlarge for prod main (on-demand)", money(3 * (P.p(A, "EC2", "c7i.xlarge Linux (comparison)", "OnDemand") - vm(A, "c6i.xlarge")) * H), "-", "if c6i is missing in a zone"],
        ["[CC] 14 regional NAT and NLB with 1 public IP each instead of 3", money(-4 * P.p(A, "VPC", "public IPv4 address in use") * H), "-", "IP count unknown"],
        ["AKS full stop does not work: only the user pools stop (case C')", "-", money(R.tot(Z, "C", "high", "user") - R.tot(Z, "C", "high")), "section 8.3"],
    ]
    out["uncertainty"] = table(["item", "AWS per month", "Azure per month", "note"], rows)

    # --- one-time costs
    w = R.one_time_work()
    hrs = Q("one_time_hours")
    rows = [[n, h] for n, h in zip(ONE_TIME_ITEMS, hrs)]
    rows.append(["**sum**", f"**{num(w['h_sum'])}**"])
    out["onetime-hours"] = table(["work item (ASSUMPTION)", "hours"], rows)
    out["onetime-work"] = table(["case", "hours", "calculation", "USD"], [
        ["low", num(w["h_low"]), f"{num(w['h_sum'])} h x {Q('one_time_low_high')[0]} x {num(round(R.rate, 3))}", money(w["low"])],
        ["base", num(round(w["h_base"], 1)), f"{num(w['h_sum'])} h x 1.2 (20 % reserve) x {num(round(R.rate, 3))}", money(w["base"])],
        ["high", num(w["h_high"]), f"{num(w['h_sum'])} h x {Q('one_time_low_high')[1]} x {num(round(R.rate, 3))}", money(w["high"])],
    ])
    rows = []
    items = {p: R.one_time_cloud(p, "C", "high", "full", 3) for p in PROVIDERS}
    for i in range(len(items[A])):
        rows.append([items[A][i][0], money(items[A][i][1]), money(items[Z][i][1])])
    rows.append(["**sum (3 years)**", f"**{money(sum(x[1] for x in items[A]))}**", f"**{money(sum(x[1] for x in items[Z]))}**"])
    out["onetime-cloud"] = table(["one-time cloud item, case C", "AWS", "Azure (standby on-demand)"], rows)

    # --- local server and the comparison
    lo = R.local()
    out["local"] = table(["local item", "low power", "high power"], [
        ["power (ASSUMPTION)", f"{Q('power_w')[0]} W", f"{Q('power_w')[1]} W"],
        ["energy per month", f"{num(round(lo['kwh_low'], 2))} kWh", f"{num(round(lo['kwh_high'], 2))} kWh"],
        [f"whole server, {num(round(lo['price'], 4))} c/kWh without tax", money(lo["whole_low"]), money(lo["whole_high"])],
        [f"VM share {int(Q('vm_share') * 100)} %", money(lo["vm_low"]), money(lo["vm_high"])],
        [f"whole server, {num(round(lo['price_tax'], 4))} c/kWh with taxes (sensitivity)", money(lo["whole_low_tax"]), money(lo["whole_high_tax"])],
        [f"admin work {Q('admin_hours_local')} h x {num(round(R.rate, 3))}", money(lo["admin"]), money(lo["admin"])],
        ["CapEx (existing server)", money(Q("capex_usd")), money(Q("capex_usd"))],
    ])
    rows = []
    adm_cloud = Q("admin_hours_cloud") * R.rate
    for name, monthly in (("local, VM share, low power", lo["vm_low"]), ("local, VM share, high power", lo["vm_high"]),
                          ("local, whole server, high power", lo["whole_high"])):
        vals = [name]
        for months in Q("months_compared"):
            vals += [money(monthly * months + Q("capex_usd")), money((monthly + lo["admin"]) * months + Q("capex_usd"))]
        rows.append(vals)
    for prov, sb in ((A, "high"), (Z, "high"), (Z, "low")):
        name = f"{prov} case C" + ("" if prov == A else (", standby on-demand" if sb == "high" else ", standby reserved"))
        vals = [name]
        for months in Q("months_compared"):
            vals += [money(R.cloud_cost(prov, months, "C", sb)), money(R.cloud_cost(prov, months, "C", sb, work=True))]
        rows.append(vals)
    out["local-compare"] = table(["", "1 year, without work", "1 year, with work", "3 years, without work", "3 years, with work"], rows)
    rows = []
    for prov in PROVIDERS:
        c3 = R.cloud_cost(prov, 36, "C", "high")
        c3w = R.cloud_cost(prov, 36, "C", "high", work=True)
        rows.append([f"{prov} case C", money(c3 - 36 * lo["whole_high"]), money(c3w - 36 * (lo["whole_high"] + lo["admin"]))])
    out["breakeven"] = table(["3 years, high power", "whole server: price at which local = cloud, without work", "the same, with work"], rows)
    out["admin"] = table(["monthly admin work (ASSUMPTION)", "hours", "USD per month"], [
        ["cloud, both providers (2 clusters, 3 accounts)", num(Q("admin_hours_cloud")), money(adm_cloud)],
        ["local (1 VM on 1 server)", num(Q("admin_hours_local")), money(lo["admin"])],
    ])

    # --- decision
    names = ["3-year cost", "availability and SLA", "operating effort", "limits and unconfirmed items", "support and cost tools"]
    d = R.decision("C", Q("weights")[0])
    rows = []
    for i, n in enumerate(names):
        rows.append([n, f'{int(round(d["weights"][i] * 100))} %', f'{d[A]["scores"][i]:.2f}', f'{d[Z]["scores"][i]:.2f}'])
    rows.append(["**weighted total**", "100 %", f'**{d[A]["total"]:.2f}**', f'**{d[Z]["total"]:.2f}**'])
    rows.append([f"result (a difference below {num(Q('tie_margin'))} is a tie)", "", f'{d["winner"]}, difference {abs(d["diff"]):.2f}', ""])
    out["decision"] = table(["criterion", "weight", "AWS score", "Azure score"], rows)
    out["decision-inputs"] = table(["input, case C", "AWS", "Azure (standby on-demand)"], [
        ["3-year cost: 36 monthly bills + one-time cloud items (no work hours)", money(d[A]["cost"]), money(d[Z]["cost"])],
        ["support line per month", money(d[A]["support"]), money(d[Z]["support"])],
    ])
    rows = []
    for case, sb, st, name in (("A", "high", "full", "A"), ("B", "high", "full", "B"), ("C", "high", "full", "C"), ("C", "high", "user", "C'"),
                               ("C", "low", "full", "C, standby reserved")):
        vals = [name]
        for cw_ in Q("cost_weights_tested"):
            dd = R.decision(case, cw_, sb, st)
            vals.append(f'{dd["winner"]} ({dd[A]["total"]:.2f} / {dd[Z]["total"]:.2f})')
        rows.append(vals)
    out["decision-sens"] = table(["case", "cost weight 30 %: winner (AWS / Azure)", "cost weight 40 %", "cost weight 50 %"], rows)
    # what if one score changes: each scored criterion one point lower or higher for Azure,
    # and the AWS support line for the prod account only or for all 3 accounts (case C, 40 %)
    rows = []
    cw0 = Q("weights")[0]
    for k, n in ((1, "availability and SLA"), (2, "operating effort"), (3, "limits and unconfirmed items")):
        for delta in (-1, 1):
            dd = R.decision("C", cw0, azure_delta={k: delta})
            rows.append([f"Azure {n} {d[Z]['scores'][k]:.0f} -> {d[Z]['scores'][k] + delta:.0f}",
                         f'{dd[A]["total"]:.2f}', f'{dd[Z]["total"]:.2f}', f'{abs(dd["diff"]):.2f}', dd["winner"]])
    for scope, n in (("prod", "AWS support for the prod account only (used)"), ("all", "AWS support for all 3 accounts")):
        dd = R.decision("C", cw0, scope=scope)
        rows.append([f"{n}: {money(dd[A]['support'])} per month", f'{dd[A]["total"]:.2f}', f'{dd[Z]["total"]:.2f}', f'{abs(dd["diff"]):.2f}', dd["winner"]])
    out["decision-whatif"] = table(["case C, cost weight 40 %: one change", "AWS total", "Azure total", "difference", "winner"], rows)

    # --- cost of high availability in prod (case C prices: reserved where the line is reserved)
    LC = R.lines("C", "high")
    xz = [x["cost"] for x in LC if x["prov"] == A and x["name"].startswith("traffic between zones")][0]
    ri = lambda t: P.p(A, "EC2", f"{t} Linux", "Reserved", "1yr No Upfront standard") * H  # noqa: E731
    zr = lambda t: P.p(Z, "Virtual Machines", f"{t} Linux, reservation total", "Reservation", "1 Year") * H / 8760  # noqa: E731
    gp3, p4 = P.p(A, "EBS", "gp3 storage"), P.p(Z, "Managed Disks", "Premium SSD P4 (32 GiB) LRS")
    ha = [
        ["database standby in a second zone (compute)",
         (P.p(A, "RDS", "db.m8g.large Multi-AZ PostgreSQL", "Reserved", "1yr No Upfront standard")
          - P.p(A, "RDS", "db.m8g.large Single-AZ PostgreSQL (cost of HA)", "Reserved", "1yr No Upfront standard")) * H,
         2 * P.p(Z, "PostgreSQL Flexible Server", "General Purpose Ddsv5 per vCore", "Consumption") * H],
        ["database standby storage", Q("db_storage_aws_gib") * (P.p(A, "RDS", "gp3 storage Multi-AZ PostgreSQL") - P.p(A, "RDS", "gp3 storage Single-AZ PostgreSQL")),
         Q("db_storage_azure_gib") * P.p(Z, "PostgreSQL Flexible Server", "storage")],
        ["third main node (one per zone)", ri("c6i.xlarge"), zr("D4als_v6")],
        ["second monitoring and tools node", ri("m6i.large") + ri("c6i.large"), zr("D2as_v6") + zr("D2als_v6")],
        ["OS disks of these 3 nodes", 3 * Q("os_disk_gib") * gp3, 3 * p4],
        ["NAT in 3 zones instead of 1", 2 * P.p(A, "VPC", "Regional NAT gateway hour (per active zone)") * H, 0.0],
        ["endpoints in 3 zones instead of 1", Q("endpoints") * 2 * P.p(A, "VPC", "interface endpoint hour (per zone)") * H, 0.0],
        ["public IPs for the 2 extra zones (NLB, NAT)", 4 * P.p(A, "VPC", "public IPv4 address in use") * H, 0.0],
        ["traffic between zones", xz, 0.0],
        ["control plane SLA", 0.0, P.p(Z, "AKS", "Standard tier (Uptime SLA)") * H],
    ]
    rows = [[n, money(a_), money(z_)] for n, a_, z_ in ha]
    rows.append(["**cost of HA per month**", f"**{money(sum(round(x[1], 2) for x in ha))}**", f"**{money(sum(round(x[2], 2) for x in ha))}**"])
    out["ha"] = table(["prod HA item, case C", "AWS", "Azure (standby on-demand)"], rows)

    # --- top 5 lines per provider (case C)
    rows = []
    for prov in PROVIDERS:
        top = sorted([x for x in R.lines("C", "high") if x["prov"] == prov], key=lambda x: -x["cost"])[:5]
        for x in top:
            rows.append([prov, x["env"], x["name"], f'{qty(x)} x {x["pstr"]}', money(x["cost"])])
    out["top5"] = table(["provider", "environment", "line", "quantity x unit price", "cost"], rows)
    # --- official sources of every price row used above (generated, so it cannot miss one)
    groups = {}
    for i in sorted(P.used):
        r = P.rows[i]
        url = r["source_url"]
        if url.startswith("https://prices.azure.com/api/retail/prices"):
            url = "https://prices.azure.com/api/retail/prices (Azure Retail Prices API, one query per meter ID)"
        g = groups.setdefault((r["provider"], url), {"items": [], "checked": set()})
        g["items"].append(f'{r["service"]}: {r["item"]}')
        g["checked"].add(r["checked"])
    rows = []
    for prov in (A, Z, "GitLab", "Statistics Finland", "ECB", "Zone.eu"):
        for (pv, url), g in groups.items():
            if pv == prov:
                items = sorted(set(g["items"]))
                shown = "; ".join(items) if len(items) <= 6 else "; ".join(items[:6]) + f"; and {len(items) - 6} more"
                rows.append([pv, url, len(items), shown, ", ".join(sorted(g["checked"]))])
    out["sources"] = table(["provider", "official source", "price rows used", "items", "checked"], rows)
    # billing rules: page rows that hold a rule, not a price used in a line (quoted from the page)
    rules = ("NLCU:", "backup storage up to 100", "free 100 GB per month is global", "Multi-AZ replication", "data transfer to EC2",
             "AWS managed key", "free egress when", "data processed counts", "Premium SSD v2: 3000", "stopped server",
             "CloudTrail: event history", "root volume deleted", "no instance charges after termination", "reducing the desired node count",
             "greater of the minimum", "billed per account")
    rows = []
    for prov in (A, Z):
        for r in P.rows:
            if r["provider"] == prov and r["price_type"] == "page" and any(k in r["item"] or k in f'{r["service"]}: {r["item"]}' for k in rules):
                rows.append([prov, f'{r["service"]}: {r["item"]}', f'"{r["match"]}"', r["source_url"]])
    out["rules"] = table(["provider", "billing rule used", "quote on the official page", "source"], rows)

    # Blocks of docs/risk-management.md come last, so the sources table above lists only the
    # price rows of docs/migration-cost.md.
    step, alerts = Q("budget_round_usd"), Q("budget_alerts")
    # --- first month: reservations are bought after 1 month of data, so prod runs on-demand
    # in month 1 (this document calculates case C with reservations from month 1)
    first = M.build(prod_res=False, test_spot=True, test_off=True, month=1, standby="high")
    res1 = M.build(prod_res=True, test_spot=True, test_off=True, month=1, standby="high")
    rows = []
    for prov in PROVIDERS:
        t_od, t_res = total(first, prov, "prod"), total(res1, prov, "prod")
        bud1 = max(step, math.ceil(t_od * (1 + Q("budget_headroom")) / step) * step)
        bud12 = max(step, math.ceil(total(R.lines("C", "high"), prov, "prod") * (1 + Q("budget_headroom")) / step) * step)
        rows.append([prov, money(t_od), money(t_res), money(t_od - t_res), money(bud1), money(bud12),
                     ", ".join(money(bud1 * a_ / 100) for a_ in alerts)])
    out["budgets-first-month"] = table(["provider", "prod month 1, on-demand", "prod month 1, reserved", "difference",
                                        "first-month prod budget", "normal prod budget (from month 2)",
                                        f"first-month alerts at {', '.join(str(a_) for a_ in alerts)} %"], rows)

    # --- GitLab hosted runner minutes of the test start and stop jobs (case C)
    jobs = [("start job (working days)", Q("working_days"), Q("runner_start_min")),
            ("check job 40 minutes after the start (working days)", Q("working_days"), Q("runner_check_min")),
            ("stop job (every day, also weekends and holidays)", M.days, Q("runner_stop_min")),
            ("retries of failed starts", Q("failed_starts_per_month") * Q("retries_per_failed_start"), Q("runner_start_min"))]
    rows, tot_min = [], 0.0
    for name, runs, mins in jobs:
        tot_min += runs * mins
        rows.append([name, num(round(runs, 2)), num(mins), num(round(runs * mins, 2))])
    free_min = 400
    P.p("GitLab", "GitLab.com", "Free tier", "page")
    extra = P.p("GitLab", "GitLab.com", "extra compute minutes", "page")
    rows.append(["**sum per month**", "", "", f"**{num(round(tot_min, 2))}**"])
    rows.append([f"cost: max(0, {num(round(tot_min, 2))} - {free_min} free) / 1000 x {money(extra)}", "", "",
                 money(max(0, tot_min - free_min) / 1000 * extra)])
    out["runner-minutes"] = table(["hosted runner job (cost factor 1)", "runs per month", "minutes per run", "minutes per month"], rows)

    return out


# ---------------------------------------------------------------- checks
def checks(R, out):
    Q, M = R.Q, R.M
    errors = []
    for case, sb, st in (("A", "high", "full"), ("B", "low", "full"), ("B", "high", "full"), ("C", "low", "full"),
                         ("C", "high", "full"), ("C", "high", "user")):
        L = R.lines(case, sb, st)
        for prov in PROVIDERS:
            t = total(L, prov)
            if abs(sum(total(L, prov, e) for e in ENVS) - t) > 0.005:
                errors.append(f"{case} {prov}: environments do not add up")
            if abs(sum(total(L, prov, None, c) for c in CATS) - t) > 0.005:
                errors.append(f"{case} {prov}: categories do not add up")
            for e in ENVS:
                if abs(sum(total(L, prov, e, c) for c in CATS) - total(L, prov, e)) > 0.005:
                    errors.append(f"{case} {prov} {e}: categories do not add up")
        for x in L:
            if not x["label"] or not x["source"]:
                errors.append(f"line without label or source: {x['name']}")
            if x["ptype"] in ("Reserved", "Reservation") and x["hours"] != "fixed":
                errors.append(f"reservation on {x['hours']} hours: {x['name']}")
            if x["hours"] in ("spot", "autoscaled") and x["ptype"] in ("Reserved", "Reservation", "SavingsPlan"):
                errors.append(f"reservation price on spot or autoscaled hours: {x['name']}")
            if x["ptype"] == "Spot" or "spot" in x["ref"]:
                if x["env"] != "test":
                    errors.append(f"spot outside test: {x['name']}")
            if x["unit"] == "GB" and x["kind"] != "transfer" and x["cost"] != 0:
                errors.append(f"GB price used outside data transfer: {x['name']}")
            if x["unit"] == "GB-month" and x["kind"] == "transfer":
                errors.append(f"storage price used as data transfer: {x['name']}")
            if abs(round(x["qty"] * x["price"], 2) - x["cost"]) > 0.005:
                errors.append(f"cost is not quantity x price: {x['name']}")
    # cases differ only where they should: the case C' changes only the Azure test system pool
    lc, lu = R.lines("C", "high"), R.lines("C", "high", "user")
    diff = [(a["name"], b["name"]) for a, b in zip(lc, lu) if a["cost"] != b["cost"]]
    if len(diff) != 1 or "system pool" not in diff[0][0]:
        errors.append(f"C' must differ from C only in the AKS system pool: {diff}")
    # usage formulas reproduce the [IA] values
    u = M.usage()
    if abs(u["egress"] - Q("egress_prod_gib") * M.gb) > 0.2:
        errors.append(f"egress formula {u['egress']:.1f} GB does not match [IA] {Q('egress_prod_gib')} GiB")
    up = M.usage(upper=True)
    if abs(up["egress"] - Q("egress_prod_upper_gib") * M.gb) > 0.2:
        errors.append("upper egress formula does not match [IA]")
    if abs(M.usage(month=12)["loki"] - 62.08) > 0.01:
        errors.append("Loki month 12 does not match [IA] 62.08 GiB")
    # AWS before Azure in every table header that names both, and in the provider rows
    for name, text in out.items():
        head = text.splitlines()[0]
        if "AWS" in head and "Azure" in head and head.index("AWS") > head.index("Azure"):
            errors.append(f"block {name}: Azure before AWS in the header")
        cells = [[c.strip(" *") for c in ln.split("|")[1:-1]] for ln in text.splitlines()[2:] if ln.startswith("|")]
        col = head.split("|")[1:-1]
        pcol = [i for i, c in enumerate(col) if c.strip() == "provider"]
        if pcol:
            i = pcol[0]
            seen = {}
            for c in cells:
                group = c[0] if i else ""
                seen.setdefault(group, []).append(c[i])
            for group, provs in seen.items():
                if A in provs and Z in provs and provs.index(A) > provs.index(Z):
                    errors.append(f"block {name}: Azure before AWS in group {group}")
    # every TOML quantity is used (a forgotten input would be a silent error)
    unused = sorted(set(Q.q) - Q.used)
    if unused:
        errors.append(f"quantities not used: {unused}")
    return errors


def render(out):
    return "\n\n".join(f"<!-- cost:{k} -->\n{v}\n<!-- /cost:{k} -->" for k, v in out.items())


def main():
    ap = argparse.ArgumentParser(description="Migration Cost Analysis calculations")
    ap.add_argument("--check", metavar="DOC", nargs="+",
                    help="compare the cost blocks in each DOC with a fresh calculation (each document holds its own blocks)")
    ap.add_argument("--block", help="print only this block")
    args = ap.parse_args()
    R = Report(Prices(PRICE_FILES), Quantities(QFILE))
    out = blocks(R)
    errors = checks(R, out)
    for e in errors:
        print("CHECK FAILED:", e, file=sys.stderr)
    if args.check:
        bad = 0
        for path in args.check:
            doc = open(path).read()
            found = dict(re.findall(r"<!-- cost:([a-z0-9-]+) -->\n(.*?)\n<!-- /cost:\1 -->", doc, re.S))
            own = RM_BLOCKS if os.path.basename(path) == "risk-management.md" else set(out) - RM_BLOCKS
            n_bad = 0
            for k in sorted(own, key=list(out).index):
                if k not in found:
                    print(f"MISSING  {path}: {k}")
                    n_bad += 1
                elif found[k] != out[k]:
                    print(f"DIFFERENT {path}: {k}")
                    n_bad += 1
            for k in found:
                if k not in own:
                    print(f"UNKNOWN  {path}: {k}")
                    n_bad += 1
            print(f"{path}: {len(own)} blocks, {len(own) - n_bad} identical")
            bad += n_bad
        print(f"{len(errors)} failed checks")
        return 1 if bad or errors else 0
    if args.block:
        print(out[args.block])
    else:
        print(render(out))
    return 1 if errors else 0


if __name__ == "__main__":
    sys.exit(main())
