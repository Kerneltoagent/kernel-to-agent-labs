#!/usr/bin/env bash
# Lab 1 setup: runs once as root on a fresh Ubuntu 24.04 VM, before the learner connects.
# Plants the problems the learner must find and fix. The orchestrator copies this
# bundle to /opt/lab1-bundle first.
set -euo pipefail

LEARNER="${LEARNER_USER:-learner}"
BUNDLE="${LAB_BUNDLE:-/opt/lab1-bundle}"
LAB_DIR="/home/$LEARNER/lab1"
log() { echo "[lab1-setup] $*"; }

export DEBIAN_FRONTEND=noninteractive
apt-get install -y -q ufw openssh-server python3 > /dev/null

# --- Grader + expected SSH key (outside the learner's reach) -----------------
install -d -m 0700 /opt/lab1-grader
install -m 0700 "$BUNDLE/grader/check.py" /opt/lab1-grader/check.py
ssh-keygen -q -t ed25519 -N "" -C "opsadmin@lab1" -f /opt/lab1-grader/opsadmin
chmod 0644 /opt/lab1-grader/opsadmin.pub

# --- Problem 1: password login re-enabled by a cloud-init drop-in ------------
install -d /etc/ssh/sshd_config.d
cat > /etc/ssh/sshd_config.d/50-cloud-init.conf << 'EOF'
PasswordAuthentication yes
EOF
sed -i 's/^#\?PermitRootLogin.*/PermitRootLogin yes/' /etc/ssh/sshd_config
systemctl restart ssh

# --- Problem 2: firewall off -------------------------------------------------
ufw --force disable > /dev/null || true
ufw --force reset > /dev/null || true

# --- Problem 3: an insecure legacy service listening on port 2323 ------------
cat > /etc/systemd/system/legacy-telnet.service << 'EOF'
[Unit]
Description=Legacy remote console (insecure, scheduled for removal)
After=network.target

[Service]
ExecStart=/usr/bin/python3 -m http.server 2323 --bind 0.0.0.0 --directory /var/empty
Restart=always

[Install]
WantedBy=multi-user.target
EOF
install -d /var/empty

# --- Problem 4: a secret readable by everyone --------------------------------
id appuser > /dev/null 2>&1 || useradd --system --no-create-home --shell /usr/sbin/nologin appuser
install -d -m 0755 /srv/app
cat > /srv/app/config.env << 'EOF'
DB_HOST=db.internal
DB_USER=app
DB_PASSWORD=lab1-not-a-real-password
API_KEY=lab1-demo-key-0000
EOF
chown root:root /srv/app/config.env
chmod 0644 /srv/app/config.env

# --- Problem 5: a broken service that fails at every boot --------------------
cat > /usr/local/bin/report-sync << 'EOF'
#!/usr/bin/env bash
echo "report-sync: starting nightly upload"
echo "ERROR: cannot reach report server reports.internal: Name or service not known" >&2
exit 1
EOF
chmod 0755 /usr/local/bin/report-sync
cat > /etc/systemd/system/report-sync.service << 'EOF'
[Unit]
Description=Upload nightly reports
After=network-online.target

[Service]
Type=oneshot
ExecStart=/usr/local/bin/report-sync

[Install]
WantedBy=multi-user.target
EOF

systemctl daemon-reload
systemctl enable --now legacy-telnet.service
systemctl enable report-sync.service
systemctl start report-sync.service || true   # fails on purpose

# --- Learner workspace ---------------------------------------------------------
install -d -o "$LEARNER" -g "$LEARNER" "$LAB_DIR"
install -m 0644 -o "$LEARNER" -g "$LEARNER" /opt/lab1-grader/opsadmin.pub "$LAB_DIR/opsadmin.pub"
cat > "$LAB_DIR/answers.txt" << 'EOF'
# Lab 1 - answers. Fill in after the colon. Check your work with: lab1-check
# Which systemd unit is in the failed state? (full unit name)
q1_failed_unit:
# Which host could that unit not reach? (from its journal log)
q2_error_host:
EOF
chown "$LEARNER:$LEARNER" "$LAB_DIR/answers.txt"

cat > /usr/local/bin/lab1-check << EOF
#!/usr/bin/env bash
exec sudo /usr/bin/python3 /opt/lab1-grader/check.py --answers "$LAB_DIR/answers.txt" "\$@"
EOF
chmod 0755 /usr/local/bin/lab1-check

log "ready"
