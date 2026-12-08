#!/usr/bin/env python3
"""Lab 12: generate 35 days of metrics for a simulated 128-GPU production cluster, ending one day
before 'now', in OpenMetrics text for `promtool tsdb create-blocks-from openmetrics`.

Usage: gen_fleet.py OUT_DIR [--end UNIX_TS]
Writes OUT_DIR/fleet.om (metrics), OUT_DIR/truth.json (answers, root only), OUT_DIR/brief.json
(times for the learner's incident brief). Deterministic for a given --end. Standard library only.

Story (times relative to END):
  * chat-api (team-llm) serves ~3,000 req/min with a daily cycle; 0.02% 5xx and 0.5% 429 normally
  * END-16d 09:00 UTC: 4-minute blip, 20% 5xx (should NOT page a good burn-rate alert)
  * END-20d 03:00 UTC: gpu-node-12 GPU 5 logs Xid 13 (application error, red herring)
  * END-9d 14:05 UTC: gpu-node-07 GPU 3 falls off the bus (Xid 79); the chat-api replica on it
    returns 503 for 6% of traffic for 75 minutes until it is removed
  * team-vision holds 40 GPUs, then 48 from END-20d, at ~17% utilization
"""
import argparse
import json
import math
import os
import time

DAY, MIN = 86400, 60
NODES = [f"gpu-node-{i:02d}" for i in range(1, 17)]
MODEL = "NVIDIA H100 80GB HBM3"
SLO = 0.999
RATE_PER_GPU_HOUR = 2.50


def floor_to(t, step):
    return t - t % step


def noise(*key):
    """Deterministic pseudo-random in [-1, 1)."""
    h = 2166136261
    for ch in repr(key).encode():
        h = ((h ^ ch) * 16777619) & 0xFFFFFFFF
    return (h / 2**31) - 1.0


