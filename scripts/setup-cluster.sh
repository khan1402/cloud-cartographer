#!/usr/bin/env bash
# setup-cluster.sh - turn the fresh VM into a single-node Minikube cluster.
# Runs ON the VM as the devops user:  bash /tmp/setup-cluster.sh
# Safe to run again.
set -euo pipefail

MINIKUBE_CPUS=14          # the VM has 16; 2 stay free for the VM itself
MINIKUBE_MEMORY=124g      # the VM has 128 GB; 4 GB stay free for the VM itself
ADDONS=ingress,metrics-server

VM_IP="$(ip -4 route get 1.1.1.1 | awk '{for (i=1; i<=NF; i++) if ($i=="src") {print $(i+1); exit}}')"
echo "==> VM address: ${VM_IP}"

echo "==> 1/7 Packages: Docker, nginx (TCP forwarder), QEMU guest agent"
sudo apt-get update -qq
sudo DEBIAN_FRONTEND=noninteractive apt-get install -y -qq \
  docker.io nginx libnginx-mod-stream qemu-guest-agent curl ca-certificates
sudo systemctl enable --now docker qemu-guest-agent
sudo usermod -aG docker "$USER"

# The Minikube node is a container and shares this VM's kernel, so the limit
# on watched files is set here. Alloy watches many log files at once.
echo "==> 2/7 Kernel settings for the log collector"
sudo tee /etc/sysctl.d/90-cloud-cartographer.conf >/dev/null <<'EOF'
fs.inotify.max_user_instances = 512
fs.inotify.max_user_watches = 524288
EOF
sudo sysctl --system >/dev/null

echo "==> 3/7 kubectl, minikube, helm"
if ! command -v kubectl >/dev/null; then
  KUBECTL_VERSION="$(curl -fsSL https://dl.k8s.io/release/stable.txt)"
  curl -fsSLo /tmp/kubectl "https://dl.k8s.io/release/${KUBECTL_VERSION}/bin/linux/amd64/kubectl"
  sudo install -m 0755 /tmp/kubectl /usr/local/bin/kubectl
fi
if ! command -v minikube >/dev/null; then
  curl -fsSLo /tmp/minikube https://storage.googleapis.com/minikube/releases/latest/minikube-linux-amd64
  sudo install -m 0755 /tmp/minikube /usr/local/bin/minikube
fi
if ! command -v helm >/dev/null; then
  curl -fsSL https://raw.githubusercontent.com/helm/helm/main/scripts/get-helm-3 | bash
fi

# --apiserver-ips adds the VM's IP to the API certificate, so kubectl on the
# laptop can use https://VM_IP:8443
echo "==> 4/7 Starting Minikube (first run downloads about 1 GB, 5-10 min)"
sg docker -c "minikube start --driver=docker \
  --cpus=${MINIKUBE_CPUS} --memory=${MINIKUBE_MEMORY} \
  --apiserver-ips=${VM_IP} --addons=${ADDONS}"
MINIKUBE_IP="$(sg docker -c 'minikube ip')"

echo "==> 5/7 Minikube starts automatically when the VM boots"
sudo tee /etc/systemd/system/minikube.service >/dev/null <<EOF
[Unit]
Description=Minikube cluster (cloud-cartographer)
After=docker.service network-online.target
Requires=docker.service
Wants=network-online.target

[Service]
Type=oneshot
RemainAfterExit=yes
User=${USER}
Group=docker
ExecStart=/usr/local/bin/minikube start
ExecStop=/usr/local/bin/minikube stop
TimeoutStartSec=600

[Install]
WantedBy=multi-user.target
EOF
sudo systemctl daemon-reload
sudo systemctl enable --now minikube.service

# The Minikube node is on a Docker network the home network cannot reach.
# nginx passes these ports through as plain TCP.
echo "==> 6/7 Forwarding VM ports 80, 443, 8443 to Minikube (${MINIKUBE_IP})"
sudo mkdir -p /etc/nginx/stream.d
sudo tee /etc/nginx/stream.d/minikube.conf >/dev/null <<EOF
server { listen 80;   proxy_pass ${MINIKUBE_IP}:80;   }   # Ingress (HTTP)
server { listen 443;  proxy_pass ${MINIKUBE_IP}:443;  }   # Ingress (HTTPS)
server { listen 8443; proxy_pass ${MINIKUBE_IP}:8443; }   # Kubernetes API
EOF
sudo rm -f /etc/nginx/sites-enabled/default
if ! grep -q 'stream.d' /etc/nginx/nginx.conf; then
  printf '\nstream {\n    include /etc/nginx/stream.d/*.conf;\n}\n' | sudo tee -a /etc/nginx/nginx.conf >/dev/null
fi
# Connection limits of the forwarder. Every forwarded connection uses 2 nginx connections
# (client side and Minikube side), and one worker may get most of them. The Ubuntu default
# (worker_connections 768, 1024 open files per worker) is too low for the load test with
# 1000 users, which needs about 2500 per worker. Each line is set to its value whether it
# exists or not, so running this again changes nothing.
NGINX_CONF=/etc/nginx/nginx.conf
if grep -qE '^[[:space:]]*worker_rlimit_nofile[[:space:]]' "$NGINX_CONF"; then
  sudo sed -i -E 's/^([[:space:]]*)worker_rlimit_nofile[[:space:]]+[^;]*;/\1worker_rlimit_nofile 8192;/' "$NGINX_CONF"
else
  # Main context: the first line of the file is outside every block.
  sudo sed -i '1i worker_rlimit_nofile 8192;' "$NGINX_CONF"
fi
if grep -qE '^[[:space:]]*worker_connections[[:space:]]' "$NGINX_CONF"; then
  sudo sed -i -E 's/^([[:space:]]*)worker_connections[[:space:]]+[^;]*;/\1worker_connections 4096;/' "$NGINX_CONF"
elif grep -qE '^[[:space:]]*events[[:space:]]*\{' "$NGINX_CONF"; then
  sudo sed -i -E '/^[[:space:]]*events[[:space:]]*\{/a\    worker_connections 4096;' "$NGINX_CONF"
else
  printf '\nevents {\n    worker_connections 4096;\n}\n' | sudo tee -a "$NGINX_CONF" >/dev/null
fi
sudo nginx -t
sudo systemctl enable nginx
sudo systemctl restart nginx

echo "==> 7/7 Checking the cluster"
kubectl get nodes
kubectl wait --namespace ingress-nginx --for=condition=Ready pod \
  --selector=app.kubernetes.io/component=controller --timeout=300s
kubectl get pods -n kube-system -l k8s-app=metrics-server

echo "Done. Kubernetes API: https://${VM_IP}:8443"
