# Kernel to Agent - practice labs (Labs 1, 2 and 12)

Practice copies of the three CPU-only labs from the Kernel to Agent GPU Sysadmin + MLOps
course. Set them up on your own throwaway Ubuntu 24.04 VM, without waiting for a
course lab slot.

| Lab | Title | VM size | Setup time |
| --- | --- | --- | --- |
| 1 | Harden a server and automate a health check | 2 vCPU, 4 GB RAM, 20 GB disk | ~2 min |
| 2 | Containerize an app and deploy it on Kubernetes | 2 vCPU, 8 GB RAM, 30 GB disk | ~5-10 min |
| 12 | Run an incident on a multi-tenant GPU platform | 4 vCPU, 16 GB RAM, 30 GB disk | ~5 min |

## Quick start

```bash
sudo apt-get update && sudo apt-get install -y git
git clone https://github.com/YOUR-ORG/kernel-to-agent-labs.git    # or the GitLab URL
cd kernel-to-agent-labs
sudo ./practice.sh 1          # or 2, or 12
sudo -iu learner
cd ~/lab1
lab1-check
```

## Rules

- One lab per VM, on a new VM. The labs plant real security problems on purpose.
- To start a lab over, delete the VM and create a new one.
- Labs 3-11 need NVIDIA GPUs and run on course lab VMs: request them through the course lab form.
- The step-by-step guide is in the course: "Set Up Your Own Practice Lab".

## What's in here

| Path | What it is |
| --- | --- |
| `practice.sh` | Installs what a lab needs, creates the `learner` user, runs the lab's `setup.sh` |
| `labs/lab-NN-*/setup.sh` | The lab's own setup, the same script the course lab VMs run |
| `labs/lab-NN-*/grader/` | The checker behind `labN-check` |
| `images/` | Install steps shared with the course's VM images (Docker, k3s, Prometheus) |
