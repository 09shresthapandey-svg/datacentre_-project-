# Scalable Image Classification Service — Final Report

**Shrestha Pandey** · CSCI 4253/5253 Datacenter Scale Computing · individual project

## 1. Summary
I built a service that accepts images through a REST API, classifies them with a pretrained MobileNetV2 inside
worker containers, and returns the labels through a job ID (`POST /jobs`, then `GET /jobs/{id}`). I evaluated how it
scales with more workers, how it behaves when a worker crashes, and what a Redis result cache changes.
Everything ran on one MacBook Air under Docker Desktop (10 CPUs and 8 GiB of memory given to Docker).

Main findings:
* **Scaling:** throughput grew from 49.4 img/s with 1 worker to 154.0 img/s with 8 workers (3.12x speedup, 39% efficiency).
  It stopped scaling well after 2 workers because all services share the same 10 cores and the submission path (API, MinIO, PostgreSQL) slows down as workers are added.
* **Fault tolerance:** a worker was killed with 181 of 500 jobs finished. All 500 jobs still ended in `done`,
  there were exactly 500 unique job IDs and 0 duplicate results.
* **Cache:** with the cache on, 100% of requests were hits, p50 latency fell from 3125 ms to 777 ms and throughput rose from 81.6 to 332.3 img/s.

## 2. Architecture
![architecture](architecture.png)

Components and why each was chosen:

| Component | Role | Why |
|---|---|---|
| FastAPI (2 uvicorn processes) | REST API | Simple, fast, easy to test |
| RabbitMQ | Work queue | Durable queue, manual acknowledgements and redelivery give fault tolerance |
| MinIO | Image storage | S3-style object storage, keeps large images out of the queue and database |
| Redis | Job status and result cache | Fast reads for status polling; cache keyed by the image's SHA-256 |
| PostgreSQL | Durable jobs and results | The source of truth; its primary key prevents duplicate results |
| Docker Compose | Deployment and scaling | `--scale worker=N` changes the number of workers |

One job from start to finish:
1. The client sends the image to `POST /jobs`.
2. The API computes the SHA-256 and stores the image in MinIO.
3. The API creates the job row in PostgreSQL (status `queued`) and sets the status in Redis.
4. If the cache is on and the hash is already known, the API completes the job immediately (cache hit) and returns.
5. Otherwise the API publishes a small JSON message (job ID, object key, hash) to the RabbitMQ queue, waits for the broker's confirmation and returns the job ID.
6. A worker takes one message (prefetch 1), marks the job `processing`, downloads the image from MinIO and runs MobileNetV2.
7. The worker writes the top-5 labels to PostgreSQL, updates Redis, and only then acknowledges the message.
8. The client polls `GET /jobs/{id}`, which reads Redis while the job is running and PostgreSQL once it is finished.

## 3. Implementation highlights
* **Acknowledge after write.** A worker acknowledges the message only after the result is stored, and the insert uses
  `INSERT ... ON CONFLICT (job_id) DO NOTHING`. If a worker dies mid-job, RabbitMQ redelivers it; if a job is delivered twice, the second copy is skipped. This gives no lost jobs and no duplicates.
* **Prefetch 1** gives fair work sharing. **Persistent messages and a durable queue** let jobs survive a broker restart.
* **Error handling.** A corrupt image ends in `failed` and is acknowledged (retrying would never help). An infrastructure error requeues the job, up to 5 attempts.
* **Traceability.** Every log line carries `job_id=`, so a job can be followed across the API and the workers.
* **Testable design.** The business logic (`JobService`, `JobProcessor`) has no web or broker code, so it is tested with in-memory fakes.

## 3b. Testing
Five levels of testing:
1. **Component tests** (pytest): the job service, the worker processor, the API with a fake service, and the load-generator helpers.
2. **Integration test** against the running stack (submits real images and checks the results).
3. **Accuracy check** on 500 Imagenette images.
4. **Load test** at 1, 2, 4 and 8 workers.
5. **Fault injection** (kill a worker mid-batch).

Result: `pytest` gave **32 passed, 1 skipped**. The skipped test is the model test, which needs PyTorch installed on the host.

