#!/usr/bin/env bash
# Shared helpers for every image build script. k2a_labs.py build-image uploads
#   common.sh + <family>.sh + 'main "$@"'
# as one file, runs "install", reboots the builder, then runs "verify".
# Each <family>.sh defines image_install() and image_verify(). Never name a function after a
# command the scripts also use (a function called install() made `install -d` recurse forever).
set -euo pipefail
export DEBIAN_FRONTEND=noninteractive

log() { echo "[k2a-build] $*"; }
die() { echo "[k2a-build] ERROR: $*" >&2; exit 1; }

apt_wait() {                       # wait for apt/dpkg locks held by first-boot jobs
  for _ in $(seq 1 120); do
    fuser /var/lib/dpkg/lock-frontend /var/lib/dpkg/lock > /dev/null 2>&1 || return 0
    sleep 5
  done
  die "apt is still locked after 10 minutes"
}

quiet_apt() {                      # no background upgrades in the image: they hold the apt
  systemctl disable --now apt-daily.timer apt-daily-upgrade.timer > /dev/null 2>&1 || true   # lock during
  systemctl disable --now unattended-upgrades.service > /dev/null 2>&1 || true              # lab setup and
  systemctl stop apt-daily.service apt-daily-upgrade.service > /dev/null 2>&1 || true       # can swap kernels
  apt_wait
}

apt_install() { apt_wait; apt-get install -y -q "$@"; }

record() {                         # versions baked into this image, for your notes
  mkdir -p /etc/k2a
  echo "$1=$2" >> /etc/k2a/image-versions
  log "recorded $1=$2"
}

save_image() {                     # save_image IMAGE_REF /path/file.tar
  local i
  for i in 1 2 3 4 5; do
    docker pull -q "$1" > /dev/null && break
    [ "$i" = 5 ] && die "could not pull $1"
    log "pull of $1 failed (attempt $i), retrying"; sleep $((i * 10))
  done
  docker save "$1" -o "$2"
  chmod 0644 "$2"
  log "saved $1 -> $2 ($(du -h "$2" | cut -f1))"
}

fetch_script() {                   # fetch_script URL FILE: download fully (with retries) and
  local url="$1" out="$2"           # syntax-check before anyone runs it. Never `curl | sh`:
  for i in 1 2 3 4 5; do            # a cut-off download runs as a truncated script.
    if curl -fsSL --retry 3 --retry-delay 5 --connect-timeout 20 -o "$out" "$url" \
       && [ -s "$out" ] && sh -n "$out"; then
      chmod 0755 "$out"; return 0
    fi
    log "download of $url failed or incomplete (attempt $i), retrying"; sleep $((i * 5))
  done
  die "could not download a complete copy of $url"
}

download() {                       # download URL FILE, with retries; never leaves a partial file
  local url="$1" out="$2"
  for i in 1 2 3 4 5; do
    rm -f "$out"
    if curl -fsSL --retry 3 --retry-delay 5 --connect-timeout 20 -o "$out" "$url" && [ -s "$out" ]; then
      return 0
    fi
    log "download of $url failed (attempt $i), retrying"; sleep $((i * 5))
  done
  die "could not download $url"
}

K3S_DEFAULT_VERSION=v1.37.2+k3s1      # current stable on 2026-12-02; override with --set K3S_VERSION=

k3s_install() {                    # k3s_install [VERSION]. We fetch and checksum the binary
  local ver="${1:-$K3S_DEFAULT_VERSION}" base want have   # ourselves; the installer then makes
  base="https://github.com/k3s-io/k3s/releases/download/${ver//+/%2B}"   # no network calls.
  download "$base/k3s" /var/tmp/k3s
  download "$base/sha256sum-amd64.txt" /var/tmp/k3s.sha256
  want=$(awk '$2 == "k3s" {print $1}' /var/tmp/k3s.sha256)
  have=$(sha256sum /var/tmp/k3s | cut -d' ' -f1)
  [ -n "$want" ] && [ "$want" = "$have" ] || die "k3s $ver checksum mismatch"
  install -m 0755 /var/tmp/k3s /usr/local/bin/k3s
  # Air-gap images (CoreDNS, Traefik, pause, local-path, metrics-server): lab VMs have no
  # internet, so k3s must find its own system images on disk. k3s imports this file at start.
  install -d -m 0755 /var/lib/rancher/k3s/agent/images
  download "$base/k3s-airgap-images-amd64.tar.zst" /var/lib/rancher/k3s/agent/images/k3s-airgap-images-amd64.tar.zst
  download "$base/sha256sum-amd64.txt" /var/tmp/k3s.sha256
  want=$(awk '$2 == "k3s-airgap-images-amd64.tar.zst" {print $1}' /var/tmp/k3s.sha256)
  have=$(sha256sum /var/lib/rancher/k3s/agent/images/k3s-airgap-images-amd64.tar.zst | cut -d' ' -f1)
  [ -n "$want" ] && [ "$want" = "$have" ] || die "k3s air-gap images checksum mismatch"
  fetch_script https://get.k3s.io /var/tmp/k3s-install.sh
  INSTALL_K3S_SKIP_DOWNLOAD=true INSTALL_K3S_VERSION="$ver" sh /var/tmp/k3s-install.sh
  record k3s-version "$ver"
}

k3s_reset() {                      # forget this builder's cluster; each lab VM starts a fresh one
  systemctl stop k3s > /dev/null 2>&1 || true
  [ -x /usr/local/bin/k3s-killall.sh ] && /usr/local/bin/k3s-killall.sh > /dev/null 2>&1 || true
  # Wipe the cluster state but KEEP the air-gap images: the lab VM has no internet.
  local airgap=/var/lib/rancher/k3s/agent/images
  [ -d "$airgap" ] && mv "$airgap" /var/tmp/k3s-airgap-keep
  rm -rf /var/lib/rancher/k3s /etc/rancher/node /etc/rancher/k3s/k3s.yaml
  install -d -m 0755 /var/lib/rancher/k3s/agent
  [ -d /var/tmp/k3s-airgap-keep ] && mv /var/tmp/k3s-airgap-keep "$airgap"
  ls "$airgap"/k3s-airgap-images-*.tar* > /dev/null 2>&1 || die "k3s air-gap images missing after reset"
  log "k3s state cleared; air-gap images kept (k3s starts fresh, offline, on the lab VM)"
}

cleanup() {
  apt-get clean
  rm -rf /tmp/* /var/tmp/* /root/.cache
  journalctl --vacuum-time=1s > /dev/null 2>&1 || true
  rm -f /root/.bash_history
  log "cleanup done"
}

main() {
  case "${1:-}" in
    install) quiet_apt; image_install; log "INSTALL DONE" ;;
    verify)  image_verify; [ "$(type -t post_verify)" = function ] && post_verify; cleanup; log "VERIFY OK" ;;
    *) echo "usage: $0 install|verify" >&2; exit 2 ;;
  esac
}
