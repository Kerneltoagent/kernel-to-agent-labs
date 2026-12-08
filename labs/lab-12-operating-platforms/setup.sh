#!/usr/bin/env bash
# Lab 12 setup: runs once as root on first boot, before the learner connects.
# Base image (platform-ubuntu-2404-ops): Ubuntu 24.04 with the 'prometheus' package
# (/usr/bin/prometheus, /usr/bin/promtool, user prometheus), python3 and python3-yaml.
set -euo pipefail

LEARNER="${LEARNER_USER:-learner}"
BUNDLE="${LAB_BUNDLE:-/opt/lab12-bundle}"
LAB_DIR="/home/$LEARNER/lab12"
GEN=/var/lib/lab12/gen
log() { echo "[lab12-setup] $*"; }

for b in prometheus promtool python3; do command -v "$b" > /dev/null || { log "ERROR: $b missing"; exit 1; }; done
python3 -c "import yaml" || { log "ERROR: python3-yaml missing"; exit 1; }

# The distro Prometheus would clash on port 9090.
systemctl disable --now prometheus.service > /dev/null 2>&1 || true

# --- Generate the cluster's metrics history and turn it into TSDB blocks ----------------------
install -d -m 0700 "$GEN"
python3 "$BUNDLE/files/gen_fleet.py" "$GEN"
install -d -m 0755 /var/lib/lab12/blocks
promtool tsdb create-blocks-from openmetrics "$GEN/fleet.om" /var/lib/lab12/blocks
rm -f "$GEN/fleet.om"                                  # 60 MB; the blocks are the source of truth now
chmod -R a+rX /var/lib/lab12/blocks                    # pristine copy the learner restores from

# --- Prometheus for the lab: misconfigured retention, empty data directory ---------------------
install -d -m 0755 /etc/lab12 /etc/lab12/rules
install -m 0644 "$BUNDLE/files/prometheus.yml" /etc/lab12/prometheus.yml
install -d -o prometheus -g prometheus -m 0755 /var/lib/prometheus-lab
install -m 0644 "$BUNDLE/files/prometheus-lab.service" /etc/systemd/system/prometheus-lab.service
systemctl daemon-reload
systemctl enable --now prometheus-lab.service

# --- Workspace ------------------------------------------------------------------------------------
install -d -o "$LEARNER" -g "$LEARNER" "$LAB_DIR"
for f in postmortem.md slo-rules.yml; do
  install -m 0644 -o "$LEARNER" -g "$LEARNER" "$BUNDLE/files/$f" "$LAB_DIR/$f"
done
python3 - "$GEN/brief.json" > "$LAB_DIR/incident-brief.md" << 'PY'
import json, sys, time
b = json.load(open(sys.argv[1]))
f = lambda t: time.strftime("%Y-%m-%d %H:%M UTC", time.gmtime(t))
day = time.strftime("%A %Y-%m-%d", time.gmtime(b["incident_day"]))
print(f"""# gpu-prod: incident brief and facts for Lab 12

## Ticket INC-2291 (from team-llm)
"Customers reported errors from the chat assistant on the afternoon of {day} (UTC).
It recovered on its own after an hour or so. What happened, and how much of our error
budget did it use?"

## Facts you need
- Prometheus: http://127.0.0.1:9090 (history from {f(b['start'])} to {f(b['end'])})
- SLO and billing period: the 30 days ending {f(b['end'])} (use that time for 30-day queries)
- chat-api SLO: 99.9% of requests without a 5xx response, over 30 days. 429 (rate limited) is not an error.
- Internal GPU rate for chargeback: $2.50 per allocated GPU-hour
- Cluster: 16 nodes x 8 H100 GPUs (gpu-node-01 .. gpu-node-16); teams: team-llm, team-search, team-vision
- Agreed at last month's capacity review: team-vision's GPU quota drops to 24

## Metrics available
- http_requests_total{{service="chat-api", code}}            1-minute counters
- DCGM_FI_DEV_XID_ERRORS{{Hostname, gpu}}                       last Xid per GPU, 15-minute samples
- kube_pod_container_resource_requests{{namespace, resource="nvidia_com_gpu"}}   GPUs requested, 5-minute samples
- namespace:gpu_utilization:avg{{namespace}}                    average GPU utilization of the team's GPUs, 5-minute samples
""")
PY
chown "$LEARNER:$LEARNER" "$LAB_DIR/incident-brief.md"
cat > "$LAB_DIR/answers.txt" << 'ANS'
# Lab 12 - answers. Fill in after the colon. Check your work with: lab12-check

# Part B: node, GPU index and Xid code of the hardware fault behind INC-2291:
q_xid_node:
q_xid_gpu:
q_xid_code:
# Part B: time (UTC, HH:MM) the chat-api 5xx rate first jumped:
q_incident_start_utc:
# Part B: percent of the 30-day error budget consumed in the SLO window (e.g. 41.7):
q_budget_consumed_percent:
# Part D: team-vision GPU-hours allocated in the 30-day window, and its chargeback in USD:
q_vision_gpu_hours:
q_vision_chargeback_usd:
# Part D: the team with the lowest average GPU utilization:
q_lowest_util_team:
ANS
chown "$LEARNER:$LEARNER" "$LAB_DIR/answers.txt"

# --- Grader ------------------------------------------------------------------------------------------
install -d -m 0700 /opt/lab12-grader
install -m 0700 "$BUNDLE/grader/check.py" /opt/lab12-grader/check.py
install -m 0600 "$GEN/truth.json" /opt/lab12-grader/truth.json
printf '#!/usr/bin/env bash\nexec sudo /usr/bin/python3 /opt/lab12-grader/check.py --answers "%s/answers.txt" "$@"\n' \
  "$LAB_DIR" > /usr/local/bin/lab12-check
chmod 0755 /usr/local/bin/lab12-check

log "ready: blocks in /var/lib/lab12/blocks, prometheus-lab running with 15d retention and no history (by design)"
