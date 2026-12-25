# Build log - Cloud Cartographer

What was built in each group, the decisions, and the problems met.
Format per item: **Did** / **Problem** / **Fix**.

Groups:
- Group 0 - VM and local cluster
- Group 1 - Sample application on Kubernetes
- Group 2 - Monitoring and logging
- Group 3 - CI/CD (GitLab, registry, ArgoCD)
- Group 4 - Load test and measurements

---

## Group 0 - VM and local cluster (done)

**Did**
- Proxmox VM 700 "cloud-cartographer" (16 vCPU, 128 GB RAM, 40 GB disk,
  IP 192.168.0.122), created with `infra/proxmox/create-vm.sh` as a linked
  clone of template 9000.
- Single-node Minikube with the Docker driver, created with
  `scripts/setup-cluster.sh`: Kubernetes v1.37.0, addons ingress and
  metrics-server. Minikube starts with the VM (systemd unit). nginx on the VM
  forwards ports 80, 443 and 8443 to the Minikube node.
- Reboot test passed: the cluster came back by itself after a VM restart.
- Proxmox snapshot "base-cluster" taken as a clean starting point.

**Decisions**
- 14 CPUs and 124 GB RAM for Minikube; the rest stays for the VM itself.
- kubectl and helm run on the WSL laptop against https://192.168.0.122:8443.
- Web UIs through the Ingress at `<tool>.192.168.0.122.nip.io`.

**Problem** - none recorded for this group.

---

## Group 1 - Sample application on Kubernetes

**Did**
- PostgreSQL in the chart (`charts/sample-app/templates/postgres.yaml`):
  StatefulSet with 1 replica, ClusterIP Service `postgres`, image
  `postgres:17-alpine3.21` (same as `app/docker-compose.yml`), 2Gi volume on
  the StorageClass `standard`, login from the Secret `sample-app-secrets`.
  Switch `postgres.enabled` turns it off for the cloud design (managed
  database).
- Init container `wait-for-db` in the backend Deployment, with the PostgreSQL
  image: waits with `pg_isready` until the database accepts TCP connections.
- `checksum/config` annotation on the frontend pods.
- `scripts/create-secrets.sh`: namespace and Secret with random values.
- `scripts/build-images.sh`: builds both images on carto-vm and loads them
  into Minikube, then cleans up.
- `scripts/smoke-test.sh`: 7 end-to-end checks through the Ingress.
- The application is installed with plain Helm in this group. ArgoCD takes
  over in Group 3.

**Decisions**
- PostgreSQL keeps all default settings (also `max_connections=100`), so the
  measurements in Group 4 show the normal behaviour.
- Memory limit but no CPU limit on all application pods, so the real CPU
  peak is visible.
- PostgreSQL probes use timeoutSeconds 5 and failureThreshold 6, so a slow
  check under load does not restart the database during a measurement.
- The Secret is created with `kubectl create`, never with `kubectl apply`.
  `apply` would save the values in plain text in the
  `last-applied-configuration` annotation.
- An existing Secret is never changed: a new password would not match the
  one stored in the database volume.
- Images are built on the VM because Docker exists only there. Base images,
  build cache and the sample-app entries of minikube's image cache are
  removed after each build, because disk is the tight resource.

**Problems found in app/ (documented, not fixed - app/ stays unchanged)**
- Every register request leaks one database connection, also when the email
  already exists: `UserExists` and `CreateUser` call `Query()` and never
  close the result.
  Effect: about 100 register requests fill PostgreSQL's 100 connections.
  Only a restart of the backend pod gives them back.
- The app logs in as the superuser `postgres`. Superusers may also use the
  reserved connection slots, so the leak can use all of them. Then the
  Postgres exporter (Group 2) and admin logins are blocked too.
- When the database fails, `/api/session` returns 200 with an empty user and
  `/api/login` returns 401. The smoke test therefore checks the email in the
  session answer, not only the status code.
- The cookie Domain is set to the full URL (`CLIENT_URL`), so browsers reject
  that cookie. No effect: the frontend saves the token from the JSON answer
  in its own cookie.
- Every probe request on `/api/ping` writes one line to the backend log
  (request logger). Relevant for the log volume in Groups 2 and 4.
- The image tag `postgres:17-alpine3.21` exists on Docker Hub but was last
  updated on 2025-11-15 (checked 2026-12-25): no more security patches. Kept,
  because the local setup must use the school's image. Noted for the risk
  document.

**Problem** - on cloud block disks the volume root contains `lost+found`, and
initdb refuses to start in a folder that is not empty.
**Fix** - `PGDATA=/var/lib/postgresql/data/pgdata`, a subfolder of the volume.

**Problem** - `config.js` is mounted with `subPath`. Kubernetes never updates
`subPath` mounts, so a change in the ConfigMap would not reach running pods.
**Fix** - `checksum/config` annotation on the frontend pod template: a new
config.js gives a new checksum, and the pods restart.

**Problem** - with `imagePullPolicy: IfNotPresent`, rebuilding the same tag
does not change the running pods.
**Fix** - `build-images.sh` prints the restart command. New builds should use
a new tag.

**Problem** - `minikube image load` keeps a tar copy in
`~/.minikube/cache/images` on the VM. A stale copy could hide a rebuild of the
same tag.
**Fix** - `build-images.sh` deletes the sample-app cache entries before and
after the load, uses `--daemon=true --overwrite=true`, and then compares the
image ID in the cluster with the image just built. It stops with exit code 1
if an image is missing or old.

**Problem** - `volumeClaimTemplates` of a StatefulSet cannot be changed after
creation. The normal labels contain the chart version, so a version bump
would break every later upgrade.
**Fix** - only the stable selector labels on the volume template.

**Problem** - `tr < /dev/urandom | head -c N` ends `tr` with SIGPIPE, and
`set -o pipefail` stops the script.
**Fix** - read a fixed 512 bytes with `head` first, then filter with `tr`.

**Live results** - all live tests passed on 2026-12-25.
- `create-secrets.sh`: namespace and Secret created, 3 keys.
- `build-images.sh`: both images built, loaded and verified (backend
  d238f7c5f3b4, frontend bb58875684c9). The image ID check worked at the
  first run. Disk used on the VM: 7.1G before, 7.3G after.
- Helm install: STATUS deployed, revision 1. postgres-0, backend and frontend
  are 1/1 Running with 0 restarts after 40 s. PVC data-postgres-0 is Bound,
  2Gi, StorageClass standard. The backend log shows "All config & secrets set"
  and "running db migrations".
- `smoke-test.sh`: 7 of 7 PASS in 1 s, register with a new account.
- Browser test: register, login, session page and logout work.
