"""RabbitMQ helpers.

The queue is durable and messages are persistent. Workers use manual acknowledgements and
a prefetch of 1, so a job whose worker dies before acking is redelivered to another worker.
"""
import json
import logging
import threading
import time

from common.errors import PublishError

log = logging.getLogger("queue")


def open_connection(settings, attempts: int = 60, delay: float = 2.0):
    import pika
    params = pika.ConnectionParameters(
        host=settings.rabbitmq_host,
        port=settings.rabbitmq_port,
        credentials=pika.PlainCredentials(settings.rabbitmq_user, settings.rabbitmq_password),
        heartbeat=60,
        blocked_connection_timeout=300,
    )
    last = None
    for i in range(1, attempts + 1):
        try:
            return pika.BlockingConnection(params)
        except pika.exceptions.AMQPConnectionError as exc:
            last = exc
            log.warning("waiting for RabbitMQ (%d/%d): %s", i, attempts, exc)
            time.sleep(delay)
    raise RuntimeError("RabbitMQ did not become available") from last


def declare_queue(channel, name: str) -> None:
    channel.queue_declare(queue=name, durable=True)


class Publisher:
    """Thread-safe publisher that reconnects if the broker connection drops."""

    def __init__(self, settings):
        self._settings = settings
        self._queue = settings.queue_name
        self._lock = threading.Lock()
        self._conn = None
        self._channel = None

    def _close(self):
        try:
            if self._conn is not None and self._conn.is_open:
                self._conn.close()
        except Exception:  # noqa: BLE001
            pass
        self._conn = None
        self._channel = None

    def connect(self) -> None:
        if self._conn is not None and self._conn.is_open and self._channel is not None and self._channel.is_open:
            return
        self._close()
        self._conn = open_connection(self._settings)
        self._channel = self._conn.channel()
        declare_queue(self._channel, self._queue)
        self._channel.confirm_delivery()  # publish raises if the broker does not accept the message

    def publish(self, message: dict) -> None:
        import pika
        body = json.dumps(message).encode()
        last = None
        with self._lock:
            for _ in range(3):
                try:
                    self.connect()
                    self._channel.basic_publish(
                        exchange="", routing_key=self._queue, body=body, mandatory=True,
                        properties=pika.BasicProperties(delivery_mode=2, content_type="application/json"),
                    )
                    return
                except (pika.exceptions.AMQPError, OSError) as exc:
                    last = exc
                    log.warning("publish failed, reconnecting: %s", exc)
                    self._close()
        raise PublishError(f"could not publish job: {last}") from last

    def queue_depth(self) -> int:
        import pika
        with self._lock:
            for _ in range(3):
                try:
                    self.connect()
                    return int(self._channel.queue_declare(queue=self._queue, passive=True).method.message_count)
                except (pika.exceptions.AMQPError, OSError):
                    self._close()
        return -1

    def purge(self) -> None:
        import pika
        with self._lock:
            for _ in range(3):
                try:
                    self.connect()
                    self._channel.queue_purge(queue=self._queue)
                    return
                except (pika.exceptions.AMQPError, OSError):
                    self._close()
        raise PublishError("could not purge queue")
