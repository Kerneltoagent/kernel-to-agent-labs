# Lab 12: Prometheus tools (prometheus, promtool), python3-yaml, curl, jq. No GPU.

image_install() {
  apt-get update -q
  apt_install prometheus python3-yaml curl jq
  systemctl disable --now prometheus.service > /dev/null 2>&1 || true   # the lab runs its own
  record prometheus "$(prometheus --version 2>&1 | head -1)"
}

image_verify() {
  for b in prometheus promtool python3 curl jq; do command -v "$b" > /dev/null || die "$b missing"; done
  python3 -c "import yaml" || die "python3-yaml missing"
  ! systemctl is-enabled --quiet prometheus.service || die "distro prometheus service must be disabled"
  log "ops tools OK"
}