## 4. Experiments and results

### 4.1 Correctness
Top-1 accuracy on 500 Imagenette images (50 per class) is **68.2%**, top-5 is **89.8%**. This only shows that the model is integrated correctly; it is not a model-quality study.
Accuracy differs by class. "tench" reached 98%, while "church" reached only 24% (80% in top-5). A pretrained 1000-class model has many classes that look like a church (for example monastery and palace), so the correct label often appears in the top 5 but not at rank 1.
In the scaling batches every job reached a terminal state: **500/500 done, 0 failed** in all 12 runs.

### 4.2 Scaling (1, 2, 4, 8 workers)
500-image burst, cache off, 3 repetitions per setting (mean ± standard deviation):

| workers | throughput img/s | speedup | efficiency | p50 ms | p95 ms | worker CPU % |
|---|---|---|---|---|---|---|
| 1 | 49.36 ± 0.54 | 1.00x | 100% | 4937 | 8864 | 87 |
| 2 | 87.89 ± 1.27 | 1.78x | 89% | 2626 | 4546 | 71 |
| 4 | 126.85 ± 2.29 | 2.57x | 64% | 1598 | 2549 | 59 |
| 8 | 154.00 ± 1.50 | 3.12x | 39% | 1965 | 2388 | 44 |

![throughput](../results/scaling_throughput.png)
![latency](../results/scaling_latency.png)
![efficiency](../results/scaling_efficiency.png)

Average CPU per container (100% = one fully used vCPU), from a supplementary 2000-image run (one repetition, so no standard deviation). I use this run for the CPU table because the 500-image runs last only 3 to 10 seconds, which is a short sampling window:

| workers | throughput img/s | api | minio | postgres | rabbitmq | redis | worker |
|---|---|---|---|---|---|---|---|
| 1 | 45.25 | 98 | 6 | 12 | 11 | 8 | 87 |
| 2 | 80.43 | 110 | 14 | 32 | 15 | 8 | 85 |
| 4 | 128.66 | 127 | 33 | 69 | 25 | 7 | 86 |
| 8 | 155.11 | 88 | 41 | 65 | 21 | 5 | 72 |

![cpu by service](../results/cpu_by_service_long.png)

**Analysis.**
1. *Speedup.* 8 workers are 3.12x faster than 1 worker, far from the ideal 8x. The longer run agrees (155.1 vs 45.3 img/s, 3.43x), so the plateau is not an artifact of a short test.
2. *Where efficiency drops.* Scaling is good at 2 workers (89%) and falls clearly below 75% at 4 workers (64% in the 500-image run, 71% in the 2000-image run). From 4 to 8 workers throughput grows only about 20% (127 to 154 img/s).
3. *Bottleneck.* A single worker is CPU-bound as designed (87% of its one core, about 49 img/s). As workers are added, throughput per worker falls from 49 to 32 (4 workers) to 19 img/s (8 workers). In the 2000-image run at 8 workers the workers use about 5.8 cores and the API, PostgreSQL, MinIO and RabbitMQ about 2.2 more, which is about 8 of the 10 cores Docker may use. The load generator also runs on the same laptop. PostgreSQL (12% to 65–69%) and the API (up to 127%, using two processes) are the busiest shared services. The time to submit the 500 images grew from 0.9 s with 1 worker to 2.3 s with 8, and in the 500-image runs worker CPU fell to 44% at 8 workers and the server-side median latency fell to about 0.55 s. So with 8 workers the queue is almost empty and the workers partly wait for jobs. My conclusion is that the limit is the shared machine and the submission path (API, upload to MinIO, database writes), not RabbitMQ and not the number of workers. I did not move services to separate machines, so this is a conclusion from the CPU data and not a controlled test. I also did not measure thermal throttling or the fast/slow core split of the laptop's CPU.
4. *Latency.* A 500-image burst means queueing time dominates. With 1 worker the last job waits for 499 others, so p50 is 4.9 s and p95 is 8.9 s. More workers shorten the queue: p95 falls to 2.4 s with 8 workers. At 8 workers p50 (1965 ms) is slightly higher than at 4 workers (1598 ms) because the client's submission and polling now compete with the workers for CPU; the server-side median (created to finished) is much lower, about 0.55 s.

