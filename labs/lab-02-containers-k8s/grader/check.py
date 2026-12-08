#!/usr/bin/env python3
"""Lab 2 grader: Containerize an app and deploy a 2-service stack on k3s.

Runs as root on the lab VM. Learners run it through `lab2-check`.

Usage:
  python3 check.py [--answers PATH] [--json]

Exit code: 0 = all checks passed, 1 = at least one failed, 2 = grader error.
Standard library only, Python 3.8+.

Testing without a VM: set LAB2_MOCK to a JSON file mapping a command line
(space-joined) to [exit_code, stdout]. A list of outputs is returned in turn on
repeated calls (used for the two end-to-end requests).
"""
import argparse
import json
import os
import subprocess
import sys

MOCK_FILE = os.environ.get("LAB2_MOCK")
_MOCK = None
_CALLS = {}
DEFAULT_ANSWERS = "/home/learner/lab2/answers.txt"
KUBECONFIG = os.environ.get("KUBECONFIG", "/etc/rancher/k3s/k3s.yaml")
NS = "shop"
GREETING = "Hello from Lab 2"
E2E_SCRIPT = ("import urllib.request;"
              "print(urllib.request.urlopen('http://hello.shop.svc.cluster.local/',timeout=5).read().decode())")


def run(cmd):
    global _MOCK
    if MOCK_FILE:
        if _MOCK is None:
            with open(MOCK_FILE) as fh:
                _MOCK = json.load(fh)
        key = " ".join(cmd)
        val = _MOCK.get(key, [1, ""])
        if val and isinstance(val[0], list):  # sequence of outputs
            i = _CALLS.get(key, 0)
            _CALLS[key] = i + 1
            val = val[min(i, len(val) - 1)]
        return val[0], val[1]
    try:
        p = subprocess.run(cmd, capture_output=True, text=True, timeout=60,
                           env=dict(os.environ, KUBECONFIG=KUBECONFIG))
        return p.returncode, p.stdout
    except (OSError, subprocess.SubprocessError):
        return 127, ""


def kget(kind, name, ns=NS):
    cmd = ["kubectl", "get", kind, name, "-o", "json"]
    if ns:
        cmd += ["-n", ns]
    rc, out = run(cmd)
    if rc != 0:
        return None
    try:
        return json.loads(out)
    except ValueError:
        return None


def container(dep, name):
    for c in (dep or {}).get("spec", {}).get("template", {}).get("spec", {}).get("containers", []):
        if c.get("name") == name:
            return c
    cs = (dep or {}).get("spec", {}).get("template", {}).get("spec", {}).get("containers", [])
    return cs[0] if cs else None


def read_answers(p):
    out = {}
    try:
        with open(p, encoding="utf-8") as fh:
            for line in fh:
                line = line.strip()
                if line and not line.startswith("#") and ":" in line:
                    k, _, v = line.partition(":")
                    out[k.strip()] = v.strip()
    except OSError:
        pass
    return out


# ---------------------------------------------------------------- checks

def c_image_built(a):
    rc, _ = run(["docker", "image", "inspect", "lab2/hello:1.0"])
    return rc == 0, "Build the image with: docker build -t lab2/hello:1.0 ."


def c_image_non_root(a):
    rc, out = run(["docker", "image", "inspect", "-f", "{{.Config.User}}", "lab2/hello:1.0"])
    user = out.strip()
    ok = rc == 0 and user not in ("", "root", "0", "0:0", "root:root")
    return ok, f"The image runs as '{user or 'root'}'. Add a non-root USER to the Dockerfile and rebuild."


def c_container(a):
    rc, out = run(["docker", "inspect", "-f", "{{.State.Running}}", "hello-test"])
    if rc != 0 or out.strip() != "true":
        return False, "Run the image as a container named hello-test with port 8080 published."
    rc, code = run(["curl", "-s", "-o", "/dev/null", "-w", "%{http_code}", "http://127.0.0.1:8080/healthz"])
    return code.strip() == "200", "hello-test is running, but http://127.0.0.1:8080/healthz did not return 200. Check -p 8080:8080."


def c_namespace(a):
    return kget("namespace", NS, ns=None) is not None, "Create the namespace shop."


def c_configmap(a):
    cm = kget("configmap", "hello-config")
    ok = cm is not None and cm.get("data", {}).get("GREETING") == GREETING
    return ok, f"Create ConfigMap hello-config in shop with GREETING set to exactly '{GREETING}'."


def c_redis(a):
    dep, svc = kget("deployment", "redis"), kget("service", "redis")
    ready = (dep or {}).get("status", {}).get("readyReplicas", 0) >= 1
    port = any(p.get("port") == 6379 for p in (svc or {}).get("spec", {}).get("ports", []))
    return ready and port, "Deploy redis (redis:7-alpine) with a Service named redis on port 6379."


def c_hello_ready(a):
    dep = kget("deployment", "hello")
    if dep is None:
        return False, "Create Deployment hello in shop."
    want = dep["spec"].get("replicas")
    ready = dep.get("status", {}).get("readyReplicas", 0)
    return want == 3 and ready == 3, f"hello should have 3 replicas, all Ready (now {ready}/{want})."


def c_hello_version(a):
    dep = kget("deployment", "hello")
    c = container(dep, "hello")
    if not c:
        return False, "Deployment hello not found."
    st = dep.get("status", {})
    done = (c.get("image") == "lab2/hello:1.1" and st.get("updatedReplicas") == 3 and
            st.get("observedGeneration", 0) >= dep["metadata"].get("generation", 0))
    return done, f"Image is {c.get('image')}. Roll out lab2/hello:1.1 and wait for kubectl rollout status."


