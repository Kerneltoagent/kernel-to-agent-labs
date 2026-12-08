# Lab 1 - Harden a server and automate a health check

GPU Sysadmin + MLOps track, Level 0, Module 1 (Linux for Infrastructure). Free tier.

The learner gets a fresh Ubuntu 24.04 VM with five planted problems, creates an
admin account, hardens SSH and the firewall, fixes the problems, and writes a
scheduled health-check script. The grader checks 17 things.

## Files

| Path | What it is |
| --- | --- |
| `lab.yaml` | Lab definition: small VM, 3-hour limit, setup and grading |
| `setup.sh` | Runs as root on first boot. Plants the problems, creates `~/lab1`, installs `lab1-check` |
| `grader/check.py` | Grader, 17 checks. Must run as root. `--json` for the platform |
| `solution/` | Reference `healthcheck.sh`, `.service` and `.timer` (instructors only) |
| `tests/run_tests.py` | Tests the grader with mocked system commands, no VM needed |

## Planted problems (instructors)

| # | Problem | Lesson |
| --- | --- | --- |
| 1 | `50-cloud-init.conf` turns password login back on; `PermitRootLogin yes` | 1.4 |
| 2 | Firewall disabled | 1.4 |
| 3 | `legacy-telnet.service` listening on 0.0.0.0:2323 | 1.3, 1.4 |
| 4 | `/srv/app/config.env` (secrets) mode 644, owned by root | 1.2 |
| 5 | `report-sync.service` enabled and failing (cannot reach `reports.internal`) | 1.3 |

## The 17 checks

1. `opsadmin` exists  2. in `sudo` group  3. SSH key installed with correct owner and modes (700/600)
4. effective `PermitRootLogin no`  5. effective `PasswordAuthentication no` (via `sshd -T`)
6. ufw active, default deny incoming  7. ufw allows 22/tcp
8. `legacy-telnet` stopped, disabled, nothing on 2323  9. `config.env` owned by `appuser`, mode 600 or 640
10. `report-sync` disabled and failed state cleared  11-12. journal questions (`report-sync.service`, `reports.internal`)
13. `/usr/local/bin/healthcheck.sh` executable  14. OK mode: keys present, values match the system, exit 0 at `DISK_THRESHOLD=100`
15. WARN mode: exit 1 and `status=WARN` at `DISK_THRESHOLD=1`  16. `healthcheck.timer` enabled and active
17. `healthcheck.service` has run successfully at least once

## Health-check contract (what learners must build)

```
disk_root_used_pct=37
mem_available_mb=2950
load_1m=0.08
failed_units=0
status=OK            # or WARN when disk_root_used_pct >= DISK_THRESHOLD (default 90); then exit 1
```

## Test locally

```bash
python3 tests/run_tests.py
```

## Notes

- The most common learner mistake is editing `/etc/ssh/sshd_config` only. The
  planted `50-cloud-init.conf` is read first and wins, so check 5 fails until they
  use a drop-in that sorts earlier (e.g. `00-hardening.conf`) or fix that file.
- Learners can lock themselves out of SSH. The browser terminal uses the platform
  gateway, so they keep access; **Reset lab** gives a fresh VM if needed.
