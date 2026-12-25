#!/usr/bin/env bash
# create-vm.sh - create VM 700 "cloud-cartographer" on Proxmox from template 9000.
# Runs ON the Proxmox host:  bash /root/create-vm.sh
# Needs the laptop's public key at /root/cloud-cartographer.pub.
# Safe to run again: it stops if the VM already exists.
set -euo pipefail

TEMPLATE_ID=9000
VMID=700
NAME=cloud-cartographer
CORES=16
MEMORY_MB=131072           # 128 GB: Minikube gets 124 GB, 4 GB stay for the VM
DISK_SIZE=40G              # the storage pool has about 48 GB in total
VM_IP=192.168.0.122        # must be outside the router's DHCP range
GATEWAY=192.168.0.1
CI_USER=devops
SSH_KEY=/root/cloud-cartographer.pub

# --- Safety checks ---
[[ -f "$SSH_KEY" ]] || { echo "ERROR: $SSH_KEY not found - copy the public key first"; exit 1; }
if qm status "$VMID" &>/dev/null; then
  echo "VM $VMID already exists - nothing to do."
  exit 0
fi
if ping -c 1 -W 1 "$VM_IP" &>/dev/null; then
  echo "ERROR: something already answers on $VM_IP - is the old VM still running?"
  exit 1
fi

# --- Create: a linked clone stores only its own changes ---
echo "==> Linked clone: template $TEMPLATE_ID -> VM $VMID ($NAME)"
qm clone "$TEMPLATE_ID" "$VMID" --name "$NAME"

# Find the main disk (scsi0, virtio0, ...) and its current settings
DISK="$(qm config "$VMID" | grep -E '^(scsi|virtio|sata)[0-9]+:' | grep -v cloudinit | head -1 | cut -d: -f1)"
SPEC="$(qm config "$VMID" | grep -E "^${DISK}:" | sed -E "s/^${DISK}: //; s/,size=[^,]*//")"

# balloon 0: fixed memory, because Kubernetes plans with the RAM it saw at start
echo "==> CPU, memory, user, SSH key, network"
qm set "$VMID" \
  --cores "$CORES" --cpu host \
  --memory "$MEMORY_MB" --balloon 0 \
  --ciuser "$CI_USER" --sshkeys "$SSH_KEY" \
  --ipconfig0 "ip=${VM_IP}/24,gw=${GATEWAY}" --nameserver "$GATEWAY" \
  --agent enabled=1 --onboot 1

# discard=on: deleted files give their space back to the storage pool
echo "==> Disk $DISK: discard on, grow to $DISK_SIZE"
if [[ "$SPEC" != *discard=* ]]; then
  qm set "$VMID" --"$DISK" "${SPEC},discard=on,ssd=1"
fi
qm resize "$VMID" "$DISK" "$DISK_SIZE"

# --- Start ---
echo "==> Starting VM $VMID and waiting for SSH (1-3 min)"
qm start "$VMID"
for _ in $(seq 1 60); do
  if timeout 2 bash -c "</dev/tcp/${VM_IP}/22" 2>/dev/null; then
    echo "VM is up: ssh ${CI_USER}@${VM_IP}"
    exit 0
  fi
  sleep 5
done
echo "WARNING: no SSH after 5 minutes - open the VM console in Proxmox"
exit 1