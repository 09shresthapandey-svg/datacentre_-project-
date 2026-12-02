"""Scaling experiment: throughput and latency with 1, 2, 4 and 8 worker containers.

    python experiments/run_scaling.py                      # 1,2,4,8 workers x 3 repetitions x 500 images
    python experiments/run_scaling.py --workers 1 2 --reps 1 --n 100     # quick smoke test
    python experiments/run_scaling.py --n 2000 --reps 1 --suffix _long   # longer run: steadier CPU numbers

Result: results/scaling.csv (one row per run) and results/cpu_scaling.csv (average CPU per service).
The result cache is switched OFF so every job really reaches a worker.
"""
import argparse

import common
import loadgen


def main():
    p = argparse.ArgumentParser()
    p.add_argument("--workers", type=int, nargs="+", default=[1, 2, 4, 8])
    p.add_argument("--reps", type=int, default=3)
    p.add_argument("--n", type=int, default=500)
    p.add_argument("--images", default=str(common.DATA / "batch500"))
    p.add_argument("--api", default=common.API)
    p.add_argument("--mgmt", default=common.MGMT)
    p.add_argument("--compose-file", "-f", action="append", default=[],
                   help="compose file(s) to scale workers with (default: docker-compose.yml)")
    p.add_argument("--suffix", default="", help="e.g. _long writes scaling_long.csv instead of scaling.csv")
    p.add_argument("--no-cpu", action="store_true", help="do not sample docker stats (e.g. remote API)")
    args = p.parse_args()

    files = loadgen.list_images(args.images, args.n)
    common.wait_for_api(args.api)

    for w in args.workers:
        print(f"\n=== {w} worker(s) ===")
        common.scale_workers(w, args.compose_file)
        common.wait_for_consumers(w, args.mgmt)
        for rep in range(1, args.reps + 1):
            common.admin_reset(args.api)
            common.set_cache(False, args.api)
            sampler = None
            if not args.no_cpu:
                sampler = common.CpuSampler()
                sampler.start()
            print(f"  run {rep}/{args.reps}")
            summary, _ = loadgen.run_batch(
                args.api, files, on_progress=lambda d, t: print(f"\r    finished {d}/{t}", end="", flush=True))
            print()
            cpu = {}
            if sampler:
                sampler.stop()
                cpu = sampler.averages()
            row = {"workers": w, "rep": rep, **summary,
                   "worker_cpu_pct": round(cpu.get("worker", float("nan")), 1)}
            loadgen.append_csv(common.RESULTS / f"scaling{args.suffix}.csv", row)
            for service, pct in cpu.items():
                loadgen.append_csv(common.RESULTS / f"cpu_scaling{args.suffix}.csv",
                                   {"workers": w, "rep": rep, "service": service, "avg_cpu_pct": round(pct, 1)})
            print(f"    {summary['done']}/{summary['n_jobs']} done, {summary['failed']} failed, "
                  f"{summary['throughput_img_s']} img/s, p50 {summary['p50_ms']} ms, p95 {summary['p95_ms']} ms")
    print("\nSaved results/scaling.csv. Next: python experiments/plot_results.py")


if __name__ == "__main__":
    main()
