"""Small helpers shared by the API and the workers."""
import logging
import time

log = logging.getLogger("util")


def setup_logging(level: str = "INFO") -> None:
    logging.basicConfig(
        level=getattr(logging, level.upper(), logging.INFO),
        format="%(asctime)s %(levelname)s %(name)s %(message)s",
    )
    # pika is very chatty at INFO level
    logging.getLogger("pika").setLevel(logging.WARNING)
    logging.getLogger("botocore").setLevel(logging.WARNING)
    logging.getLogger("boto3").setLevel(logging.WARNING)


def retry(fn, what: str, attempts: int = 60, delay: float = 2.0):
    """Call fn() until it works. Used at start-up while other containers are still booting."""
    last = None
    for i in range(1, attempts + 1):
        try:
            return fn()
        except Exception as exc:  # noqa: BLE001 - any start-up failure is worth retrying
            last = exc
            log.warning("waiting for %s (%d/%d): %s", what, i, attempts, exc)
            time.sleep(delay)
    raise RuntimeError(f"{what} did not become available") from last
