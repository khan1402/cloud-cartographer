<!--
README.md - entry point of the Cloud Cartographer repository.
What: the goal, the result, the four documents, the repository structure, how to run the
Sample application locally as a reviewer, how to repeat the load test and the cost
calculation, the limits, and where each review criterion is answered.
Read it in GitLab, Gitea or GitHub. Commands run from the repository root.
-->

# Cloud Cartographer

A cloud cost analysis of the Sample application (React frontend, Go backend, PostgreSQL). The
application runs on a local single-node Kubernetes cluster with Prometheus, Grafana, Loki and
Grafana Alloy. Its resource use was measured under a load test of up to 1000 simultaneous
users, and the measured values were used to design and price the same system on **AWS (EKS,
Stockholm eu-north-1)** and **Microsoft Azure (AKS, Sweden Central)**.

No cloud resources were created. The cloud exists only in the documents.

## Result in short

- Monthly cost in the recommended case C (prod with 1-year reservations for the minimum, test
  on spot and off outside working hours), USD without VAT, 730 hours per month
  ([Migration Cost Analysis](docs/migration-cost.md), section 1):
  - AWS: **1,339.65**
  - Azure: **1,287.13** (HA standby on-demand; 1,228.62 if the standby is covered by the
    reservation, NOT CONFIRMED)
