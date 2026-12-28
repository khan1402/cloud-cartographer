<!--
docs/risk-management.md - Risk Assessment & Management Plan of Cloud Cartographer.
What: the risks of the migration to the cloud, the cost management controls (budgets, alerts,
cost tracking, tags, cleanup, test schedule), the optimization and scaling rules, the test
method in the cloud and the migration steps with rollback.
Read it in GitLab, Gitea or GitHub: the diagrams are Mermaid flowcharts.
The two cost tables between <!-- cost:NAME --> markers are made by scripts/migration-cost.py:
  python3 scripts/migration-cost.py --check docs/migration-cost.md docs/risk-management.md
-->

# Risk Assessment & Management Plan

Plan for the migration of the Sample application (React frontend, Go backend, PostgreSQL)
with its monitoring stack and CI/CD to AWS (EKS, eu-north-1) or Azure (AKS, Sweden Central).
Nothing is deployed: every cloud command and configuration in this document is **NOT TESTED**.

Short names of the other documents:
- **[IA]** `docs/infrastructure-analysis.md` (Infrastructure Analysis Report)
- **[CC]** `docs/cloud-comparison.md` (Cloud Provider Comparison)
- **[MC]** `docs/migration-cost.md` (Migration Cost Analysis)
- **[LT]** `docs/measurements/loadtest-20261227T191339Z-run-summary.md` (the valid load test)
- **[LOG]** `docs/build-log.md`

## Contents

1. Summary
2. Scope, labels, roles and sources
3. Task sentences and review criteria answered here
4. Risk register
5. Cost management controls
6. Free tier maximization
7. Resource tagging strategy
8. Automated cleanup and the test schedule
9. Resource optimization strategy
10. Resource scaling criteria
11. Testing methodology for the cloud environment
12. Migration steps, go / no-go, cutover and rollback
13. Security risks compared with on-premises, and their controls
14. Official sources
15. Review criteria and sections

---

## 1. Summary

- Recommendation of [MC] 16: **Azure in case C** (test off outside working hours), with the
  full AKS stop as the condition. If the stop test fails, **AWS**. Every control below is
  described for both providers, AWS first.
- The highest risks in the register (section 4):
  - R03 the database connection leak of the backend (score 16, the only high risk): it can
    stop the application with normal use. PgBouncer and a test with 150 registrations
    (section 11) must pass before go-live.
  - R10 expiring tokens (score 12): the GitLab deploy tokens expire on 2027-02-28 ([LOG]).
  - Four risks with score 10: R05 the uncompressed JavaScript file, R13 personal data and
    region, R15 public access by mistake, R16 too many IAM rights.
  - R01 the AKS stop and start (score 9) is lower, but it decides the provider ([MC] 16).
- Cost controls: one budget per account with alerts at 50, 80 and 100 % and a forecast alert
  (section 5). A budget alert does **not** stop spending, and cost data arrives late (up to
  72 hours on an Azure pay-as-you-go subscription). The first month has its own, higher prod
  budget, because the reservations are bought after 1 month of data.
- Test runs 10 hours on 22 working days (Europe/Helsinki, Finnish public holidays). The
  start and stop jobs run on GitLab hosted runners with a short-lived OIDC login, no stored
  cloud key (section 8).
- Before go-live: the AKS stop and start test, the load test with 1000 users, zone and
  database failover, a restore to a fixed point in time and the leak test (section 11).
- The local setup is not reachable from the internet, so there is no public rollback to it:
  the plan is fix forward and restore (section 12).

---

## 2. Scope, labels, roles and sources

Scope: test, prod and shared accounts (AWS) or subscriptions (Azure) as designed in [IA] 10
and [CC] 3 to 11. Costs are the ones of [MC]: USD without VAT, 730 hours per month.

Labels, as in the other documents:
- **MEASURED**: from a file in `docs/measurements/`.
- **ESTIMATE**: calculated from measured values; the calculation is shown.
- **ASSUMPTION**: a chosen value with its reason.
- **CALCULATED**: derived from other values.
- **PRICE**: from an official price source (`docs/pricing/*.csv`).
- **NOT TESTED**: a cloud command or setting that was never run.
- **NOT CONFIRMED**: no official source was found.

Roles (one person can hold several):
- **platform engineer**: clusters, networks, schedules, cleanup, upgrades.
- **budget owner**: budgets, alerts, reservations, the monthly cost review.
- **security owner**: identities, policies, secrets, audits, personal data.
- **application developer**: the code in `app/` (not changed in this project) and its fixes.

Cloud features are taken from the official pages in section 14, read on 2026-12-28.

---

## 3. Task sentences and review criteria answered here

| task sentence or review criterion | section |
|---|---|
| Brief: "operational disruptions, performance degradations, cost overruns, security vulnerabilities, and compliance violations" | 4 |
| Deliverable: Cost management controls | 5 |
| Deliverable: Resource optimization strategy | 6, 9 |
| Deliverable: Risk mitigation approach | 4, 11, 12, 13 |
| Deliverable: Resource tagging strategy | 7 |
| Brief: "Implement and review your billing alerts and budget." | 5.1, 5.2 |
| Brief: "Be mindful of hidden costs (idle resources, data transfer, accumulating storage)." | 5.3, 8 ([MC] 10) |
| Brief: "Size your resources appropriately for your infrastructure." | 9, 10 |
| Brief: "Development resources should be cost-efficient, using smaller instances and spot/preemptible options where possible." | 6, 8.3, 9 |
| Brief: "Implement automated cleanup policies and shutdown non-critical resources outside working hours." | 8 |
| Brief: "Tag all resources from the start to track ownership and purpose." | 7 |
| Brief: "Monitor resource usage and costs through cloud provider tools." | 5.3 |
| Brief: "Test thoroughly in the cloud environment as services often behave differently than in local setups." | 11 |
| Risk Assessment & Management Plan exists | this document |
| Resource optimization strategy demonstrates free tier maximization | 6 |
| Documentation includes billing alert and budget implementation details | 5.1, 5.2 |
| Resource monitoring and cost tracking strategy defined | 5.3, 5.4 |
| Student can explain their approach to cost control mechanisms for cloud resources | 5, 7, 8, 9 |
| Student demonstrates understanding of resource optimization impact on costs | 9 ([MC] 14) |
| Automated cleanup policies specified | 8.1, 8.2 |
| Testing methodology for cloud environment specified | 11 |
| Resource scaling criteria established | 10 |
| Student can identify and explain potential security challenges in cloud migration compared to on-premises infrastructure | 13 |

---

## 4. Risk register

### 4.1 Scoring

- **Likelihood** 1 to 5: 1 = not expected in 3 years, 2 = once in 3 years, 3 = once a year,
  4 = several times a year, 5 = every month or already happening.
- **Impact** 1 to 5: 1 = no user effect, below 10 USD; 2 = test or admin access affected, or
  below 100 USD per month; 3 = prod slower or CI blocked for a day, or below 500 USD;
  4 = prod down for less than 1 hour, or above 500 USD; 5 = prod down for longer, data loss,
  or a legal breach.
- **Score** = likelihood x impact. 1 to 6 **low**: reviewed every month. 8 to 12 **medium**:
  owner and a check. 15 to 25 **high**: must be solved before go-live.
- All likelihood and impact values are ASSUMPTIONS, set from the findings of [IA], [CC] and
  [MC] named in each row.

### 4.2 Register

