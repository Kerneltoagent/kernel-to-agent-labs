# Lab 2 - Containerize an app and deploy it on Kubernetes

GPU Sysadmin + MLOps track, Level 0, Module 2 (Containers and Kubernetes Essentials). Free tier.

The learner writes a Dockerfile for a small Python app, runs it, deploys it with
Redis on a single-node k3s cluster, rolls out a new version, and fixes a broken
Deployment. The grader checks 16 things.

## Files

| Path | What it is |
| --- | --- |
| `lab.yaml` | Lab definition: e2-standard-2 VM with Docker + k3s, no internet, 3-hour limit |
| `setup.sh` | Runs as root on first boot: loads images, gives the learner docker/kubectl access, copies the app, plants `broken-web` |
| `app/app.py` | The app to containerize. Python standard library only; Redis visit counter over raw RESP |
| `grader/check.py` | Grader, 16 checks. Reads docker and kubectl JSON, calls the app from inside the cluster |
| `solution/` | Reference `Dockerfile` and `shop.yaml` (instructors only) |
| `tests/test_app.py` | Runs the app for real against a fake Redis |
| `tests/test_grader.py` | Runs the grader against mocked docker/kubectl output (solved, fresh, 4 typical mistakes) |

## Base image requirements (`platform-ubuntu-2404-k3s`)

- Ubuntu 24.04, Docker Engine, k3s (single node), `kubectl`, `curl`
- `/opt/lab2-images/python-3.12-slim.tar`, `redis-7-alpine.tar`, `nginx-1.27-alpine.tar`
  (create with `docker pull IMAGE && docker save IMAGE -o FILE.tar` when building the image)

## The 16 checks

1. `lab2/hello:1.0` built  2. image runs as non-root  3. container `hello-test` serves `/healthz` on host port 8080
4. namespace `shop`  5. ConfigMap `hello-config` with `GREETING=Hello from Lab 2`  6. `redis` Deployment ready + Service on 6379
7. `hello` 3/3 Ready  8. rolled out to `lab2/hello:1.1`  9. GREETING from configMapKeyRef, `REDIS_HOST=redis`
10. readiness probe `/healthz:8080`  11. CPU/memory requests + memory limit  12. Service `hello` 80->8080 with 3 endpoints
13. end to end: in-cluster request returns the greeting, version 1.1, and a counter that increments
14. `broken-web` (namespace `debug`) fixed and Ready  15-16. questions: `ImagePullBackOff`, `nginx:1.27-alpien`

## Key steps learners must discover

- Images built with Docker are not visible to k3s automatically. Import them:
  `docker save lab2/hello:1.0 | sudo k3s ctr images import -`
- Use a non-`latest` tag (or `imagePullPolicy: IfNotPresent`) so Kubernetes uses the local image.

## Test locally

```bash
python3 tests/test_app.py && python3 tests/test_grader.py
```
