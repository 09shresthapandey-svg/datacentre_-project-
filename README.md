# Scalable Image Classification Service

**CSCI 4253/5253 Datacenter Scale Computing — individual project by Shrestha Pandey**

A cloud-style service that accepts uploaded images through a REST API and labels what they contain.
A client uploads an image, immediately receives a **job ID**, and can later query the job to get its
**status** and **labels**. The classifier is a pretrained MobileNetV2; the project is about the
**datacenter architecture** around it: queues, storage, caching, scaling and fault tolerance.

![architecture](docs/architecture.png)

## Components (7 datacenter building blocks)

| Component | Choice | Role |
|---|---|---|
| REST API / RPC | FastAPI + Uvicorn (Docker) | `POST /jobs` returns a job ID right away; `GET /jobs/{id}` returns status and labels |
| Message queue | RabbitMQ (durable queue, manual acks, prefetch 1) | Shares work between workers; redelivers a job if its worker dies before acking |
| Object storage | MinIO (S3 API via boto3) | Stores uploaded images so queue messages stay tiny |
| Key-value store | Redis | Job status lookups and a result cache keyed by the image's SHA-256 |
| Database | PostgreSQL | Durable jobs and labels; results keyed by job ID so a redelivery cannot create a duplicate |
| Containers | Docker + Docker Compose | Everything is containerized; workers scale by replica count |
| Encoding | JSON | Queue messages and API responses |
| ML model | Pretrained MobileNetV2 (ImageNet), PyTorch, CPU only | The AI component inside each worker (no training) |

### How one job flows (numbers match the diagram)

1. Client sends `POST /jobs` with an image.
2. API hashes the image (SHA-256), stores it in MinIO and creates a durable job row in PostgreSQL. If Redis already holds a cached result for that hash, the job is completed immediately (caching experiment).
3. Otherwise the API sets status `queued` in Redis, publishes a small JSON message (job ID, object key, hash) to RabbitMQ and returns the job ID. Uploads never wait for classification.
4. A worker takes one message at a time (prefetch 1) and marks the job `processing`.
5. The worker downloads the image from MinIO.
6. The worker runs MobileNetV2, writes the labels to PostgreSQL (`INSERT ... ON CONFLICT DO NOTHING`, keyed by job ID), sets `done` in Redis and fills the cache.
7. The worker **acks the message only after the database write succeeded**. If it is killed first, RabbitMQ redelivers the job to another worker. A corrupt image is caught and the job is marked `failed`.
8. The client polls `GET /jobs/{id}`: status from Redis, labels from PostgreSQL.

---

## Quick start (about 10 minutes the first time)

**You need:** Docker Desktop (running) and Python 3.10+. For the 8-worker experiment give Docker Desktop
at least **8 CPUs and 8 GB RAM** (Docker Desktop → Settings → Resources).

```bash
# 1. get the code
git clone https://github.com/09shresthapandey-svg/datacentre_-project-.git image-service
cd image-service

# 2. start the whole stack with 2 workers (first build downloads PyTorch, ~5 min)
docker compose up -d --build --scale worker=2

# 3. check it is alive
curl http://localhost:8000/health          # {"status":"ok"}
```

Open the interactive API docs at **http://localhost:8000/docs**, the RabbitMQ UI at
**http://localhost:15672** (user `rabbit`, password `rabbit`) and the MinIO console at
**http://localhost:9001** (`minioadmin` / `minioadmin123`).

### Try it by hand

```bash
# upload an image -> immediate job ID
curl -F "file=@some_photo.jpg" http://localhost:8000/jobs
# {"job_id":"3f2c...","status":"queued","cached":false}

# ask for the result (repeat until status is "done")
curl http://localhost:8000/jobs/3f2c...
# {"job_id":"3f2c...","status":"done","labels":[{"label":"church","class_id":497,"score":0.93}, ...],
#  "cached":false,"worker":"a1b2c3","latency_ms":412.0,"error":null}
```

Job states: `queued` → `processing` → `done` or `failed` (a failed job carries an `error` message).
Other endpoints: `GET /stats` (counts, queue depth), `POST /admin/reset`, `POST /admin/cache?enabled=true|false` (used by the experiments).

### Look inside while it runs

