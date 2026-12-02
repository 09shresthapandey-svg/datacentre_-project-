"""Redis: fast job-status lookups and the result cache keyed by the image's SHA-256 hash."""
import json
import logging

log = logging.getLogger("cache")


class StatusCache:
    def __init__(self, host: str, port: int, cache_default: bool = True, ttl_s: int = 86400):
        import redis
        self._r = redis.Redis(host=host, port=port, decode_responses=True,
                              socket_timeout=5, socket_connect_timeout=5)
        self._default = cache_default
        self._ttl = ttl_s

    def ping(self) -> bool:
        return bool(self._r.ping())

    # ---- job status -----------------------------------------------------------
    def set_status(self, job_id: str, status: str) -> None:
        self._r.set(f"job:{job_id}:status", status, ex=self._ttl)

    def get_status(self, job_id: str):
        return self._r.get(f"job:{job_id}:status")

    def incr_attempts(self, job_id: str) -> int:
        key = f"job:{job_id}:attempts"
        n = self._r.incr(key)
        self._r.expire(key, self._ttl)
        return int(n)

    # ---- result cache -----------------------------------------------------------
    def cache_enabled(self) -> bool:
        value = self._r.get("config:cache_enabled")
        if value is None:
            return self._default
        return value == "1"

    def set_cache_enabled(self, enabled: bool) -> None:
        self._r.set("config:cache_enabled", "1" if enabled else "0")

    def get_cached(self, image_hash: str):
        value = self._r.get(f"cache:{image_hash}")
        return json.loads(value) if value else None

    def set_cached(self, image_hash: str, labels: list) -> None:
        self._r.set(f"cache:{image_hash}", json.dumps(labels), ex=self._ttl)

    def reset(self) -> None:
        self._r.flushdb()