| id | risk | category | cause | L | I | score | prevention | reaction | sign that it happens | role |
|---|---|---|---|---|---|---|---|---|---|---|
| R01 | the full AKS stop or start fails | disruption, cost | capacity in the region, webhooks, the private endpoint that is made again at each start ([MC] 8.3) | 3 | 3 | 9 | stop and start test in the first week (11.3, T07); check the webhooks; kubectl uses the private DNS name | that day: retry, wait, then make test again from code (8.4); after that: case C', only the user pools stop (+175.44 per month, [MC] 1); if the stop test fails: AWS | the start job or the check job fails; `powerState` is not `Running` 40 minutes after the start | platform engineer |
| R02 | Azure prices that are not confirmed | cost | StandardV2 NAT and IP, the meter FreeTierInfrastructureCost (36.50 per month), the HA standby reservation (58.51 per month) ([MC] 11) | 3 | 2 | 6 | read them in the Azure pricing calculator before the first purchase | correct [MC]; if the order of the providers changes, review [MC] 16 | first invoice lines differ from [MC] (cost check, T14) | budget owner |
| R03 | database connection leak of the backend | disruption, performance | every register request keeps one connection; `max_connections` is 100; about 100 registrations fill it ([IA] 6.3) | 4 | 4 | **16** | PgBouncer sidecar in transaction mode, own app role, not a superuser ([IA] 10.6); leak test T09 before go-live; the fix belongs in the code | rolling restart of the backend pods; report to the developers | database connections of the app role above 70 % of `max_connections`; "too many clients" in the database log | application developer, platform engineer |
| R04 | high CPU at login (bcrypt) | performance | 0.2 CPU seconds per login; 3.56 m per user; 16.58 logins per second at 1000 users ([IA] 6.1) | 3 | 3 | 9 | HPA at 70 % of the request; Traefik rate limit 2 per second, burst 10, per client IP ([IA] 10.4) | the HPA adds pods; raise the HPA maximum and the main node maximum (section 10) | login p95 above 2 s for 5 minutes; HPA at its maximum | platform engineer |
| R05 | uncompressed JavaScript file | cost | 97.2 % of the response bodies is one file without compression ([IA] 6.2) | 5 | 2 | 10 | Traefik compress middleware on the frontend route, saves 75.56 (AWS) or 73.04 (Azure) per month in prod ([MC] 14.2) | if the CPU of Traefik rises too much, raise its request | prod egress above the [MC] ESTIMATE of 1,350.9 GB per month | platform engineer |
| R06 | spot nodes in test are taken back | disruption of test | spot capacity can be reclaimed with 2 minutes (AWS) or 30 seconds (Azure) of notice ([MC] 8.1) | 3 | 2 | 6 | spot only in test; CI jobs can run again | the autoscaler adds a new node; the CI job is retried | node not ready, CI job lost | platform engineer |
| R07 | one zone is down | disruption | a zone failure in the region | 2 | 4 | 8 | 3 zones, PodDisruptionBudgets, database standby in a second zone ([IA] 10.11); on AKS main needs a new node first ([CC] 4.4) | the database fails over in 60-120 seconds (both); the autoscaler adds nodes in the other zones | nodes of one zone not ready; error rate above 1 % | platform engineer |
| R08 | the single WireGuard server fails | disruption of admin access | one server, no HA ([CC] 9.1) | 2 | 2 | 4 | server made from code, keys in the secret store | make the server again from code; the application is not affected | admins cannot reach the private UIs | platform engineer |
| R09 | GitLab.com is down | disruption of CI/CD | an outage of the SaaS | 2 | 3 | 6 | prod keeps running from the images in the provider registry ([IA] 10.9) | wait; no deploy until it is back | pipelines and ArgoCD fetches fail | platform engineer |
| R10 | expiring tokens | disruption | the deploy tokens `argocd-repo` and `sample-app-pull` expire on 2027-02-28 ([LOG], section CI/CD) | 4 | 3 | 12 | in the cloud: OIDC for the pipeline and workload identity for the pods; reminder 30 days before each expiry date | new token, update the Secret | ArgoCD shows a repository error; image pull errors | platform engineer |
| R11 | end of Kubernetes support | cost, security | 1.37 is supported until 2027-12-01 (EKS) and October 2027 (AKS) ([CC] 4.1) | 3 | 3 | 9 | upgrade plan every quarter; test upgrade in test first | upgrade; otherwise +365.00 (EKS) or +438.00 (AKS Premium) per cluster and month ([CC] 4.1) | the provider's end-of-support notice | platform engineer |
| R12 | wrong reservation size | cost | node types or counts change during the 1-year term | 2 | 3 | 6 | reserve only the minimum nodes and the prod database, after 1 month of data (5.2) | AWS: sell EC2 Standard reservations on the Marketplace, an RDS reservation cannot be cancelled; Azure: refund or exchange ([MC] 10.4) | reservation use below 100 % | budget owner |
| R13 | personal data and region | compliance | the users table holds names, emails and password hashes; the access logs hold client IP addresses | 2 | 5 | 10 | both regions are in the EU (Sweden, [CC] 1); backups and logs stay in the region; encryption at rest; access to the database only through the VPN | security owner reports the incident under the GDPR | data or a backup outside the region; public access to a bucket or the database | security owner |
| R14 | cost overrun | cost | test left on, forgotten disks, IPs or snapshots, more traffic | 3 | 3 | 9 | test schedule (8.3), budgets (5.1), weekly cleanup report (8.2) | stop the cause; see the action per alert level (5.1) | budget alert, anomaly alert, cost check | budget owner |
| R15 | public access by mistake | security | a public bucket, a public API endpoint or a public IP on a node | 2 | 5 | 10 | private endpoints, private subnets; organization policies that deny public access; security test T13 | remove the access; check the access logs | the weekly check finds a public address on a node or a database; the provider's security advice | security owner |
| R16 | too many IAM rights | security | one role with wide rights can reach all accounts ([IA] 9.5) | 2 | 5 | 10 | least privilege per workload; OIDC with conditions on the project and the branch (8.3); MFA for people | remove the rights; rotate keys | access review every 3 months finds unused or wide rights | security owner |
| R17 | lock-in | lock-in | provider-specific parts and reservations | 3 | 3 | 9 | Kubernetes, Helm, ArgoCD and the self-managed monitoring stay the same on both; list of the provider-specific parts in [MC] 10.4 | exit plan of [MC] 10.4: free egress when leaving, the work of section 12 again | a price rise or a missing feature | budget owner |
| R18 | one Prometheus replica | disruption of monitoring | monitoring HA is not required and would double its cost ([IA] 10.7) | 2 | 2 | 4 | volume in one zone, retention 30 days | new volume in another zone; the metrics of the lost volume are gone | Prometheus target down | platform engineer |
| R19 | cost data arrives late | cost | AWS Budgets is updated "up to three times a day"; Azure data is "typically available within 8-24 hours", on pay-as-you-go up to 72 hours (5.1) | 3 | 2 | 6 | thresholds at 50 % and 80 %, a forecast alert, the daily check of the schedule | act on the alert as if the cost is already higher | an alert at 100 % that comes after the cost was already spent | budget owner |
| R20 | a stopped database starts again after 7 days | cost | RDS and Azure PostgreSQL start a stopped server after 7 days ([MC] 8.3) | 3 | 2 | 6 | the stop job runs every day, also on weekends and holidays (8.3) | the next stop job stops it again | database running outside working hours | platform engineer |
| R21 | prices change | cost | the providers change their price lists | 2 | 2 | 4 | `python3 scripts/check-prices.py` every month | update [MC]; review the reservations at the end of the term | the price check reports a row that is not OK | budget owner |

Every risk above has a prevention, a reaction, a sign and a role.

### 4.3 Order of work

- High (solve before go-live): R03.
- Medium: R10, R05, R13, R15, R16, R01, R04, R11, R14, R17, R07.
- Low: R02, R06, R09, R12, R19, R20, R08, R18, R21.

---

## 5. Cost management controls

```mermaid
flowchart LR
  tags["Tags on every resource (section 7)"] --> data["Cost data of the provider"]
  data --> bud["Budgets per account: 50, 80, 100 % and forecast"]
  data --> anom["Anomaly alerts"]
  data --> weekly["Weekly and monthly checks (5.3)"]
  bud --> mail["Email to the budget owner and the platform engineer"]
  anom --> mail
  mail --> act["Action per level (5.1): manual stop in test, review in prod"]
  weekly --> clean["Cleanup report (8.2)"]
  act --> data
  clean --> data
```

### 5.1 Budgets and billing alerts

Amounts: [MC] 14.3, case C, month 12, plus 10 % headroom, rounded up to the next 50
(ASSUMPTION):
- AWS: test 300, prod 1,250, shared 50 USD per month
- Azure: test 350, prod 1,050, shared 100 USD per month
- in EUR (USD / 1.0695): [MC] 14.3

First month: [MC] calculates case C with the reservations from month 1. In this plan the
reservations are bought after 1 month of data (5.2), so prod runs on-demand in month 1 and
costs 315.72 (AWS) or 322.62 (Azure) more. The normal prod budget would be too low, so month 1
has its own prod budget with the same rule. Test and shared do not change.

<!-- cost:budgets-first-month -->
| provider | prod month 1, on-demand | prod month 1, reserved | difference | first-month prod budget | normal prod budget (from month 2) | first-month alerts at 50, 80, 100 % |
|---|---|---|---|---|---|---|
| AWS | 1,424.23 | 1,108.51 | 315.72 | 1,600.00 | 1,250.00 | 800.00, 1,280.00, 1,600.00 |
| Azure | 1,269.88 | 947.26 | 322.62 | 1,400.00 | 1,050.00 | 700.00, 1,120.00, 1,400.00 |
<!-- /cost:budgets-first-month -->