```bash
docker compose logs -f worker              # every log line contains job_id=... so one job can be traced
docker compose exec postgres psql -U imguser -d imgservice -c "select status, count(*) from jobs group by status;"
docker compose exec redis redis-cli keys '*'
docker stats                               # CPU/memory of every container
```

---

## Run the tests

```bash
python3 -m venv .venv && source .venv/bin/activate        # Windows: .venv\Scripts\activate
pip install -r requirements-dev.txt
python experiments/download_data.py                       # Imagenette sample (~100 MB), builds data/batch500
pytest -v
```

| Test file | What it checks | Needs the stack? |
|---|---|---|
| `tests/test_model.py` | model wrapper on known images, corrupt-image error (skipped if PyTorch is not installed on your host) | no |
| `tests/test_service.py`, `tests/test_api.py` | API endpoints, caching logic, error codes (in-memory fakes) | no |
| `tests/test_worker.py` | worker logic, corrupt image → `failed`, **redelivery never duplicates a result** | no |
| `tests/test_loadgen.py` | load-generator metrics and the accuracy calculation | no |
| `tests/test_integration.py` | submits 20 images and checks every job reaches `done` with labels; corrupt image; 404; cache hit | **yes** (auto-skipped if the stack is down) |

---

## Run the experiments

Everything below writes into `results/`. The easiest way is one command:

```bash
python experiments/run_all.py --quick     # ~10 min smoke test: 100 images, 1 and 2 workers
python experiments/run_all.py             # the full proposal: 500 images, 1/2/4/8 workers x 3 repetitions
```

Or run the pieces one by one:

| Goal | Command | Output |
|---|---|---|
| Data for tests and load | `python experiments/download_data.py` | `data/batch500/` (500 labeled validation images, 50 per class) |
| **Accuracy sanity check** (top-1 of the deployed pipeline) | `python experiments/accuracy_check.py` | `results/accuracy.json` |
| **Scaling** with 1, 2, 4, 8 workers (3 runs each, 500-image burst, cache off) | `python experiments/run_scaling.py` | `results/scaling.csv`, `results/cpu_scaling.csv` |
| **Fault tolerance** (kills a worker mid-batch) | `python experiments/fault_injection.py` | `results/fault_injection.json` (prints PASS/FAIL) |
| **Caching** (same images repeated, cache off vs on) | `python experiments/cache_experiment.py` | `results/cache.csv` |
| Graphs + tables | `python experiments/plot_results.py` | `results/*.png`, `results/summary.md` |

What each experiment measures:

* **Scaling** — all 500 images are submitted at once, then polled until every job is terminal.
  Reports throughput (images/s), p50/p95 end-to-end latency, and the average CPU of every container
  (`docker stats`), so you can see which component saturates first. Each worker is limited to one vCPU (`cpus: 1.0` in `docker-compose.yml`).
* **Fault injection** — kills a worker with `docker kill` once 20% of the jobs are finished, then checks:
  all jobs terminal, every valid image `done`, exactly N unique job IDs in PostgreSQL, no duplicate result rows,
  and reads RabbitMQ's own *redelivered* counter as proof that the killed worker's job was retried.
  (Docker restarts the killed container because of `restart: unless-stopped`; the test still passes because the other workers finish the batch.)
* **Caching** — a hot set of 20 distinct images is submitted once (warm-up), then 500 random requests from that set
  are sent with the cache **off** and **on**. Compares latency, how many classifications the workers had to run, and worker CPU.
* **Accuracy** — Imagenette's 10 classes are 10 of the 1000 ImageNet classes, so the top-1 prediction must equal the true ImageNet class id.
  This only verifies that the model is integrated correctly; improving accuracy is not a goal.

> **Interpreting scaling:** the workers share one machine, so throughput grows with the worker count only until the machine
> runs out of cores or a shared service (RabbitMQ, PostgreSQL, the API) becomes the bottleneck. The CPU table in
> `results/summary.md` shows which service is busiest. The measured results and their analysis are in `docs/REPORT.md`.

---

## Cloud deployment (Google Cloud Compute Engine, or AWS)

> All experiments in this project were run on a single laptop (see `docs/REPORT.md`). The two-VM layout below was not tested.

The whole stack runs on one VM with the same `docker-compose.yml`. For the two-VM layout from the proposal:

**Control VM** (e.g. `e2-standard-4`, runs API, RabbitMQ, Redis, PostgreSQL, MinIO):