def build(end):
    start = end - 35 * DAY
    win_lo = end - 30 * DAY
    inc_start = floor_to(end - 9 * DAY, DAY) + 14 * 3600 + 5 * MIN
    inc_end = inc_start + 75 * MIN
    blip = floor_to(end - 16 * DAY, DAY) + 9 * 3600
    herring = floor_to(end - 20 * DAY, DAY) + 3 * 3600
    vision_step = end - 20 * DAY

    def err_ratio(t):
        if inc_start <= t < inc_end:
            return 0.06
        if blip <= t < blip + 4 * MIN:
            return 0.20
        return 0.0002

    def req_per_min(t):
        hour = (t % DAY) / 3600
        return 3000 * (1 + 0.4 * math.sin(2 * math.pi * (hour - 8) / 24))

    lines = []
    # ---- chat-api request counters, 1-minute samples
    acc = {"200": 0.0, "429": 0.0, "503": 0.0}
    samples = {k: [] for k in acc}
    for t in range(start, end + 1, MIN):
        if t > start:
            m = t - MIN                       # the minute (t-60, t] uses the ratio at its start
            n = req_per_min(m)
            e, r = err_ratio(m), 0.005
            acc["503"] += n * e
            acc["429"] += n * r
            acc["200"] += n * (1 - e - r)
        for k in acc:
            samples[k].append((t, math.floor(acc[k])))
    lines.append("# TYPE http_requests counter")
    lines.append("# HELP http_requests Requests served by the API gateway.")
    for code in ("200", "429", "503"):
        for t, v in samples[code]:
            lines.append(f'http_requests_total{{service="chat-api",namespace="team-llm",code="{code}"}} {v} {t}')

    # ---- DCGM last-Xid gauge, 15-minute samples, all 128 GPUs
    lines.append("# TYPE DCGM_FI_DEV_XID_ERRORS gauge")
    lines.append("# HELP DCGM_FI_DEV_XID_ERRORS Value of the last XID error encountered.")
    xid_first = floor_to(inc_start - 2 * MIN, 15 * MIN) + 15 * MIN
    for node in NODES:
        for gpu in range(8):
            for t in range(start, end + 1, 15 * MIN):
                v = 0
                if node == "gpu-node-12" and gpu == 5 and t >= herring:
                    v = 13
                if node == "gpu-node-07" and gpu == 3 and t >= xid_first:
                    v = 79
                lines.append(f'DCGM_FI_DEV_XID_ERRORS{{Hostname="{node}",gpu="{gpu}",modelName="{MODEL}"}} {v} {t}')

    # ---- per-namespace GPU allocation and utilization, 5-minute samples
    def alloc(ns, t):
        hour = (t % DAY) / 3600
        if ns == "team-llm":
            return int(round(40 + 8 * math.sin(2 * math.pi * (hour - 8) / 24)))
        if ns == "team-search":
            weekday = time.gmtime(t).tm_wday
            return 16 if weekday >= 5 else 24
        return 40 if t < vision_step else 48

    util_base = {"team-llm": 62.0, "team-search": 45.0, "team-vision": 17.0}
    hours = {ns: 0.0 for ns in util_base}
    util_sum = {ns: 0.0 for ns in util_base}
    util_n = {ns: 0 for ns in util_base}
    lines.append("# TYPE kube_pod_container_resource_requests gauge")
    lines.append("# HELP kube_pod_container_resource_requests GPUs requested by running pods, summed per namespace.")
    for ns in util_base:
        for t in range(start, end + 1, 5 * MIN):
            a = alloc(ns, t)
            lines.append(f'kube_pod_container_resource_requests{{namespace="{ns}",resource="nvidia_com_gpu",unit="integer"}} {a} {t}')
            if win_lo < t <= end:
                hours[ns] += a * 5 / 60
    lines.append("# TYPE namespace:gpu_utilization:avg gauge")
    lines.append("# HELP namespace:gpu_utilization:avg Average DCGM_FI_DEV_GPU_UTIL of the GPUs allocated to the namespace.")
    for ns, base in util_base.items():
        for t in range(start, end + 1, 5 * MIN):
            u = max(0.0, min(100.0, base + 6 * noise(ns, t // 3600)))
            lines.append(f'namespace:gpu_utilization:avg{{namespace="{ns}"}} {u:.1f} {t}')
            if win_lo < t <= end:
                util_sum[ns] += u
                util_n[ns] += 1
    lines.append("# EOF")

    # ---- truth for the grader
    idx = lambda t: (t - start) // MIN
    def delta(code, lo, hi):
        return samples[code][idx(hi)][1] - samples[code][idx(lo)][1]
    tot = sum(delta(c, win_lo, end) for c in acc)
    err = delta("503", win_lo, end)
    truth = {
        "end": end, "start": start, "window_start": win_lo,
        "incident_start": inc_start, "incident_end": inc_end, "blip_start": blip, "herring": herring,
        "incident_start_hhmm": time.strftime("%H:%M", time.gmtime(inc_start)),
        "xid": {"node": "gpu-node-07", "gpu": 3, "code": 79},
        "budget_consumed_percent": round(err / tot / (1 - SLO) * 100, 2),
        "incident_budget_percent": round(delta("503", inc_start, inc_end) / tot / (1 - SLO) * 100, 2),
        "gpu_hours": {ns: round(h, 1) for ns, h in hours.items()},
        "chargeback_usd": {ns: round(h * RATE_PER_GPU_HOUR, 2) for ns, h in hours.items()},
        "avg_util": {ns: round(util_sum[ns] / util_n[ns], 1) for ns in util_base},
        "lowest_util_team": min(util_base, key=lambda ns: util_sum[ns] / util_n[ns]),
        "eval_times": {
            "fast_should_fire": inc_start + 30 * MIN,
            "slow_should_fire": inc_start + 55 * MIN,
            "after_incident": inc_end + 20 * MIN,
            "blip": blip + 3 * MIN,
            "quiet": floor_to(end - 25 * DAY, DAY) + 12 * 3600,
        },
    }
    brief = {"start": start, "end": end, "window_start": win_lo, "incident_day": floor_to(inc_start, DAY)}
    return "\n".join(lines) + "\n", truth, brief


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("out")
    ap.add_argument("--end", type=int, default=None)
    a = ap.parse_args()
    end = a.end or floor_to(int(time.time()), 3600) - DAY
    om, truth, brief = build(end)
    os.makedirs(a.out, exist_ok=True)
    with open(os.path.join(a.out, "fleet.om"), "w") as fh:
        fh.write(om)
    with open(os.path.join(a.out, "truth.json"), "w") as fh:
        json.dump(truth, fh, indent=2)
    with open(os.path.join(a.out, "brief.json"), "w") as fh:
        json.dump(brief, fh, indent=2)
    print(f"wrote {om.count(chr(10))} lines; window {time.strftime('%F %H:%M', time.gmtime(truth['window_start']))} "
          f"-> {time.strftime('%F %H:%M', time.gmtime(end))} UTC")


if __name__ == "__main__":
    main()
