#!/usr/bin/env python3
"""Lab 12 grader: restore Prometheus history, investigate INC-2291, burn-rate alerts that behave
correctly on the real history, chargeback, quota and a postmortem.

Runs as root on the lab VM. Learners run it through `lab12-check`.

Usage:
  python3 check.py [--answers PATH] [--json]

Exit code: 0 = all checks passed, 1 = at least one failed, 2 = grader error.
Needs python3-yaml (present on the image). Otherwise standard library, Python 3.8+.

Testing without a VM: LAB12_MOCK = JSON file mapping a command line (space-joined), an HTTP GET
("GET /path"), or a PromQL evaluation ("QUERY <unix_time> <expr>") to [status_or_rc, body];
LAB_ROOT = a directory standing in for / for file checks.
"""
import argparse
import json
import os
import re
import subprocess
import sys
import urllib.error
import urllib.parse
import urllib.request

import yaml

MOCK_FILE = os.environ.get("LAB12_MOCK")
LAB_ROOT = os.environ.get("LAB_ROOT", "")
_MOCK = None
LAB_DIR = "/home/learner/lab12"
DEFAULT_ANSWERS = LAB_DIR + "/answers.txt"
TRUTH = "/opt/lab12-grader/truth.json"
UNIT = "/etc/systemd/system/prometheus-lab.service"
PROM = "http://127.0.0.1:9090"
FAST, SLOW = "ChatAPIErrorBudgetFastBurn", "ChatAPIErrorBudgetSlowBurn"
MIN_RETENTION_DAYS = 40
_CACHE = {}


def path(p):
    return LAB_ROOT + p if LAB_ROOT else p


def _mock(key):
    global _MOCK
    if _MOCK is None:
        with open(MOCK_FILE) as fh:
            _MOCK = json.load(fh)
    return _MOCK.get(key)


def run(cmd):
    if MOCK_FILE:
        rc, out = _mock(" ".join(cmd)) or [1, ""]
        return rc, out
    try:
        p = subprocess.run(cmd, capture_output=True, text=True, timeout=60)
        return p.returncode, p.stdout + p.stderr
    except (OSError, subprocess.SubprocessError):
        return 127, ""


def http_get(endpoint, key=None):
    key = key or f"GET {endpoint}"
    if key in _CACHE:
        return _CACHE[key]
    if MOCK_FILE:
        res = _mock(key) or [0, ""]
        out = (res[0], res[1] if isinstance(res[1], str) else json.dumps(res[1]))
    else:
        try:
            with urllib.request.urlopen(PROM + endpoint, timeout=30) as r:
                out = (r.status, r.read().decode("utf-8", "replace"))
        except urllib.error.HTTPError as e:
            out = (e.code, e.read().decode("utf-8", "replace"))
        except (urllib.error.URLError, OSError):
            out = (0, "")
    _CACHE[key] = out
    return out


def query(expr, t):
    """Instant query at time t. Returns (ok, result_list_or_error_string)."""
    q = urllib.parse.urlencode({"query": expr, "time": str(int(t))})
    status, body = http_get(f"/api/v1/query?{q}", key=f"QUERY {int(t)} {expr}")
    if status == 0:
        return False, "Prometheus is not reachable on 127.0.0.1:9090"
    try:
        d = json.loads(body)
    except ValueError:
        return False, f"bad response (HTTP {status})"
    if d.get("status") != "success":
        return False, d.get("error", f"HTTP {status}")
    res = d["data"]["result"]
    if d["data"].get("resultType") == "scalar":
        return True, [res] if res and float(res[1]) != 0 else []
    return True, res


def read(p):
    try:
        with open(path(p), encoding="utf-8", errors="replace") as fh:
            return fh.read()
    except OSError:
        return None


def load_yaml(p):
    t = read(p)
    if t is None:
        return None
    try:
        return yaml.safe_load(t)
    except yaml.YAMLError:
        return None


def answers_from(p):
    out = {}
    for line in (read(p) or "").splitlines():
        line = line.strip()
        if line and not line.startswith("#") and ":" in line:
            k, _, v = line.partition(":")
            out[k.strip()] = v.strip()
    return out


def num(s):
    m = re.search(r"-?\d+(?:\.\d+)?", str(s or "").replace(",", "").replace("$", ""))
    return float(m.group()) if m else None


