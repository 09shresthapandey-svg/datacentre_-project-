"""Caching experiment: submit the same images repeatedly, with the Redis result cache OFF and ON.

Workload: a hot set of K unique images is submitted once as a warm-up, then N requests are drawn at
random from that set. With the cache ON, repeats are answered by the API from Redis and never reach a
worker. We compare latency and how many classifications the workers had to run.

    python experiments/cache_experiment.py
"""
import argparse
import random

import common
import loadgen


def main():
    p = argparse.ArgumentParser()
    p.add_argument("--unique", type=int, default=20, help="size of the hot set of distinct images")
    p.add_argument("--requests", type=int, default=500)
    p.add_argument("--workers", type=int, default=2)
    p.add_argument("--images", default=str(common.DATA / "batch500"))
    p.add_argument("--api", default=common.API)
    p.add_argument("--mgmt", default=common.MGMT)
    p.add_argument("--compose-file", "-f", action="append", default=[])
    p.add_argument("--no-cpu", action="store_true")
    args = p.parse_args()

    hot = loadgen.list_images(args.images, args.unique, seed=7)
    rng = random.Random(123)
    workload = [rng.choice(hot) for _ in range(args.requests)]

    common.wait_for_api(args.api)
    common.scale_workers(args.workers, args.compose_file)
    common.wait_for_consumers(args.workers, args.mgmt)

    for mode in ("off", "on"):
        print(f"\n=== cache {mode.upper()} ===")
        common.admin_reset(args.api)
        common.set_cache(mode == "on", args.api)
        print("  warm-up (each distinct image once)")
        loadgen.run_batch(args.api, hot)
        before = common.get_stats(args.api)

        sampler = None
        if not args.no_cpu:
            sampler = common.CpuSampler()
            sampler.start()
        print(f"  measured phase: {args.requests} requests drawn from {args.unique} distinct images")
        summary, _ = loadgen.run_batch(args.api, workload)
        cpu = {}
        if sampler:
            sampler.stop()
            cpu = sampler.averages()
        after = common.get_stats(args.api)

        hits = after["cached_jobs"] - before["cached_jobs"]
        row = {
            "cache": mode, "requests": args.requests, "distinct_images": args.unique, "workers": args.workers,
            **summary, "cache_hits": hits, "hit_rate": round(hits / args.requests, 3),
            "classified_by_workers": args.requests - hits,
            "worker_cpu_pct": round(cpu.get("worker", float("nan")), 1),
        }
        loadgen.append_csv(common.RESULTS / "cache.csv", row)
        print(f"  hit rate {row['hit_rate']:.0%}, classified by workers: {row['classified_by_workers']}, "
              f"{summary['throughput_img_s']} img/s, p50 {summary['p50_ms']} ms, p95 {summary['p95_ms']} ms")

    common.set_cache(True, args.api)  # leave the service in its normal state
    print("\nSaved results/cache.csv. Next: python experiments/plot_results.py")


if __name__ == "__main__":
    main()
