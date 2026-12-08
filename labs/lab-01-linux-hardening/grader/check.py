#!/usr/bin/env python3
"""Lab 1 grader: Harden a server and automate a health check.

Must run as root (sshd -T and ufw need it). Learners run it through `lab1-check`,
which calls it with sudo.

Usage:
  python3 check.py [--answers PATH] [--json]

Exit code: 0 = all checks passed, 1 = at least one failed, 2 = grader error.
Standard library only, Python 3.8+.

Testing without a real VM: set LAB1_MOCK to a JSON file mapping a command line
(space-joined) to [exit_code, stdout], and LAB_ROOT to a directory that stands in
for / for file checks.
"""
import argparse
import json
import math
import os
import re
import stat
import subprocess
import sys

LAB_ROOT = os.environ.get("LAB_ROOT", "")
MOCK_FILE = os.environ.get("LAB1_MOCK")
_MOCK = None

DEFAULT_ANSWERS = "/home/learner/lab1/answers.txt"
EXPECTED_KEY = "/opt/lab1-grader/opsadmin.pub"   # written by setup.sh
HEALTHCHECK = "/usr/local/bin/healthcheck.sh"
SECRET_FILE = "/srv/app/config.env"
# Tests may override expected file owners (the test user cannot chown).
OPS_OWNER = os.environ.get("LAB1_TEST_OWNER", "opsadmin")
APP_OWNER = os.environ.get("LAB1_TEST_OWNER", "appuser")
REQUIRED_KEYS = ["disk_root_used_pct", "mem_available_mb", "load_1m", "failed_units", "status"]


def path(p):
    return LAB_ROOT + p if LAB_ROOT else p


def run(cmd):
    """Run a system command, or answer from the mock table in tests."""
    global _MOCK
    if MOCK_FILE:
        if _MOCK is None:
            with open(MOCK_FILE) as fh:
                _MOCK = json.load(fh)
        rc, out = _MOCK.get(" ".join(cmd), [1, ""])
        return rc, out
    try:
        p = subprocess.run(cmd, capture_output=True, text=True, timeout=30)
        return p.returncode, p.stdout
    except (OSError, subprocess.SubprocessError):
        return 127, ""


def read_answers(p):
    answers = {}
    try:
        with open(p, encoding="utf-8") as fh:
            for line in fh:
                line = line.strip()
                if line and not line.startswith("#") and ":" in line:
                    k, _, v = line.partition(":")
                    answers[k.strip()] = v.strip()
    except OSError:
        pass
    return answers


def owner_mode(p):
    st = os.stat(path(p))
    try:
        import pwd
        owner = pwd.getpwuid(st.st_uid).pw_name
    except (KeyError, ImportError):
        owner = str(st.st_uid)
    return owner, stat.S_IMODE(st.st_mode)


def unit_state(unit):
    _, enabled = run(["systemctl", "is-enabled", unit])
    _, active = run(["systemctl", "is-active", unit])
    return enabled.strip(), active.strip()


def root_disk_pct():
    """Same rounding as df: used / (used + available), rounded up."""
    s = os.statvfs("/")
    used = (s.f_blocks - s.f_bfree) * s.f_frsize
    avail = s.f_bavail * s.f_frsize
    return math.ceil(used * 100 / (used + avail)) if used + avail else 0


def parse_kv(text):
    out = {}
    for line in text.splitlines():
        if "=" in line:
            k, _, v = line.partition("=")
            out[k.strip()] = v.strip()
    return out


# ---------------------------------------------------------------- checks
# Each check returns (passed: bool, hint: str).

def c_user_exists(a):
    rc, _ = run(["getent", "passwd", "opsadmin"])
    return rc == 0, "Create the user opsadmin (adduser)."


def c_user_sudo(a):
    _, out = run(["id", "-nG", "opsadmin"])
    return "sudo" in out.split(), "Add opsadmin to the sudo group: usermod -aG sudo opsadmin."