def truth():
    with open(path(TRUTH)) as fh:
        return json.load(fh)


def duration_days(s):
    m = re.fullmatch(r"(\d+)([hdwy])", s or "")
    if not m:
        return None
    return int(m.group(1)) * {"h": 1 / 24, "d": 1, "w": 7, "y": 365}[m.group(2)]


def alert_rules():
    """{alert_name: rule_dict} from the learner's rule file, or None if unreadable."""
    d = load_yaml(LAB_DIR + "/slo-rules.yml")
    if not isinstance(d, dict):
        return None
    out = {}
    for g in d.get("groups") or []:
        for r in (g or {}).get("rules") or []:
            if isinstance(r, dict) and r.get("alert"):
                out[r["alert"]] = r
    return out


def fires(name, t):
    """(ok, firing_bool_or_error) for the learner's alert expression at time t."""
    rules = alert_rules() or {}
    if name not in rules:
        return False, f"{name} not found in ~/lab12/slo-rules.yml"
    ok, res = query(str(rules[name].get("expr", "")), t)
    if not ok:
        return False, f"{name}: query failed: {res}"
    return True, bool(res)


# ---------------------------------------------------------------- checks

def c_prom_config(a):
    t = read(UNIT)
    if t is None:
        return False, f"{UNIT} is missing."
    m = re.search(r"--storage\.tsdb\.retention\.time[ =]+(\S+)", t)
    days = duration_days(m.group(1)) if m else 15
    if days is None or days < MIN_RETENTION_DAYS:
        return False, (f"Retention is {m.group(1) if m else 'the 15d default'}: shorter than the history you must keep "
                       f"(35 days plus room). Set --storage.tsdb.retention.time to at least {MIN_RETENTION_DAYS}d.")
    _, active = run(["systemctl", "is-active", "prometheus-lab"])
    _, enabled = run(["systemctl", "is-enabled", "prometheus-lab"])
    if active.strip() != "active":
        return False, "prometheus-lab is not running (journalctl -u prometheus-lab)."
    return enabled.strip() == "enabled", "prometheus-lab is running but not enabled."


def c_history(a):
    tr = truth()
    ok, res = query("count(DCGM_FI_DEV_XID_ERRORS)", tr["start"] + 3600)
    if not ok:
        return False, res
    n = int(float(res[0]["value"][1])) if res else 0
    return n == 128, (f"Prometheus has no data from the start of the history (found {n} of 128 GPU series). "
                      "Restore the blocks from /var/lib/lab12/blocks into /var/lib/prometheus-lab "
                      "(with Prometheus stopped and retention fixed), then start it.")


def c_rules_loaded(a):
    status, body = http_get("/api/v1/rules")
    if status != 200:
        return False, "Could not read /api/v1/rules from Prometheus."
    names = set(re.findall(r'"name":\s*"([^"]+)"', body))
    if FAST in names and SLOW in names:
        return True, ""
    return False, ("Your alerts aren't loaded. Copy slo-rules.yml to /etc/lab12/rules/, add a rule_files entry to "
                   "/etc/lab12/prometheus.yml, then reload (curl -X POST localhost:9090/-/reload).")


def c_xid(a):
    tr = truth()["xid"]
    ok = (a.get("q_xid_node", "").strip().lower() == tr["node"] and num(a.get("q_xid_gpu")) == tr["gpu"]
          and num(a.get("q_xid_code")) == tr["code"])
    return ok, "q_xid_*: which GPU reported an Xid during the incident? (One other Xid in the history is a red herring.)"


def c_start(a):
    tr = truth()
    m = re.fullmatch(r"(\d{1,2}):(\d{2})", a.get("q_incident_start_utc", "").strip())
    if not m:
        return False, "q_incident_start_utc: give HH:MM in UTC."
    want_h, want_m = map(int, tr["incident_start_hhmm"].split(":"))
    diff = abs((int(m.group(1)) * 60 + int(m.group(2))) - (want_h * 60 + want_m))
    return diff <= 5, "q_incident_start_utc: when did the 5xx rate first jump? Graph the error ratio around the ticket time."


