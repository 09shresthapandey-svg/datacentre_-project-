"""Helpers shared by the experiment scripts (these run on YOUR machine, not in a container)."""
import os
import pathlib
import re
import subprocess
import threading
import time

import requests

ROOT = pathlib.Path(__file__).resolve().parents[1]
DATA = ROOT / "data"
RESULTS = ROOT / "results"

API = os.environ.get("API_URL", "http://localhost:8000")
MGMT = os.environ.get("RABBITMQ_MGMT_URL", "http://localhost:15672")
MGMT_AUTH = (os.environ.get("RABBITMQ_USER", "rabbit"), os.environ.get("RABBITMQ_PASSWORD", "rabbit"))
QUEUE = "classify_jobs"
PROJECT_PREFIX = "imgservice-"


# ---- docker compose ---------------------------------------------------------------
def compose_cmd(compose_files=None):
    cmd = ["docker", "compose"]
    for f in compose_files or []:
        cmd += ["-f", f]
    return cmd


def run(cmd, check=True, capture=False):
    print("  $", " ".join(cmd), flush=True)
    return subprocess.run(cmd, cwd=ROOT, check=check, text=True,
                          stdout=subprocess.PIPE if capture else None,
                          stderr=subprocess.STDOUT if capture else None)


def scale_workers(n, compose_files=None):
    run(compose_cmd(compose_files) + ["up", "-d", "--scale", f"worker={n}", "--no-recreate"])


# ---- waiting for the service ----------------------------------------------------------
def wait_for_api(api=API, timeout=300):
    deadline = time.time() + timeout
    while time.time() < deadline:
        try:
            if requests.get(f"{api}/health", timeout=3).status_code == 200:
                return
        except requests.RequestException:
            pass
        time.sleep(2)
    raise SystemExit(f"API at {api} did not become healthy within {timeout}s. Is `docker compose up -d` running?")


def consumer_count(mgmt=MGMT):
    try:
        r = requests.get(f"{mgmt}/api/queues/%2F/{QUEUE}", auth=MGMT_AUTH, timeout=5)
        if r.status_code == 200:
            return int(r.json().get("consumers", 0))
    except requests.RequestException:
        pass
    return 0


def wait_for_consumers(n, mgmt=MGMT, timeout=300):
    """Workers load the model before they start consuming, so wait until all n are attached."""
    deadline = time.time() + timeout
    while time.time() < deadline:
        if consumer_count(mgmt) >= n:
            return
        time.sleep(2)
    raise SystemExit(f"Only {consumer_count(mgmt)} of {n} workers attached to the queue after {timeout}s. "
                     f"Check `docker compose logs worker`.")


def admin_reset(api=API):
    requests.post(f"{api}/admin/reset", timeout=180).raise_for_status()


def set_cache(enabled, api=API):
    requests.post(f"{api}/admin/cache", params={"enabled": str(bool(enabled)).lower()}, timeout=30).raise_for_status()


def get_stats(api=API):
    r = requests.get(f"{api}/stats", timeout=30)
    r.raise_for_status()
    return r.json()


# ---- CPU sampling (docker stats) ----------------------------------------------------------
class CpuSampler(threading.Thread):
    """Streams `docker stats` (about one sample per second) while an experiment runs. The result tells you
    which service is busiest, which is how the scaling bottleneck is identified."""

    _ANSI = re.compile(r"\x1b\[[0-9;?]*[A-Za-z]")

    def __init__(self):
        super().__init__(daemon=True)
        self._stop_event = threading.Event()
        self._proc = None
        self.samples = []   # (service, container, cpu_percent)

    def run(self):
        try:
            self._proc = subprocess.Popen(
                ["docker", "stats", "--format", "{{.Name}}|{{.CPUPerc}}"],
                stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, text=True, bufsize=1)
        except Exception:  # noqa: BLE001
            return
        for line in self._proc.stdout:
            if self._stop_event.is_set():
                break
            name, _, pct = self._ANSI.sub("", line).strip().partition("|")
            if not name.startswith(PROJECT_PREFIX):
                continue
            service = name[len(PROJECT_PREFIX):].rsplit("-", 1)[0]
            try:
                self.samples.append((service, name, float(pct.strip().rstrip("%"))))
            except ValueError:
                pass

    def stop(self):
        self._stop_event.set()
        if self._proc is not None:
            try:
                self._proc.terminate()
            except Exception:  # noqa: BLE001
                pass
        self.join(timeout=10)

    def averages(self):
        """Average CPU% per container, per service (100% = one fully used vCPU)."""
        per_service = {}
        for service, _, pct in self.samples:
            per_service.setdefault(service, []).append(pct)
        return {s: sum(v) / len(v) for s, v in per_service.items()}
