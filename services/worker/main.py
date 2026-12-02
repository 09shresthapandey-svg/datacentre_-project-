"""Worker entry point: consume one job at a time from RabbitMQ and classify the image."""
import json
import logging
import os
import signal
import socket
import threading
import time

from common.blob import BlobStore
from common.cache import StatusCache
from common.config import load_settings
from common.db import JobStore
from common.queueing import declare_queue, open_connection
from common.util import retry, setup_logging
from worker.processor import JobProcessor

log = logging.getLogger("worker")


def make_callback(processor, status, store, settings, worker_id):
    def on_message(channel, method, properties, body):
        try:
            message = json.loads(body)
            job_id = message["job_id"]
        except (ValueError, KeyError, TypeError):
            log.error("event=poison_message_dropped body=%r", body[:200])
            channel.basic_ack(method.delivery_tag)
            return

        try:
            outcome = processor.process(message)
        except Exception:  # database / storage / cache problem: not the image's fault
            log.exception("event=processing_error job_id=%s worker=%s", job_id, worker_id)
            try:
                attempts = status.incr_attempts(job_id)
                if attempts >= settings.max_attempts:
                    store.fail_job(job_id, f"gave up after {attempts} attempts", worker_id)
                    status.set_status(job_id, "failed")
                    channel.basic_ack(method.delivery_tag)
                    return
                time.sleep(min(2 * attempts, 10))
            except Exception:  # noqa: BLE001
                time.sleep(2)
            channel.basic_nack(method.delivery_tag, requeue=True)   # another attempt (maybe another worker)
            return

        channel.basic_ack(method.delivery_tag)                      # only now: the result is safely stored
        log.debug("event=acked job_id=%s outcome=%s", job_id, outcome)

    return on_message


def run() -> None:
    setup_logging(os.environ.get("LOG_LEVEL", "INFO"))
    settings = load_settings()
    worker_id = os.environ.get("HOSTNAME") or socket.gethostname()

    store = retry(lambda: JobStore(settings.postgres_dsn, 1, 3), "PostgreSQL")
    store.init_schema()
    status = StatusCache(settings.redis_host, settings.redis_port, settings.cache_default, settings.status_ttl_s)
    retry(status.ping, "Redis")
    blobs = BlobStore(settings.minio_endpoint, settings.minio_access_key, settings.minio_secret_key,
                      settings.minio_bucket)
    retry(blobs.ensure_bucket, "MinIO")

    from worker.model import Classifier          # imported here so start-up errors above are clear
    classifier = Classifier(top_k=settings.top_k)
    classifier.warm_up()
    processor = JobProcessor(store, status, blobs, classifier, worker_id)
    callback = make_callback(processor, status, store, settings, worker_id)

    stopping = threading.Event()
    holder = {}

    def shutdown(signum, frame):
        log.info("event=shutdown_requested worker=%s", worker_id)
        stopping.set()
        conn, channel = holder.get("conn"), holder.get("channel")
        if conn is not None and channel is not None:
            try:
                conn.add_callback_threadsafe(channel.stop_consuming)
            except Exception:  # noqa: BLE001
                pass

    signal.signal(signal.SIGTERM, shutdown)
    signal.signal(signal.SIGINT, shutdown)

    import pika
    log.info("event=worker_ready worker=%s queue=%s", worker_id, settings.queue_name)
    while not stopping.is_set():
        try:
            conn = open_connection(settings)
            channel = conn.channel()
            declare_queue(channel, settings.queue_name)
            channel.basic_qos(prefetch_count=1)        # fair sharing: one unacknowledged job at a time
            channel.basic_consume(queue=settings.queue_name, on_message_callback=callback, auto_ack=False)
            holder.update(conn=conn, channel=channel)
            channel.start_consuming()
            if not conn.is_closed:
                conn.close()
        except (pika.exceptions.AMQPError, OSError) as exc:
            log.warning("event=broker_connection_lost error=%s", exc)
            time.sleep(2)
    log.info("event=worker_stopped worker=%s", worker_id)


if __name__ == "__main__":
    run()
