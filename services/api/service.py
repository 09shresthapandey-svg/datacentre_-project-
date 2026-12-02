"""Business logic of the REST API, kept free of web-framework code so it can be unit-tested."""
import hashlib
import logging
import uuid

from common.errors import PayloadTooLarge

log = logging.getLogger("api")


class JobService:
    def __init__(self, store, status, blobs, publisher, settings):
        self.store = store
        self.status = status
        self.blobs = blobs
        self.publisher = publisher
        self.settings = settings

    # ---- POST /jobs -----------------------------------------------------------
    def submit(self, data: bytes, content_type: str = "application/octet-stream") -> dict:
        if not data:
            raise ValueError("empty upload")
        if len(data) > self.settings.max_upload_mb * 1024 * 1024:
            raise PayloadTooLarge(f"upload larger than {self.settings.max_upload_mb} MB")

        image_hash = hashlib.sha256(data).hexdigest()
        job_id = str(uuid.uuid4())
        key = f"images/{job_id}"

        self.blobs.put(key, data, content_type or "application/octet-stream")   # step 2: store the image
        self.store.create_job(job_id, image_hash, key)                           # durable record first
        self.status.set_status(job_id, "queued")

        if self.status.cache_enabled():                                          # caching experiment
            labels = self.status.get_cached(image_hash)
            if labels is not None:
                self.store.complete_job(job_id, labels, worker="cache", cached=True)
                self.status.set_status(job_id, "done")
                log.info("event=cache_hit job_id=%s hash=%s", job_id, image_hash[:12])
                return {"job_id": job_id, "status": "done", "cached": True}

        try:
            self.publisher.publish({"job_id": job_id, "object_key": key, "image_hash": image_hash})
        except Exception as exc:
            self.store.fail_job(job_id, f"could not enqueue: {exc}")
            self.status.set_status(job_id, "failed")
            raise
        log.info("event=queued job_id=%s hash=%s bytes=%d", job_id, image_hash[:12], len(data))
        return {"job_id": job_id, "status": "queued", "cached": False}

    # ---- GET /jobs/{id} -------------------------------------------------------
    def get(self, job_id: str):
        status = self.status.get_status(job_id)          # fast path: Redis
        if status in ("queued", "processing"):
            return {"job_id": job_id, "status": status, "labels": None, "error": None}
        row = self.store.get_job(job_id)                 # done / failed / unknown: ask Postgres
        if row is None:
            return None
        if row["status"] != "done":
            row = dict(row, labels=None)
        return row

    # ---- helpers for experiments ----------------------------------------------
    def stats(self) -> dict:
        out = self.store.stats()
        out["queue_depth"] = self.publisher.queue_depth()
        out["cache_enabled"] = self.status.cache_enabled()
        return out

    def reset(self) -> None:
        """Empty the queue, database, Redis and object store (between experiment runs)."""
        keep_cache_setting = self.status.cache_enabled()
        self.publisher.purge()
        self.store.reset()
        self.status.reset()
        self.status.set_cache_enabled(keep_cache_setting)
        self.blobs.clear()
        log.info("event=reset")

    def set_cache(self, enabled: bool) -> None:
        self.status.set_cache_enabled(enabled)
        log.info("event=cache_setting enabled=%s", enabled)
