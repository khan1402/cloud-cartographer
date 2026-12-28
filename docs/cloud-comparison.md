<!--
docs/cloud-comparison.md - Cloud Provider Comparison Document of Cloud Cartographer.
What: why Azure and AWS, the service mapping of every component, the chosen types and sizes,
free tiers, pricing models, unit prices and hidden costs, GitLab options and a decision table.
Prices: docs/pricing/*.csv (only the used rows). Re-check them: python3 scripts/check-prices.py
-->

# Cloud Provider Comparison Document

This document compares **Microsoft Azure** (Azure Kubernetes Service, region Sweden Central)
and **Amazon Web Services** (Amazon Elastic Kubernetes Service, region Europe (Stockholm),
`eu-north-1`) for the Sample application, its monitoring stack and its CI/CD.

- Sizes and traffic come only from `docs/infrastructure-analysis.md` (short name **[IA]**),
  mainly sections 8 to 11.
- This document gives **unit prices and small examples**. The monthly total for the whole
  project is in the Migration Cost Analysis.
- All prices and facts were read on **2026-12-28** from official sources (section 15). Every
  price is in `docs/pricing/aws-prices.csv`, `docs/pricing/azure-prices.csv` or
  `docs/pricing/gitlab-prices.csv` with its SKU or meter ID, unit and source URL.

Labels:
- **ASSUMPTION**: a chosen value; the reason is given.
- **ESTIMATE**: calculated; the calculation is shown.
- **NOT CONFIRMED**: an official source was not found; listed again in section 14.

---

## 1. Why Azure and AWS

The project description asks for 2 of the 3 leading providers (AWS, Google Cloud, Azure).

| reason | AWS | Azure |
|---|---|---|
| market share, Q3 2026 (Synergy Research Group, 2026-10-29) | 26 %, number 1 | 19 %, number 2 |
| region near the users, in the EU | Europe (Stockholm), `eu-north-1`, "a minimum of three" Availability Zones per region | Sweden Central, 3 availability zones |
| use in companies | the largest share of cloud revenue, so the most used by companies | the second largest share |
| managed Kubernetes in standard mode | EKS (not Auto Mode, not Fargate) | AKS (not AKS Automatic) |
| managed PostgreSQL 17 with HA across zones | Amazon RDS for PostgreSQL, Multi-AZ | Azure Database for PostgreSQL flexible server, zone-redundant HA |

- Market share is measured by revenue: "Q3's worldwide market share for these companies was
  26%, 19%, and 16%, respectively" (Amazon, Microsoft, Google).
- Google Cloud also has a close region: `europe-north1` in Hamina, Finland, with zones a, b
  and c. It is not compared because the task asks for two providers, and Google Cloud has the
  smallest share of the three. Its region would be a valid choice too.
- Both chosen regions are in Sweden, so the data stays in the EU, and the two providers are
  compared in the same place.

---

## 2. Assumptions, units and sources

- Currency USD, pay-as-you-go list price, without VAT or other taxes.
- 1 month = **730 hours**. Per-day prices: 730 / 24 = 30.4167 days per month.
- Same assumptions for both providers: same traffic, same storage, comparable node sizes.
- AWS prices: AWS Price List bulk files for `eu-north-1` (EC2 file published 2026-12-24) and
  the data file of the official spot price page. Azure prices: Azure Retail Prices API.
  Prices without a machine-readable source (support plans, budgets, free tiers, GitLab) come
  from the official pricing pages.
- Reserved prices: AWS Standard Reserved Instances, 1 or 3 years, **No Upfront**. Azure
  reservations: the API gives the total price for the term; per hour = total / 8760 (1 year)
  or / 26280 (3 years).
- Spot prices change often. The values here are those of 2026-12-28.
- All calculations were checked with a script.

Units: "GB" in the price lists.
- Storage is binary on both. Amazon S3: "1 GB is 2^30 bytes. This unit of measurement is also
  known as a gibibyte (GiB)". Azure Blob Storage: "1 GB = 2^30 bytes". So 1 GiB from [IA] =
  1 GB of storage.
- Data transfer: neither provider states the size of a "GB" on the pages read. NOT CONFIRMED.
  This document uses the larger value: 1 GB = 10^9 bytes, so **1 GiB = 1.073741824 GB**.
  Examples: test egress 104.4 GiB per month = 112.1 GB; prod egress (daily profile, [IA] 8.2)
  1258.1 GiB = 1350.9 GB.
- Test egress, ESTIMATE: 125.0 KiB/s at 100 users ([IA] 8.2) x 8 h x 3600 s x 30.4167 days
  (ASSUMPTION of [IA] 10.7 and 12: 100 users for 8 h per day) = 104.4 GiB per month.

---

## 3. Service mapping

### 3.1 Managed services per component

| component ([IA] section) | AWS | Azure |
|---|---|---|
| accounts: test, prod, shared (10.1) | 3 accounts in AWS Organizations | 3 subscriptions under a management group |
| Kubernetes control plane (10.4) | EKS, standard support. Private endpoint access only | AKS, Standard mode. Test: Free tier. Prod: Standard tier (uptime SLA). Private cluster |
| node groups main, monitoring, tools (10.5) | managed node groups with the Cluster Autoscaler | node pools with the cluster autoscaler (prod main is the system pool, 4.5) |
| network plugin with NetworkPolicy (10.4) | Amazon VPC CNI with network policy, prefix delegation | Azure CNI Overlay with Cilium data plane |
| block volumes, `WaitForFirstConsumer` (10.7) | EBS gp3 | Premium SSD v2 for volumes; Premium SSD for OS disks |
| PostgreSQL 17, HA in prod (10.6) | Amazon RDS for PostgreSQL; prod Multi-AZ DB instance (one synchronous standby) | Azure Database for PostgreSQL flexible server, General Purpose; prod with zone-redundant HA |
| private container registry, shared (10.9) | Amazon ECR, private repositories | Azure Container Registry, Premium (needed for private endpoints) |
| log bucket for Loki (10.7, 10.8) | S3 Standard | Blob Storage, Hot, ZRS in prod, LRS in test |
| network (10.2) | VPC per account, peering shared to test and shared to prod | virtual network per account, peering shared to test and shared to prod |
| external load balancer (10.4) | Network Load Balancer by the AWS Load Balancer Controller | Standard Load Balancer, public frontend |
| internal load balancer (10.4) | internal Network Load Balancer | Standard Load Balancer, internal (`service.beta.kubernetes.io/azure-load-balancer-internal: "true"`) |
| outbound internet (10.3) | regional NAT gateway (one resource, billed per active zone) | NAT Gateway StandardV2 (zone-redundant) |
| private endpoints (10.3) | interface endpoints (ECR API, ECR Docker, STS) and the S3 gateway endpoint | Private Link private endpoints (ACR, Blob, Key Vault); the database uses VNet integration |
| VPN, shared (9.2) | WireGuard server on a small EC2 instance; managed option: AWS Client VPN | WireGuard server on a small VM; managed option: VPN Gateway VpnGw1AZ point-to-site |
| public DNS zone `<domain>`, shared (9.2) | Route 53 public hosted zone | Azure DNS public zone |
| private DNS zones `test.internal.<domain>`, `prod.internal.<domain>` (9.2) | Route 53 private hosted zones, associated with the environment VPC and the shared VPC | Azure Private DNS zones, linked to the environment network and the shared network |
| TLS (9.2) | cert-manager with Let's Encrypt on both; the database with the provider CA | same |
| secrets (10.9) | Secrets Manager (keys in KMS) + External Secrets Operator | Key Vault + External Secrets Operator |
| workload identity (9.1) | EKS Pod Identity | Microsoft Entra Workload ID |
| user identity and RBAC (9.1) | IAM Identity Center, IAM roles | Microsoft Entra ID groups, Azure RBAC |
| encryption at rest | AWS managed or KMS keys (EBS, S3, ECR, RDS) | platform-managed keys (disks, Blob, ACR, PostgreSQL) |
| budgets and cost alerts | AWS Budgets | Microsoft Cost Management budgets |

### 3.2 Self-managed components (same on both providers)

| component | where it runs | provider-specific part |
|---|---|---|
| Prometheus, Grafana, Loki, Alloy, Postgres exporter | monitoring node group of each environment | Loki writes to Blob or S3 with workload identity |
| ArgoCD | tools node group of each cluster | none (pulls from GitLab.com through NAT) |
| GitLab runner (Kubernetes executor) | tools node group of the test cluster | pushes images to ACR or ECR |
| Traefik, external and internal | external in main, internal in tools | the Service annotations of the load balancer (4.6) |
| cert-manager, ExternalDNS, External Secrets | tools node group | DNS and secret store APIs with workload identity |
| Cluster Autoscaler | tools node group (EKS only) | AKS runs it "in the managed control plane" |
| AWS Load Balancer Controller | tools node group (EKS only) | AKS has the cloud controller built in |
| WireGuard and a DNS forwarder | one small VM in the shared account | section 9 |

### 3.3 Not used

- No EKS Auto Mode, no Fargate, no AKS Automatic. The Azure price list shows AKS Automatic
  meters; they are not used.
- No managed monitoring: no Amazon Managed Prometheus or Grafana, no CloudWatch Container
  Insights, no Azure Monitor managed Prometheus, no Container Insights. The database logs stay
  in the database service (RDS log files, Azure PostgreSQL server logs).

---

## 4. Kubernetes on AKS and EKS

### 4.1 Control plane, tiers and versions

| item | AWS EKS | Azure AKS |
|---|---|---|
| control plane price | 0.10 per hour per cluster (standard support) | Free tier: free ("Free (only pay for underlying resources)"), no SLA. Standard tier: 0.10 per hour |
| SLA of the API server | included in the 0.10 per hour: "Monthly Uptime Percentage of at least 99.95%" | Standard tier "With availability zones: 99.95%"; Free tier best effort |
| choice | test and prod: 73.00 per month each | test: Free tier; prod: Standard tier (73.00 per month) |
| version | 1.37: in standard support until 2027-12-01 | 1.37: GA Oct 2026, end of life Oct 2027 |
| after the support end | extended support: plus 0.50 per hour (365.00 per month) | LTS only with the Premium tier: 0.60 per hour (438.00 per month) |

- Kubernetes **1.37** is in standard support on both providers and is the local version
  (v1.37.0). The next upgrade must be done before October 2027 (AKS) and 2027-12-01 (EKS),
  or the extra support price applies.
- The Azure price list has a meter "FreeTierInfrastructureCost Uptime SLA" at 0.05 per hour
  in Sweden Central. Its meaning was not found in the official pages, which say the Free tier
  control plane is free. This document treats the Free tier as free. NOT CONFIRMED.

### 4.2 Network plugin, subnets and pods per node

- **EKS needs subnets in 2 zones**: "The subnets must be in at least two different
  Availability Zones". The RDS subnet group too: "Each DB subnet group should have subnets in
  at least two Availability Zones". So the AWS test network needs subnets in 2 zones, even
  if the nodes and the database run in one zone. Azure has no such rule: subnets in Azure are
  not bound to a zone.
- **EKS pods per node**: without prefix delegation the limit is ENIs x (IPs per ENI - 1) + 2
  (nodeadm code). From the official instance data file: c6i.large and m6i.large 3 x (10 - 1)
  + 2 = **29**, c6i.xlarge 4 x (15 - 1) + 2 = **58**. The busiest node (one prod tools node
  alone, 4.4) needs 29 pods, so 29 is too tight.
  - Decision: **prefix delegation** (VPC CNI) with **max pods 50** on every node group.
    Prefixes need Nitro instances (c6i and m6i are Nitro) and free contiguous /28 blocks in
    the node subnets. Managed node groups allow up to 110 for "instances with less than 30
    vCPUs".
  - Set it with `maxPodsExpression` in the nodeadm `NodeConfig`, because nodeadm calculates
    the memory reserve from this value (4.4).
- **AKS pods per node**: Azure CNI Overlay supports "250 pods per node". Decision: **max pods
  50** (system pools need at least 30), because the AKS memory reserve grows with max pods.
- NetworkPolicy: EKS needs "Version 1.21.0 (or later) of Amazon VPC CNI". AKS: Cilium data
  plane. Azure Network Policy Manager is not used: "Starting on September 30, 2028, AKS no
  longer supports Azure Network Policy Manager (NPM) on Linux nodes".

### 4.3 System pods

[IA] 11.1 assumed 100 m / 200 Mi per node for the provider's pods and left out the cluster
pods. Below are the real requests from official manifests and charts. A pod without published
requests gets **ASSUMPTION 50 m / 64 Mi**, the size of the largest published small provider
pods (aws-node 50 m, cloud-node-manager 50 m / 50 Mi).

DaemonSet pods per node:

| pod | AWS EKS requests | source | Azure AKS requests | source |
|---|---|---|---|---|
| network plugin | aws-node 50 m / 0 Mi (2 containers x 25 m, includes the network policy agent) | VPC CNI manifest `aws-k8s-cni.yaml` | cilium agent 50 m / 64 Mi; azure-cns 50 m / 64 Mi; azure-ip-masq-agent 50 m / 64 Mi | ASSUMPTION (AKS add-ons, no published requests) |
| kube-proxy | 50 m / 64 Mi | ASSUMPTION (EKS add-on) | 50 m / 64 Mi | ASSUMPTION (listed for 1.37 in the AKS release table; it may not run with Cilium) |
| storage driver | ebs-csi-node 30 m / 104 Mi | `aws-ebs-csi-driver` chart 2.70.0, rendered | csi-azuredisk-node 30 m / 60 Mi | `azuredisk-csi-driver` chart 1.36.0, rendered |
| other | eks-pod-identity-agent 0 m / 0 Mi (chart sets no requests) | `eks-pod-identity-agent` chart | cloud-node-manager 50 m / 50 Mi | `cloud-provider-azure` chart 1.37.6 |
| ours: Alloy, node-exporter | 80 m / 192 Mi | [IA] 11.1 | 80 m / 192 Mi | [IA] 11.1 |
| **total per node** | **210 m / 360 Mi, 6 pods** | | **360 m / 558 Mi, 8 pods** | |

- The Azure Files CSI driver is turned off (`--disable-file-driver`): the project uses no
  file shares. That saves its node pod (30 m / 60 Mi).

Cluster pods (Deployments):

| pod | AWS EKS | Azure AKS |
|---|---|---|
| CoreDNS | 2 x 100 m / 70 Mi (upstream CoreDNS manifest; EKS add-on not published) | 2 x 100 m / 70 Mi (same upstream values, ASSUMPTION) + coredns-autoscaler 1 x 50 m / 64 Mi (ASSUMPTION) |
| metrics-server | 2 x 100 m / 200 Mi (upstream manifest) | 2 x 100 m / 200 Mi (upstream values, ASSUMPTION) |
| storage controller | ebs-csi-controller 2 x 50 m / 192 Mi (chart) | csi-azuredisk-controller 2 x 60 m / 120 Mi (chart; ASSUMPTION that AKS runs it on the nodes) |
| other | AWS Load Balancer Controller 2 x 10 m / 64 Mi ([IA] rule for small controllers, its chart sets no requests) | konnectivity-agent 2 x 50 m / 64 Mi (ASSUMPTION) |
| cluster autoscaler | in tools, 100 m / 300 Mi ([IA] 11.2) | in the managed control plane: no pod on the nodes |
| **total** | **520 m / 1052 Mi, 8 pods** | **670 m / 972 Mi, 9 pods** |

Placement: on EKS the cluster pods are placed in the tools node group (add-on node selectors,
ASSUMPTION). On AKS, AKS places system pods on the system pool (prod main, test tools, 4.5).

### 4.4 Usable capacity and the capacity check

Reserve per node:
- EKS (nodeadm): CPU 6 % of the first core, 1 % of the second, 0.5 % of cores 3 and 4; memory
  11 MiB x max pods + 255 MiB; eviction 100 Mi. With max pods 50: 11 x 50 + 255 + 100 =
  **905 MiB** on every type.
- AKS: CPU 100 m (2 cores) or 140 m (4 cores); memory "20 MB * Max Pods supported on the Node
  + 50 MB or 25% of the total system memory", whichever is less, + 100 Mi eviction. With max
  pods 50: min(1050, 25 %) + 100. MB is taken as MiB (the larger reserve).

| type | vCPU / RAM | reserve CPU / RAM | usable CPU / RAM |
|---|---|---|---|
| c6i.large | 2 / 4096 MiB | 70 m / 905 MiB | 1930 m / 3191 MiB |
| m6i.large | 2 / 8192 MiB | 70 m / 905 MiB | 1930 m / 7287 MiB |
| c6i.xlarge | 4 / 8192 MiB | 80 m / 905 MiB | 3920 m / 7287 MiB |
| D2als_v6 | 2 / 4096 MiB | 100 m / 1124 MiB | 1900 m / 2972 MiB |
| D2as_v6 | 2 / 8192 MiB | 100 m / 1150 MiB | 1900 m / 7042 MiB |
| D4als_v6 | 4 / 8192 MiB | 140 m / 1150 MiB | 3860 m / 7042 MiB |

Check: requests of [IA] 11.3 and 11.5 + DaemonSets per node + cluster pods where they run, in
% of the usable capacity. ESTIMATE.

| case | EKS CPU / RAM | AKS CPU / RAM | result |
|---|---|---|---|
| prod main, 3 nodes, 1000 users | 61.9 % / 13.7 % | 72.5 % / 21.6 % | fits on both |
| prod main, **one zone down** (2 nodes) | 90.2 % / 18.1 % | **104.1 %** / 28.5 % | EKS: fits. AKS: does not fit; the autoscaler must add a third node in a remaining zone |
| prod monitoring, one node alone | 47.7 % / 38.3 % | 56.3 % / 42.5 % | fits on both |
| prod tools, 2 nodes | 46.9 % / 59.5 % | 39.2 % / 47.8 % | fits on both |
| prod tools, **one node alone** (zone down) | 82.9 % / **107.8 %** | 59.5 % / 76.9 % | EKS: does not fit; the autoscaler must add a second node in a remaining zone. AKS: fits |
| test main, 2 backend pods | 78.2 % / 26.3 % | 87.4 % / 34.9 % | fits; a third backend pod needs a second node (max 2) |
| test monitoring | 34.7 % / 71.5 % | 43.2 % / 83.4 % | fits |
| test tools with a CI job | 53.6 % / 62.1 % (1 x c6i.xlarge) | 34.5 % / 34.8 % (2 x D4als_v6, 4.5) | fits |

When the cluster autoscaler must add a node:
- It adds a node only when a pod is **pending** (cannot be scheduled by its requests). Real
  use is lower than the requests: [IA] 11.3 measured 4027.2 m of real use for 1000 users,
  which runs on 2 nodes.
- AKS prod main, one zone down: 6650 m + 670 m of pods need 3 nodes of 3860 m - 360 m. Some
  backend pods stay pending until the new node is ready; the running pods carry the load. The
  main group max is 9, so there is room.
- EKS prod tools, one zone down: the cluster pods (CoreDNS, metrics-server, EBS controller,
  load balancer controller) and the tools need 3440 MiB on a node with 3191 MiB. The Cluster
  Autoscaler pod itself runs in this group. If it is one of the pending pods, nobody adds a
  node. The priorities below solve this.
- Test main: [IA] 11.5 measured 468.2 m at the 100-user peak. ESTIMATE: a third backend pod
  is needed above 2 x 350 m / (468.2 m / 100 users) = 149.5 users; then the autoscaler adds
  the second main node.
- Pods per node: the busiest node is the EKS prod tools node alone with 15 + 8 + 6 = 29 pods
  (limit 50). On AKS the busiest is a main node with one zone down: 9 + 9 + 8 = 26 (limit 50).

EKS prod tools with one zone down: priorities (NOT TESTED)
- Decision: the Cluster Autoscaler runs with `priorityClassName: system-cluster-critical`.
  This is already the default of the official chart (cluster-autoscaler 9.61.0, app version
  1.37.0, `values.yaml`: `priorityClassName: "system-cluster-critical"`). The value is kept
  explicitly in the values file, so a chart change cannot remove it.
- Why it works: the scheduler "orders pending Pods by their priority", and when a pod cannot
  be scheduled, it "tries to preempt (evict) lower priority Pods" (Kubernetes documentation).
  So the autoscaler starts first, even on a full node.
- The other cluster pods have the same class by default: metrics-server v0.9.2 manifest, EBS
  CSI controller (chart 2.70.0), AWS Load Balancer Controller (chart 3.8.0), CoreDNS (upstream
  manifest; ASSUMPTION that the EKS add-on keeps it).
- Check, one c6i.large (1930 m / 3191 MiB usable): DaemonSets 210 m / 360 Mi + critical pods
  620 m / 1352 Mi (autoscaler 100 m / 300 Mi, CoreDNS 2 x 100 m / 70 Mi, metrics-server
  2 x 100 m / 200 Mi, EBS controller 2 x 50 m / 192 Mi, load balancer controller 2 x 10 m /
  64 Mi) = **43.0 % CPU, 53.7 % RAM**. The critical pods fit on one node.
- Left for the pods with priority 0: 1930 - 210 - 620 = 1100 m and 3191 - 360 - 1352 =
  1479 Mi. They need 770 m / 1728 Mi: ArgoCD 5 pods (application controller 250 m / 512 Mi,
  repo-server 100 m / 256 Mi, server 50 m / 128 Mi, ApplicationSet 50 m / 64 Mi, Redis
  50 m / 64 Mi), cert-manager 3 x 10 m / 64 Mi, ExternalDNS 10 m / 64 Mi, External Secrets
  3 x 10 m / 64 Mi, internal Traefik 2 x 100 m / 128 Mi.
- **1728 - 1479 = 249 Mi are missing.** Pods with priority 0 and together at least 249 Mi
  wait, for example the ArgoCD application controller (512 Mi), or the repo-server (256 Mi),
  or both internal Traefik pods (2 x 128 Mi). Which ones wait is not fixed, because they have
  the same priority. While the ArgoCD controller waits, nothing is synced; the application
  keeps running.
- The waiting pods have priority 0, above the autoscaler cutoff of -10 (Cluster Autoscaler
  FAQ: pods below the cutoff "don't cause scale up"). So the autoscaler adds a tools node in
  a remaining zone (max 3), and the waiting pods start there.

Alternative (NOT TESTED): prod tools on **m6i.large** (2 vCPU, 8 GiB) instead of c6i.large.
- One node alone: 1600 m / 3440 Mi on 1930 m / 7287 MiB = **82.9 % CPU, 47.2 % RAM**. 2 nodes:
  46.9 % CPU, 26.1 % RAM. No pod waits when a zone is down.
- Price: 2 x (0.102 - 0.091) x 730 = **16.06 more per month** on-demand, or 2 x (0.06747 -
  0.0602) x 730 = 10.61 more with the 1-year reservation.
- Not chosen: the priority setting costs nothing, and the waiting pods are not on the user
  path. The Migration Cost Analysis can still choose it.

### 4.5 AKS system node pool

AKS rules: "Spot node pools require user node pools". "System node pools require a VM SKU of
at least 4 vCPUs and 4 GB of memory". "System pools must contain at least two nodes but the
recommendation is three nodes". B-series VMs are not allowed.

- **Test**: the tools pool becomes the system pool with **2 x D4als_v6 on-demand**
  (0.344 per hour, 251.12 per month). One D4als_v6 on spot would cost 0.031786 per hour
  (23.20 per month). Main and monitoring stay on spot. A separate system pool would need the
  same 2 x 4 vCPU and add nodes.
- **Prod**: the main pool (3 x D4als_v6, 4 vCPU, one per zone) is the system pool.
  - Microsoft recommends something else: "The recommendation is to schedule your application
    pods on user node pools, and dedicate system node pools to only critical system pods",
    with the taint `CriticalAddonsOnly=true:NoSchedule`. The risk: a busy application pod can
    disturb CoreDNS or the network pods.
  - Why this project does it: cost, and the project description asks for exactly three node
    groups. The requests in 4.4 include the system pods, and every application container has
    a memory limit ([IA] 11.1).
  - Alternative: a dedicated system pool of 3 x D4als_v6 = **0.516 per hour, 376.68 per
    month** on-demand (222.25 per month with a 1-year reservation). With it, main loses the
    670 m / 972 Mi of cluster pods.
- EKS has no system pool. Its cluster pods go to the tools node group (4.3).

### 4.6 Autoscaler, NetworkPolicy and the client IP at Traefik

- Cluster autoscaler: AKS has it built in per node pool; "AKS manages the cluster autoscaler
  on your behalf and runs it in the managed control plane". EKS supports the Kubernetes
  Cluster Autoscaler (self-managed, in tools).
- Client IP at Traefik ([IA] 10.4, login rate limit):
  - AWS NLB: "an NLB with IP targets doesn't pass the client source IP address, unless you
    specifically configure it". With instance targets the pods may still not see it "if you're
    using instance mode with externalTrafficPolicy set to Cluster". Decision: **instance
    targets with `externalTrafficPolicy: Local`**. Proxy protocol v2 is not used: the
    controller warns against it with instance mode and `Local`.
  - Azure: "To maintain the client's IP address, you must set
    service.spec.externalTrafficPolicy to local". Decision: **`externalTrafficPolicy: Local`**.
  - So both use the same Traefik Service setting. `Local` sends traffic only to nodes with a
    Traefik pod; the 3 replicas spread over 3 zones cover this.

---

## 5. Chosen types and sizes

### 5.1 Node groups

Sizes from [IA] 10.5. Prices per hour, Linux.

| environment | node group | [IA] size | min / max | AWS type | AWS price | Azure type | Azure price |
|---|---|---|---|---|---|---|---|
| prod | main | 4 vCPU, 8 GiB, compute-optimised | 3 / 9 | c6i.xlarge | 0.182 on-demand; 0.12039 (1-year reserved) | D4als_v6 (system pool) | 0.172 on-demand; 0.1015 (1-year reserved) |
| prod | monitoring | 2 vCPU, 8 GiB | 2 / 3 | m6i.large | 0.102; 0.06747 | D2as_v6 | 0.097; 0.0572 |
| prod | tools | 2 vCPU, 4 GiB | 2 / 3 | c6i.large | 0.091; 0.0602 | D2als_v6 | 0.086; 0.0507 |
| test | main | 2 vCPU, 4 GiB | 1 / 2 | c6i.large spot | 0.0308 | D2als_v6 spot | 0.015893 |
| test | monitoring | 2 vCPU, 4 GiB | 1 / 1 | c6i.large spot | 0.0308 | D2als_v6 spot | 0.015893 |
| test | tools | 4 vCPU, 8 GiB, 50 GiB disk | AWS 1 / 2; Azure 2 / 3 | c6i.xlarge spot | 0.0649 | D4als_v6 on-demand (system pool, 4.5) | 0.172 |

- All types have 4 GiB per 2 vCPU or 8 GiB per 2 vCPU, as in [IA]. c6i.large and D2als_v6 are
  compute-optimised ratios (2 GiB per vCPU), so "tools, general purpose" in [IA] is in fact a
  compute-optimised size (section 13).
- Why these generations: c6i and m6i (Intel) are the cheapest x86 types with reserved prices;
  c7i.xlarge costs 0.1911 per hour, 5.0 % more than c6i.xlarge. On Azure, Dalsv6 and Dasv6
  (AMD) are the cheapest current x86 types. Arm types (Graviton, Cobalt) are not used for nodes
  because the images are built for amd64.
- The Dalsv6 and Dasv6 series have "No local storage", so ephemeral OS disks are not possible
  ("Ephemeral OS disks are supported on VM sizes with local SSD storage"). The OS disks are
  managed disks (5.3).

### 5.2 Database

| | AWS prod | Azure prod | AWS test | Azure test |
|---|---|---|---|---|
| class | db.m8g.large, 2 vCPU, 8 GiB (Graviton4) | General Purpose D2ds_v5, 2 vCores, 8 GiB | db.t4g.micro, 2 vCPU, 1 GiB, burstable | General Purpose D2ds_v5, 2 vCores, 8 GiB |
| HA | Multi-AZ DB instance: "synchronous standby replica in a different Availability Zone" | zone-redundant HA (✅ for Sweden Central) | Single-AZ | no HA |
| compute price per hour | 0.354 (both instances included) | **2 x 0.187 = 0.374**: "You are billed for the provisioned compute and storage for both the primary and secondary replica" | 0.016 | 0.187 |
| per month | 258.42 | 273.02 | 11.68 | 136.51 |
| storage, smallest | gp3 20 GiB (range "20–65,536 GiB"), 3000 IOPS and 125 MiB/s baseline | 32 GiB (the smallest size in the storage table; a stated minimum was not found, NOT CONFIRMED) | gp3 20 GiB | 32 GiB |
| storage price | 0.24 per GB-month (Multi-AZ): 20 x 0.24 = 4.80 per month | 0.1369 per GB-month, billed twice: 2 x 32 x 0.1369 = 8.76 per month | 0.12: 2.40 per month | 32 x 0.1369 = 4.38 per month |
| backups | 30 days ("between 0 and 35 days"), point-in-time recovery | 30 days (7 to 35), point-in-time recovery | 7 days | 7 days |
| free backup storage | "up to 100% of your total database storage"; above: 0.09 per GB-month | "up to 100% of your total provisioned server storage"; above: 0.103 per GB-month | same | same |
| database logs, 7 days | `rds.log_retention_period` = 10080 ("from 1 day (1,440 minutes) to 7 days (10,080 minutes)") | server logs, retention 7 days | 4320 (3 days) | 3 days |
| PostgreSQL 17 | 17.12 listed | 17.12 ("The current minor release is 17.12") | same | same |

- **Azure test does not plan with Burstable** in Sweden Central: the official region table of
  the PostgreSQL overview marks Burstable ❌ (not available) for Sweden Central, so this
  document does not plan with it. The price API still lists B1MS at 0.0199 per hour for
  `swedencentral`; whether it can be created there was not tested. So Azure test uses the
  smallest General Purpose class (0.187 per hour). This is the largest price gap between the
  providers for the same role (0.016 against 0.187 per hour).
- Data is 7.46 MiB ([IA] 10.6), so the backups of 30 days stay far inside the free amount.
- RDS Multi-AZ prices for db.m8g.large and the Azure HA total both cover the primary and the
  standby.

### 5.3 Volumes and disks

| volume ([IA] 10.7) | size | AWS gp3 (0.0836 per GB-month) | Azure Premium SSD v2 (0.00011 per GiB-hour = 0.0803 per GiB-month) |
|---|---|---|---|
| Prometheus prod | 35 GiB | 2.926 | 2.811 |
| Prometheus test | 30 GiB | 2.508 | 2.409 |
| Loki WAL prod / test | 10 / 5 GiB | 0.836 / 0.418 | 0.803 / 0.402 |
| Grafana | 1 GiB | 0.084 | 0.08 |
| node OS disk | 30 GiB | gp3: 2.508 | Premium SSD P4 (32 GiB tier): 5.8072 |
| test tools OS disk | 50 GiB | gp3: 4.18 | Premium SSD P6 (64 GiB tier): 11.2272 |

Prices per month. Billed size for small disks:

| size | AWS gp3 | Azure Premium SSD v2 | Azure Premium SSD (billed tier) |
|---|---|---|---|
| 1 GiB | 0.084 | 0.08 | P1 (4 GiB): 0.78 |
| 5 GiB | 0.418 | 0.402 | P2 (8 GiB): 1.56 |
| 10 GiB | 0.836 | 0.803 | P3 (16 GiB): 3.12 |
| 30 GiB | 2.508 | 2.409 | P4 (32 GiB): 5.8072 |
| 35 GiB | 2.926 | 2.811 | P6 (64 GiB): 11.2272 |

- Azure Premium SSD is billed by tier: a 35 GiB volume pays for 64 GiB. Premium SSD v2 is
  billed per GiB (1 GiB to 64 TiB, 3000 IOPS and 125 MB/s included), so all PVCs use it.
- Premium SSD v2 "can't be used as an OS disk". OS disks are Premium SSD.
- gp3 is billed per GB. EBS includes 3000 IOPS and 125 MiB/s on gp3.

### 5.4 Shared account

| item | AWS | Azure |
|---|---|---|
| registry | ECR, 0.10 per GB-month; images 5 tags x (11.2 + 20.4) MiB = 0.154 GiB, plus build cache | ACR Premium 1.6666 per day (50.69 per month), 500 GiB included |
| public DNS zone | Route 53, 0.50 per zone-month | Azure DNS, 0.50 per zone-month |
| VPN server with DNS forwarder | t4g.nano, 0.0043 per hour | B1ls, 0.0054 per hour (or B1s, free for 12 months, 6.4) |
| GitLab | GitLab.com Free (section 11) | same |

### 5.5 Availability in the regions

- Both price lists have the chosen node types and their spot versions in these regions.
- PostgreSQL 17: 17.12 on both. Zone-redundant HA is ✅ for
  Sweden Central. RDS Multi-AZ prices exist for `eu-north-1`.
- Sweden Central has 3 zones; AWS: "Each AWS Region consists of a minimum of three" zones.
- Not checked: whether every type is offered in every zone. That needs an account
  (`az vm list-skus`, `aws ec2 describe-instance-type-offerings`). NOT CONFIRMED.

---

## 6. Free tier

### 6.1 What both offer

| | AWS | Azure |
|---|---|---|
| credit | "USD $100 in credits after you create an account regardless of your account plan", plus "up to an additional USD $100" for activities | $200 credit |
| duration | Free account plan: "ends after six months or when your credits are fully used" | credit: 30 days; some services free for 12 months (new customers) |
| after the end | "your account closes automatically"; content kept 90 days; upgrade to the Paid plan to keep it; remaining credits apply to later bills | move to pay-as-you-go, or the services stop; after 12 months normal prices |
| limits | Free plan: only eligible services; no Reserved Instances or Savings Plans | 12 months: 750 hours each of B1s, B2pts v2, B2ats v2; PostgreSQL Burstable B1MS 750 hours + 32 GB storage + 32 GB backup; 1 ACR Standard registry with 100 GB |
| always free (used here) | 100 GB internet egress per month "aggregated across all AWS Services and Regions"; 20,000 KMS requests per month; budget monitoring and 2 action budgets | AKS "cluster management is free" (Free tier); Cost Management "at no additional cost"; first 100 GB internet egress per month (price API tier 0) |

### 6.2 Several accounts

- AWS: "Free account plans will automatically upgrade to paid plan if you join AWS
  Organizations". This project needs Organizations (3 accounts), so all accounts are on the
  Paid plan from the start. The credits stay: with credit sharing, AWS applies a credit "To
  the service charges of the account that owns the credit", then "To the AWS account with the
  highest spend". Whether each new member account gets its own $100: NOT CONFIRMED.
- Azure: the free account is one subscription. Whether the 12-month free amounts apply to the
  other subscriptions under the same account: NOT CONFIRMED.

### 6.3 Which components fit, with our numbers

| component | AWS | Azure |
|---|---|---|
| test control plane | no (0.10 per hour; only the credits cover it) | **yes**: AKS Free tier (no SLA) |
| prod control plane | no | no (the SLA needs the Standard tier) |
| nodes | no free type; credits only | no: the free B-series are too small and not allowed in system pools |
| VPN server | no (t4g.nano 6.79 per month with its IP) | **yes**: one B1s runs 730 hours per month, below 750 hours, for 12 months |
| test database | no; credits only | no: the free B1MS is Burstable, marked as not available in Sweden Central |
| registry | no; credits only | partly: ACR Standard with 100 GB fits the 0.154 GiB of images, but Standard has no private endpoint (Premium needed, 5.4) |
| test egress, 104.4 GiB = 112.1 GB per month | almost: (112.1 - 100) x 0.09 = **1.09** per month, if nothing else uses the 100 GB | almost: (112.1 - 100) x 0.087 = **1.05** per month |
| budgets, cost alerts | **yes** | **yes** |
| KMS requests | **yes** (below 20,000 per month, ASSUMPTION for few secrets) | Key Vault has no free amount: 0.03 per 10,000 operations |
| credits | $100 to $200: a part of the first month | $200 for 30 days: a part of the first month |

The prod environment cannot run inside any free tier: it needs HA, an SLA and reserved
capacity.

### 6.4 Free tier maximization

- Use the free AKS tier for the test cluster; keep the Standard tier only in prod.
- On Azure, run the WireGuard server on B1s in the first 12 months: the server costs 0 instead
  of 0.0054 x 730 = 3.94 per month for B1ls (B1s itself would cost 0.0108 x 730 = 7.88). The
  public IP (0.005 x 730 = 3.65) and the OS disk (P4, 5.8072, 9.1) are still paid: the free
  list names no managed disk. Per month: B1ls 3.94 + 3.65 + 5.8072 = 13.40, B1s in the first
  12 months 3.65 + 5.8072 = 9.46, so the saving is 3.94 per month (5.4 and 9.1 use the same
  prices).
- Keep test egress below 100 GB per month where possible: enable gzip for the JavaScript file
  ([IA] 6.2), which is 97.2 % of the response bodies.
- Use the credits for the first deployments and the cloud tests of the migration project.
- Budgets and alerts are free on both: set them up first (Risk Assessment & Management Plan).

---

## 7. Pricing models

### 7.1 Compute: on-demand, spot, reserved

Per hour, Linux. Savings against on-demand.

| type | on-demand | spot | 1-year reserved | 3-year reserved | spot saving | 1-year saving | 3-year saving |
|---|---|---|---|---|---|---|---|
| c6i.xlarge | 0.182 | 0.0649 | 0.12039 | 0.08256 | 64.3 % | 33.9 % | 54.6 % |
| c6i.large | 0.091 | 0.0308 | 0.0602 | 0.04128 | 66.2 % | 33.8 % | 54.6 % |
| m6i.large | 0.102 | 0.0355 | 0.06747 | 0.04627 | 65.2 % | 33.9 % | 54.6 % |
| D4als_v6 | 0.172 | 0.031786 | 0.1015 (889 / 8760) | 0.0654 (1718 / 26280) | 81.5 % | 41.0 % | 62.0 % |
| D2als_v6 | 0.086 | 0.015893 | 0.0507 (444 / 8760) | 0.0327 (859 / 26280) | 81.5 % | 41.1 % | 62.0 % |
| D2as_v6 | 0.097 | 0.017926 | 0.0572 (501 / 8760) | 0.0369 (969 / 26280) | 81.5 % | 41.0 % | 62.0 % |

Per month for one node (x 730): c6i.xlarge 132.86 on-demand, 87.88 reserved for 1 year;
D4als_v6 125.56 and 74.08.

### 7.2 Database

| class | on-demand | 1-year reserved | 3-year reserved | 1-year saving | 3-year saving |
|---|---|---|---|---|---|
| RDS db.m8g.large Multi-AZ | 0.354 | 0.237 | 0.1663 | 33.1 % | 53.0 % |
| RDS db.t4g.micro Single-AZ | 0.016 | 0.0116 | - | 27.5 % | - |
| Azure General Purpose Ddsv5, per vCore | 0.0935 | 0.05342 (468 / 8760) | 0.03562 (936 / 26280) | 42.9 % | 61.9 % |
| Azure prod HA (4 vCores: 2 primary + 2 standby) | 0.374 | 0.2137 | 0.1425 | 42.9 % | 61.9 % |

Spot does not exist for managed databases. Whether the Azure reservation also covers the HA
standby vCores: NOT CONFIRMED (the HA billing FAQ bills them as vCores).

### 7.3 Which model fits, and the trade-offs

- **Prod: 1-year reservation for the minimum nodes** (main 3, monitoring 2, tools 2) **and the
  database**. Nodes that the autoscaler adds above the minimum stay on-demand.
  - Why: the minimum runs 24 hours a day, so a reservation saves 33 to 34 % (AWS) or 41 %
    (Azure) with no change in the service.
  - Why not 3 years: it saves more (54.6 % and 62.0 %), but the load after the migration is
    not measured yet ([IA] 12), and node sizes or generations may change. A 3-year term would
    lock the wrong size.
  - Why not spot: AWS gives "two minutes" of warning, Azure "30 seconds' notice". Losing a
    main node at peak drops backend pods; the HA design of prod would not help.
- **Test: spot** for all user node groups (saves 64 to 66 % on AWS, 81.5 % on Azure).
  - An interrupted node only stops a test or a CI job ([IA] 10.5).
  - Exception: the Azure test system pool (2 x D4als_v6) cannot be spot (4.5).
  - The test database stays on-demand: it is small (0.016 per hour on AWS) and may be
    stopped or changed.
- Trade-offs:
  - On-demand: no commitment, highest price; for nodes above the minimum.
  - Reserved: a fixed bill for 1 or 3 years, even if the node is not needed later.
  - Spot: lowest price, can be taken back at any time; the spot price changes.
  - AWS Savings Plans and the Azure savings plan for compute are flexible alternatives to
    reservations. They are not priced in this document.

---

## 8. Storage, data transfer, load balancer and DNS prices

### 8.1 Storage

| item | AWS | Azure |
|---|---|---|
| block volume | EBS gp3: 0.0836 per GB-month | Premium SSD v2: 0.00011 per GiB-hour; Premium SSD tiers P1 0.78 to P6 11.2272 per month |
| volume snapshots | 0.0475 per GB-month | 0.145 per GB-month (Premium SSD LRS meter) or 0.05 (Standard HDD LRS meter) |
| object storage (Loki bucket) | S3 Standard: 0.023 per GB-month (first 50 TB) | Blob Hot: LRS 0.0184, ZRS 0.023 per GB-month |
| object requests | PUT 0.005 per 1,000; GET 0.004 per 10,000 | write 0.05 per 10,000 (Hot LRS) or 0.0625 (Hot ZRS); read 0.004 per 10,000 (Hot LRS) |
| registry | ECR: 0.10 per GB-month | ACR per day: Basic 0.1666, Standard 0.6666, Premium 1.6666; above the included 10 / 100 / 500 GiB: 0.1 per GB-month |
| database storage | 0.12 (Single-AZ), 0.24 (Multi-AZ) per GB-month | 0.1369 per GB-month (twice with HA) |
| database backup above the free amount | 0.09 per GB-month | 0.103 per GB-month (LRS) |

Example, Loki bucket prod after 1 year: 62.08 GiB ([IA] 10.7) x 0.023 = **1.43 per month** on
S3 or Blob ZRS; upper bound 154.75 GiB x 0.023 = 3.56 per month.

### 8.2 Data transfer

| direction | AWS | Azure |
|---|---|---|
| internet in | 0 | 0 |
| internet out | 100 GB per month free, then 0.09 per GB up to 10 TB, 0.085 to 50 TB, 0.07 to 150 TB, 0.05 above | first 100 GB 0, then 0.087, 0.083 (from 10335 GB), 0.07 (from 51295 GB), 0.05 (from 153695 GB) |
| between zones in the region | 0.01 per GB in each direction | **0**: "Azure will not charge for the data transfer across availability zones" (update of 2024-05-21). The price API still lists 0.01 out and 0.01 in; these meters are not used |
| peering in the same region | when the traffic crosses zones: "charged at $0.01/GB in both 'In' and 'Out' direction" (0.01 each way) | 0.01 per GB egress and 0.01 per GB ingress, in every case ("charged at both ends of the peered networks") |
| through NAT | + 0.046 per GB processed | + 0.045 per GB processed |
| through a private endpoint | + 0.01 per GB (interface endpoint) | + 0.01 per GB in and out (Private Link) |
| through the load balancer | NLB capacity units (8.3) | + 0.005 per GB processed (Standard LB) |

- Example, test egress: 112.1 GB per month costs 1.09 (AWS) or 1.05 (Azure) after the free
  100 GB (6.3). On Azure the load balancer adds 112.1 x 0.005 = 0.56.
- The prod egress (1350.9 GB per month) and the traffic between zones are calculated in the
  Migration Cost Analysis. The traffic between zones was not measured ([IA] 12).
- Traffic between zones: Azure announced on 2024-05-21 that it does not charge for it,
  "regardless of using private or public IPs". No newer Azure update changes this (search of
  the Azure updates feed, 2026-12-28). The current bandwidth page lists no price between
  zones, only "Data transfer within same Availability Zone: Free". On AWS each GB between
  zones costs 0.01 when it leaves and 0.01 when it arrives, so 0.02 per GB in total.
- Peering is different on Azure: traffic between peered networks is charged even inside one
  zone. This affects the shared network (VPN, registry pulls) and not the traffic inside a
  cluster.

### 8.3 Load balancers

| item | AWS NLB | Azure Standard Load Balancer |
|---|---|---|
| hourly | 0.02394 per hour (17.48 per month) | 0.025 per hour for the first 5 rules (18.25 per month); 0.01 per hour for each extra rule |
| usage | 0.0057 per NLB capacity unit-hour | 0.005 per GB processed |
| per cluster | 2: external and internal | 1 external + 1 internal (one AKS load balancer resource each) |

- Each Traefik Service of type LoadBalancer creates one load balancer (or a frontend) on both.
- An NLB capacity unit is a mix of connections and bytes; it is calculated in the Migration
  Cost Analysis from [IA] 8.

### 8.4 DNS

| item | AWS Route 53 | Azure DNS |
|---|---|---|
| public zone | 0.50 per zone-month (first 25), then 0.10 | 0.50 per zone-month (first 25), then 0.10 |
| public queries | 0.40 per million (first 1 billion) | 0.40 per million (first 1 billion) |
| private zone | 0.50 per zone-month | 0.50 per zone-month |
| private queries | free from inside the VPC ("Queries that resolve locally using the Route 53 Resolver will not be charged") | 0.40 per million |
| resolver endpoint (managed alternative, 9.2) | 0.125 per ENI-hour, at least 2 ENIs = 0.25 per hour (182.50 per month) | inbound endpoint: 180 per month |

Zones in this project: 1 public zone (shared) and 2 private zones (test and prod).
Azure DNS uses billing "Zone 1". Sweden Central is in Zone 1 on the bandwidth page; the DNS
page's own zone list does not name Sweden Central. ASSUMPTION that DNS uses the same zones.

### 8.5 NAT and private endpoints

| item | AWS | Azure |
|---|---|---|
| NAT, hourly | 0.046 per hour per zone (zonal or regional NAT gateway) | Standard 0.045 per hour; StandardV2: same price, ASSUMPTION ("There is no cost difference between the two SKUs") |
| NAT, prod (3 zones) | regional NAT gateway, billed per active zone: 3 x 0.046 x 730 = **100.74 per month** | one StandardV2, zone-redundant: 0.045 x 730 = **32.85 per month** |
| NAT, test (1 zone) | 33.58 per month | 32.85 per month |
| NAT, data | 0.046 per GB | 0.045 per GB |
| private endpoint | interface endpoint 0.0105 per hour **per zone** + 0.01 per GB; S3 gateway endpoint free ("There is no additional charge for using gateway endpoints") | 0.01 per hour per endpoint + 0.01 per GB in and out |
| our set, prod | ECR API, ECR Docker, STS in 3 zones: 3 x 3 x 0.0105 x 730 = **68.98 per month** + S3 gateway | ACR, Blob, Key Vault: 3 x 0.01 x 730 = **21.90 per month** |
| our set, test | the same 3 in 1 zone: **23.00 per month** | 21.90 per month |

- AWS lists more endpoints for a fully private cluster (EC2, Elastic Load Balancing, CloudWatch
  Logs, EKS, EKS Auth, Route 53 and others). 10 types in 3 zones would cost 229.95 per month in
  prod. Decision: only the image path and STS use endpoints; the other API
  calls are small and go through NAT with TLS.
- Without a private endpoint on both: GitLab.com, Let's Encrypt and the public image
  registries (Docker Hub, quay.io, ghcr.io, registry.k8s.io). They go through NAT ([IA] 10.3).
- The Azure database needs no private endpoint: VNet integration gives it only a private
  address.

---

## 9. VPN and DNS over the VPN

### 9.1 VPN options

Per month, one VPN in the shared account. User hours: ASSUMPTION 2 admins x 8 hours x 22 days
= 352 connection hours.

| option | base price | base per month | user hours (352 h) | notes |
|---|---|---|---|---|
| AWS Client VPN | 0.15 per subnet association-hour | 109.50 | 0.05 per hour: 17.60 | managed; each extra subnet association (second zone) costs 0.15 per hour again |
| Azure VPN Gateway VpnGw1AZ | 0.21 per hour | 153.30 + public IP 3.65 | 0.01 per hour: 3.52 | managed, zone-redundant SKU; up to 250 IKEv2 / OpenVPN connections |
| WireGuard on t4g.nano (AWS) | 0.0043 per hour + public IPv4 0.005 per hour | 6.79 + 8 GiB gp3 disk 0.669 (ASSUMPTION size) | 0 | self-managed, one server |
| WireGuard on B1ls (Azure) | 0.0054 per hour + public IP 0.005 per hour | 7.59 + OS disk (P4 5.8072, ASSUMPTION of the image size) | 0 | self-managed; B1s is free for 12 months (6.4) |

Decision: **WireGuard** on the smallest server in the shared account. It serves
only admin access (Grafana, Prometheus, ArgoCD, `kubectl` to the private API endpoints).

Single server, no HA:
- If the server fails, admins cannot reach the private UIs, the private Kubernetes API and the
  database.
- The application is not affected: users come through the public load balancer.
- Deployments go on: ArgoCD pulls from GitLab.com through NAT, and the runner takes jobs from
  GitLab.com. Neither needs the VPN.
- Recovery: recreate the server from code with its keys from the secret store (Risk Assessment
  & Management Plan). The managed VPNs avoid this single point of failure, at about 16 times
  (AWS: 109.50 / 6.79 = 16.1) or 21 times (Azure: (153.30 + 3.65) / 7.59 = 20.7) the base
  price.

### 9.2 DNS over the VPN

The private zones (`test.internal.<domain>`, `prod.internal.<domain>`) answer only inside the
cloud networks:
- AWS: the VPC resolver is at the VPC range plus two (10.0.0.2 for the shared VPC) and at
  169.254.169.253. "Private hosted zones do not support transitive relationships outside of the
  VPC; for example, you cannot access your resources using their custom private DNS names from
  the other side of a VPN connection."
- Azure: 168.63.129.16 gives "name resolution to the resources (such as virtual machine)"
  in the virtual network. A VPN client is not such a resource.

Design (same on both):
1. Link the private zones to the **shared network** too: Azure virtual network links;
   Route 53 association of the zones (in the test and prod accounts) with the shared VPC. The
   cross-account association needs an authorization first ("authorize the association of the
   VPC with the private hosted zone").
2. Run a **DNS forwarder** (for example CoreDNS or dnsmasq) on the WireGuard server. It forwards
   to 168.63.129.16 (Azure) or 10.0.0.2 (AWS).
3. The WireGuard client config sets this server as its DNS server.

Managed alternative (and a hidden cost if chosen): Azure DNS Private Resolver inbound endpoint
**180 per month** (plus 2.5 per month for a forwarding ruleset, only for outbound forwarding);
Route 53 Resolver inbound endpoint with the minimum 2 ENIs: 2 x 0.125 = 0.25 per hour =
**182.50 per month**, plus 0.40 per million queries through it. Both cost more than the whole
WireGuard server.

---

## 10. Supplementary and hidden costs

| cost | AWS | Azure | note |
|---|---|---|---|
| public IPv4 addresses | 0.005 per hour each; prod: NLB 3 (one per zone) + NAT 3 = 6 x 0.005 x 730 = 21.90 per month (ASSUMPTION: one address per zone) | Standard IPv4 0.005 per hour each (3.65 per month): load balancer frontend, NAT, VPN | every load balancer, NAT and VPN server needs one |
| NAT gateways | per zone-hour + 0.046 per GB | per gateway-hour + 0.045 per GB | 8.5; image pulls through NAT would add 0.046 or 0.045 per GB |
| NAT flow logs | - | StandardV2 flow logs: 4 per month | only if turned on |
| private endpoints | per zone-hour (8.5) | per endpoint-hour (8.5) | AWS cost grows with the zones |
| registry tier | ECR pays per GB only | ACR Premium 50.69 per month, needed for private endpoints | 5.4 |
| control plane SLA | included | Standard tier 73.00 per month per cluster | 4.1 |
| extended Kubernetes support | + 0.50 per hour per cluster | LTS needs Premium: 0.60 per hour | when the version is not upgraded in time (4.1) |
| database HA | standby included in the Multi-AZ price | compute and storage twice | 5.2 |
| backups | free up to 100 % of storage, then 0.09 per GB-month | free up to 100 %, then 0.103 per GB-month | point-in-time recovery logs count as backup storage |
| snapshots | 0.0475 per GB-month | 0.145 or 0.05 per GB-month | old snapshots stay until deleted |
| disk tier rounding | none (per GB) | Premium SSD tiers: 35 GiB billed as 64 GiB | 5.3 |
| log growth | S3 0.023 per GB-month, growing each month to 1.43 after 1 year (8.1) | Blob ZRS the same | the Loki bucket grows until the 1-year retention starts deleting |
| object API requests | S3 PUT 0.005 per 1,000: Loki chunks about **0.095 per month** (upper bound 0.173) | Blob write per 10,000: LRS 0.05, ZRS 0.0625: about **0.095 (LRS) or 0.118 (ZRS) per month** (upper bound 0.173 or 0.216) | ESTIMATE from measured chunk flushes (below); index files and compaction add more |
| secret store and key requests | Secrets Manager 0.40 per secret-month + 0.05 per 10,000 calls; KMS 1 per key-month + 0.03 per 10,000 (20,000 free) | Key Vault 0.03 per 10,000 operations | External Secrets refreshes on a schedule |
| DNS queries | 0.40 per million (public) | 0.40 per million (public and private) | small |
| cross-zone traffic | 0.01 per GB each way | 0 (not charged since 2024-05-21; the API still lists 0.01) | prod in 3 zones: load balancer, Traefik, backend and database may be in different zones; not measured |
| support plan | Business Support+: "$29/month per account" or 9 % of the AWS charges (3 accounts: at least 87 per month) | Developer 29, Standard 100, Professional Direct 1,000 per month | needed for production help |
| budgets with actions | 2 free, then 0.10 per day each | Cost Management free | |
| idle resources | stopped instances still pay EBS; unused load balancers, IPs and NAT keep billing | stopped PostgreSQL still pays storage ("you will only be billed for the storage"); unattached disks keep billing | cleanup policies in the Risk Assessment & Management Plan |
| managed resolver | 182.50 per month | 180 per month | only if chosen instead of the forwarder (9.2) |
| managed monitoring | not used; EKS control plane logs in CloudWatch would be billed | not used; AKS diagnostic logs in Log Analytics would be billed | not priced, because not used |
| domain | from a registrar | from a registrar | not priced here ([IA] 9.2: not chosen) |

Loki object writes, ESTIMATE:
- Measured (`docs/measurements/loki-chunks-20261228T122149Z.txt`, run
  loadtest-20261227T191339Z-run, raw counter `sum(loki_ingester_chunks_flushed_total)` at the
  window borders): 1000 users, 2026-12-27 19:33:04 to 19:47:00 UTC (836 s): 76 - 65 = **11
  chunks** (9,194,926 B). Idle, 0 users, 19:14:43 to 19:18:39 UTC (236 s): 61 - 60 = **1 chunk**.
  The last 24 h were not used, because the VM was off for part of that time.
- Each flushed chunk is one object write (PUT) in the bucket.
- Per day with the daily profile ([IA] 8.2): 8 h x 3600 s x 11 / 836 s + 16 h x 3600 s x
  1 / 236 s = 378.9 + 244.1 = **623 writes**; per month x 30.4167 = **18,950 writes**. The idle
  rate stands for the 16 h at 100 users, so this is a low value; upper bound 24 h at 1000
  users: 1137 per day, 34,579 per month.
- Price per month: S3 18,950 x 0.005 / 1,000 = 0.095 (upper bound 0.173); Blob LRS 18,950 x
  0.05 / 10,000 = 0.095 (0.173); Blob ZRS 18,950 x 0.0625 / 10,000 = 0.118 (0.216).
- Not included, so the real number of writes is higher: Loki also uploads index files and
  the compactor writes and deletes objects; queries read objects (S3 GET and Blob Hot LRS read: both 0.004 per
  10,000). The cloud cluster has more pods and nodes, so more log streams and more chunks.
  The cost stays small: even 10 times the upper bound is 10 x 0.216 = 2.16 per month.

---

## 11. GitLab

### 11.1 Options and prices

| option | price | limits |
|---|---|---|
| GitLab.com Free (used) | 0 | "5 users per top-level group", "400 compute minutes per top-level group per month", "10 GiB adjustable storage per project" |
| GitLab.com Premium | $29 per user/month, billed annually (348 per user per year) | 10,000 compute minutes per month |
| extra compute minutes | $10 per 1,000 minutes | all plans |
| extra storage | $5 per month for 10 GiB | Premium and Ultimate |
| self-managed GitLab (Free edition) on own server | the server, disk, backups and the work to run it | "For a single-node installation, 8 vCPU is the baseline", "16 GB is the baseline" |

### 11.2 Runners and compute minutes

- Hosted runners use compute minutes: job duration / 60 x cost factor. The default
  `saas-linux-small-amd64` has 2 vCPUs, 8 GB, cost factor 1; medium (4 vCPUs, 16 GB) has
  factor 2.
- "Execution on your own runners will not use your compute minutes and is unlimited."
- Our pipeline ([IA] 8.3): cold 391 s = 6.52 minutes, warm 73 s = 1.22 minutes.
  - 400 minutes = 61 cold or 328 warm pipelines per month on the small runner; 30 cold on
    medium. 1000 extra minutes ($10) = 153 cold pipelines.
  - ESTIMATE: the CI job peaked at 5.261 cores without a limit ([IA] 11.2). On a 2-vCPU hosted
    runner the jobs would take longer than measured, so these counts are an upper limit.
- Decision: **own runner** in the test tools node group (as today). It uses no minutes, its
  CPU is in the test node price, and it pushes to the private registry through the private
  endpoint. The hosted runners stay as a fallback within the 400 free minutes.

### 11.3 Self-managed GitLab, calculated

Server for the baseline 8 vCPU / 16 GB, in the shared account:

| item | AWS | Azure |
|---|---|---|
| server | c6i.2xlarge (8 vCPU, 16 GiB): 0.364 per hour = 265.72 per month; 1-year reserved 0.24079 = 175.78 | D8als_v6 (8 vCPU, 16 GiB): 0.344 per hour = 251.12 per month; 1-year 1778 / 8760 = 0.203 per hour = 148.17 |
| disk | 50 GiB gp3 (ASSUMPTION): 4.18 | 64 GiB tier P6 (ASSUMPTION 50 GiB needed): 11.2272 |
| per month, on-demand | 265.72 + 4.18 = 269.90 | 251.12 + 11.2272 = 262.35 |

- Not included: backups, a second server for HA, the time for upgrades and security fixes.
- Decision: **GitLab.com Free**. It costs 0 and fits (1 project, under 5 users, own runner). A
  self-managed server would cost about 260 to 270 per month only for compute and disk.

---

## 12. Feature differences and decision table

| topic | AWS | Azure | better fit |
|---|---|---|---|
| control plane in test | 0.10 per hour always | Free tier 0 | Azure |
| control plane in prod | 0.10 per hour, SLA included | 0.10 per hour, Standard tier | equal |
| node price per hour (same size) | c6i.xlarge 0.182 | D4als_v6 0.172 | Azure (5.5 % lower) |
| spot saving | 64 to 66 % | 81.5 % | Azure |
| 1-year reservation saving | 33.8 to 33.9 % | 41.0 to 41.1 % | Azure |
| spot in the test design | every node group | not for the system pool (2 x D4als_v6 on-demand) | AWS |
| system pool rules | none | system pool needed, 4 vCPU and at least 2 nodes; prod main doubles as system pool | AWS |
| capacity with one zone down | main fits; tools needs a new node | main needs a new node; tools fits | equal (the autoscaler covers both) |
| managed cluster autoscaler | no (pod in tools) | yes, in the control plane | Azure |
| subnets | 2 zones required, also for test | no zone rule for subnets | Azure |
| pods per node | 29 / 58 without prefix delegation; 50 with it | 250 possible; 50 chosen | Azure (simpler) |
| prod database HA | 0.354 per hour, storage 0.24 | 0.374 per hour, storage twice 0.1369 | AWS (slightly) |
| test database | db.t4g.micro burstable 0.016 | Burstable marked not available in Sweden Central: 0.187 | AWS (clearly) |
| registry with private access | ECR, per GB | ACR Premium 50.69 per month | AWS |
| private endpoints | per zone-hour (68.98 per month prod) | per endpoint-hour (21.90 per month prod) | Azure |
| traffic between zones | 0.01 per GB each way | 0 | Azure |
| NAT in 3 zones | 100.74 per month | 32.85 per month (ASSUMPTION for StandardV2) | Azure |
| block volumes | gp3 per GB | Premium SSD v2 per GiB; OS disks rounded to tiers | AWS (slightly) |
| client IP at Traefik | NLB instance mode + `Local` | `Local` | equal |
| managed VPN base price | 109.50 per month | 153.30 per month | AWS; WireGuard is cheapest on both |
| private DNS queries | free inside the VPC | 0.40 per million | AWS |
| free tier for this project | credits; all accounts on the Paid plan | AKS Free tier, B1s for 12 months, 30-day credit | Azure |
| support plan | from $29 per account | from $29 | equal for one account, AWS more with 3 accounts |
| extra support for old Kubernetes | + 0.50 per hour | 0.60 per hour (Premium) | AWS (slightly) |

Reading of the table:
- Azure is cheaper for the compute that runs all the time (nodes, reservations, NAT, private
  endpoints), for traffic between zones (free) and for test (Free control plane, deeper spot discount).
- AWS is cheaper for the database in test, the registry and the managed VPN, and has fewer
  rules for node pools.
- The final choice depends on the monthly totals, which the Migration Cost Analysis
  calculates from these unit prices.

---

## 13. Points where the Infrastructure Analysis Report does not fit a provider

[IA] is not changed. These points are taken into the Migration Cost Analysis:

1. [IA] 10.2, test network "1 zone": AWS needs subnets in 2 zones for EKS and the RDS subnet
   group (4.2). The nodes and the database can still run in one zone.
2. [IA] 10.5, test "capacity type spot" for all groups: not possible on AKS, the system pool
   cannot be spot (4.5).
3. [IA] 10.5, tools "2 vCPU, 4 GiB, general purpose": 2 GiB per vCPU is a compute-optimised
   ratio on both providers (c6i.large, D2als_v6).
4. [IA] 10.6, test database "smallest burstable class": marked as not available on Azure
   in Sweden Central in the official region table (5.2).
5. [IA] 10.3, "one NAT gateway per zone (3)": both providers now offer one zone-redundant NAT
   (AWS regional NAT gateway, Azure StandardV2). On AWS it costs the same as 3 zonal ones.
6. [IA] 10.7, Prometheus volume 35 GiB: on Azure Premium SSD it is billed as 64 GiB; Premium
   SSD v2 avoids this (5.3).
7. [IA] 11.1 and 11.4, provider pods "100 m / 200 Mi per node" and "5 DaemonSet pods per
   node": EKS has 6 pods and 210 m / 360 Mi, AKS 8 pods and 360 m / 558 Mi, plus 8 or 9
   cluster pods (4.3). With them, AKS prod main with one zone down and EKS prod tools with
   one node alone need the autoscaler (4.4).
8. [IA] 11.2, tools pods: EKS also needs the AWS Load Balancer Controller (2 pods); AKS needs
   no cluster autoscaler pod (4.3).
9. [IA] 10.4, "control plane: provider default": on AKS the default is the Free tier without an
   SLA, so prod must choose the Standard tier (4.1).

---

## 14. Not confirmed

| item | what is missing | next step |
|---|---|---|
| Azure NAT StandardV2 price | no price in the API, "$-" on the page; only "There is no cost difference between the two SKUs" | read it in the Azure pricing calculator |
| Azure StandardV2 public IP price | not checked; the NAT needs StandardV2 public IPs | Azure pricing calculator |
| AKS meter "FreeTierInfrastructureCost Uptime SLA" (0.05 per hour) | meaning not found | ask Azure support or read the invoice of a Free tier cluster |
| Azure PostgreSQL minimum storage | 32 GiB is the smallest listed size; no stated minimum | Azure portal create form |
| Azure PostgreSQL reservation for the HA standby | not stated | reservation page or calculator |
| AWS credits for member accounts | whether each account in Organizations gets $100 | AWS Billing console after sign-up |
| Azure free amounts for several subscriptions | not stated | Azure free account FAQ or support |
| AWS free basic support level | not listed on the support pricing page | AWS support page |
| provider pod requests | AKS add-ons (Cilium, azure-cns, ip-masq-agent, kube-proxy, konnectivity, CoreDNS, metrics-server) and EKS kube-proxy and CoreDNS add-ons: no published requests; ASSUMPTION 50 m / 64 Mi or upstream values (4.3) | `kubectl get pods -n kube-system -o yaml` in the first cloud cluster |
| AKS CSI controller placement | on the nodes or in the control plane | same command |
| GB unit for data transfer | 10^9 or 2^30 bytes; this document uses 10^9 (the larger amount) | provider support |
| node type per zone | availability per zone needs an account | `az vm list-skus`, `aws ec2 describe-instance-type-offerings` |
| Azure DNS billing zone of Sweden Central | the DNS page's zone list does not name Sweden Central | Azure pricing calculator |
| public IPs of the AWS regional NAT and of the NLB | one address per zone is an ASSUMPTION | AWS console when created |

---

## 15. Official sources

All read on 2026-12-28.

Prices (machine-readable; the exact rows are in `docs/pricing/`):
- Azure Retail Prices API: https://prices.azure.com/api/retail/prices
- AWS Price List bulk files: https://pricing.us-east-1.amazonaws.com/offers/v1.0/aws/index.json
  (AmazonEC2, AmazonEKS, AmazonRDS, AmazonECR, AmazonS3, AmazonVPC, AWSELB, AmazonRoute53,
  AWSDataTransfer, awskms, AWSSecretsManager)
- AWS spot prices (data of the official spot pricing page): https://aws.amazon.com/ec2/spot/pricing/

Pricing pages:
- AKS: https://azure.microsoft.com/en-us/pricing/details/kubernetes-service/
- EKS: https://aws.amazon.com/eks/pricing/
- EC2 on-demand and data transfer: https://aws.amazon.com/ec2/pricing/on-demand/
- EC2 Reserved Instances: https://aws.amazon.com/ec2/pricing/reserved-instances/
- RDS for PostgreSQL: https://aws.amazon.com/rds/postgresql/pricing/
- Azure Database for PostgreSQL flexible server: https://azure.microsoft.com/en-us/pricing/details/postgresql/flexible-server/
- Azure managed disks: https://azure.microsoft.com/en-us/pricing/details/managed-disks/
- EBS: https://aws.amazon.com/ebs/pricing/
- S3: https://aws.amazon.com/s3/pricing/
- Azure Blob Storage: https://azure.microsoft.com/en-us/pricing/details/storage/blobs/
- Azure bandwidth: https://azure.microsoft.com/en-us/pricing/details/bandwidth/
- Azure, no charge between availability zones (2024-05-21): https://azure.microsoft.com/en-us/updates/update-on-interavailability-zone-data-transfer-pricing/
  (text read from the Azure updates feed: https://www.microsoft.com/releasecommunications/api/v2/azure/update-on-interavailability-zone-data-transfer-pricing)
- Azure virtual network peering: https://azure.microsoft.com/en-us/pricing/details/virtual-network/
- AWS VPC peering and endpoints: https://aws.amazon.com/vpc/pricing/
- Azure NAT Gateway: https://azure.microsoft.com/en-us/pricing/details/azure-nat-gateway/
- Azure DNS: https://azure.microsoft.com/en-us/pricing/details/dns/
- Route 53: https://aws.amazon.com/route53/pricing/
- AWS VPN: https://aws.amazon.com/vpn/pricing/
- Azure VPN Gateway: https://azure.microsoft.com/en-us/pricing/details/vpn-gateway/
- AWS Budgets: https://aws.amazon.com/aws-cost-management/aws-budgets/pricing/
- Microsoft Cost Management: https://azure.microsoft.com/en-us/pricing/details/cost-management/
- AWS support plans: https://aws.amazon.com/premiumsupport/pricing/
- Azure support plans: https://azure.microsoft.com/en-us/support/plans/
- AWS Free Tier: https://aws.amazon.com/free/
- AWS free plans: https://docs.aws.amazon.com/awsaccountbilling/latest/aboutv2/free-tier-plans.html
- AWS credits in an organization: https://docs.aws.amazon.com/awsaccountbilling/latest/aboutv2/useconsolidatedbilling-credits.html
- AWS Organizations FAQ: https://aws.amazon.com/organizations/faqs/
- Azure free account: https://azure.microsoft.com/en-us/pricing/purchase-options/azure-account
- Azure free services: https://azure.microsoft.com/en-us/pricing/free-services/
- GitLab pricing: https://about.gitlab.com/pricing/

Documentation, Azure:
- Regions and zones: https://learn.microsoft.com/en-us/azure/reliability/regions-list
- AKS system node pools: https://learn.microsoft.com/en-us/azure/aks/use-system-pools
- AKS resource reservations: https://learn.microsoft.com/en-us/azure/aks/node-resource-reservations
- AKS pricing tiers: https://learn.microsoft.com/en-us/azure/aks/free-standard-pricing-tiers
- AKS versions and add-on list: https://learn.microsoft.com/en-us/azure/aks/supported-kubernetes-versions
- AKS cluster autoscaler: https://learn.microsoft.com/en-us/azure/aks/cluster-autoscaler
- AKS network plugins (250 pods per node): https://learn.microsoft.com/en-us/azure/aks/concepts-network-cni-overview
- Azure CNI powered by Cilium: https://learn.microsoft.com/en-us/azure/aks/azure-cni-powered-by-cilium
- AKS network policies: https://learn.microsoft.com/en-us/azure/aks/use-network-policies
- AKS CSI drivers: https://learn.microsoft.com/en-us/azure/aks/csi-storage-drivers
- AKS internal load balancer: https://learn.microsoft.com/en-us/azure/aks/internal-lb
- AKS load balancer and client IP: https://learn.microsoft.com/en-us/azure/aks/configure-load-balancer-standard
- AKS private cluster: https://learn.microsoft.com/en-us/azure/aks/private-clusters
- Workload identity: https://learn.microsoft.com/en-us/azure/aks/workload-identity-overview
- Dalsv6 series: https://learn.microsoft.com/en-us/azure/virtual-machines/sizes/general-purpose/dalsv6-series
- Ephemeral OS disks: https://learn.microsoft.com/en-us/azure/virtual-machines/ephemeral-os-disks
- Disk types: https://learn.microsoft.com/en-us/azure/virtual-machines/disks-types
- Spot VMs: https://learn.microsoft.com/en-us/azure/virtual-machines/spot-vms
- Reservations: https://learn.microsoft.com/en-us/azure/cost-management-billing/reservations/save-compute-costs-reservations
- PostgreSQL overview and region table: https://learn.microsoft.com/en-us/azure/postgresql/overview
- PostgreSQL versions: https://learn.microsoft.com/en-us/azure/postgresql/configure-maintain/concepts-supported-versions
- PostgreSQL compute: https://learn.microsoft.com/en-us/azure/postgresql/compute-storage/concepts-compute
- PostgreSQL storage: https://learn.microsoft.com/en-us/azure/postgresql/compute-storage/concepts-storage
- PostgreSQL backups: https://learn.microsoft.com/en-us/azure/postgresql/backup-restore/concepts-backup-restore
- Container Registry tiers: https://learn.microsoft.com/en-us/azure/container-registry/container-registry-skus
- Container Registry private endpoints: https://learn.microsoft.com/en-us/azure/container-registry/container-registry-private-endpoints
- NAT Gateway: https://learn.microsoft.com/en-us/azure/nat-gateway/nat-overview
- VPN Gateway SKUs: https://learn.microsoft.com/en-us/azure/vpn-gateway/about-gateway-skus
- IP address 168.63.129.16: https://learn.microsoft.com/en-us/azure/virtual-network/what-is-ip-address-168-63-129-16
- DNS Private Resolver: https://learn.microsoft.com/en-us/azure/dns/dns-private-resolver-overview
- Private DNS virtual network links: https://learn.microsoft.com/en-us/azure/dns/private-dns-virtual-network-links
- Management groups: https://learn.microsoft.com/en-us/azure/governance/management-groups/overview

Documentation, AWS:
- Regions and zones: https://aws.amazon.com/about-aws/global-infrastructure/regions_az/
- EKS network requirements: https://docs.aws.amazon.com/eks/latest/userguide/network-reqs.html
- EKS versions: https://docs.aws.amazon.com/eks/latest/userguide/kubernetes-versions-standard.html
- EKS prefix delegation: https://docs.aws.amazon.com/eks/latest/userguide/cni-increase-ip-addresses.html
- EKS prefix delegation procedure: https://docs.aws.amazon.com/eks/latest/userguide/cni-increase-ip-addresses-procedure.html
- EKS network policy: https://docs.aws.amazon.com/eks/latest/userguide/cni-network-policy.html
- EKS private clusters: https://docs.aws.amazon.com/eks/latest/userguide/private-clusters.html
- EKS cluster endpoint: https://docs.aws.amazon.com/eks/latest/userguide/cluster-endpoint.html
- EKS Network Load Balancer: https://docs.aws.amazon.com/eks/latest/userguide/network-load-balancing.html
- EKS Pod Identity: https://docs.aws.amazon.com/eks/latest/userguide/pod-identities.html
- EKS SLA: https://aws.amazon.com/eks/sla/
- EKS Cluster Autoscaler: https://docs.aws.amazon.com/eks/latest/best-practices/cas.html
- AWS Load Balancer Controller, NLB: https://kubernetes-sigs.github.io/aws-load-balancer-controller/latest/guide/service/nlb/
- nodeadm reserve and max pods: https://github.com/awslabs/amazon-eks-ami/blob/main/nodeadm/internal/kubelet/config.go,
  https://github.com/awslabs/amazon-eks-ami/blob/main/nodeadm/internal/kubelet/eni_max_pods.go,
  https://github.com/awslabs/amazon-eks-ami/blob/main/nodeadm/internal/kubelet/instance-info.jsonl
- Nitro instances: https://docs.aws.amazon.com/ec2/latest/instancetypes/ec2-nitro-instances.html
- Spot interruption notices: https://docs.aws.amazon.com/AWSEC2/latest/UserGuide/spot-instance-termination-notices.html
- EBS gp3: https://docs.aws.amazon.com/ebs/latest/userguide/general-purpose.html
- RDS in a VPC: https://docs.aws.amazon.com/AmazonRDS/latest/UserGuide/USER_VPC.WorkingWithRDSInstanceinaVPC.html
- RDS Multi-AZ: https://docs.aws.amazon.com/AmazonRDS/latest/UserGuide/Concepts.MultiAZSingleStandby.html
- RDS storage: https://docs.aws.amazon.com/AmazonRDS/latest/UserGuide/CHAP_Storage.html
- RDS backup retention: https://docs.aws.amazon.com/AmazonRDS/latest/UserGuide/USER_WorkingWithAutomatedBackups.BackupRetention.html
- RDS PostgreSQL log retention: https://docs.aws.amazon.com/AmazonRDS/latest/UserGuide/USER_LogAccess.Concepts.PostgreSQL.overview.parameter-groups.html
- RDS PostgreSQL versions: https://docs.aws.amazon.com/AmazonRDS/latest/PostgreSQLReleaseNotes/postgresql-versions.html
- ECR endpoints: https://docs.aws.amazon.com/AmazonECR/latest/userguide/vpc-endpoints.html
- Gateway endpoints: https://docs.aws.amazon.com/vpc/latest/privatelink/gateway-endpoints.html
- VPC DNS: https://docs.aws.amazon.com/vpc/latest/userguide/AmazonDNS-concepts.html
- Route 53 cross-account private zones: https://docs.aws.amazon.com/Route53/latest/DeveloperGuide/hosted-zone-private-associate-vpcs-different-accounts.html
- Organizations: https://docs.aws.amazon.com/organizations/latest/userguide/orgs_introduction.html

Kubernetes manifests and charts (official projects, rendered with `helm template`):
- VPC CNI: https://github.com/aws/amazon-vpc-cni-k8s/blob/master/config/master/aws-k8s-cni.yaml
- CoreDNS: https://github.com/coredns/deployment/blob/master/kubernetes/coredns.yaml.sed
- metrics-server: https://github.com/kubernetes-sigs/metrics-server/blob/master/manifests/base/deployment.yaml
- EBS CSI driver chart: https://github.com/kubernetes-sigs/aws-ebs-csi-driver/tree/master/charts/aws-ebs-csi-driver
- Kubernetes pod priority and preemption: https://kubernetes.io/docs/concepts/scheduling-eviction/pod-priority-preemption/
- Cluster Autoscaler chart 9.61.0 (`priorityClassName` default): https://github.com/kubernetes/autoscaler/blob/cluster-autoscaler-chart-9.61.0/cluster-autoscaler/charts/cluster-autoscaler/values.yaml
- Cluster Autoscaler FAQ (priority cutoff): https://github.com/kubernetes/autoscaler/blob/master/cluster-autoscaler/FAQ.md
- metrics-server manifest: https://github.com/kubernetes-sigs/metrics-server/releases/latest/download/components.yaml
- AWS Load Balancer Controller chart: https://github.com/aws/eks-charts/blob/master/stable/aws-load-balancer-controller/values.yaml
- CoreDNS upstream manifest: https://github.com/coredns/deployment/blob/master/kubernetes/coredns.yaml.sed
- EKS Pod Identity Agent chart: https://github.com/aws/eks-pod-identity-agent/tree/main/charts/eks-pod-identity-agent
- AWS Load Balancer Controller chart: https://github.com/kubernetes-sigs/aws-load-balancer-controller/tree/main/helm/aws-load-balancer-controller
- Azure Disk CSI driver chart: https://github.com/kubernetes-sigs/azuredisk-csi-driver/tree/master/charts
- Azure cloud provider chart: https://github.com/kubernetes-sigs/cloud-provider-azure/tree/master/helm/cloud-provider-azure

Other:
- Market share: https://www.srgresearch.com/articles/cloud-market-growth-rate-surges-to-well-over-50-per-year-q3-revenues-reach-168-billion
- Google Cloud regions: https://docs.cloud.google.com/compute/docs/regions-zones
- GitLab requirements: https://docs.gitlab.com/install/requirements/
- GitLab compute minutes: https://docs.gitlab.com/ci/pipelines/compute_minutes/
- GitLab hosted runners on Linux: https://docs.gitlab.com/ci/runners/hosted_runners/linux/

---

## 16. Review criteria and sections

| review criterion | section |
|---|---|
| Cloud Provider Comparison Document exists | this document |
| Cloud Provider Comparison Document compares 2 out of 3 major cloud providers (AWS, GCP, Azure) | 1 |
| Student can explain the reasoning behind choosing those 2 specific providers | 1 |
| Each infrastructure component is mapped to equivalent services for both cloud providers | 3.1, 3.2, 5 |
| Network services mapping includes load balancing solutions | 3.1, 4.6, 8.3, 8.5, 9 |
| Document lists free tier limitations and duration for both providers | 6.1, 6.2 |
| Analysis includes which components can operate within free tier limits based on current usage | 6.3 |
| Resource optimization strategy demonstrates free tier maximization | 6.4 |
| On-demand vs reserved vs spot pricing comparison provided for compute resources | 7.1, 7.2 |
| Student can explain trade-offs between different pricing models for their use case | 7.3 |
| Document identifies all supplementary costs including data transfer, storage beyond base allocation, and operational costs | 8, 10, 11 |
| Document includes break down of potential hidden costs (e.g., scaling, API calls, backup, etc) | 10 |
| All pricing calculations reference official cloud provider documentation | 2, 15, `docs/pricing/` |
| Brief: compute, storage, network, Kubernetes, database, registry, bucket and VPN mapping | 3, 4, 5 |
| Brief: basic storage, data transfer, load balancing and DNS costs | 8 |
| Brief: IP address charges, monitoring and logging costs, API calls, management services | 10 |
| Brief: managed vs self-managed GitLab, hosted vs own runners, CI costs | 11 |
| Quality: level of detail in cloud provider feature comparison and decision rationale | 4, 12, 13 |
| Quality: cloud pricing navigation and interpretation of pricing documentation | 2, 5.2, 8.4, 8.5, 14 |
