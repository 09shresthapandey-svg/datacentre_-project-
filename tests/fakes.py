"""In-memory stand-ins for Postgres, Redis, MinIO, RabbitMQ and the model, so the logic of the API
and the worker can be tested without any containers. They follow the same interfaces as the real classes."""
import json
import threading

from common.errors import BlobNotFound, InvalidImage, PublishError


class FakeStore:
    def __init__(self):
        self.jobs, self.results, self.lock = {}, {}, threading.Lock()

    def init_schema(self): pass

    def create_job(self, job_id, image_hash, object_key, status="queued"):
        with self.lock:
            if job_id in self.jobs:
                raise ValueError("duplicate job id")
            self.jobs[job_id] = {"status": status, "error": None, "cached": False, "worker": None,
                                 "hash": image_hash, "key": object_key}

    def get_job_status(self, job_id):
        j = self.jobs.get(job_id)
        return j["status"] if j else None

    def mark_processing(self, job_id, worker):
        with self.lock:
            j = self.jobs[job_id]
            if j["status"] in ("queued", "processing"):
                j.update(status="processing", worker=worker)

    def complete_job(self, job_id, labels, worker, cached=False):
        with self.lock:                                   # mirrors INSERT ... ON CONFLICT DO NOTHING
            inserted = job_id not in self.results
            if inserted:
                self.results[job_id] = labels
            j = self.jobs[job_id]
            if j["status"] != "done":
                j.update(status="done", error=None, worker=worker, cached=cached)
            return inserted

    def fail_job(self, job_id, error, worker=None):
        with self.lock:
            j = self.jobs[job_id]
            if j["status"] != "done":
                j.update(status="failed", error=error, worker=worker or j["worker"])

    def get_job(self, job_id):
        j = self.jobs.get(job_id)
        if not j:
            return None
        return {"job_id": job_id, "status": j["status"], "error": j["error"], "cached": j["cached"],
                "worker": j["worker"], "latency_ms": 1.0 if j["status"] in ("done", "failed") else None,
                "labels": self.results.get(job_id)}

    def stats(self):
        by = {}
        for j in self.jobs.values():
            by[j["status"]] = by.get(j["status"], 0) + 1
        return {"jobs_total": len(self.jobs), "jobs_distinct": len(self.jobs), "results_total": len(self.results),
                "results_distinct": len(self.results), "by_status": by,
                "cached_jobs": sum(1 for j in self.jobs.values() if j["cached"]),
                "done_without_result": sum(1 for k, j in self.jobs.items() if j["status"] == "done" and k not in self.results)}

    def reset(self):
        self.jobs.clear()
        self.results.clear()


class FakeStatus:
    def __init__(self, cache_enabled=True):
        self.s, self.cache, self.enabled, self.attempts = {}, {}, cache_enabled, {}

    def ping(self): return True
    def set_status(self, job_id, status): self.s[job_id] = status
    def get_status(self, job_id): return self.s.get(job_id)
    def incr_attempts(self, job_id):
        self.attempts[job_id] = self.attempts.get(job_id, 0) + 1
        return self.attempts[job_id]
    def cache_enabled(self): return self.enabled
    def set_cache_enabled(self, enabled): self.enabled = enabled
    def get_cached(self, image_hash): return self.cache.get(image_hash)
    def set_cached(self, image_hash, labels): self.cache[image_hash] = labels
    def reset(self): self.s.clear(); self.cache.clear(); self.attempts.clear()


class FakeBlobs:
    def __init__(self): self.objects = {}
    def ensure_bucket(self): pass
    def put(self, key, data, content_type="application/octet-stream"): self.objects[key] = data
    def get(self, key):
        if key not in self.objects:
            raise BlobNotFound(key)
        return self.objects[key]
    def clear(self): self.objects.clear()


class FakePublisher:
    def __init__(self, fail=False):
        self.messages, self.fail, self.purged = [], fail, 0
    def connect(self): pass
    def publish(self, message):
        if self.fail:
            raise PublishError("broker down")
        self.messages.append(json.loads(json.dumps(message)))
    def queue_depth(self): return len(self.messages)
    def purge(self): self.messages.clear(); self.purged += 1


class FakeClassifier:
    """Treats the bytes b'BAD...' as a corrupt image; everything else gets fixed labels."""
    def __init__(self): self.calls = 0
    def classify_bytes(self, data):
        self.calls += 1
        if data.startswith(b"BAD"):
            raise InvalidImage("cannot identify image file")
        return [{"label": "tench", "class_id": 0, "score": 0.9}, {"label": "goldfish", "class_id": 1, "score": 0.05}]