- The prod budget changes to the normal value in the first full month after the purchase of
  the reservations (month 2). The parallel run of [MC] 12 (1 month) is priced with the
  reservations, so the real first month is 315.72 (AWS) or 322.62 (Azure) higher than [MC].
- Scope: one budget per account (AWS) or per subscription (Azure): 3 budgets per provider.
- Thresholds: 50 %, 80 % and 100 % of the actual cost, and 100 % of the forecast.
- Who gets the alert: the budget owner and the platform engineer, by email.

Action per level:
- **50 %**: no action; the budget owner notes the date. Early in the month it is a sign of a
  problem.
- **80 %**: the budget owner looks at the 5 biggest lines of the month in Cost Explorer (AWS)
  or Cost Analysis (Azure) and compares them with [MC] 3.
- **100 % actual or forecast**: in test, the platform engineer stops what is not needed
  manually (the schedule of 8.3 must already be working); in prod, the budget owner and the
  platform engineer find the cause the same day. Prod is never stopped by a budget.

What a budget does not do:
- AWS: "your actual costs or usage may continue to increase or decrease after you receive the
  notification". Budget actions can apply "an IAM policy or a service control policy (SCP)"
  or target "specific Amazon EC2 or Amazon RDS instances". They are not used here: the EKS
  nodes belong to Auto Scaling groups, which would start new instances.
- Azure: "Resources aren't affected, and your consumption isn't stopped." A budget can call
  an action group; only email is used here.
- Cost data comes late:
  - AWS Budgets: "updated up to three times a day. Updates typically occur 8–12 hours after
    the previous update." Cost Explorer "refreshes your cost data at least once every 24
    hours".
  - Azure: "Cost and usage data is typically available within 8-24 hours and budgets are
    evaluated against these costs every 24 hours." For pay-as-you-go subscriptions "it could
    take up to 72 hours for cost and usage data to become available" (cost data page).
- Forecast alerts:
  - AWS: "AWS requires approximately 5 weeks of usage data to generate budget forecasts". A
    forecast alert "isn't triggered until you have enough historical usage information". So
    in the first 5 weeks only the actual alerts work.
  - Azure: "Forecasted alerts provide advanced notification that your spending trends are
    likely to exceed your budget." No minimum history was found on the official page.

Implementation (NOT TESTED). AWS, prod account, CLI (`aws budgets create-budget`):

```bash
# Budget of the prod account, amortized cost (5.2), 1,250 USD per month.
aws budgets create-budget --account-id "$PROD_ACCOUNT_ID" \
  --budget '{"BudgetName":"prod-monthly","BudgetType":"COST","TimeUnit":"MONTHLY",
             "BudgetLimit":{"Amount":"1250","Unit":"USD"},
             "CostTypes":{"UseAmortized":true}}' \
  --notifications-with-subscribers file://budget-alerts.json
```

`budget-alerts.json` holds 4 notifications ("A budget can have up to five notifications", CLI
reference):
`ACTUAL` at 50, 80 and 100 and `FORECASTED` at 100, each with `"ThresholdType":"PERCENTAGE"`,
`"ComparisonOperator":"GREATER_THAN"` and the two email subscribers. The same is made for
test (300) and shared (50). For month 1 the prod amount is 1,600 and is changed to 1,250 with
`aws budgets update-budget` in month 2.

Azure, prod subscription, Bicep (`Microsoft.Consumption/budgets`):

```bicep
// Budget of the prod subscription: 1,050 USD per month, actual cost (5.2).
targetScope = 'subscription'
resource prodBudget 'Microsoft.Consumption/budgets@2024-08-01' = {
  name: 'prod-monthly'
  properties: {
    category: 'Cost'
    amount: 1050
    timeGrain: 'Monthly'
    timePeriod: { startDate: '2027-02-01T00:00:00Z' }   // first day of month 2
    notifications: {
      actual50:     { enabled: true, operator: 'GreaterThan', threshold: 50,  thresholdType: 'Actual',     contactEmails: [ 'budget-owner@<domain>', 'platform@<domain>' ] }
      actual80:     { enabled: true, operator: 'GreaterThan', threshold: 80,  thresholdType: 'Actual',     contactEmails: [ 'budget-owner@<domain>', 'platform@<domain>' ] }
      actual100:    { enabled: true, operator: 'GreaterThan', threshold: 100, thresholdType: 'Actual',     contactEmails: [ 'budget-owner@<domain>', 'platform@<domain>' ] }
      forecast100:  { enabled: true, operator: 'GreaterThan', threshold: 100, thresholdType: 'Forecasted', contactEmails: [ 'budget-owner@<domain>', 'platform@<domain>' ] }
    }
  }
}
```

The month 1 budget (1,400) is a second resource with the start date of month 1 and an end date
at the end of month 1. The dates and `<domain>` are placeholders. The API version is checked
in the template reference when the file is written.

### 5.2 Reservations in the cost data

AWS (EC2 and RDS reservations, 1 year, No Upfront, [MC] 8.1):
- Billed in the account that buys them: the prod account. "In every sharing mode, commitments
  apply first to the account that owns them." Test runs on spot, which a reservation does not
  cover.
- A No Upfront reservation is billed as a recurring monthly RI fee: "The RI Fee initially is
  added to your bill on the day of purchase and on the first day of each billing period
  thereafter. The RI Fee is calculated by multiplying your discounted hourly rate and the
  number of hours in the month." It is paid whether the node runs or not.
- In the unblended (default) or actual view the whole fee of the month is on day 1. The RI
  fees of prod are 263.65 + 98.51 + 87.89 + 173.01 = 623.06 USD per month ([MC] 3.2,
  CALCULATED), 49.8 % of the 1,250 budget. With the day-1 usage, a 50 % alert on the first
  day is normal in such a view (from month 2, after the purchase). The budget owner then checks
  that the day-1 lines are the RI fees before acting.
- Amortized cost spreads the fee over the hours it covers. "Budgets can track your blended,
  unblended, net unblended, amortized, and net amortized costs"; the prod budget uses
  `UseAmortized: true` (5.1), so its alerts follow the daily use and not the day-1 fee.

