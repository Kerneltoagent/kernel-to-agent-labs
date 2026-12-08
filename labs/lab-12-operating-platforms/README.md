# Lab 12 - Run an incident on a multi-tenant GPU platform

Module 12 (Operating AI Platforms) of the GPU Sysadmin + MLOps track. No GPU: learners operate
Prometheus loaded with 35 days of generated metrics from a 128-GPU cluster ("gpu-prod"), restore its
history, investigate a real incident (Xid 79 on gpu-node-07 GPU 3 -> 6% 5xx for 75 minutes), measure
error budget, write multiwindow burn-rate alerts that the grader evaluates against that history,
compute chargeback, write a ResourceQuota and a blameless postmortem.

## Layout

| Path | Goes to the VM? | Purpose |
|---|---|---|
| `lab.yaml` | no (orchestrator) | e2-standard-4, no GPU, lifecycle, grading, steps |
| `setup.sh` | runs once as root | generates history (`gen_fleet.py`), builds TSDB blocks with promtool, starts `prometheus-lab` with 15d retention and an empty data dir (planted), writes `incident-brief.md`, installs `lab12-check` |
| `files/gen_fleet.py` | yes (setup only) | deterministic generator: OpenMetrics + `truth.json` (grader answers) + `brief.json`; times relative to setup |
| `files/prometheus-lab.service`, `prometheus.yml` | `/etc/...` | planted retention fault; config without `rule_files` |
| `files/slo-rules.yml`, `postmortem.md` | `~/lab12` | templates |
| `grader/check.py` | `/opt/lab12-grader` (root, with truth.json) | 15 checks; evaluates the learner's alert expressions with Prometheus at 5 points in the history |
| `tests/test_scenario.py` | no | the story is in the data; truth recomputes; solution alerts fire/stay quiet at the eval times; three wrong alerts are caught |
| `tests/test_grader.py` | no | solved (15/15), fresh (0/15), 27 mistake cases |
| `solution/` | no | unit, prometheus.yml, slo-rules.yml, quota, postmortem, solution.md |

## Base image `platform-ubuntu-2404-ops`

Ubuntu 24.04 + `apt-get install -y prometheus python3-yaml curl jq` (prometheus package gives
/usr/bin/prometheus, /usr/bin/promtool and the prometheus user). Setup disables the distro service.

## Cost

e2-standard-4, about $0.14/hr on demand; 4-hour limit.

## Run the tests

    python3 tests/test_scenario.py     # standard library only
    python3 tests/test_grader.py       # needs PyYAML

## Before going live

- [ ] On the image, run setup.sh and time it (generation <1 s; `promtool tsdb create-blocks-from openmetrics`
      on ~640k samples should take well under a minute). Check the blocks load and queries at END work.
- [ ] Confirm the retention trap behaves as described: starting with 15d after copying the blocks
      deletes the older blocks (Prometheus applies time retention relative to the newest block).
- [ ] Run solution.md end to end on a VM, then `lab12-check` (expect 15/15), and evaluate the solution's
      alert expressions with `curl /api/v1/query` at the truth.json eval_times to confirm real PromQL agrees
      with test_scenario.py (it checks with exact sample differences; PromQL extrapolation is slightly different
      but the margins are large: e.g. 3.0% vs 1.44% threshold).
- [ ] Confirm the learner has sudo (Part A edits a unit and copies blocks).