def c_key_installed(a):
    try:
        with open(path(EXPECTED_KEY)) as fh:
            key = fh.read().split()[1]
    except (OSError, IndexError):
        return False, "Grader error: expected key missing. Press Reset lab."
    ak = "/home/opsadmin/.ssh/authorized_keys"
    try:
        with open(path(ak)) as fh:
            if key not in fh.read():
                return False, "Put the key from ~/lab1/opsadmin.pub into authorized_keys."
        d_owner, d_mode = owner_mode("/home/opsadmin/.ssh")
        f_owner, f_mode = owner_mode(ak)
    except OSError:
        return False, "Create /home/opsadmin/.ssh/authorized_keys."
    if d_owner != OPS_OWNER or f_owner != OPS_OWNER:
        return False, "The .ssh folder and authorized_keys must be owned by opsadmin."
    if d_mode & 0o077 or f_mode & 0o077:
        return False, "Use mode 700 for .ssh and 600 for authorized_keys."
    return True, ""


def _sshd_setting(name):
    rc, out = run(["sshd", "-T"])
    if rc != 0:
        return None
    for line in out.splitlines():
        parts = line.split()
        if parts and parts[0].lower() == name:
            return parts[1].lower() if len(parts) > 1 else ""
    return None


def c_root_login(a):
    v = _sshd_setting("permitrootlogin")
    if v is None:
        return False, "sshd -T failed: run sudo sshd -t to find the config error."
    return v == "no", f"Effective PermitRootLogin is '{v}'. Check sshd -T, including files in sshd_config.d."


def c_password_auth(a):
    v = _sshd_setting("passwordauthentication")
    if v is None:
        return False, "sshd -T failed: run sudo sshd -t to find the config error."
    return v == "no", (f"Effective PasswordAuthentication is '{v}'. A file in "
                       "/etc/ssh/sshd_config.d/ may override you; the first value read wins.")


def c_ufw_active(a):
    _, out = run(["ufw", "status", "verbose"])
    ok = "Status: active" in out and "deny (incoming)" in out
    return ok, "Enable ufw with a default deny incoming policy."


def c_ufw_ssh(a):
    _, out = run(["ufw", "status", "verbose"])
    ok = re.search(r"^(22/tcp|22|OpenSSH)\s+ALLOW", out, re.M) is not None
    return ok, "Allow SSH: ufw allow 22/tcp."


def c_legacy_off(a):
    enabled, active = unit_state("legacy-telnet.service")
    _, ss = run(["ss", "-ltnH"])
    listening = re.search(r":2323\s", ss + " ") is not None
    ok = active != "active" and enabled not in ("enabled", "enabled-runtime") and not listening
    return ok, "Stop AND disable legacy-telnet.service, so nothing listens on port 2323."


def c_secret_perms(a):
    try:
        owner, mode = owner_mode(SECRET_FILE)
    except OSError:
        return False, f"{SECRET_FILE} is missing. Do not delete it; fix its permissions."
    ok = owner == APP_OWNER and mode in (0o600, 0o640)
    return ok, f"Now owner={owner}, mode={oct(mode)[2:]}. Make appuser the owner and use mode 600 or 640."


def c_report_sync(a):
    enabled, active = unit_state("report-sync.service")
    _, failed = run(["systemctl", "is-failed", "report-sync.service"])
    ok = enabled not in ("enabled", "enabled-runtime") and failed.strip() != "failed"
    return ok, "Disable report-sync.service and clear its failed state (systemctl reset-failed)."


def c_q1(a):
    v = a.get("q1_failed_unit", "").lower()
    return v in ("report-sync.service", "report-sync"), "Which unit does systemctl --failed show?"


def c_q2(a):
    v = a.get("q2_error_host", "").lower().strip(".")
    return v == "reports.internal", "Read the failed unit's log with journalctl -u."


def c_hc_exec(a):
    p = path(HEALTHCHECK)
    return os.path.isfile(p) and os.access(p, os.X_OK), f"Create {HEALTHCHECK} and make it executable (chmod 755)."


def _run_healthcheck(threshold):
    env = dict(os.environ, DISK_THRESHOLD=str(threshold))
    try:
        p = subprocess.run([path(HEALTHCHECK)], capture_output=True, text=True, timeout=30, env=env)
        return p.returncode, parse_kv(p.stdout)
    except (OSError, subprocess.SubprocessError):
        return None, {}


