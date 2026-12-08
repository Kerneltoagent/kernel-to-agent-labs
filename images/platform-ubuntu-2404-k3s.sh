# Lab 2: Docker, single-node k3s (with kubectl), and the three images the lab uses offline.
K3S_VERSION="${K3S_VERSION:-}"      # empty = K3S_DEFAULT_VERSION in common.sh (v1.37.2+k3s1)

image_install() {
  apt-get update -q
  apt_install docker.io curl ca-certificates
  systemctl enable --now docker
  k3s_install "$K3S_VERSION"
  install -d -m 0755 /opt/lab2-images
  save_image python:3.12-slim   /opt/lab2-images/python-3.12-slim.tar
  save_image redis:7-alpine     /opt/lab2-images/redis-7-alpine.tar
  save_image nginx:1.27-alpine  /opt/lab2-images/nginx-1.27-alpine.tar
  record k3s "$(k3s --version | head -1)"
  record docker "$(docker --version)"
}

image_verify() {
  systemctl is-active --quiet docker || die "docker not running"
  for _ in $(seq 1 60); do k3s kubectl get nodes 2> /dev/null | grep -q ' Ready' && break; sleep 3; done
  k3s kubectl get nodes | grep -q ' Ready' || die "k3s node not Ready"
  for _ in $(seq 1 60); do
    k3s kubectl -n kube-system get deploy coredns -o jsonpath='{.status.readyReplicas}' 2> /dev/null | grep -q '^[1-9]' && break
    sleep 3
  done
  k3s kubectl -n kube-system get deploy coredns -o jsonpath='{.status.readyReplicas}' | grep -q '^[1-9]' \
    || die "CoreDNS not ready"
  ls /var/lib/rancher/k3s/agent/images/k3s-airgap-images-*.tar* > /dev/null || die "air-gap images missing"
  command -v kubectl > /dev/null || die "kubectl missing"
  [ "$(ls /opt/lab2-images/*.tar | wc -l)" -eq 3 ] || die "expected 3 tars in /opt/lab2-images"
  log "docker, k3s and images OK"
}

post_verify() { k3s_reset; }