- Recommendation: **Azure in case C**, under one condition: the full stop and start of the
  AKS test cluster must work. If that test fails, Azure costs 1,462.57 per month (case C')
  and **AWS** is the choice ([Migration Cost Analysis](docs/migration-cost.md), section 16).
- The highest risk is in the application code: every register request leaks one database
  connection ([Risk Assessment & Management Plan](docs/risk-management.md), section 4, R03).

## The four documents

1. [Infrastructure Analysis Report](docs/infrastructure-analysis.md): measured CPU, RAM,
   disk, network and database values; bottlenecks; dependency map; security requirements;
   target specification and scaling criteria.
2. [Cloud Provider Comparison](docs/cloud-comparison.md): why AWS and Azure, service mapping,
   node and database types, free tier, pricing models, storage, transfer, load balancer, DNS,
   VPN, hidden costs, GitLab.
3. [Migration Cost Analysis](docs/migration-cost.md): bill of materials, monthly cost per
   environment and component, data transfer, autoscaling, the cases A, B, C and C',
   one-time costs, CapEx and OpEx, HA, recommendation.
4. [Risk Assessment & Management Plan](docs/risk-management.md): risk register, budgets and
   alerts, cost tracking, free tier, tagging, cleanup and the test schedule, optimization,
   scaling, cloud tests, migration and rollback, security risks.

The work log with the decisions and problems of each part is in
[docs/build-log.md](docs/build-log.md).

## Repository structure

| path | what it is |
|---|---|
| `app/` | the school's Sample application, unchanged (its known problems are documented, not fixed) |
| `charts/sample-app/` | Helm chart of the application: frontend, backend, PostgreSQL 17, Ingress |
| `manifests/monitoring/` | Helm values and Grafana dashboards of the monitoring stack |
| `manifests/ingress/` | Ingress objects of the monitoring and tools UIs (local addresses) |
| `manifests/gitlab-runner/` | values of the self-managed GitLab runner |
| `argocd/` | ArgoCD install values, project and application |
| `.gitlab-ci.yml` | pipeline: builds and pushes the images, writes the new tags to Git (ArgoCD deploys) |
| `infra/proxmox/` | creation of the local VM |
| `scripts/` | setup, install, smoke test, load test and cost scripts (each file has a header) |
| `loadtest/` | Locust load test, pinned Python packages, user model |
| `docs/measurements/` | every measured value: load test runs, CI/CD traffic, storage samples |
| `docs/pricing/` | official prices (one row per price, URL and date) and the quantities of the cost calculation |
| `docs/` | the four documents and the build log |

## Run the application locally (reviewer path)

The project's own cluster runs in a VM with addresses of a home network
(`*.192.168.0.122.nip.io`), so it is not reachable for a reviewer. This path starts a
**separate** Minikube cluster on the reviewer's machine.

**NOT TESTED**: the commands below were written for this README and have not been run yet in
this form. The project's own cluster was built with `scripts/setup-cluster.sh`, which is for
the project's VM.

Rules of this path, so that no other cluster is touched:
- every `minikube` command has its own profile: `-p cloud-cartographer-review`
- every `kubectl`, `helm` and script command has its own kubeconfig file:
  `KUBECONFIG=$HOME/.kube/cloud-cartographer-review`
- nothing else is changed in `~/.kube/config`

Needed on the machine:
- Docker Engine (Linux) or Docker Desktop; at least 4 CPUs, 8 GB RAM and 25 GB free disk
- minikube **v1.39.0** (its default Kubernetes is v1.37.0, the version of the project)
- kubectl **v1.37.4** (newest 1.37 patch)
- Helm **v4.3.3** (the version used for the offline checks in this project)
- curl, jq, Python 3.11 or newer
- internet access (images, Helm charts, nip.io names)

### 1. Start the cluster

```bash
# Separate profile and kubeconfig: the cluster does not appear in ~/.kube/config.
mkdir -p ~/.kube
KUBECONFIG=$HOME/.kube/cloud-cartographer-review minikube -p cloud-cartographer-review start \
  --driver=docker --kubernetes-version=v1.37.0 --cpus=4 --memory=8g \
  --addons=ingress,metrics-server
KUBECONFIG=$HOME/.kube/cloud-cartographer-review kubectl get nodes
```

Expected: one node `cloud-cartographer-review`, status `Ready`, version `v1.37.0`.

### 2. Build the images inside the cluster

The normal path pulls the images from the project's private GitLab registry, which needs a
token. A reviewer builds them from `app/` with the school's own Dockerfiles instead:

```bash
minikube -p cloud-cartographer-review image build -t sample-app/backend:local app/backend
minikube -p cloud-cartographer-review image build -t sample-app/frontend:local app/frontend
```

### 3. Secret and application

`scripts/create-secrets.sh` needs only kubectl: no registry token, no SSH, no fixed address.
It makes random database and JWT passwords and prints none of them.

```bash
KUBECONFIG=$HOME/.kube/cloud-cartographer-review bash scripts/create-secrets.sh

# Local images instead of the private registry; no pull secret; a local host name.
KUBECONFIG=$HOME/.kube/cloud-cartographer-review helm upgrade --install sample-app charts/sample-app \
  -n sample-app -f charts/sample-app/values.yaml \
  --set backend.image.repository=sample-app/backend --set backend.image.tag=local \
  --set frontend.image.repository=sample-app/frontend --set frontend.image.tag=local \
  --set imagePullSecrets=null --set ingress.host=app.127.0.0.1.nip.io
KUBECONFIG=$HOME/.kube/cloud-cartographer-review kubectl -n sample-app get pods
```

Expected: `postgres-0`, one `backend` and one `frontend` pod, all `Running`.

### 4. Open the application and run the smoke test

The Ingress is reached through a port forward, so the same commands work with every Docker
setup:

```bash
# Terminal 1 (keeps running):
KUBECONFIG=$HOME/.kube/cloud-cartographer-review kubectl -n ingress-nginx \
  port-forward svc/ingress-nginx-controller 8080:80
# Terminal 2: one run only, because every run leaks one database connection.
BASE_URL=http://app.127.0.0.1.nip.io:8080 bash scripts/smoke-test.sh
```

Expected: every check `PASS`. In the browser: http://app.127.0.0.1.nip.io:8080/

### 5. Monitoring (optional)

`scripts/install-monitoring.sh`:
- needs kubectl, helm, ssh and base64. ssh is used only for a disk space note about the
  project's VM: without the alias `carto-vm` it prints a WARNING and goes on.
- asks for a new Grafana admin password (at least 12 characters, hidden input)
- creates the database role of the Postgres exporter in `postgres-0`, so step 3 comes first
- applies an Ingress with the project's fixed `*.192.168.0.122.nip.io` names; these names do
  not work for a reviewer, so the UIs are opened with port forwards

```bash
KUBECONFIG=$HOME/.kube/cloud-cartographer-review bash scripts/install-monitoring.sh
KUBECONFIG=$HOME/.kube/cloud-cartographer-review kubectl -n monitoring port-forward svc/grafana 3000:80
KUBECONFIG=$HOME/.kube/cloud-cartographer-review kubectl -n monitoring port-forward svc/kps-prometheus 9090:9090
```

Grafana: http://localhost:3000/ (user `admin`). Prometheus: http://localhost:9090/

ArgoCD and the GitLab pipeline are not part of this path: they need the project's GitLab
repository and tokens. They are shown on the project's own cluster.

### 6. Cleanup

```bash
minikube -p cloud-cartographer-review delete
rm -f $HOME/.kube/cloud-cartographer-review
```

This deletes only the review profile and its kubeconfig file.

### Where to test this path without changing the project's cluster

The project's cluster runs in its own VM and is never used by this path. Docker is needed on
the machine that runs minikube. Options:
- Docker Engine inside WSL (Ubuntu), installed from the official Docker page for Ubuntu.
  Docker Desktop's WSL page says to uninstall Docker Engine from WSL before Docker Desktop is
  used, so only one of the two is used.
- Docker Desktop with WSL integration.
- another machine or a temporary VM with Docker Engine.

## Repeat the load test

The measured runs used `scripts/loadtest-vm.sh` and `scripts/run-loadtest.sh` on the
project's VM ([loadtest/README.md](loadtest/README.md)). They need the SSH alias of the VM.

On the reviewer cluster (NOT TESTED; the numbers are not comparable with the measured run,
because the machine is different):

- `loadtest/requirements.txt` pins every package with its SHA-256; the measured runs used
  Python 3.12.16. Another Python version can need other wheel files, and pip then refuses.

```bash
python3 -m venv loadtest/.venv
loadtest/.venv/bin/pip install --require-hashes -r loadtest/requirements.txt
# 50 fixed accounts in batches of 10; the script restarts the backend after each batch
# because of the connection leak.
APP_URL=http://app.127.0.0.1.nip.io:8080 KUBECONFIG=$HOME/.kube/cloud-cartographer-review \
  python3 scripts/loadtest-create-accounts.py
# Trial profile, about 6 minutes.
mkdir -p /tmp/loadtest-review
LOADTEST_RUN_DIR=/tmp/loadtest-review LOADTEST_PROFILE=trial \
  loadtest/.venv/bin/locust -f loadtest/locustfile.py --headless \
  --host http://app.127.0.0.1.nip.io:8080 --only-summary --csv /tmp/loadtest-review/locust
# Give the leaked connections back.
KUBECONFIG=$HOME/.kube/cloud-cartographer-review kubectl -n sample-app rollout restart deployment/backend
```

## Repeat the cost calculation

Python 3.11 or newer, no extra packages:

```bash
# Recalculate every cost table and compare it with the documents (exit code 0 = identical).
python3 scripts/migration-cost.py --check docs/migration-cost.md docs/risk-management.md
# Read every price again from the official source and compare it with the CSV files.
python3 scripts/check-prices.py
```

- `docs/pricing/aws-prices.csv`, `azure-prices.csv` and `other-prices.csv` hold one row per
  price with the official URL, region, unit and check date.
- `docs/pricing/quantities.toml` holds every quantity with its label (MEASURED, ESTIMATE,
  ASSUMPTION) and source.
- `python3 scripts/migration-cost.py --block NAME` prints one table.

## Limits

- No cloud resource was created: every cloud command and setting in the documents is NOT
  TESTED. Prices were checked on 2026-12-28; some Azure items are NOT CONFIRMED
  ([Migration Cost Analysis](docs/migration-cost.md), section 11).
- The measurements come from one single-node cluster in one VM and a load test of up to 1000
  users ([Infrastructure Analysis Report](docs/infrastructure-analysis.md), section 12).
- The school's code was not changed, so the known problems stay: the database connection
  leak, the superuser database login, `sslmode=disable` in the code, the JWT key in the
  image's `.env`, no `/metrics` endpoint in the backend.
- `scripts/setup-cluster.sh` installs the newest kubectl, minikube and Helm and does not pin
  the Kubernetes version; it is for the project's VM. The reviewer path above pins all four.

## Review criteria and sections

Short names: [IA] Infrastructure Analysis Report, [CC] Cloud Provider Comparison, [MC]
Migration Cost Analysis, [RM] Risk Assessment & Management Plan.

| # | review criterion | document and section |
|---|---|---|
| 1 | Infrastructure Analysis Report exists | [IA] |
| 2 | Cloud Provider Comparison Document exists | [CC] |
| 3 | Migration Cost Analysis exists | [MC] |
| 4 | Risk Assessment & Management Plan exists | [RM] |
| 5 | Student can explain the key differences between cloud deployment models (IaaS, PaaS, SaaS) and identify which model best suits different infrastructure components | [IA] 10.10 |
| 6 | Student demonstrates understanding of cloud cost structures by explaining the differences between CapEx vs OpEx in cloud computing context | [MC] 13 |
| 7 | Student can identify and explain potential security challenges in cloud migration compared to on-premises infrastructure | [IA] 9.5, 7.11; [RM] 13 |
| 8 | Resource utilization metrics include peak and average CPU & RAM usage for each infrastructure component | [IA] 4.1, 4.2, 4.4, 4.5 |
| 9 | Network traffic volumes are documented for both internal and external communications | [IA] 4.3, 8.1, 8.2 |
| 10 | Student can explain their approach on metric collections | [IA] 3 |
| 11 | Dependency map clearly shows all service connections and data flow directions between infrastructure components | [IA] 7.1 to 7.10, 8.1 |
| 12 | Network traffic volumes are documented for key operations (CI/CD pipeline, deployments) | [IA] 8.3 |
| 13 | Report documents required cloud security mechanisms | [IA] 9.1 to 9.4 |
| 14 | Student can explain different cloud security mechanisms | [IA] 9 |
| 15 | Document lists detailed specifications for all servers, including compute, storage, and network resources | [IA] 10.2 to 10.7 |
| 16 | Kubernetes infrastructure requirements are properly documented, including runtime, network and storage specifications | [IA] 10.4, 10.5, 10.7 |
| 17 | Student can explain their infrastructure sizing decisions and potential scaling requirements | [IA] 11.1 to 11.5 |
| 18 | Cloud Provider Comparison Document compares 2 out of 3 major cloud providers (AWS, GCP, Azure) | [CC] 1 |
| 19 | Student can explain the reasoning behind choosing those 2 specific providers | [CC] 1 |
| 20 | Each infrastructure component is mapped to equivalent services for both cloud providers | [CC] 3.1, 3.2, 5 |
| 21 | Network services mapping includes load balancing solutions | [CC] 3.1, 4.6, 8.3, 8.5, 9 |
| 22 | Document lists free tier limitations and duration for both providers | [CC] 6.1, 6.2 |
| 23 | Analysis includes which components can operate within free tier limits based on current usage | [CC] 6.3 |
| 24 | On-demand vs reserved vs spot pricing comparison provided for compute resources | [CC] 7.1, 7.2; [MC] 8.1 |
| 25 | Student can explain trade-offs between different pricing models for their use case | [CC] 7.3; [MC] 8.1 |
| 26 | Document identifies all supplementary costs including data transfer, storage beyond base allocation, and operational costs | [CC] 8, 10, 11 |
| 27 | All pricing calculations reference official cloud provider documentation | [CC] 2, 15; [MC] 2, 3, 17; `docs/pricing/` |
| 28 | Full cloud implementation monthly cost estimate provided for both cloud providers | [MC] 1, 3, 4 |
| 29 | Costs broken down by major components (compute, storage, network) | [MC] 5 |
| 30 | Data transfer costs calculated based on documented traffic patterns | [MC] 6 |
| 31 | Student can explain the benefits and drawbacks of full cloud implementation | [MC] 15 |
| 32 | Resource optimization strategy demonstrates free tier maximization | [CC] 6.4; [MC] 14.1; [RM] 6 |
| 33 | Document includes break down of potential hidden costs (e.g., scaling, API calls, backup, etc) | [CC] 10; [MC] 7, 10 |
| 34 | Documentation includes billing alert and budget implementation details | [MC] 14.3; [RM] 5.1, 5.2 |
| 35 | Resource monitoring and cost tracking strategy defined | [RM] 5.3, 5.4 |
| 36 | Student can explain their approach to cost control mechanisms for cloud resources | [MC] 8.3, 14; [RM] 5, 7, 8, 9 |
| 37 | Student demonstrates understanding of resource optimization impact on costs | [MC] 14; [RM] 9 |
| 38 | Automated cleanup policies specified | [RM] 8.1, 8.2 |
| 39 | Testing methodology for cloud environment specified | [RM] 11 |
| 40 | Resource scaling criteria established | [IA] 11.6; [MC] 7, 9; [RM] 10 |
| 41 | Student can explain the benefits and drawbacks of High Availability (HA) | [IA] 10.11; [MC] 15 |
| 42 | Quality: Depth of infrastructure analysis and assessment methodology | [IA] 3, 12 |
| 43 | Quality: Depth of resource utilization metrics and performance bottleneck documentation | [IA] 4, 5, 6 |
| 44 | Quality: Depth of migration planning and execution strategy | [MC] 8.3, 12, 16; [RM] 11, 12 |
| 45 | Quality: Level of detail in cloud provider feature comparison and decision rationale | [CC] 4, 12, 13 |
| 46 | Quality: Cloud pricing navigation and interpretation of pricing documentation | [CC] 2, 5.2, 8.4, 8.5, 14; [MC] 2, 8, 10, 17 |
| 47 | Quality: Overall quality of technical documentation and reports | all four documents; [MC] 2 (labels and rounding); this README |