### 4.3 Fault tolerance
With 4 workers and a 500-image batch, a worker container was killed with `docker kill` after **181 of 500** jobs had finished (a mid-batch kill, confirmed by the test itself).
The RabbitMQ redelivered counter went from **2 to 3**, so the killed worker's unacknowledged job was redelivered to another worker.

| check | result |
|---|---|
| a worker was killed while jobs were still pending | PASS |
| RabbitMQ redelivered the killed worker's job (counter went up) | PASS |
| all jobs reached a terminal state | PASS |
| every valid image ended in `done` | PASS |
| exactly 500 unique job IDs in PostgreSQL | PASS |
| no duplicate result rows | PASS |
| no `done` job without a result | PASS |

*Why no job was lost:* a worker acknowledges a message only after the result is written to PostgreSQL, so a job whose worker died was never acknowledged and RabbitMQ gives it to another worker. Docker also restarts the killed container (`restart: unless-stopped`).
*Why no duplicate appeared:* results are inserted with `ON CONFLICT (job_id) DO NOTHING` and the status update only applies if the job is not already `done`, so a job processed twice still produces one row. The job ID is the primary key.

### 4.4 Caching
Hot set of 20 repeated images, 500 requests (the cache was warmed first):

| cache | hit rate | classified by workers | throughput img/s | p50 ms | p95 ms | worker CPU % |
|---|---|---|---|---|---|---|
| off | 0% | 500 | 81.63 | 3125 | 4981 | 80.4 |
| on | 100% | 0 | 332.34 | 777 | 1064 | 2.0 |

![cache effect](../results/cache_effect.png)

With the cache on, the workers classified nothing and their CPU fell from 80% to 2%. Throughput rose about 4x and p50 latency fell by about 75%. The remaining latency is the API's work (store the image, write the job row, look up the hash).
The trade-off: the cache only helps repeated images (the exact same bytes give the same SHA-256), and if the model changed, the cached labels would have to be invalidated. The result of this experiment depends on how repetitive the workload is; a hot set of 20 images is a best case.

## 5. Limitations and lessons learned
* Workers share one machine, so scaling is bounded by its core count. I observed 3.12x speedup at 8 workers and a plateau near 155 img/s, which matches the CPU data above.
* One small CPU model and no GPU. Accuracy was only a sanity check.
* Known gap: a crash between "create job row" and "publish to RabbitMQ" leaves a job in `queued` (a production system would need a sweeper that re-publishes old queued jobs).
* Development passwords are in the compose files and the API has no authentication.
* The MinIO images on Docker Hub and Quay were withdrawn while I was building, so I use the free Chainguard MinIO image (`cgr.dev/chainguard/minio`), which runs as root in my compose file for local use only.
* **What surprised me.** My first fault-injection and accuracy runs failed (497/500 correct jobs) even though the design looked right. The cause was that the API's PostgreSQL connection pool was exhausted under 32 parallel uploads. I fixed it with a bounded semaphore and a larger pool, and the re-run gave 500/500. Also, one of my own fault tests passed falsely when the batch finished before the worker was killed; I made the test require a real mid-batch kill and an actual redelivery.
* **What I would improve next:** run the load generator and the services on separate machines to test my bottleneck conclusion, add the sweeper for stuck `queued` jobs, and add API authentication.

## 6. How to reproduce
See the README: `docker compose up -d --build`, then `python experiments/run_all.py` (use `--quick` for a short run).

## 7. Use of outside resources
Pretrained MobileNetV2 weights (torchvision, ImageNet); Imagenette dataset (fast.ai); FastAPI, RabbitMQ, MinIO, Redis, PostgreSQL and Docker as building blocks.
I used an AI assistant (Claude, by Anthropic) to help generate the project code and the draft of this report. I ran all the experiments on my own computer and the numbers above come from my own runs.
**[Add one sentence here about the classmate feedback that led to the fault-tolerance goal, if your course requires it.]**
