"""Fault-injection test: kill a worker container in the middle of a batch.

Pass condition (from the proposal): all jobs reach a terminal state, every valid image ends in `done`,
PostgreSQL holds exactly N unique job IDs, and there are no duplicate result rows.

    python experiments/fault_injection.py
"""
import argparse
import json
import time

import requests

import common
import loadgen


def first_worker_container(compose_files):
    out = common.run(common.compose_cmd(compose_files) + ["ps", "-q", "worker"], capture=True).stdout
    ids = [line.strip() for line in out.splitlines() if line.strip()]
    if not ids:
        raise SystemExit("No running worker containers found.")
    return ids[0]


def redelivered(mgmt):
    """RabbitMQ's own counter of messages that were delivered again (stats refresh every ~5 s)."""
    time.sleep(7)
    try:
        r = requests.get(f"{mgmt}/api/queues/%2F/{common.QUEUE}", auth=common.MGMT_AUTH, timeout=10)
        return int(r.json().get("message_stats", {}).get("redeliver", 0))
    except Exception:  # noqa: BLE001
        return None


def main():
    p = argparse.ArgumentParser()
    p.add_argument("--workers", type=int, default=4)
    p.add_argument("--n", type=int, default=500)
    p.add_argument("--kill-at", type=float, default=0.2, help="kill when this fraction of jobs is finished")
    p.add_argument("--images", default=str(common.DATA / "batch500"))
    p.add_argument("--api", default=common.API)
    p.add_argument("--mgmt", default=common.MGMT)
    p.add_argument("--compose-file", "-f", action="append", default=[])
    args = p.parse_args()

    files = loadgen.list_images(args.images, args.n)
    common.wait_for_api(args.api)
    common.scale_workers(args.workers, args.compose_file)
    common.wait_for_consumers(args.workers, args.mgmt)
    common.admin_reset(args.api)
    common.set_cache(False, args.api)
    before = redelivered(args.mgmt) or 0   # baseline (reset does not clear RabbitMQ's counters)

    state = {"killed": False, "container": None, "finished_at_kill": None}

    def on_progress(done, total):
        print(f"\r  finished {done}/{total}", end="", flush=True)
        if not state["killed"] and done >= args.kill_at * total:
            state["container"] = first_worker_container(args.compose_file)
            state["finished_at_kill"] = done
            common.run(["docker", "kill", state["container"]])
            state["killed"] = True
            print(f"\n  >>> killed worker {state['container'][:12]} with {done}/{total} jobs finished")

    summary, _ = loadgen.run_batch(args.api, files, on_progress=on_progress)
    print()
    stats = common.get_stats(args.api)
    after = redelivered(args.mgmt)

    n = len(files)
    checks = {
        "a worker was killed while jobs were still pending": bool(state["killed"]) and state["finished_at_kill"] < n,
        "RabbitMQ redelivered the killed worker's job (counter went up)": after is not None and after > before,
        "all jobs reached a terminal state": summary["unfinished"] == 0 and summary["done"] + summary["failed"] == n,
        "every valid image ended in done": summary["done"] == n and summary["failed"] == 0,
        f"exactly {n} unique job IDs in PostgreSQL": stats["jobs_total"] == n and stats["jobs_distinct"] == n,
        "no duplicate result rows": stats["results_total"] == stats["results_distinct"] == summary["done"],
        "no 'done' job without a result": stats["done_without_result"] == 0,
    }
    result = {
        "n_jobs": n, "workers": args.workers, "killed_container": state["container"],
        "finished_when_killed": state["finished_at_kill"],
        "rabbitmq_redelivered_before": before, "rabbitmq_redelivered_after": after,
        "batch": summary, "db_stats": stats, "checks": checks, "passed": all(checks.values()),
    }
    common.RESULTS.mkdir(exist_ok=True)
    (common.RESULTS / "fault_injection.json").write_text(json.dumps(result, indent=2, default=str))

    print("\nChecks:")
    for name, ok in checks.items():
        print(f"  [{'PASS' if ok else 'FAIL'}] {name}")
    if after is not None:
        print(f"  RabbitMQ redelivered messages: {before} -> {after} (a redelivery is the retry of the killed job)")
    print("\nOVERALL:", "PASS" if result["passed"] else "FAIL", "- saved results/fault_injection.json")
    raise SystemExit(0 if result["passed"] else 1)


if __name__ == "__main__":
    main()