```bash
git clone https://github.com/09shresthapandey-svg/datacentre_-project-.git image-service && cd image-service
docker compose -f docker-compose.yml -f docker-compose.control.yml up -d --build rabbitmq redis postgres minio api
```

**Worker VM** (e.g. `e2-standard-8`, runs 1–8 workers, 1 vCPU each):

```bash
git clone https://github.com/09shresthapandey-svg/datacentre_-project-.git image-service && cd image-service
export CONTROL_HOST=<control VM INTERNAL IP>
docker compose -f docker-compose.worker-vm.yml up -d --build --scale worker=4
```

Firewall: allow TCP 8000 (API) and 15672 (RabbitMQ UI) from your own IP only, and ports 5672, 6379, 5432, 9000
**only from the worker VM's internal IP**. Never expose Redis or PostgreSQL to the internet.

Run the experiments from the worker VM (or any machine) against the control VM:

```bash
export API_URL=http://<control VM IP>:8000 RABBITMQ_MGMT_URL=http://<control VM IP>:15672
python experiments/run_scaling.py -f docker-compose.worker-vm.yml --api $API_URL --mgmt $RABBITMQ_MGMT_URL
python experiments/fault_injection.py -f docker-compose.worker-vm.yml --api $API_URL --mgmt $RABBITMQ_MGMT_URL
```

(`docker stats` only sees containers on the machine where the script runs, so CPU columns for the control services will be empty. Check them on the control VM with `docker stats`.)
**Stop or delete the VMs when finished to avoid charges.** If credits are limited, the same experiments run fine on one multi-core laptop.

---

## Repository layout

```
docker-compose.yml            whole stack (API, workers, RabbitMQ, Redis, PostgreSQL, MinIO)
docker-compose.control.yml    cloud control VM override (publishes infra ports)
docker-compose.worker-vm.yml  cloud worker VM (workers only)
services/
  common/   config, PostgreSQL store, Redis cache, MinIO client, RabbitMQ helpers
  api/      FastAPI app (main.py) and its logic (service.py)
  worker/   queue consumer (main.py), per-job logic (processor.py), MobileNetV2 wrapper (model.py)
experiments/  data download, load generator, scaling / fault / cache / accuracy scripts, plots
tests/        pytest suite
docs/         architecture.png, REPORT.md (final report)
results/      measured data, graphs and summary.md (filled by the experiment scripts)
```

## Design decisions

* **At-least-once delivery + idempotent writes = effectively-once results.** The worker acks only after the
  database write, so a crash never loses a job; the `results.job_id` primary key plus `ON CONFLICT DO NOTHING`
  means a redelivery cannot create a second row. A redelivery that finds the job already `done` is skipped entirely.
* **Prefetch 1** gives fair sharing between workers (a slow job does not hold a backlog hostage).
* **Images live in MinIO, not in the queue**, so messages stay a few hundred bytes.
* **Status in Redis, truth in PostgreSQL.** Polling a pending job only touches Redis; once a job is terminal the answer comes from PostgreSQL.
* **Transient infrastructure errors** (database/storage hiccup) requeue the job up to 5 attempts; a **corrupt image** is a permanent per-job failure (`failed`, message acked).
* **Known limitation:** if the API crashes between creating the job row and publishing the message, the job stays `queued`
  (a production system would add a sweeper that re-publishes stale queued jobs). Passwords in the compose files are development defaults.

## Troubleshooting

| Problem | Fix |
|---|---|
| `docker compose` not found | Update Docker Desktop (Compose v2 is required) |
| Worker build fails downloading PyTorch | Re-run `docker compose build worker` (network blip); needs internet access |
| `wait_for_consumers` times out | `docker compose logs worker` — usually not enough Docker memory/CPU; raise Docker Desktop resources |
| Scaling to 8 workers is not faster than 4 | The services, load generator and workers share the same CPU cores (see the scaling analysis in `docs/REPORT.md`); also check Docker Desktop's CPU limit |
| `pull access denied` for MinIO | MinIO removed its public images; this project uses the free `cgr.dev/chainguard/minio` image (already set in `docker-compose.yml`) |
| Port already in use (8000, 15672, 9001) | Stop the other program or edit the `ports:` mapping in `docker-compose.yml` |
| Start fresh | `docker compose down -v` (also deletes stored images and the database) |
