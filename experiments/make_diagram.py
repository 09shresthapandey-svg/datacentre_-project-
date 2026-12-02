"""Draw docs/architecture.png (Figure 1 of the proposal)."""
import pathlib

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt  # noqa: E402
from matplotlib.patches import FancyArrowPatch, FancyBboxPatch  # noqa: E402

OUT = pathlib.Path(__file__).resolve().parents[1] / "docs" / "architecture.png"
fig, ax = plt.subplots(figsize=(12, 7.2))
ax.set_xlim(0, 120)
ax.set_ylim(0, 72)
ax.axis("off")


def box(x, y, w, h, title, sub, fc, tc="white"):
    ax.add_patch(FancyBboxPatch((x, y), w, h, boxstyle="round,pad=0.3,rounding_size=1.2", fc=fc, ec="none"))
    ax.text(x + w / 2, y + h * 0.62, title, ha="center", va="center", color=tc, fontsize=13, weight="bold")
    ax.text(x + w / 2, y + h * 0.28, sub, ha="center", va="center", color=tc, fontsize=9.5)


def arrow(p1, p2, label, lp, color="#1b2233", rad=0.0):
    ax.add_patch(FancyArrowPatch(p1, p2, arrowstyle="-|>", mutation_scale=14, lw=1.6, color=color,
                                 connectionstyle=f"arc3,rad={rad}"))
    ax.text(lp[0], lp[1], label, ha="center", va="center", fontsize=9.5, color=color,
            bbox=dict(fc="white", ec="none", pad=1.2))


BLUE, DARK, ORANGE, GREY = "#2f5fd0", "#1b2233", "#e8772e", "#5b6a8c"
box(4, 58, 26, 10, "Client", "user / load generator", GREY)
box(48, 58, 26, 10, "REST API", "FastAPI + Uvicorn", BLUE)
box(92, 58, 26, 10, "MinIO", "S3-compatible image store", DARK)
box(48, 36, 26, 10, "RabbitMQ", "durable queue, manual ack", ORANGE, "#1b2233")
box(4, 36, 26, 10, "Redis", "job status + result cache", DARK)
box(96, 36, 22, 10, "PostgreSQL", "jobs + labels (durable)", DARK)
for i, x in enumerate((8, 38, 68)):
    box(x, 6, 24, 11, f"Worker {i + 1}" if i < 2 else "Worker N", "MobileNetV2 (CPU)", BLUE)
ax.text(40, 1.5, "workers are scaled to 1, 2, 4 and 8 replicas, one vCPU each", ha="center", fontsize=10, color=GREY)

arrow((30, 64), (48, 64), "1 POST /jobs", (39, 66.2))
arrow((48, 61), (30, 61), "8 GET /jobs/{id}", (39, 58.4))
arrow((74, 64), (92, 64), "2 store image", (83, 66.2))
arrow((61, 58), (61, 46), "3 publish job", (68, 52))
arrow((50, 58), (20, 46), "3 status = queued", (28, 53), rad=0.12)
arrow((55, 36), (48, 17), "4 consume job", (42, 27))
arrow((68, 17), (68, 36), "7 ack", (72, 27), color=ORANGE)
arrow((94, 58), (86, 17), "5 fetch image", (91, 27), color=GREY)
arrow((88, 14), (106, 36), "6 write labels", (104, 27), rad=-0.1)
arrow((14, 17), (14, 36), "6 status = done", (14, 27))
ax.text(60, 70.5, "Scalable Image Classification Service", ha="center", fontsize=15, weight="bold", color=DARK)
OUT.parent.mkdir(exist_ok=True)
fig.savefig(OUT, dpi=150, bbox_inches="tight")
print("wrote", OUT)
