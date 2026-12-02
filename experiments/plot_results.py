"""Turn results/*.csv|json into graphs (results/*.png) and tables (results/summary.md).

    python experiments/plot_results.py
"""
import csv
import json
import pathlib

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt  # noqa: E402
import numpy as np  # noqa: E402

ROOT = pathlib.Path(__file__).resolve().parents[1]
RES = ROOT / "results"
BLUE, ORANGE, GREY, INK = "#2f5fd0", "#e8772e", "#9aa4ba", "#1b2233"
plt.rcParams.update({"font.size": 12, "axes.spines.top": False, "axes.spines.right": False})


def read_csv(name):
    path = RES / name
    if not path.exists():
        return []
    with open(path) as f:
        return list(csv.DictReader(f))


def fnum(x):
    try:
        return float(x)
    except (TypeError, ValueError):
        return float("nan")


def group_by_workers(rows, key):
    groups = {}
    for r in rows:
        groups.setdefault(int(r["workers"]), []).append(fnum(r[key]))
    return {w: groups[w] for w in sorted(groups)}


def scaling_section(md, sfx="", label="500-image burst"):
    rows = read_csv(f"scaling{sfx}.csv")
    if not rows:
        md.append(f"## Scaling{sfx}\n\n_No results yet: run `python experiments/run_scaling.py`._\n")
        return
    thr = group_by_workers(rows, "throughput_img_s")
    p50 = group_by_workers(rows, "p50_ms")
    p95 = group_by_workers(rows, "p95_ms")
    cpu = group_by_workers(rows, "worker_cpu_pct")
    ws = list(thr)
    mean_thr = [np.nanmean(thr[w]) for w in ws]
    std_thr = [np.nanstd(thr[w]) for w in ws]
    base = mean_thr[0] / ws[0]
    ideal = [base * w for w in ws]
    speedup = [m / mean_thr[0] for m in mean_thr]
    efficiency = [m / (mean_thr[0] * w / ws[0]) for m, w in zip(mean_thr, ws)]

    fig, ax = plt.subplots(figsize=(7, 4.5))
    ax.bar([str(w) for w in ws], mean_thr, yerr=std_thr, color=BLUE, capsize=4, label="measured (mean ± sd)")
    ax.plot([str(w) for w in ws], ideal, color=ORANGE, marker="o", lw=2, label="ideal linear scaling")
    ax.set_xlabel("worker containers (1 vCPU each)")
    ax.set_ylabel("throughput (images / second)")
    ax.set_title("Throughput vs. number of workers")
    ax.legend()
    fig.tight_layout()
    fig.savefig(RES / f"scaling_throughput{sfx}.png", dpi=150)
    plt.close(fig)

    fig, ax = plt.subplots(figsize=(7, 4.5))
    ax.errorbar(ws, [np.nanmean(p50[w]) for w in ws], yerr=[np.nanstd(p50[w]) for w in ws], marker="o", color=BLUE, label="p50", capsize=3)
    ax.errorbar(ws, [np.nanmean(p95[w]) for w in ws], yerr=[np.nanstd(p95[w]) for w in ws], marker="s", color=ORANGE, label="p95", capsize=3)
    ax.set_xscale("log", base=2)
    ax.set_xticks(ws)
    ax.set_xticklabels([str(w) for w in ws])
    ax.set_xlabel("worker containers")
    ax.set_ylabel("end-to-end latency (ms)")
    ax.set_title("Latency of a burst of images vs. workers")
    ax.legend()
    fig.tight_layout()
    fig.savefig(RES / f"scaling_latency{sfx}.png", dpi=150)
    plt.close(fig)

    fig, ax = plt.subplots(figsize=(7, 4.5))
    ax.plot(ws, [e * 100 for e in efficiency], marker="o", color=BLUE, lw=2)
    ax.axhline(100, color=GREY, ls="--")
    ax.set_ylim(0, 110)
    ax.set_xlabel("worker containers")
    ax.set_ylabel("scaling efficiency (%)")
    ax.set_title("Efficiency = throughput / (workers x single-worker throughput)")
    fig.tight_layout()
    fig.savefig(RES / f"scaling_efficiency{sfx}.png", dpi=150)
    plt.close(fig)

    md.append(f"## Scaling ({label}, cache off)\n")
    md.append("| workers | throughput img/s (mean ± sd) | speedup | efficiency | p50 ms | p95 ms | worker CPU % |")
    md.append("|---|---|---|---|---|---|---|")
    for i, w in enumerate(ws):
        md.append(f"| {w} | {mean_thr[i]:.2f} ± {std_thr[i]:.2f} | {speedup[i]:.2f}x | {efficiency[i]*100:.0f}% | "
                  f"{np.nanmean(p50[w]):.0f} | {np.nanmean(p95[w]):.0f} | {np.nanmean(cpu[w]):.0f} |")
    md.append("")
    flat = next((w for w, e in zip(ws, efficiency) if w > ws[0] and e < 0.75), None)
    if flat:
        md.append(f"Scaling first drops below 75% efficiency at **{flat} workers**. "
                  "Use the CPU table below to see which service was busiest at that point.\n")
    else:
        md.append("Efficiency stayed at or above 75% for every tested worker count.\n")

    cpu_rows = read_csv(f"cpu_scaling{sfx}.csv")
    if cpu_rows:
        services = sorted({r["service"] for r in cpu_rows})
        by = {}
        for r in cpu_rows:
            by.setdefault((int(r["workers"]), r["service"]), []).append(fnum(r["avg_cpu_pct"]))
        md.append("Average CPU% per container (100% = one fully used vCPU):\n")
        md.append("| workers | " + " | ".join(services) + " |")
        md.append("|---|" + "---|" * len(services))
        for w in ws:
            cells = [f"{np.nanmean(by[(w, s)]):.0f}" if (w, s) in by else "-" for s in services]
            md.append(f"| {w} | " + " | ".join(cells) + " |")
        md.append("")
        fig, ax = plt.subplots(figsize=(8, 4.5))
        width = 0.8 / len(services)
        for j, s in enumerate(services):
            vals = [np.nanmean(by[(w, s)]) if (w, s) in by else 0 for w in ws]
            ax.bar(np.arange(len(ws)) + j * width, vals, width, label=s)
        ax.set_xticks(np.arange(len(ws)) + 0.4 - width / 2)
        ax.set_xticklabels([str(w) for w in ws])
        ax.set_xlabel("worker containers")
        ax.set_ylabel("avg CPU % per container")
        ax.set_title("Where the CPU goes")
        ax.legend(ncol=3, fontsize=9)
        fig.tight_layout()
        fig.savefig(RES / f"cpu_by_service{sfx}.png", dpi=150)
        plt.close(fig)


