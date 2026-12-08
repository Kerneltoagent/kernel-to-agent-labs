#!/usr/bin/env bash
# Kernel to Agent - set up a practice copy of Lab 1, 2 or 12 on your own Ubuntu 24.04 VM.
#
#   sudo ./practice.sh 1      # Lab 1  - Harden a server (stock Ubuntu, ~2 min)
#   sudo ./practice.sh 2      # Lab 2  - Docker + k3s Kubernetes (~5-10 min, downloads ~1 GB)
#   sudo ./practice.sh 12     # Lab 12 - Prometheus incident (~5 min)
#
# Run it on a NEW, throwaway VM, one lab per VM. The labs plant real problems on the
# server (an open firewall, a leaked secret, a broken service), so never run this on a
# computer you care about. To start a lab over, delete the VM and create a new one.
set -euo pipefail

REPO="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
LEARNER=learner                     # the graders expect this user name
LAB="${1:-}"

say() { echo; echo "==> $*"; }
fail() { echo "ERROR: $*" >&2; exit 1; }

case "$LAB" in
  1|01)  N=1;  DIR=lab-01-linux-hardening ;;
  2|02)  N=2;  DIR=lab-02-containers-k8s ;;
  12)    N=12; DIR=lab-12-operating-platforms ;;
  *) echo "usage: sudo $0 1|2|12" >&2
     echo "Labs 3-11 need an NVIDIA GPU: request them through the course lab form." >&2
     exit 2 ;;
esac

[ "$(id -u)" -eq 0 ] || fail "run with sudo: sudo $0 $LAB"
. /etc/os-release
[ "${ID:-}" = ubuntu ] && [ "${VERSION_ID:-}" = "24.04" ] \
  || echo "WARNING: tested on Ubuntu 24.04 only; you have ${PRETTY_NAME:-unknown}. Continuing."
[ -d "$REPO/labs/$DIR" ] || fail "labs/$DIR not found: run this from the cloned repo"
if [ -f "/var/lib/k2a-practice/lab$N.done" ]; then
  fail "Lab $N was already set up on this VM. To start over, delete the VM and create a new one."
fi

# Helpers shared with the course's own image builds (apt_install, save_image, k3s_install, ...).
# shellcheck source=images/common.sh
. "$REPO/images/common.sh"

say "Creating the user '$LEARNER' (passwordless sudo, like the course lab VMs)"
id "$LEARNER" > /dev/null 2>&1 || useradd -m -s /bin/bash "$LEARNER"
echo "$LEARNER ALL=(ALL) NOPASSWD:ALL" > /etc/sudoers.d/90-k2a-learner
chmod 0440 /etc/sudoers.d/90-k2a-learner

say "Installing what Lab $N needs"
apt_wait
apt-get update -q
case "$N" in
  1)  apt_install ufw openssh-server python3 ;;
  2)  . "$REPO/images/platform-ubuntu-2404-k3s.sh"; image_install ;;   # Docker, k3s, 3 image tars
  12) . "$REPO/images/platform-ubuntu-2404-ops.sh"; image_install ;;   # prometheus, promtool, python3-yaml
esac

say "Copying the lab files to /opt/lab$N-bundle"
rm -rf "/opt/lab$N-bundle"
install -d -m 0755 "/opt/lab$N-bundle"
for sub in grader app files; do
  [ -d "$REPO/labs/$DIR/$sub" ] && cp -r "$REPO/labs/$DIR/$sub" "/opt/lab$N-bundle/"
done

say "Running the lab's own setup.sh (plants the problems you will fix)"
LEARNER_USER="$LEARNER" LAB_BUNDLE="/opt/lab$N-bundle" bash "$REPO/labs/$DIR/setup.sh"

install -d -m 0755 /var/lib/k2a-practice
date -u +%FT%TZ > "/var/lib/k2a-practice/lab$N.done"

cat << EOF

============================================================
 Lab $N is ready.
 1. Switch to the lab user:   sudo -iu $LEARNER
 2. Go to your lab folder:    cd ~/lab$N
 3. Follow the Lab $N brief in the course.
 4. Check your work any time: lab$N-check
============================================================
EOF
