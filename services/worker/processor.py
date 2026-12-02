"""The per-job logic of a worker (steps 4 to 6 of the architecture). No queue code in here,
so it can be unit-tested with fakes. Acknowledging the message is the caller's job and happens
only AFTER process() returns, that is, after the database write succeeded."""
import logging

from common.errors import BlobNotFound, InvalidImage

log = logging.getLogger("worker")


class JobProcessor:
    def __init__(self, store, status, blobs, classifier, worker_id: str):
        self.store = store
        self.status = status
        self.blobs = blobs
        self.classifier = classifier
        self.worker_id = worker_id

    def process(self, message: dict) -> str:
        """Returns 'done', 'failed', 'skipped' (already finished) or 'unknown_job'."""
        job_id = message["job_id"]
        key = message["object_key"]
        image_hash = message.get("image_hash")

        current = self.store.get_job_status(job_id)
        if current is None:
            log.warning("event=unknown_job job_id=%s worker=%s", job_id, self.worker_id)
            return "unknown_job"
        if current in ("done", "failed"):
            # Redelivery after the result was already written (e.g. the worker died just before the ack).
            log.info("event=duplicate_delivery_skipped job_id=%s status=%s worker=%s", job_id, current, self.worker_id)
            return "skipped"

        self.store.mark_processing(job_id, self.worker_id)
        self.status.set_status(job_id, "processing")
        log.info("event=processing job_id=%s worker=%s", job_id, self.worker_id)

        try:
            data = self.blobs.get(key)
        except BlobNotFound:
            return self._fail(job_id, "image missing from object storage")

        try:
            labels = self.classifier.classify_bytes(data)
        except InvalidImage as exc:
            return self._fail(job_id, f"invalid image: {exc}")

        inserted = self.store.complete_job(job_id, labels, self.worker_id)   # DB write first ...
        if not inserted:
            log.info("event=duplicate_write_ignored job_id=%s worker=%s", job_id, self.worker_id)
        self.status.set_status(job_id, "done")
        if image_hash and self.status.cache_enabled():
            self.status.set_cached(image_hash, labels)
        log.info("event=done job_id=%s worker=%s top1=%s", job_id, self.worker_id, labels[0]["label"])
        return "done"                                                          # ... ack happens after this

    def _fail(self, job_id: str, reason: str) -> str:
        self.store.fail_job(job_id, reason, self.worker_id)
        self.status.set_status(job_id, "failed")
        log.warning("event=failed job_id=%s worker=%s reason=%s", job_id, self.worker_id, reason)
        return "failed"