def cache_section(md):
    rows = read_csv("cache.csv")
    if not rows:
        md.append("## Caching\n\n_No results yet: run `python experiments/cache_experiment.py`._\n")
        return
    rows = {r["cache"]: r for r in rows}
    off, on = rows.get("off"), rows.get("on")
    if not (off and on):
        return
    fig, ax = plt.subplots(1, 2, figsize=(10, 4.2))
    labels = ["cache off", "cache on"]
    ax[0].bar(labels, [fnum(off["p50_ms"]), fnum(on["p50_ms"])], color=[GREY, BLUE], label="p50")
    ax[0].set_ylabel("p50 latency (ms)")
    ax[0].set_title("Latency")
    ax[1].bar(labels, [fnum(off["classified_by_workers"]), fnum(on["classified_by_workers"])], color=[GREY, BLUE])
    ax[1].set_ylabel("classifications run by workers")
    ax[1].set_title("Work done by workers")
    fig.tight_layout()
    fig.savefig(RES / "cache_effect.png", dpi=150)
    plt.close(fig)
    md.append("## Caching (hot set of repeated images)\n")
    md.append("| cache | requests | hit rate | classified by workers | throughput img/s | p50 ms | p95 ms | worker CPU % |")
    md.append("|---|---|---|---|---|---|---|---|")
    for r in (off, on):
        md.append(f"| {r['cache']} | {r['requests']} | {fnum(r['hit_rate'])*100:.0f}% | {r['classified_by_workers']} | "
                  f"{fnum(r['throughput_img_s']):.2f} | {fnum(r['p50_ms']):.0f} | {fnum(r['p95_ms']):.0f} | {r['worker_cpu_pct']} |")
    md.append("")


def fault_section(md):
    path = RES / "fault_injection.json"
    if not path.exists():
        md.append("## Fault injection\n\n_No results yet: run `python experiments/fault_injection.py`._\n")
        return
    d = json.loads(path.read_text())
    md.append("## Fault injection (worker killed mid-batch)\n")
    md.append(f"{d['workers']} workers, {d['n_jobs']} jobs; a worker was killed after "
              f"{d['finished_when_killed']} jobs had finished. RabbitMQ redelivered counter: "
              f"{d['rabbitmq_redelivered_before']} -> {d['rabbitmq_redelivered_after']}.\n")
    md.append("| check | result |\n|---|---|")
    for name, ok in d["checks"].items():
        md.append(f"| {name} | {'PASS' if ok else 'FAIL'} |")
    md.append(f"\n**Overall: {'PASS' if d['passed'] else 'FAIL'}**\n")


def accuracy_section(md):
    path = RES / "accuracy.json"
    if not path.exists():
        md.append("## Accuracy sanity check\n\n_No results yet: run `python experiments/accuracy_check.py`._\n")
        return
    d = json.loads(path.read_text())
    md.append("## Accuracy sanity check (Imagenette validation sample)\n")
    md.append(f"{d['n_evaluated']} images evaluated: **top-1 accuracy {d['top1_accuracy']*100:.1f}%**, "
              f"top-5 accuracy {d['top5_accuracy']*100:.1f}%.\n")
    md.append("| class | images | top-1 | top-5 |\n|---|---|---|---|")
    for c in d["per_class"].values():
        if c["n"]:
            md.append(f"| {c['name']} | {c['n']} | {c['top1']/c['n']*100:.0f}% | {c['top5']/c['n']*100:.0f}% |")
    md.append("")


def main():
    md = ["# Measured results\n", "_Generated by `experiments/plot_results.py` from the files in `results/`._\n"]
    scaling_section(md)
    if (RES / "scaling_long.csv").exists():
        scaling_section(md, "_long", "longer supplementary run")
    cache_section(md)
    fault_section(md)
    accuracy_section(md)
    (RES / "summary.md").write_text("\n".join(md))
    print("Wrote results/summary.md and PNG graphs in results/")


if __name__ == "__main__":
    main()