def c_budget(a):
    want = truth()["budget_consumed_percent"]
    got = num(a.get("q_budget_consumed_percent"))
    return got is not None and abs(got - want) <= 2.0, \
        ("q_budget_consumed_percent: 5xx / all requests over the 30-day window, divided by 0.001, as a percent. "
         "429 is not an error.")


def c_rules_valid(a):
    p = LAB_DIR + "/slo-rules.yml"
    if read(p) is None:
        return False, "~/lab12/slo-rules.yml is missing."
    rc, out = run(["promtool", "check", "rules", p if MOCK_FILE else path(p)])
    if rc != 0:
        return False, "promtool check rules fails: " + (out.strip().splitlines() or ["?"])[-1][:160]
    rules = alert_rules()
    if not rules or FAST not in rules or SLOW not in rules:
        return False, f"Need two alerts named {FAST} and {SLOW}."
    for n in (FAST, SLOW):
        r = rules[n]
        if not (r.get("labels") or {}).get("severity"):
            return False, f"{n}: add labels.severity (page)."
        bare = re.sub(r'"[^"]*"', '""', str(r.get("expr", "")))      # ignore label values
        if re.search(r"\b[a-zA-Z_]\w*:[a-zA-Z_:]\w*", bare):
            return False, f"{n}: use a self-contained expression; recording rules have no history to test against."
    return True, ""


def c_fast_fires(a):
    tr = truth()["eval_times"]
    ok, res = fires(FAST, tr["fast_should_fire"])
    if not ok:
        return False, res
    return res, f"{FAST} doesn't fire 30 minutes into the incident. Check the threshold (14.4 x 0.001) and the windows."


def c_fast_quiet(a):
    tr = truth()["eval_times"]
    for label, key in (("20 minutes after the incident ended", "after_incident"),
                       ("during a 4-minute blip that should not page", "blip"), ("on a quiet day", "quiet")):
        ok, res = fires(FAST, tr[key])
        if not ok:
            return False, res
        if res:
            hint = {"after_incident": " Add the 5m short window so it stops soon after recovery.",
                    "blip": " A 5-minute window alone pages on blips; it needs the 1h long window too (AND).",
                    "quiet": " Check the threshold and that only 5xx count as errors."}[key]
            return False, f"{FAST} fires {label}.{hint}"
    return True, ""


def c_slow_fires(a):
    tr = truth()["eval_times"]
    ok, res = fires(SLOW, tr["slow_should_fire"])
    if not ok:
        return False, res
    return res, f"{SLOW} doesn't fire 55 minutes into the incident. Threshold 6 x 0.001 over 6h AND 30m."


def c_slow_quiet(a):
    tr = truth()["eval_times"]
    for label, key in (("during the blip", "blip"), ("on a quiet day", "quiet")):
        ok, res = fires(SLOW, tr[key])
        if not ok:
            return False, res
        if res:
            return False, f"{SLOW} fires {label}. Check the threshold, windows and error codes."
    return True, ""


def c_chargeback(a):
    tr = truth()
    h, usd = tr["gpu_hours"]["team-vision"], tr["chargeback_usd"]["team-vision"]
    gh, gu = num(a.get("q_vision_gpu_hours")), num(a.get("q_vision_chargeback_usd"))
    if gh is None or abs(gh - h) > 0.02 * h:
        return False, ("q_vision_gpu_hours: sum of team-vision's allocated GPUs over the 30-day window, x 5/60 "
                       "(samples are 5 minutes apart). Its allocation changed during the month.")
    return gu is not None and abs(gu - usd) <= 0.02 * usd, "q_vision_chargeback_usd: GPU-hours x $2.50."


def c_util(a):
    return a.get("q_lowest_util_team", "").strip().lower() == truth()["lowest_util_team"], \
        "q_lowest_util_team: average namespace:gpu_utilization:avg per team over the window."


def c_quota(a):
    d = load_yaml(LAB_DIR + "/quota-team-vision.yaml")
    if not isinstance(d, dict):
        return False, "~/lab12/quota-team-vision.yaml missing or not valid YAML."
    if d.get("kind") != "ResourceQuota" or d.get("apiVersion") != "v1":
        return False, "It should be apiVersion: v1, kind: ResourceQuota."
    if (d.get("metadata") or {}).get("namespace") != "team-vision":
        return False, "metadata.namespace must be team-vision."
    hard = ((d.get("spec") or {}).get("hard") or {})
    v = hard.get("requests.nvidia.com/gpu")
    if v is None:
        return False, "Set spec.hard[\"requests.nvidia.com/gpu\"] (extended resources are quota'd on requests.)."
    return str(v).strip('"') == "24", "The agreed quota for team-vision is 24 GPUs."


