"""Settings read from environment variables (set in docker-compose.yml)."""
import os
from dataclasses import dataclass


def _bool(value: str) -> bool:
    return str(value).strip().lower() in ("1", "true", "yes", "on")


@dataclass(frozen=True)
class Settings:
    postgres_host: str = "postgres"
    postgres_port: int = 5432
    postgres_db: str = "imgservice"
    postgres_user: str = "imguser"
    postgres_password: str = "imgpass"

    redis_host: str = "redis"
    redis_port: int = 6379

    rabbitmq_host: str = "rabbitmq"
    rabbitmq_port: int = 5672
    rabbitmq_user: str = "rabbit"
    rabbitmq_password: str = "rabbit"
    queue_name: str = "classify_jobs"

    minio_endpoint: str = "minio:9000"
    minio_access_key: str = "minioadmin"
    minio_secret_key: str = "minioadmin123"
    minio_bucket: str = "images"

    max_upload_mb: int = 10
    top_k: int = 5
    cache_default: bool = True      # result cache on/off at start (can be changed at runtime)
    status_ttl_s: int = 86400
    max_attempts: int = 5           # worker gives up on a job after this many infrastructure failures
    admin_enabled: bool = True      # enables /admin/reset and /admin/cache (needed by the experiments)

    @property
    def postgres_dsn(self) -> str:
        return (f"host={self.postgres_host} port={self.postgres_port} dbname={self.postgres_db} "
                f"user={self.postgres_user} password={self.postgres_password}")

    @classmethod
    def from_env(cls) -> "Settings":
        e = os.environ.get
        d = cls()
        return cls(
            postgres_host=e("POSTGRES_HOST", d.postgres_host),
            postgres_port=int(e("POSTGRES_PORT", d.postgres_port)),
            postgres_db=e("POSTGRES_DB", d.postgres_db),
            postgres_user=e("POSTGRES_USER", d.postgres_user),
            postgres_password=e("POSTGRES_PASSWORD", d.postgres_password),
            redis_host=e("REDIS_HOST", d.redis_host),
            redis_port=int(e("REDIS_PORT", d.redis_port)),
            rabbitmq_host=e("RABBITMQ_HOST", d.rabbitmq_host),
            rabbitmq_port=int(e("RABBITMQ_PORT", d.rabbitmq_port)),
            rabbitmq_user=e("RABBITMQ_USER", d.rabbitmq_user),
            rabbitmq_password=e("RABBITMQ_PASSWORD", d.rabbitmq_password),
            queue_name=e("QUEUE_NAME", d.queue_name),
            minio_endpoint=e("MINIO_ENDPOINT", d.minio_endpoint),
            minio_access_key=e("MINIO_ACCESS_KEY", d.minio_access_key),
            minio_secret_key=e("MINIO_SECRET_KEY", d.minio_secret_key),
            minio_bucket=e("MINIO_BUCKET", d.minio_bucket),
            max_upload_mb=int(e("MAX_UPLOAD_MB", d.max_upload_mb)),
            top_k=int(e("TOP_K", d.top_k)),
            cache_default=_bool(e("CACHE_DEFAULT", str(d.cache_default))),
            status_ttl_s=int(e("STATUS_TTL_S", d.status_ttl_s)),
            max_attempts=int(e("MAX_ATTEMPTS", d.max_attempts)),
            admin_enabled=_bool(e("ADMIN_ENABLED", str(d.admin_enabled))),
        )


def load_settings() -> Settings:
    return Settings.from_env()
