# ~5-minute demo video: script and checklist

Record your screen with a voice-over (QuickTime on Mac, Zoom, or Loom). Have these windows ready:
a terminal in the project folder, a browser with http://localhost:8000/docs and http://localhost:15672, and `results/summary.md`.

| Time | Show | Say (in your own words) |
|---|---|---|
| 0:00–0:30 | Title + `docs/architecture.png` | What the service does, and that the focus is the system architecture, not the model |
| 0:30–1:15 | Terminal: `docker compose up -d --scale worker=2`, then `docker compose ps` | Seven components in containers; workers scale by replica count |
| 1:15–2:00 | Browser `/docs`: upload an image with `POST /jobs`, copy the job ID, `GET /jobs/{id}` | Immediate job ID, status moves queued → done, labels returned |
| 2:00–2:45 | `python experiments/loadgen.py --images data/batch500 --n 100` while showing RabbitMQ queue graph | Burst of images, queue drains as workers consume |
| 2:45–3:30 | `results/scaling_throughput.png` + CPU table | Throughput for 1/2/4/8 workers, where it flattens, which resource was the bottleneck |
| 3:30–4:15 | Run `python experiments/fault_injection.py --n 100` (or show its saved output) | Killed a worker mid-batch; job redelivered; 0 lost, 0 duplicates |
| 4:15–4:45 | `results/cache_effect.png` | Cache hit rate and latency change |
| 4:45–5:00 | Conclusion | What you learned, limits (one machine, small model), next steps |

Tips: do a dry run first; keep `--n 100` for anything shown live so it finishes quickly; mention the failures you hit and how you debugged them
(logs with `job_id=`, RabbitMQ UI, `docker stats`) because the proposal's debugging plan promises exactly that.