def c_postmortem(a):
    t = read(LAB_DIR + "/postmortem.md")
    if t is None:
        return False, "~/lab12/postmortem.md is missing."
    if "TODO" in t:
        return False, "postmortem.md still contains TODO."
    heads = [h.strip().lower() for h in re.findall(r"^##\s+(.+)$", t, re.M)]
    for need in ("summary", "impact", "timeline", "root cause", "what went well", "what went wrong", "action items"):
        if not any(h.startswith(need) for h in heads):
            return False, f"postmortem.md needs a '## {need.capitalize()}' section."
    tr = truth()
    if tr["xid"]["node"] not in t or not re.search(r"\b79\b", t):
        return False, "Name the failed hardware (node and Xid) in the postmortem."
    tl = re.split(r"^##\s+", t, flags=re.M)
    timeline = next((s for s in tl if s.lower().startswith("timeline")), "")
    if len(re.findall(r"\b\d{1,2}:\d{2}\b", timeline)) < 4:
        return False, "The timeline needs at least four timestamped entries (HH:MM UTC)."
    pcts = [float(x) for x in re.findall(r"(\d+(?:\.\d+)?)\s*%", t)]
    targets = (tr["budget_consumed_percent"], tr["incident_budget_percent"])
    if not any(abs(p - x) <= 3 for p in pcts for x in targets):
        return False, ("State the error budget used, as a percentage: by the incident, or in the 30-day window "
                       "(Part B's answer).")
    items = re.findall(r"^\s*-\s*\[[ x]\].*owner\s*:\s*\S+", t, re.M | re.I)
    return len(items) >= 3, "List at least three action items as '- [ ] ... (owner: name, due: date)'."


CHECKS = [
    ("prometheus_configured", c_prom_config),
    ("prometheus_history_restored", c_history),
    ("alert_rules_loaded", c_rules_loaded),
    ("incident_hardware", c_xid),
    ("incident_start_time", c_start),
    ("error_budget_consumed", c_budget),
    ("slo_rules_valid", c_rules_valid),
    ("fast_burn_fires_in_incident", c_fast_fires),
    ("fast_burn_quiet_otherwise", c_fast_quiet),
    ("slow_burn_fires_in_incident", c_slow_fires),
    ("slow_burn_quiet_otherwise", c_slow_quiet),
    ("chargeback_team_vision", c_chargeback),
    ("lowest_utilization_team", c_util),
    ("quota_team_vision", c_quota),
    ("postmortem", c_postmortem),
]


def main():
    ap = argparse.ArgumentParser(description="Grade Lab 12")
    ap.add_argument("--answers", default=DEFAULT_ANSWERS)
    ap.add_argument("--json", action="store_true")
    args = ap.parse_args()
    if not MOCK_FILE and os.geteuid() != 0:
        print("GRADER ERROR: run with sudo (or use lab12-check).", file=sys.stderr)
        return 2
    answers = answers_from(args.answers)
    results = []
    for name, fn in CHECKS:
        try:
            ok, hint = fn(answers)
        except Exception as exc:
            ok, hint = False, f"check error: {exc}"
        results.append({"check": name, "passed": bool(ok), "hint": "" if ok else hint})
    passed = sum(r["passed"] for r in results)
    if args.json:
        print(json.dumps({"lab": "lab-12-operating-platforms", "passed": passed, "total": len(results),
                          "success": passed == len(results), "results": results}, indent=2))
    else:
        for r in results:
            print(f"[{'PASS' if r['passed'] else 'FAIL'}] {r['check']}" + (f"  -> {r['hint']}" if r["hint"] else ""))
        print(f"\nScore: {passed}/{len(results)}" + ("  Lab complete!" if passed == len(results) else ""))
    return 0 if passed == len(results) else 1


if __name__ == "__main__":
    sys.exit(main())
