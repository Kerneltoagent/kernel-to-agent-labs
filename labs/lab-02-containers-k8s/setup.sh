#!/usr/bin/env bash
# Lab 2 setup: runs once as root when the lab VM boots, before the learner connects.
# Expects the platform image to have Docker and k3s installed, with these images
# saved as tar files in /opt/lab2-images (egress to registries is blocked):
#   python-3.12-slim.tar  (loaded into Docker: base image for the learner's build)
#   redis-7-alpine.tar, nginx-1.27-alpine.tar  (loaded into k3s containerd)
set -euo pipefail

LEARNER="${LEARNER_USER:-learner}"
BUNDLE="${LAB_BUNDLE:-/opt/lab2-bundle}"
IMAGES="${LAB_IMAGES:-/opt/lab2-images}"
LAB_DIR="/home/$LEARNER/lab2"
export KUBECONFIG=/etc/rancher/k3s/k3s.yaml
log() { echo "[lab2-setup] $*"; }

# --- Docker and Kubernetes must be up ------------------------------------------
systemctl is-active --quiet docker || { log "ERROR: docker not running"; exit 1; }
systemctl is-active --quiet k3s || { log "ERROR: k3s not running"; exit 1; }
for i in $(seq 1 60); do
  kubectl get nodes 2> /dev/null | grep -q ' Ready' && break
  sleep 2
done
kubectl get nodes | grep -q ' Ready' || { log "ERROR: k3s node not Ready"; exit 1; }
# Cluster DNS must work: without it Services can't be reached by name. On an offline VM this
# fails if the image lacks k3s's air-gap images (CoreDNS stuck in ImagePullBackOff).
for i in $(seq 1 90); do
  [ "$(kubectl -n kube-system get deploy coredns -o jsonpath='{.status.readyReplicas}' 2> /dev/null)" -ge 1 ] 2> /dev/null && break
  sleep 2
done
[ "$(kubectl -n kube-system get deploy coredns -o jsonpath='{.status.readyReplicas}' 2> /dev/null)" -ge 1 ] 2> /dev/null \
  || { log "ERROR: CoreDNS not ready (offline image without k3s air-gap images?)"; kubectl -n kube-system get pods; exit 1; }

# --- Preload images (no internet access in the lab) --------------------------
docker image inspect python:3.12-slim > /dev/null 2>&1 || docker load -i "$IMAGES/python-3.12-slim.tar"
for img in redis-7-alpine nginx-1.27-alpine; do
  k3s ctr images import "$IMAGES/$img.tar" > /dev/null
done

# --- Learner access ------------------------------------------------------------
usermod -aG docker "$LEARNER"
install -d -m 0700 -o "$LEARNER" -g "$LEARNER" "/home/$LEARNER/.kube"
install -m 0600 -o "$LEARNER" -g "$LEARNER" /etc/rancher/k3s/k3s.yaml "/home/$LEARNER/.kube/config"
# k3s's kubectl reads /etc/rancher/k3s/k3s.yaml (root-only) unless KUBECONFIG points elsewhere,
# so point learner shells at their own copy (login shells read /etc/profile.d).
printf '[ -r "$HOME/.kube/config" ] && export KUBECONFIG="$HOME/.kube/config"\n' > /etc/profile.d/k2a-kubeconfig.sh
chmod 0644 /etc/profile.d/k2a-kubeconfig.sh
grep -q KUBECONFIG "/home/$LEARNER/.bashrc" 2> /dev/null || \
  echo 'export KUBECONFIG="$HOME/.kube/config"' >> "/home/$LEARNER/.bashrc"

# --- Workspace: the app to containerize --------------------------------------
install -d -o "$LEARNER" -g "$LEARNER" "$LAB_DIR" "$LAB_DIR/app"
install -m 0644 -o "$LEARNER" -g "$LEARNER" "$BUNDLE/app/app.py" "$LAB_DIR/app/app.py"
cat > "$LAB_DIR/answers.txt" << 'EOF'
# Lab 2 - answers. Fill in after the colon. Check your work with: lab2-check
# What status did kubectl get pods show for the broken-web pods (namespace debug)?
q1_pod_status:
# Which image name was broken-web trying to pull?
q2_bad_image:
EOF
chown "$LEARNER:$LEARNER" "$LAB_DIR/answers.txt"

# --- Planted problem: a Deployment with a typo in its image tag -------------------
kubectl create namespace debug --dry-run=client -o yaml | kubectl apply -f - > /dev/null
kubectl apply -f - > /dev/null << 'EOF'
apiVersion: apps/v1
kind: Deployment
metadata:
  name: broken-web
  namespace: debug
spec:
  replicas: 2
  selector:
    matchLabels: {app: broken-web}
  template:
    metadata:
      labels: {app: broken-web}
    spec:
      containers:
        - name: web
          image: nginx:1.27-alpien
          imagePullPolicy: IfNotPresent
          ports: [{containerPort: 80}]
EOF

# --- Grader + self-check command ------------------------------------------------
install -d -m 0700 /opt/lab2-grader
install -m 0700 "$BUNDLE/grader/check.py" /opt/lab2-grader/check.py
cat > /usr/local/bin/lab2-check << EOF
#!/usr/bin/env bash
exec sudo /usr/bin/python3 /opt/lab2-grader/check.py --answers "$LAB_DIR/answers.txt" "\$@"
EOF
chmod 0755 /usr/local/bin/lab2-check

log "ready"
