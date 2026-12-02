"""Load generator: submits a batch of images, polls until every job is finished, reports
throughput and latency.

    python experiments/loadgen.py --images data/batch500 --n 500

Latency is measured two ways:
  * client latency  = from the moment the client starts the POST until the client SEES the job in a
                      terminal state (includes time waiting in the queue, so it is end-to-end under a burst).
                      It is rounded up to the polling interval (default 0.2 s).
  * server latency  = created_at to finished_at, both stamped by PostgreSQL (no polling error).
"""
import argparse
import csv
import json
import pathlib
import random
import threading
import time
from concurrent.futures import ThreadPoolExecutor

import numpy as np
import requests

TERMINAL = ("done", "failed")
IMAGE_EXT = (".jpg", ".jpeg", ".png", ".bmp", ".webp")


def list_images(folder, n=None, seed=42):
    files = sorted(p for p in pathlib.Path(folder).iterdir() if p.suffix.lower() in IMAGE_EXT)
    if not files:
        raise SystemExit(f"No images found in {folder}. Run: python experiments/download_data.py")
    if n is None or n == len(files):
        return files
    rng = random.Random(seed)
    if n < len(files):
        return rng.sample(files, n)
    return [files[i % len(files)] for i in range(n)]


_local = threading.local()


def _session():
    if not hasattr(_local, "s"):
        _local.s = requests.Session()
    return _local.s


def _submit(api, idx, path):
    data = pathlib.Path(path).read_bytes()
    t0 = time.monotonic()
    last_error = None
    for attempt in range(4):                       # a transient 5xx should not silently drop an image
        try:
            r = _session().post(f"{api}/jobs", files={"file": (pathlib.Path(path).name, data, "image/jpeg")}, timeout=60)
            body = r.json() if r.content else {}
            if r.status_code in (200, 202) and body.get("job_id"):
                return {"idx": idx, "file": str(path), "t_submit": t0, "job_id": body["job_id"],
                        "cached": body.get("cached", False), "error": None, "retries": attempt}
            last_error = f"HTTP {r.status_code}"
        except requests.RequestException as exc:
            last_error = str(exc)
        time.sleep(0.2 * (attempt + 1))
    return {"idx": idx, "file": str(path), "t_submit": t0, "job_id": None, "error": last_error, "retries": 3}


def _poll_one(api, rec):
    try:
        r = _session().get(f"{api}/jobs/{rec['job_id']}", timeout=30)
        if r.status_code == 200:
            return rec, r.json(), time.monotonic()
    except requests.RequestException:
        pass
    return rec, None, None


def run_batch(api, files, concurrency=32, poll=0.2, timeout=3600, on_progress=None):
    """Submit every file as fast as possible, then poll until all jobs are terminal.
    Returns (summary dict, list of per-job records)."""
    t_start = time.monotonic()
    with ThreadPoolExecutor(max_workers=concurrency) as pool:
        records = list(pool.map(lambda a: _submit(api, *a), enumerate(files)))
    t_submitted = time.monotonic()

    pending = {r["idx"]: r for r in records if r.get("job_id")}
    deadline = time.monotonic() + timeout
    with ThreadPoolExecutor(max_workers=concurrency) as pool:
        while pending and time.monotonic() < deadline:
            sweep_start = time.monotonic()
            for rec, body, t_seen in pool.map(lambda r: _poll_one(api, r), list(pending.values())):
                if body and body.get("status") in TERMINAL:
                    rec["t_done"] = t_seen
                    rec["status"] = body["status"]
                    rec["server_latency_ms"] = body.get("latency_ms")
                    rec["labels"] = body.get("labels")
                    rec["worker"] = body.get("worker")
                    rec["cached"] = body.get("cached", rec.get("cached", False))
                    rec["error"] = body.get("error")
                    pending.pop(rec["idx"], None)
            if on_progress:
                on_progress(len(records) - len(pending), len(records))
            if pending:
                time.sleep(max(0.0, poll - (time.monotonic() - sweep_start)))
    return summarize(records, t_start, t_submitted), records


def summarize(records, t_start, t_submitted=None):
    n = len(records)
    done = [r for r in records if r.get("status") == "done"]
    failed = [r for r in records if r.get("status") == "failed"]
    unfinished = [r for r in records if r.get("status") not in TERMINAL]
    finished = [r for r in records if "t_done" in r]
    wall = (max(r["t_done"] for r in finished) - t_start) if finished else float("nan")
    client_ms = [(r["t_done"] - r["t_submit"]) * 1000 for r in done]
    server_ms = [r["server_latency_ms"] for r in done if r.get("server_latency_ms") is not None]

    def pct(values, q):
        return float(np.percentile(values, q)) if values else float("nan")

    return {
        "n_jobs": n, "done": len(done), "failed": len(failed), "unfinished": len(unfinished),
        "submit_errors": sum(1 for r in records if not r.get("job_id")),
        "submit_retries": sum(r.get("retries", 0) for r in records),
        "cached_jobs": sum(1 for r in records if r.get("cached")),
        "wall_s": round(wall, 3),
        "submit_s": round((t_submitted - t_start), 3) if t_submitted else None,
        "throughput_img_s": round(len(done) / wall, 3) if finished and wall > 0 else float("nan"),
        "p50_ms": round(pct(client_ms, 50), 1), "p95_ms": round(pct(client_ms, 95), 1),
        "server_p50_ms": round(pct(server_ms, 50), 1), "server_p95_ms": round(pct(server_ms, 95), 1),
    }


def append_csv(path, row):
    path = pathlib.Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    new = not path.exists()
    with open(path, "a", newline="") as f:
        w = csv.DictWriter(f, fieldnames=list(row.keys()))
        if new:
            w.writeheader()
        w.writerow(row)


def main():
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--api", default="http://localhost:8000")
    p.add_argument("--images", default="data/batch500")
    p.add_argument("--n", type=int, default=500)
    p.add_argument("--concurrency", type=int, default=32)
    p.add_argument("--poll", type=float, default=0.2)
    p.add_argument("--csv", help="append the summary row to this CSV file")
    p.add_argument("--label", action="append", default=[], help="extra column, e.g. --label workers=4")
    args = p.parse_args()

    files = list_images(args.images, args.n)
    summary, _ = run_batch(args.api, files, args.concurrency, args.poll,
                           on_progress=lambda d, t: print(f"\r  finished {d}/{t}", end="", flush=True))
    print()
    row = dict(kv.split("=", 1) for kv in args.label)
    row.update(summary)
    print(json.dumps(row, indent=2))
    if args.csv:
        append_csv(args.csv, row)


if __name__ == "__main__":
    main()
