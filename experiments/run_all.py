"""Run the whole project end to end on your machine.

    python experiments/run_all.py --quick     # ~10 minutes: 100 images, 1 and 2 workers, 1 repetition
    python experiments/run_all.py             # full proposal: 500 images, 1/2/4/8 workers, 3 repetitions

Steps: download data -> start the stack -> tests -> accuracy -> scaling -> fault injection -> caching -> graphs.
"""
import argparse
import subprocess
import sys

import common


def step(title, cmd, check=True):
    print(f"\n{'=' * 70}\n{title}\n{'=' * 70}", flush=True)
    result = subprocess.run(cmd, cwd=common.ROOT)
    if check and result.returncode != 0:
        raise SystemExit(f"Step failed: {title}")
    return result.returncode


def main():
    p = argparse.ArgumentParser()
    p.add_argument("--quick", action="store_true", help="small smoke-test version")
    p.add_argument("--skip-download", action="store_true")
    p.add_argument("--skip-build", action="store_true")
    args = p.parse_args()
    py = sys.executable
    exp = "experiments"

    if not args.skip_download:
        step("1. Download Imagenette and build the 500-image batch", [py, f"{exp}/download_data.py"])
    if not args.skip_build:
        step("2. Build and start the stack", ["docker", "compose", "up", "-d", "--build", "--scale", "worker=2"])
    common.wait_for_api()
    common.wait_for_consumers(2)

    step("3. Unit and integration tests", [py, "-m", "pytest", "-v"], check=False)
    step("4. Accuracy sanity check", [py, f"{exp}/accuracy_check.py"])

    n = "100" if args.quick else "500"
    workers = ["1", "2"] if args.quick else ["1", "2", "4", "8"]
    reps = "1" if args.quick else "3"
    step("5. Scaling experiment", [py, f"{exp}/run_scaling.py", "--n", n, "--reps", reps, "--workers", *workers])
    step("6. Fault injection", [py, f"{exp}/fault_injection.py", "--n", n, "--workers", "4" if not args.quick else "2"], check=False)
    step("7. Caching experiment", [py, f"{exp}/cache_experiment.py", "--requests", n])
    step("8. Graphs and summary", [py, f"{exp}/plot_results.py"])
    print("\nAll done. See results/summary.md and the PNG files in results/.")


if __name__ == "__main__":
    main()