def c_hello_env(a):
    c = container(kget("deployment", "hello"), "hello") or {}
    env = {e.get("name"): e for e in c.get("env", [])}
    ref = env.get("GREETING", {}).get("valueFrom", {}).get("configMapKeyRef", {})
    ok = ref.get("name") == "hello-config" and ref.get("key") == "GREETING" and env.get("REDIS_HOST", {}).get("value") == "redis"
    return ok, "Set GREETING from ConfigMap hello-config (configMapKeyRef) and REDIS_HOST=redis."


def c_hello_probe(a):
    c = container(kget("deployment", "hello"), "hello") or {}
    hg = c.get("readinessProbe", {}).get("httpGet", {})
    ok = hg.get("path") == "/healthz" and str(hg.get("port")) == "8080"
    return ok, "Add a readinessProbe: httpGet path /healthz, port 8080."


def c_hello_resources(a):
    r = (container(kget("deployment", "hello"), "hello") or {}).get("resources", {})
    ok = "cpu" in r.get("requests", {}) and "memory" in r.get("requests", {}) and "memory" in r.get("limits", {})
    return ok, "Set requests (cpu and memory) and a memory limit on the hello container."


def c_service(a):
    svc, ep = kget("service", "hello"), kget("endpoints", "hello")
    ports = (svc or {}).get("spec", {}).get("ports", [])
    port_ok = any(p.get("port") == 80 and str(p.get("targetPort")) == "8080" for p in ports)
    addrs = sum(len(s.get("addresses", [])) for s in (ep or {}).get("subsets", []))
    if not port_ok:
        return False, "Service hello must listen on port 80 and send to targetPort 8080."
    return addrs == 3, f"Service hello has {addrs} ready endpoints, expected 3. Check its selector matches the pod labels."


def c_e2e(a):
    cmd = ["kubectl", "exec", "-n", NS, "deploy/hello", "--", "python", "-c", E2E_SCRIPT]
    results = []
    for _ in range(2):
        rc, out = run(cmd)
        try:
            results.append(json.loads(out.strip().splitlines()[-1]) if rc == 0 else None)
        except (ValueError, IndexError):
            results.append(None)
    x, y = results
    if not x or not y:
        return False, "Could not reach http://hello.shop.svc.cluster.local/ from inside the cluster."
    if x.get("greeting") != GREETING or x.get("version") != "1.1":
        return False, f"The app answered greeting='{x.get('greeting')}', version='{x.get('version')}'."
    if not isinstance(x.get("visits"), int) or y.get("visits") != x["visits"] + 1:
        return False, "The visit counter is not counting. Is REDIS_HOST=redis set and the redis Service working?"
    return True, ""


def c_broken_web(a):
    dep = kget("deployment", "broken-web", ns="debug")
    if dep is None:
        return False, "Don't delete broken-web in namespace debug: fix it."
    want = dep["spec"].get("replicas", 1)
    ready = dep.get("status", {}).get("readyReplicas", 0)
    return want >= 1 and ready == want, f"broken-web has {ready}/{want} Ready pods. Find why with kubectl describe."


def c_q1(a):
    v = a.get("q1_pod_status", "").replace(" ", "").lower()
    return v in ("imagepullbackoff", "errimagepull"), "What status did kubectl get pods show for broken-web?"


def c_q2(a):
    v = a.get("q2_bad_image", "").strip().lower()
    return v in ("nginx:1.27-alpien", "docker.io/library/nginx:1.27-alpien"), "Which image name was the Deployment trying to pull?"


CHECKS = [
    ("image_built", c_image_built),
    ("image_runs_as_non_root", c_image_non_root),
    ("container_hello_test_serving", c_container),
    ("namespace_shop", c_namespace),
    ("configmap_hello_config", c_configmap),
    ("redis_deployed", c_redis),
    ("hello_3_replicas_ready", c_hello_ready),
    ("hello_rolled_out_1_1", c_hello_version),
    ("hello_env_config", c_hello_env),
    ("hello_readiness_probe", c_hello_probe),
    ("hello_resources", c_hello_resources),
    ("service_hello_endpoints", c_service),
    ("end_to_end_with_redis", c_e2e),
    ("broken_web_fixed", c_broken_web),
    ("q1_pod_status", c_q1),
    ("q2_bad_image", c_q2),
]


def main():
    ap = argparse.ArgumentParser(description="Grade Lab 2")
    ap.add_argument("--answers", default=DEFAULT_ANSWERS)
    ap.add_argument("--json", action="store_true")
    args = ap.parse_args()
    if not MOCK_FILE and os.geteuid() != 0:
        print("GRADER ERROR: run with sudo (or use lab2-check).", file=sys.stderr)
        return 2
    answers = read_answers(args.answers)
    results = []
    for name, fn in CHECKS:
        try:
            ok, hint = fn(answers)
        except Exception as exc:
            ok, hint = False, f"check error: {exc}"
        results.append({"check": name, "passed": bool(ok), "hint": "" if ok else hint})
    passed = sum(r["passed"] for r in results)
    if args.json:
        print(json.dumps({"lab": "lab-02-containers-k8s", "passed": passed, "total": len(results),
                          "success": passed == len(results), "results": results}, indent=2))
    else:
        for r in results:
            print(f"[{'PASS' if r['passed'] else 'FAIL'}] {r['check']}" + (f"  -> {r['hint']}" if r["hint"] else ""))
        print(f"\nScore: {passed}/{len(results)}" + ("  Lab complete!" if passed == len(results) else ""))
    return 0 if passed == len(results) else 1


if __name__ == "__main__":
    sys.exit(main())