def c_hc_ok(a):
    rc, kv = _run_healthcheck(100)
    if rc is None:
        return False, "The script could not run. Check the #! line and permissions."
    missing = [k for k in REQUIRED_KEYS if k not in kv]
    if missing:
        return False, "Missing output keys: " + ", ".join(missing)
    try:
        disk = int(float(kv["disk_root_used_pct"]))
        failed = int(float(kv["failed_units"]))
        float(kv["mem_available_mb"]); float(kv["load_1m"])
    except ValueError:
        return False, "Values must be plain numbers, for example disk_root_used_pct=37."
    if abs(disk - root_disk_pct()) > 2:
        return False, f"disk_root_used_pct={disk} but df shows {root_disk_pct()}."
    _, out = run(["systemctl", "--failed", "--no-legend", "--plain"])
    real_failed = len([l for l in out.splitlines() if l.strip()])
    if failed != real_failed:
        return False, f"failed_units={failed} but systemctl --failed shows {real_failed}."
    if rc != 0 or kv["status"] != "OK":
        return False, "With DISK_THRESHOLD=100 the script must print status=OK and exit 0."
    return True, ""


def c_hc_warn(a):
    rc, kv = _run_healthcheck(1)
    ok = rc == 1 and kv.get("status") == "WARN"
    return ok, "With DISK_THRESHOLD=1 the script must print status=WARN and exit 1."


def c_timer(a):
    enabled, active = unit_state("healthcheck.timer")
    return enabled == "enabled" and active == "active", "Enable and start healthcheck.timer (systemctl enable --now)."


def c_service_ran(a):
    _, out = run(["systemctl", "show", "healthcheck.service", "-p", "Result", "-p",
                  "ExecMainStartTimestampMonotonic"])
    kv = parse_kv(out)
    ok = kv.get("Result") == "success" and kv.get("ExecMainStartTimestampMonotonic", "0") not in ("", "0")
    return ok, "healthcheck.service has not run successfully yet. Start it once: systemctl start healthcheck.service."


CHECKS = [
    ("user_opsadmin_exists", c_user_exists),
    ("opsadmin_in_sudo", c_user_sudo),
    ("opsadmin_ssh_key", c_key_installed),
    ("sshd_permit_root_login_no", c_root_login),
    ("sshd_password_auth_no", c_password_auth),
    ("ufw_active_default_deny", c_ufw_active),
    ("ufw_allows_ssh", c_ufw_ssh),
    ("legacy_telnet_removed", c_legacy_off),
    ("secret_file_permissions", c_secret_perms),
    ("report_sync_disabled", c_report_sync),
    ("q1_failed_unit", c_q1),
    ("q2_error_host", c_q2),
    ("healthcheck_executable", c_hc_exec),
    ("healthcheck_ok_mode", c_hc_ok),
    ("healthcheck_warn_mode", c_hc_warn),
    ("healthcheck_timer_enabled", c_timer),
    ("healthcheck_service_ran", c_service_ran),
]


def main():
    ap = argparse.ArgumentParser(description="Grade Lab 1")
    ap.add_argument("--answers", default=DEFAULT_ANSWERS)
    ap.add_argument("--json", action="store_true")
    args = ap.parse_args()
    if not MOCK_FILE and os.geteuid() != 0:
        print("GRADER ERROR: run with sudo (or use lab1-check).", file=sys.stderr)
        return 2
    answers = read_answers(path(args.answers) if LAB_ROOT else args.answers)
    results = []
    for name, fn in CHECKS:
        try:
            ok, hint = fn(answers)
        except Exception as exc:  # one broken check must not stop the others
            ok, hint = False, f"check error: {exc}"
        results.append({"check": name, "passed": bool(ok), "hint": "" if ok else hint})
    passed = sum(r["passed"] for r in results)
    if args.json:
        print(json.dumps({"lab": "lab-01-linux-hardening", "passed": passed, "total": len(results),
                          "success": passed == len(results), "results": results}, indent=2))
    else:
        for r in results:
            print(f"[{'PASS' if r['passed'] else 'FAIL'}] {r['check']}" + (f"  -> {r['hint']}" if r["hint"] else ""))
        print(f"\nScore: {passed}/{len(results)}" + ("  Lab complete!" if passed == len(results) else ""))
    return 0 if passed == len(results) else 1


if __name__ == "__main__":
    sys.exit(main())