Azure (VM and PostgreSQL reservations, 1 year, [MC] 8.1):
- **Monthly payment** is used: "you don't pay any extra fees when you choose to pay monthly".
  - Upfront: the whole year is a cost in the month of purchase ("cost analysis shows a $1200
    cost in the month of January"). A monthly budget would alert in that month.
  - Monthly: "you see this recurring cost on the monthly anniversary date". The whole
    monthly charge, 222.25 + 83.50 + 74.00 + 78.00 = 457.75 USD ([MC] 3.5, CALCULATED, standby
    on-demand), 43.6 % of the 1,050 budget, is in the actual cost on that one day. Azure
    budgets use actual cost (next point), so the 50 % alert can come soon after the
    anniversary date without a problem; the budget owner checks the reservation lines first.
- Billed to the prod subscription (the subscription chosen at purchase). Scope: single
  subscription, prod, so the reservation never covers test. The four scope options are
  "Single resource group scope", "Single subscription scope", "Shared scope" and "Management
  group".
- Budgets use actual cost: "Budget cost evaluations are based on actual cost. They don't
  include amortization." With monthly payment the actual cost of a month holds one monthly
  reservation charge, so the normal prod budget fits.
- Amortized cost is read in Cost Analysis: filter "Pricing Model: Reservation" and select the
  "Amortized cost" metric. "Amortized cost - Shows a reservation purchase split as an
  amortized cost over the duration of the reservation term." Limit: "Cost Analysis doesn't
  support viewing amortized reservation costs for a pay-as-you-go subscription." On a
  pay-as-you-go subscription only the actual cost is shown.

When to buy: after 1 month on-demand, when the minimum nodes and the database have run the
whole month at the sizes of [CC] 5 (section 9).

### 5.3 Resource monitoring and cost tracking

Tools:
- AWS: Cost Explorer, AWS Budgets, Cost Anomaly Detection. The price of Cost Anomaly Detection
  is not stated on its official page for every monitor (NOT CONFIRMED); its default monitor is
  offered "with no effort or cost".
- Azure: Cost Analysis, budgets and anomaly alerts: "There's no charge to use Cost Management
  and Billing features for your Azure subscriptions." Anomalies are "evaluated for
  subscriptions daily" against "a forecasted total based on the last 60 days".
- In each cluster, the self-managed Grafana (no managed monitoring): node count per node group,
  HPA replicas, CPU and RAM per pod against the request, PVC use, egress bytes of Traefik.
  The dashboards of the local setup (`manifests/monitoring/dashboards/`) are the base.
- The cost data is grouped by the tags of section 7.

| when | check | tool | role |
|---|---|---|---|
| daily (working days, 09:00) | test started at 08:00, stopped the evening before; no failed start or stop job; nodes above the minimum | GitLab schedule log, Grafana | platform engineer |
| weekly (Monday) | cost per tag and account against [MC] 3; cleanup report (8.2); unattached disks, unused IPs and snapshots; anomaly alerts | Cost Explorer / Cost Analysis, cleanup report | budget owner |
| monthly (first working day) | invoice against [MC] (cost check T14 rules); use of the reservations; `python3 scripts/check-prices.py`; dates of tokens and Kubernetes support (R10, R11) | billing console, scripts | budget owner, platform engineer |
| every 3 months | access review (R16); upgrade plan (R11); right-sizing (section 9) | IAM, Grafana | security owner, platform engineer |

### 5.4 Alerts for the application and the platform

The local setup has no alerts: Alertmanager is off ([IA] 10.8). In the cloud design the alerts
come from **Grafana Alerting** in the self-hosted Grafana of each environment: "Monitor your
incoming metrics data or log entries and set up your Grafana Alerting system to watch for
specific events". Contact point: email to the platform engineer. It is **not configured
today** (NOT TESTED).

| alert | condition | source | risk |
|---|---|---|---|
| backend CPU | HPA at its maximum for 15 minutes | Prometheus (kube-state-metrics) | R04 |
| login time | login p95 above 2 s for 5 minutes | Traefik access log in Loki | R04 |
| database connections | connections of the app role above 70 % of `max_connections` for 5 minutes | Postgres exporter | R03 |
| ArgoCD | an Application is not Synced or not Healthy for 15 minutes | ArgoCD metrics in Prometheus | R10 |
| test schedule | the check job failed | GitLab pipeline email | R01 |

---

## 6. Free tier maximization

From [CC] 6 and [MC] 14.1. [MC] 14.1 shows which items are already in the totals: the AKS Free
tier and the free 100 GB egress are; B1s and the credits are not (they lower only the first
months).

| item | provider | limit | ends | what to do before the end |
|---|---|---|---|---|
| sign-up credit | AWS | 100 USD plus up to 100 USD more for activities; with Organizations all accounts are on the Paid plan ([CC] 6.2) | after six months or when used | use it for the first deployments and the cloud tests (section 11) |
| 100 GB internet egress per month | AWS | "aggregated across all AWS Services and Regions" | always | keep test egress low: compression (R05) |
| 20,000 KMS requests per month | AWS | per month | always | nothing |
| budgets | AWS | budget monitoring and 2 action budgets free ([CC] 6.1) | always | no budget actions are used (5.1) |
| credit 200 USD | Azure | 30 days | after 30 days | use it in the first month for the tests |
| AKS Free tier for test | Azure | no SLA; prod uses the Standard tier ([CC] 4.1) | always | nothing |
| B1s for the WireGuard server | Azure | 750 hours per month, 12 months, saves 3.94 per month ([CC] 6.4) | after 12 months | 30 days before: move to B1ls (+3.94 per month) |
| first 100 GB internet egress per month | Azure | price tier 0 ([CC] 6.1) | always | compression (R05) |
| Cost Management, anomaly alerts | Azure | free (5.3) | always | nothing |

- Every end date goes into the calendar of the budget owner, 30 days before.
- The prod environment cannot run inside a free tier: it needs HA, an SLA and reserved
  capacity ([CC] 6.3).

---

## 7. Resource tagging strategy

### 7.1 Tags

| tag | allowed values | example | why |
|---|---|---|---|
| `project` | `cloud-cartographer` | `cloud-cartographer` | all costs of the project |
| `environment` | `test`, `prod`, `shared` | `prod` | cost per environment, budgets |
| `owner` | a role of section 2 | `platform-engineer` | who answers for the resource |
| `component` | `app`, `monitoring`, `tools`, `network`, `database`, `registry`, `vpn`, `dns` | `database` | cost per part |
| `managed-by` | `iac`, `kubernetes`, `manual` | `kubernetes` | what may change or delete it (8.2) |
| `schedule` | `office-hours`, `always` | `office-hours` | what the test schedule stops (8.3) |

Rules: keys and values in lowercase, no personal names, no secrets. Tags are set from the start
in the infrastructure code (default tags of the provider module), so a resource without tags
is a sign of a manual change.

### 7.2 Enforcement

- AWS: an Organizations **tag policy** with enforcement: "noncompliant tagging requests on
  specified resource types are prevented from completing". The infrastructure code sets
  default tags on every resource.
- Azure: Azure Policy "Require a tag on resources" (deny; it "Does not apply to resource
  groups") and "Inherit a tag from the resource group if missing" (modify).
- Cost data:
  - AWS: user-defined tags must be activated as **cost allocation tags**: "You must activate
    both types of tags separately before they can appear in Cost Explorer or on a cost
    allocation report." "All tags can take up to 24 hours to appear". They are activated in
    the management account on the first day.
  - Azure: Cost Management **tag inheritance**: "tag inheritance applies billing, resource
    group, and subscription tags to child resource usage records". "Inherited tags are applied
    to child resource usage records and not the resources themselves."

### 7.3 Resources that do not get tags automatically

| resource | AWS | Azure |
|---|---|---|
| nodes (virtual machines) | managed node group tags do not reach the instances: "If you want to also tag the Amazon EC2 instances when you create a managed node group, create the managed node group using a launch template." | "Tags set on an AKS cluster apply to all resources related to the cluster, but not the node pools." Each node pool gets its own tags. |
| load balancers made by Kubernetes | AWS Load Balancer Controller annotation `service.beta.kubernetes.io/aws-load-balancer-additional-resource-tags` on the Traefik Services | the cluster tags reach the load balancer and the public IPs; extra tags with the annotation `service.beta.kubernetes.io/azure-pip-tags` |
| volumes made by Kubernetes | EBS CSI driver: flag `--extra-tags` ("Tags attached to each dynamically provisioned resource") or the StorageClass parameter `tagSpecification_1` | "Public IPs, files, and disks can have tags set by Kubernetes through a Kubernetes manifest": StorageClass parameter `tags` |
| node resource group (Azure) | - | gets the cluster tags |
| types without tags | the tag policy lists the resource types it enforces | the official tag support list marks each type ("The column labeled **Supports tags**"); for example billing accounts have no tags |

Check: the weekly cleanup report (8.2) lists every resource of the account without the tag
`project`.

---

## 8. Automated cleanup and the test schedule

### 8.1 Container images

The policy of [IA] 9.4 and [MC] 14.1 stays: keep the **5 newest tags** and `buildcache`, tags
are immutable. Extra rule: the image that prod runs is never deleted.

`buildcache` is the exception to immutable tags: the pipeline overwrites it at every build
(`--export-cache ...:buildcache` in `.gitlab-ci.yml`).
- AWS: ECR has a mode "immutable with exclusion": "to enable tag updates for a few immutable
  tags, enter tag names or use wildcards (*) to match multiple similar tags in the Immutable
  tag exclusion text box", in the CLI
  `--image-tag-mutability IMMUTABLE_WITH_EXCLUSION --image-tag-mutability-exclusion-filters filterType=WILDCARD,filter=buildcache`.
  So every repository is immutable except the tag `buildcache` (NOT TESTED). The same page
  still has the older sentence "Tag immutability affects all tags"; if the exclusion mode is
  refused in eu-north-1, the cache goes into a separate mutable repository
  `<component>-cache`.
- Azure: "By default, a tagged image in Azure Container Registry is mutable". The pipeline
  locks every release tag after the push with
  `az acr repository update --name <registry> --image <repo>:<tag> --write-enabled false`, so
  it cannot be overwritten. `buildcache` is not locked and stays writable (NOT TESTED).

How prod is protected: when an image goes to prod (merge request that changes the prod values
file, [IA] 10.9), the pipeline adds a second tag `prod-<commit>` to the same image (NOT
TESTED). The cleanup rules never delete a `prod-` tag of the 3 newest prod releases, so a
rollback to the last 3 prod versions is possible.

AWS, ECR lifecycle policy (NOT TESTED). The official evaluation rules:
- "A lower rule priority number means higher priority."
- "An image is expired or archived by exactly one or zero rules."
- "An image that matches the tagging requirements of a rule cannot be expired or archived by
  a rule with a lower priority."
- "Rules can never mark images that are marked by higher priority rules, but can still
  identify them as if they haven't been expired or archived." So the prod and `buildcache`
  images still count in the "5 newest" of rule 3; fewer other tags may be kept.
- "images become expired within 24 hours after they meet the expiration criteria"; the
  lifecycle policy preview shows "which images the lifecycle policy expires" and is run first.
- ECR has no lock for one image against deletion: immutability only stops a push to an
  existing tag. The protection of prod comes from the rule priority.

| priority | selection | count | effect |
|---|---|---|---|
| 1 | `tagged`, `tagPatternList: ["prod-*"]` | `imageCountMoreThan` 3 | keeps the 3 newest prod releases; older prod tags expire |
| 2 | `tagged`, `tagPatternList: ["buildcache"]` | `imageCountMoreThan` 1 | keeps the build cache |
| 3 | `tagged`, `tagPatternList: ["*"]` | `imageCountMoreThan` 5 | keeps the 5 newest other tags |
| 4 | `untagged` | `sinceImagePushed` 7 days | deletes untagged images |

Azure, ACR (NOT TESTED):
- The ACR retention policy ("a preview feature of container registries with the Premium
  pricing plan", only for untagged manifests) and `acr purge` (also in preview) are **not
  used**, because they are preview features.
- Instead: a weekly scheduled GitLab job (on the own runner in test) with generally available
  CLI commands:
  1. list the tags, newest first: `az acr repository show-tags --name <registry> --repository <repo> --orderby time_desc`
  2. choose every tag after the 5 newest, except `buildcache` and the 3 newest `prod-*` tags
  3. print the list (dry run); delete only on the second run of the same week
  4. a locked release tag cannot be deleted ("If the image attributes are set with
     writeEnabled=false or deleteEnabled=false, then it will block image deletion"), so the
     job first unlocks it with `--delete-enabled true --write-enabled true`, then deletes it with
     `az acr repository delete --name <registry> --image <repo>:<tag> --yes`
- The 3 newest prod tags are never unlocked, so they cannot be deleted by mistake.

### 8.2 Disks, IP addresses, snapshots and logs

Weekly cleanup report, made manually by the platform engineer over the VPN (Monday, working
hours). It only lists; nothing is deleted automatically.

1. Unattached disks:
   - AWS: `aws ec2 describe-volumes --filters Name=status,Values=available`
   - Azure: unattached managed disks ("After a VM is deleted, you will continue to pay for
     unattached disks")
2. Compare every unattached disk with the PersistentVolumes of both clusters
   (`kubectl get pv -o custom-columns=NAME:.metadata.name,HANDLE:.spec.csi.volumeHandle`).
   A disk that belongs to a PersistentVolume is **kept**.
3. Skip the disks of a stopped cluster: when test is off, its volumes (Prometheus, Loki,
   Grafana) are attached to no node.
   - AWS: the EKS control plane runs all the time, so the PersistentVolume list of test can
     be read.
   - Azure: the API of a stopped AKS cluster cannot be read, so every disk in the node
     resource group of a stopped cluster is skipped.
4. Delete only a disk that is not in any PersistentVolume list, has the tag
   `managed-by=kubernetes` or no `project` tag, and is unattached for more than 7 days. First
   make a snapshot (`aws ec2 create-snapshot` / `az snapshot create`), keep it 30 days, then
   delete it. A snapshot costs 0.47 (AWS) or 1.45 (Azure) per 10 GB and month ([MC] 10.1).
5. Unused public IPs:
   - AWS: `aws ec2 describe-addresses` without an association; "Any public IPv4 address
     associated to your AWS account that is not used on a resource is charged as idle public
     IPv4 address".
   - Azure: public IPs without an IP configuration.
   - They are released after the same check of the owner tag.
6. Snapshots: none are planned ([MC] 14.1). Snapshots made in step 4 are deleted after 30
   days (AWS: Data Lifecycle Manager can "automate the creation, retention, and deletion of EBS
   snapshots"; Azure: the same weekly report).
7. Logs: Loki keeps the application logs 365 days and the other logs 30 days ([IA] 10.8). A
   lifecycle rule on the log bucket deletes objects older than 400 days as a safety net. The
   provider log services stay off (control plane logs, [MC] 10.3).
8. Resources without the tag `project` (7.3).

### 8.3 Test schedule: start and stop

Times: start 08:00, stop 18:00, Monday to Friday, time zone **Europe/Helsinki**
(ASSUMPTION, [MC] 8.3: 10 hours x 22 days). Finnish public holidays are in a holiday file in
the repository; the start job does nothing on these days. The list is written manually every
December. No official list page of Finnish public holidays was found (NOT CONFIRMED): the
calendar page of the University of Helsinki Almanac Office lists flag days.

```mermaid
flowchart TB
  s0["08:00 start job (working day, not a holiday)"] --> s1["start the database"]
  s1 --> s2["start the cluster (AKS) or scale the node groups up (EKS)"]
  s2 --> c1["08:40 check job: cluster running, nodes ready, app answers"]
  c1 -->|"yes"| ok["test is on"]
  c1 -->|"no"| r1["retry the start, up to 2 times, 30 minutes apart"]
  r1 -->|"started"| ok
  r1 -->|"still not started"| re["make test again from code (8.4)"]
  t0["18:00 stop job (every day)"] --> t1["wait until no CI job runs (resource group)"]
  t1 --> t2["stop the cluster (AKS) or scale the node groups to 0 (EKS)"]
  t2 --> t3["stop the database"]
```

Order (NOT TESTED):
- Start: database first, then the cluster. The backend pods wait for the database (the init
  container `wait-for-db` of the chart runs `pg_isready` until the database answers).
- Stop: first wait until no CI job runs, then the cluster, then the database.
- Every start and stop command is sent only after the job has read the current state, and
  only when it is needed: a stop only for a cluster or server that is running, a start only
  for one that is stopped. A state in between (starting, stopping, updating) is left alone,
  and the job ends with an error so the check job and the email show it. The official pages
  do not say what a second stop of a stopped server does, so it is never sent.
  - AWS: `aws rds describe-db-instances --query 'DBInstances[0].DBInstanceStatus'`
    (`available` or `stopped`) and `aws eks describe-nodegroup --query 'nodegroup.scalingConfig'`.
  - Azure: `az aks show --query powerState.code` (`Running` or `Stopped`) and
    `az postgres flexible-server show --query state` (`Ready` or `Stopped`).
- No CI job may run when test stops (the runner and its jobs run in test). All jobs that use
  the own runner and the stop job get the same `resource_group`: "a job is mutually exclusive
  across different pipelines for the same project". The stop job then waits until a running
  CI job ends.

AWS (EKS, RDS):
- Start: `aws rds start-db-instance`, then `aws eks update-nodegroup-config` for main,
  monitoring and tools with `minSize=1`, `desiredSize=1` (maximum as in [IA] 10.5).
- Stop, in this order:
  1. tools to `minSize=0`, `desiredSize=0`, and wait until its node is gone
  2. main and monitoring to `minSize=0`, `desiredSize=0`
  3. `aws rds stop-db-instance`
- Why tools first: the Cluster Autoscaler runs in tools ([CC] 4.6), held there by a node
  selector for that node group (ASSUMPTION of this design).
  "Cluster Autoscaler will respect the minimum and maximum values of each Auto Scaling Group",
  and it can scale "from 0" when pods are pending. If it still ran while main goes to 0, the
  pending main pods would make it add a main node again. Without its node it cannot run.
- `minSize` and `desiredSize` accept 0, `maxSize` needs at least 1 ("Minimum value of 1"), so
  the maximum stays. "Pod disruption budgets aren't respected when ... reducing the desired
  node count": acceptable in test.
- The EKS control plane keeps running and is billed 730 hours ([MC] 8.3).

Azure (AKS, PostgreSQL flexible server):
- Start: `az postgres flexible-server start --no-wait`, then `az aks start --no-wait`.
- Stop: `az aks stop --no-wait`, then `az postgres flexible-server stop --no-wait`.
- The check job reads `az aks show` ("powerState shows Running") and the server state.
  Microsoft says to "wait 15-30 minutes before restarting your AKS cluster" after a stop.
- AKS stops its own autoscaler with the cluster, so no extra step is needed.

Weekends, holidays and the 7-day restart:
- RDS: "If you don't manually start your DB instance after it is stopped for seven
  consecutive days, RDS automatically starts your DB instance for you." Azure PostgreSQL:
  "automatically started after 7 days" ([MC] 8.3).
- So the stop job runs **every day**, also on weekends and holidays. It reads the state
  first: a stopped server gets no command, and a server that started by itself is stopped
  again the same evening.

Manual start: the same pipeline has a manual job "start test now" (for example for a prod
release outside working hours, [MC] 8.3). The next stop job stops test again.

Login from GitLab without a stored cloud key (NOT TESTED):
- The jobs get a short-lived OIDC token: "To use ID tokens, configure a CI/CD job with the
  id_tokens keyword", with `aud` set for the provider.
- AWS: an IAM role in the test account with the action `sts:AssumeRoleWithWebIdentity` and the
  conditions `gitlab.com:sub` = `project_path:zeeshankhan-devops/cloud-cartographer:ref_type:branch:ref:main`
  and `gitlab.com:project_id`. Rights: only start and stop of the test database and the
  scaling of the test node groups.
- Azure: a Microsoft Entra application with a federated credential for the subject
  `project_path:zeeshankhan-devops/cloud-cartographer:ref_type:branch:ref:main`; "each
  expression must also match the immutable project_id claim". Login with
  `az login --service-principal ... --federated-token $GITLAB_OIDC_TOKEN`. A custom role on
  the test resource group allows only the start and stop of the cluster and the server.
- The schedule runs "with the permissions of the user who owns the schedule"; the owner is the
  platform engineer.

Runners: the start and stop jobs run on **GitLab hosted runners**, because the own runner is
in test and is off at night. Only these jobs get the hosted runner tag; all other jobs keep the
tag of the own runner. This is the cloud design: nothing in GitLab is changed today (today the
instance runners are off for the project, [LOG], section CI/CD). Hosted runner minutes are
counted as "Job duration / 60 * Cost factor" (cost factor 1 for the small Linux runner):

<!-- cost:runner-minutes -->
| hosted runner job (cost factor 1) | runs per month | minutes per run | minutes per month |
|---|---|---|---|
| start job (working days) | 22 | 2 | 44 |
| check job 40 minutes after the start (working days) | 22 | 2 | 44 |
| stop job (every day, also weekends and holidays) | 30.42 | 2 | 60.83 |
| retries of failed starts | 4 | 2 | 8 |
| **sum per month** |  |  | **156.83** |
| cost: max(0, 156.83 - 400 free) / 1000 x 10.00 |  |  | 0.00 |
<!-- /cost:runner-minutes -->

- [MC] 8.3 counted 44 minutes (2 jobs x 1 minute x 22 days). With the daily stop job, the
  check job and 4 retries the sum is 156.83 minutes (ASSUMPTIONS in
  `docs/pricing/quantities.toml`), still inside the "400 compute minutes per month" of GitLab
  Free, so the cost stays 0.
- Effects while test is off ([MC] 8.3): CI does not run, the test ArgoCD does not run, and a
  prod release outside working hours needs the manual start.

### 8.4 When the AKS start fails

Case C' cannot repair a cluster that does not start on that day. For that day:
1. The check job fails at 08:40; the platform engineer gets the email.
2. Retry the start 2 times, 30 minutes apart (included in the runner minutes above).
3. If the error is a capacity error, wait until 12:00 and try once more.
4. If test is still not running: delete the test cluster and make it again from the
   infrastructure code. ArgoCD in the new cluster deploys from Git.
   - Deleting an AKS cluster also deletes its node resource group with the disks of the
     PersistentVolumes. Lost: the Prometheus metrics of test (up to 30 days), the Grafana
     volume (users and settings; the dashboards come back from ConfigMaps) and the Loki logs
     that were not yet written to the bucket.
   - Kept: the test database (a separate service), the Loki log bucket (a separate storage
     account) and everything in Git (charts, values, dashboards, infrastructure code).
5. From then on, test runs in **case C'**: only the user pools stop, the system pool runs
   730 hours (+175.44 per month, [MC] 1).

If the stop and start test in the first week (11.3, T07) fails, the provider is **AWS** ([MC]
16.4), where scaling node groups to 0 does not depend on a cluster start.

---

## 9. Resource optimization strategy

Effect of the optimizations already in [MC] 14.1 (case A to case C): -564.31 (AWS) and
-706.28 (Azure) per month: reservations for the prod minimum, spot in test, test off
outside working hours.

Right-sizing rules (every 3 months, with 14 days of data from Grafana):
- Pods with an HPA (backend, frontend, external Traefik): the HPA keeps the CPU near 70 % of
  the request ([IA] 11.6), so the use per pod says little. Look at the replicas instead:
  - always at the HPA minimum and CPU below 35 % of the request (half the target) at the daily
    peak: lower the request by one step (for example 500 m to 400 m)
  - at the HPA maximum for more than 1 hour per day: raise the maximum (section 10)
  - do not raise the request to lower the replica count; the target stays at 70 %
- Pods without an HPA (monitoring, tools): p95 of CPU and RAM over 14 days against the request.
  Below 50 %: lower the request; above 80 %: raise it. RAM limits stay above the p99.
- Nodes: a node group whose nodes stay below 50 % of their allocatable CPU and RAM for 14 days
  at its minimum count: next smaller type, only at the end of a reservation term.

Reservations:
- Only for what runs 730 hours: the prod minimum nodes and the prod database ([MC] 8.1).
- Bought after 1 month on-demand (5.1, 5.2), for 1 year. 3 years only after the first year,
  when the node types are stable ([MC] 8.1 shows the 3-year prices).
- Autoscaled nodes stay on-demand; test stays on spot ([MC] 8.1).

Other savings:
- Compression of the JavaScript file at Traefik: 75.56 (AWS) or 73.04 (Azure) per month in
  prod ([MC] 14.2, ESTIMATE, not in the totals). Its CPU cost is measured in the cloud load
  test (T05).
- Free tier items: section 6.
- Image cleanup and log retention: section 8.

---

## 10. Resource scaling criteria

From [IA] 11.6, with the cost from [MC] 7 and 9. Prices per extra main node hour: c6i.xlarge
0.182 (AWS), D4als_v6 0.172 (Azure), on-demand ([CC] 5.1).

| what | signal | limit | action | cost effect |
|---|---|---|---|---|
| backend pods (HPA) | CPU above 70 % of the request | min 3, max 15 (prod) | the HPA adds pods | 3.56 m per user; up to 1475 users the pods fit on the 3 minimum main nodes ([MC] 7) |
| frontend, Traefik pods | CPU above 70 % of the request | min 3, max 6 (prod) | the HPA adds pods | small |
| main nodes (autoscaler) | a pod cannot be scheduled | max 9 (prod) | the autoscaler adds a node | 0.182 / 0.172 per node hour |
| main node size | backend above 12 pods for most of the day | - | larger nodes, not more | next type, new reservation |
| database | CPU above 70 % for 15 minutes, or connections above 70 % of `max_connections`, or storage above 80 % | - | next size class; storage auto-grow | next class price ([CC] 5.2) |
| Prometheus | used size above 80 % of `retentionSize`, or RAM above 80 % of the limit | - | larger `retentionSize` and volume together | volume price per GB ([CC] 5.3) |
| Loki | bucket growth above the ESTIMATE of [IA] 5.3 | - | review retention and log volume | bucket price per GB ([MC] 3) |
| users | more than 1475 simultaneous users | - | raise the backend maximum and the main node maximum | 1475 users: +63.01 (AWS), +52.00 (Azure) per month; 3000 users: +349.85, +339.01 ([MC] 9) |

---

## 11. Testing methodology for the cloud environment

### 11.1 Stages

```mermaid
flowchart LR
  a["1 accounts, policies, budgets, tags"] --> b["2 network, VPN, DNS"]
  b --> c["3 clusters + AKS stop and start test"]
  c --> g1{"go / no-go 1"}
  g1 -->|"go"| d["4 test environment: functions, leak test, load test"]
  g1 -->|"AKS stop fails"| aws["choose AWS"]
  d --> g2{"go / no-go 2"}
  g2 -->|"go"| e["5 prod: failover, restore, security"]
  e --> g3{"go / no-go 3"}
  g3 -->|"go"| f["6 parallel run, 1 month"]
  f --> g4{"go / no-go 4, day before cutover"}
  g4 -->|"go"| h["7 cutover (section 12)"]
```

Rules:
- Every test runs first in test, then in prod (except T07, test only).
- The result of every test is saved in `docs/measurements/` with date, users, duration and
  the commands or queries, as in the local measurements.
- A failed test blocks the next go / no-go point until it passes.

### 11.2 Test cases

All NOT TESTED. Pass and fail values:

| id | test | how | pass | fail |
|---|---|---|---|---|
| T01 | functions | `BASE_URL=https://app.test.<domain> bash scripts/smoke-test.sh` (one run: each run leaks one connection) | all checks PASS | any FAIL |
| T02 | tags and policies | create a resource without tags | the request is denied (AWS tag policy, Azure Policy) | the resource is created |
| T03 | budgets | budget with a threshold below the current cost in test | email within 24 hours (AWS) or 72 hours (Azure pay-as-you-go) | no email |
| T04 | private network | from the internet: API endpoint, node IPs, database; from the VPN: the same | no answer from the internet; answers through the VPN | any answer from the internet |
| T05 | load test 1000 users | Locust as in `loadtest/README.md`, from a machine outside the cluster, rate limit raised for the test ([IA] 10.4), 2 x 1 hour ([MC] 12) | login p95 at most 2 s, every other path at most 1 s, HTTP and connection errors below 1 % | any limit missed |
| T06 | compression | `curl -H 'Accept-Encoding: gzip' -sI https://app.<domain>/static/js/<file>` | `Content-Encoding: gzip`; body about 73,895 bytes ([MC] 14.2); Traefik CPU at 1000 users written down | no compression |
| T07 | AKS stop and start (Azure only) | 5 cycles of 8.3 with the private cluster, the spot pools and the webhooks | 5 of 5 starts within 40 minutes; API reachable through the private DNS name; ArgoCD synced | any failed start or stop: choose AWS ([MC] 16.4) |
| T08 | EKS scale to 0 (AWS only) | 5 cycles of 8.3 | all node groups at 0 within 30 minutes; no node added again by the autoscaler; back within 40 minutes | a node comes back while test is off |
| T09 | connection leak with PgBouncer | in test, 1 backend pod: 150 registrations (more than the 100 `max_connections`) with test emails, then login with an existing account; then delete the test rows and restart the pod | server connections of the app role at most 5 (the `default_pool_size`, [IA] 10.6); the exporter still reports (`pg_up` = 1); the login works | "too many clients", `pg_up` = 0, or the login fails |
| T10 | zone failover | prod: drain the nodes of one zone (cordon and drain), load of 1000 users | error rate below 1 %; pods back on the other zones; the autoscaler adds nodes ([CC] 4.4) | error rate above 1 % for more than 5 minutes |
| T11 | database failover | AWS: `aws rds reboot-db-instance --force-failover`; Azure: `az postgres flexible-server restart --failover Forced` | the application works again within 120 seconds ("Failover times are typically 60–120 seconds"; Azure "within 60-120 seconds with zero data loss"); no lost row | longer than 5 minutes or a lost row |
| T12 | restore to a point in time | stop writes (scale the backend to 0), write down the time and the row count and checksum of `users` (12.3); restore to that time into a new server | count and checksum equal | any difference |
| T13 | security | IAM review (no wide rights), TLS on every public and internal endpoint, database requires TLS ([IA] 10.6), no public bucket, image scan of the registry | all OK | any open finding with a high severity |
| T14 | cost check | after 7 days: the cost data against [MC] 3 for the same days | every line above 10 USD per month within ±20 %, the total within ±10 % | outside these limits: find the cause, correct [MC] |

### 11.3 Order and owners

- T02, T03, T04 in stage 1 and 2 (security owner, budget owner).
- T07 or T08 in stage 3, in the first week (platform engineer). It decides the provider.
- T01, T05, T06, T09 in stage 4 (platform engineer, application developer).
- T10, T11, T12, T13 in stage 5 (platform engineer, security owner).
- T14 after 7 days of each stage that adds cost, and in the parallel run (budget owner).

---

## 12. Migration steps, go / no-go, cutover and rollback

### 12.1 Steps

1. Prepare: accounts, policies, budgets, tags, the OIDC roles (stage 1).
2. Build network, VPN, DNS and the clusters (stages 2 and 3).
3. Build test and run its tests (stage 4).
4. Build prod and run its tests (stage 5).
5. Parallel run of 1 month ([MC] 12): the local setup stays the system that users use; the
   cloud runs with copied test data.
6. Cutover (12.3), then 2 weeks of close watching, then the local setup is switched off.

### 12.2 Go / no-go points

| point | when | go if |
|---|---|---|
| 1 | after stage 3 | T07 (Azure) or T08 (AWS) passed; the provider is decided |
| 2 | after stage 4 | T01, T05, T06, T09 passed |
| 3 | after stage 5 | T10 to T13 passed, no open high risk (R03 solved) |
| 4 | the day before the cutover | T14 within its limits, a fresh backup of the local database, the users told about the maintenance window |

### 12.3 Cutover

The local setup uses nip.io addresses inside a home network (`app.192.168.0.122.nip.io`,
[IA] 2). Public DNS cannot point back to it: the address is private and is not reachable from
the internet. The cutover is therefore not a DNS switch from the old system to the new one: the
users get the new public address `app.<domain>`.

Steps (maintenance window, ASSUMPTION 1 hour):
1. Write stop: scale the local backend to 0. No login and no registration is possible, so no
   account can be lost. The frontend shows errors during the window (the application has no
   maintenance page).
2. Final dump of the local database: `pg_dump` of the database (7.46 MiB, [IA] 5.4).
3. Data check on the local side:
   `SELECT count(*), max(id), md5(string_agg(id || email || password, ',' ORDER BY id)) FROM users;`
   The value of `max(id)` is written down as the cutover id.
4. Restore into the cloud prod database; the same query must give the same three values.
5. Start the cloud backend, run T01 once, open `app.<domain>`.

### 12.4 Rollback

A real rollback to the local setup needs this **before** the cutover: the old system reachable
through the public name, which means a public IP and port forwarding on the home router, a DNS
record for `app.<domain>` to the home address and a TLS certificate for it. This is **not
planned**: it would open the home network to the internet (risk R15).

So the plan is **fix forward and restore**:
- Time limit: 2 hours after the cutover (ASSUMPTION).
- Within the limit: find and fix the problem in the cloud (redeploy the last good image from
  Git through ArgoCD).
- After the limit, or if the database is damaged: write stop again (backend to 0), restore the
  cloud database to the point of the cutover from the final dump or by point-in-time restore,
  start the backend.
- If the public rollback path of the first paragraph is built after all: new accounts made in
  the cloud after the cutover are copied back with
  `COPY (SELECT * FROM users WHERE id > <cutover id>) TO STDOUT` on the cloud side and `COPY users
  FROM STDIN` on the local side during a write stop, then the sequence is set with
  `SELECT setval('users_id_seq', (SELECT max(id) FROM users));`. The email is unique, so a
  conflict stops the copy instead of making a duplicate.

### 12.5 Recovery targets

| target | value | reason |
|---|---|---|
| RPO (data that can be lost) | 5 minutes (ASSUMPTION) | Azure: "The recovery point objective (RPO) can be up to five minutes." AWS: "RDS uploads transaction logs for DB instances to Amazon S3 every five minutes." |
| RTO, zone or database failover | 2 minutes (ASSUMPTION) | failover in 60-120 seconds on both (T11) |
| RTO, database restore | 4 hours (ASSUMPTION) | Azure: "The overall recovery time usually takes from few minutes up to a few hours"; the database is 7.46 MiB, so a restore is expected at the short end |
| RTO, cluster lost | 1 hour (ASSUMPTION) | a new cluster from code; ArgoCD deploys from Git |

---

## 13. Security risks compared with on-premises, and their controls

From [IA] 9.5, with a control for each provider (NOT TESTED).

| security risk | on-premises today | AWS control | Azure control |
|---|---|---|---|
| the perimeter is gone: every service is reached through identities and policies | the VM is reachable only inside the home network ([IA] 9.2) | security groups per node group and the database ([IA] 9.3), private subnets | network security groups, private subnets |
| wrong or too wide IAM rights (R16) | one admin for everything ([IA] 9.1) | IAM roles per workload (IRSA or EKS Pod Identity), SCPs, MFA | Entra ID groups, workload identity, Azure RBAC, MFA |
| data outside the building: backups and logs in cloud storage | local disk without encryption ([IA] 9.4) | encryption at rest with KMS for volumes, RDS, S3, ECR | encryption at rest for disks, PostgreSQL, Blob, ACR |
| public endpoints made by mistake (R15) | not possible from outside | private API endpoint, block public access on S3 | private cluster, private endpoints, no public access on the storage account |
| personal data and the region (R13) | stays at home | eu-north-1 only; the users table and the logs stay there | Sweden Central only; the same |
| shared responsibility | the project runs everything | AWS runs the hardware and the managed services; the project secures configuration, identities and data | the same with Microsoft |
| stored cloud keys in CI | no cloud keys | OIDC with `AssumeRoleWithWebIdentity` (8.3) | federated credential (8.3) |
| secrets in the image and superuser login | JWT key in the image's `.env`, superuser `postgres`, `sslmode=disable` ([IA] 7.11, 9.1) | Secrets Manager with External Secrets, own app role, PgBouncer with TLS ([IA] 10.6) | Key Vault with External Secrets, own app role, PgBouncer with TLS |
| supply chain: public images | images from Docker Hub and other registries | pinned versions, scan on push in ECR, public images through the private registry where possible ([IA] 9.4) | the same in ACR |
| audit | no audit log | CloudTrail event history ("most recent 90-day history"), one trail free ([MC] 10.1) | Activity Log, free for 90 days ([MC] 10.1) |
| login abuse (many fake logins) | none | Traefik rate limit 2 per second, burst 10 ([IA] 10.4); no WAF on an L4 load balancer ([IA] 9.2) | the same |

Personal data: the GDPR defines "'personal data' means any information relating to an
identified or identifiable natural person". The users table (name, email, password hash) is
personal data. ASSUMPTION: the client IP addresses in the access logs are treated as personal
data as well; the access logs are kept 30 days ([IA] 10.8).

---

## 14. Official sources

Read on 2026-12-28. Prices are in `docs/pricing/*.csv`, checked by `scripts/check-prices.py`.

AWS:
- Budgets: https://docs.aws.amazon.com/cost-management/latest/userguide/budgets-managing-costs.html,
  https://docs.aws.amazon.com/cost-management/latest/userguide/budgets-controls.html,
  https://docs.aws.amazon.com/cost-management/latest/userguide/budgets-best-practices.html,
  https://docs.aws.amazon.com/cli/latest/reference/budgets/create-budget.html
- Cost Explorer: https://docs.aws.amazon.com/cost-management/latest/userguide/ce-what-is.html
- Cost Anomaly Detection: https://aws.amazon.com/aws-cost-management/aws-cost-anomaly-detection/faqs/
- Reservations in Organizations: https://docs.aws.amazon.com/awsaccountbilling/latest/aboutv2/ri-turn-off.html
- Recurring monthly RI fee: https://docs.aws.amazon.com/cur/latest/userguide/regular-reserved-instances.html
- Cost allocation tags: https://docs.aws.amazon.com/awsaccountbilling/latest/aboutv2/cost-alloc-tags.html
- Tag policies: https://docs.aws.amazon.com/organizations/latest/userguide/orgs_manage_policies_tag-policies.html
- EKS tags: https://docs.aws.amazon.com/eks/latest/userguide/eks-using-tags.html
- EKS node group scaling: https://docs.aws.amazon.com/eks/latest/APIReference/API_NodegroupScalingConfig.html,
  https://docs.aws.amazon.com/eks/latest/userguide/managed-node-groups.html
- Load Balancer Controller annotations: https://kubernetes-sigs.github.io/aws-load-balancer-controller/latest/guide/service/annotations/
- EBS CSI driver tags: https://github.com/kubernetes-sigs/aws-ebs-csi-driver/blob/master/docs/tagging.md,
  https://github.com/kubernetes-sigs/aws-ebs-csi-driver/blob/master/docs/options.md
- Cluster Autoscaler: https://github.com/kubernetes/autoscaler/blob/master/cluster-autoscaler/cloudprovider/aws/README.md,
  https://github.com/kubernetes/autoscaler/blob/master/cluster-autoscaler/FAQ.md
- ECR (lifecycle, tag mutability with exclusions): https://docs.aws.amazon.com/AmazonECR/latest/userguide/LifecyclePolicies.html,
  https://docs.aws.amazon.com/AmazonECR/latest/userguide/lifecycle_policy_examples.html,
  https://docs.aws.amazon.com/AmazonECR/latest/userguide/image-tag-mutability.html
- EBS snapshots: https://docs.aws.amazon.com/ebs/latest/userguide/snapshot-lifecycle.html
- Public IPv4 price: https://aws.amazon.com/vpc/pricing/
- RDS instance states (`available`, `stopped`): https://docs.aws.amazon.com/AmazonRDS/latest/UserGuide/accessing-monitoring.html
- RDS: https://docs.aws.amazon.com/AmazonRDS/latest/UserGuide/USER_StopInstance.html,
  https://docs.aws.amazon.com/AmazonRDS/latest/UserGuide/USER_PIT.html,
  https://docs.aws.amazon.com/AmazonRDS/latest/UserGuide/Concepts.MultiAZ.Failover.html,
  https://docs.aws.amazon.com/AmazonRDS/latest/UserGuide/USER_RebootInstance.html

Azure:
- Budgets: https://learn.microsoft.com/en-us/azure/cost-management-billing/costs/tutorial-acm-create-budgets,
  https://learn.microsoft.com/en-us/azure/templates/microsoft.consumption/budgets?pivots=deployment-language-bicep
- Cost data (72 hours): https://learn.microsoft.com/en-us/azure/cost-management-billing/costs/understand-cost-mgt-data
- Anomalies: https://learn.microsoft.com/en-us/azure/cost-management-billing/understand/analyze-unexpected-charges
- Reservations: https://learn.microsoft.com/en-us/azure/cost-management-billing/reservations/prepare-buy-reservation,
  https://learn.microsoft.com/en-us/azure/cost-management-billing/reservations/view-amortized-costs
- Tags: https://learn.microsoft.com/en-us/azure/azure-resource-manager/management/tag-policies,
  https://learn.microsoft.com/en-us/azure/azure-resource-manager/management/tag-support,
  https://learn.microsoft.com/en-us/azure/cost-management-billing/costs/enable-tag-inheritance,
  https://learn.microsoft.com/en-us/azure/aks/use-tags
- ACR: https://learn.microsoft.com/en-us/azure/container-registry/container-registry-retention-policy,
  https://learn.microsoft.com/en-us/azure/container-registry/container-registry-auto-purge,
  https://learn.microsoft.com/en-us/azure/container-registry/container-registry-image-lock
- Disks: https://learn.microsoft.com/en-us/azure/virtual-machines/disks-find-unattached-portal
- PostgreSQL states Ready and Stopped: https://learn.microsoft.com/en-us/azure/postgresql/flexible-server/how-to-stop-start-server-cli
- AKS stop and start (`powerState` `code`): https://learn.microsoft.com/en-us/azure/aks/start-stop-cluster,
  https://learn.microsoft.com/en-us/cli/azure/aks?view=azure-cli-latest
- PostgreSQL: https://learn.microsoft.com/en-us/cli/azure/postgres/flexible-server?view=azure-cli-latest,
  https://learn.microsoft.com/en-us/azure/postgresql/flexible-server/concepts-backup-restore,
  https://learn.microsoft.com/en-us/azure/postgresql/high-availability/concepts-high-availability

GitLab, Grafana and the EU:
- ID tokens: https://docs.gitlab.com/ci/secrets/id_token_authentication/
- GitLab with AWS: https://docs.gitlab.com/ci/cloud_services/aws/
- GitLab with Azure: https://docs.gitlab.com/ci/cloud_services/azure/
- Schedules: https://docs.gitlab.com/ci/pipelines/schedules/
- `resource_group`: https://docs.gitlab.com/ci/yaml/
- Compute minutes: https://docs.gitlab.com/ci/pipelines/compute_minutes/
- Grafana Alerting: https://grafana.com/docs/grafana/latest/alerting/
- GDPR: https://eur-lex.europa.eu/legal-content/EN/TXT/HTML/?uri=CELEX:32016R0679
- Almanac Office (flag days): https://almanakka.helsinki.fi/en/en/flag-days-and-holidays/flag-days-in-2027

---

## 15. Review criteria and sections

| review criterion | section |
|---|---|
| Risk Assessment & Management Plan exists | this document |
| Documentation includes billing alert and budget implementation details | 5.1, 5.2 |
| Resource monitoring and cost tracking strategy defined | 5.3, 5.4 |
| Student can explain their approach to cost control mechanisms for cloud resources | 5, 7, 8, 9 |
| Resource optimization strategy demonstrates free tier maximization | 6 |
| Student demonstrates understanding of resource optimization impact on costs | 9 |
| Automated cleanup policies specified | 8.1, 8.2 |
| Testing methodology for cloud environment specified | 11 |
| Resource scaling criteria established | 10 |
| Student can identify and explain potential security challenges in cloud migration compared to on-premises infrastructure | 13 |
| Brief: risk mitigation, tagging, cost management, resource optimization | 4, 7, 5, 9 |
| Quality: depth of migration planning and execution strategy | 11, 12 |
