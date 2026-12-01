#!/usr/bin/env bash
# Deploy the DARPA DQ monitor to the k3s node (lima-ubuntu).
#
#   ./deploy/deploy.sh            # build image, import into k3s, apply manifests
#   IMAGE_TAG=1.0.2 ./deploy/deploy.sh
#
# Prereqs: docker + k3s on this host, and the clientco-marketing SA key at SA_KEY.
set -euo pipefail

REPO_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
IMAGE_TAG="${IMAGE_TAG:-1.0.2}"
IMAGE="darpa-dq-monitor:${IMAGE_TAG}"
SA_KEY="${SA_KEY:-/srv/nov18/creds/clientco-marketing-key.json}"
KUBECONFIG="${KUBECONFIG:-/etc/rancher/k3s/k3s.yaml}"
export KUBECONFIG

echo "==> building ${IMAGE} from ${REPO_DIR}"
docker build -t "${IMAGE}" "${REPO_DIR}"

echo "==> importing ${IMAGE} into k3s containerd"
docker save "${IMAGE}" | k3s ctr images import -

echo "==> namespace + service-account key secret (never in git)"
kubectl create namespace darpa-ops --dry-run=client -o yaml | kubectl apply -f -
kubectl -n darpa-ops create secret generic darpa-sa-key \
  --from-file=key.json="${SA_KEY}" \
  --dry-run=client -o yaml | kubectl apply -f -

echo "==> applying manifests"
kubectl apply -f "${REPO_DIR}/deploy/k8s.yaml"

echo "==> rollout"
kubectl -n darpa-ops rollout status deploy/dq-status --timeout=180s

echo "==> endpoint"
NODE_IP="$(hostname -I | awk '{print $1}')"
echo "    http://${NODE_IP}:30088/status"
curl -s "http://127.0.0.1:30088/status" | head -30 || true
