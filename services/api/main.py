"""FastAPI application: POST /jobs, GET /jobs/{id}, plus health/stats/admin helpers."""
import logging
from contextlib import asynccontextmanager

from fastapi import FastAPI, File, HTTPException, Request, UploadFile

from api.service import JobService
from common.blob import BlobStore
from common.cache import StatusCache
from common.config import load_settings
from common.db import JobStore
from common.errors import PayloadTooLarge
from common.queueing import Publisher
from common.util import retry, setup_logging

log = logging.getLogger("api")


def build_service() -> JobService:
    settings = load_settings()
    store = retry(lambda: JobStore(settings.postgres_dsn, 2, 20), "PostgreSQL")
    store.init_schema()
    status = StatusCache(settings.redis_host, settings.redis_port, settings.cache_default, settings.status_ttl_s)
    retry(status.ping, "Redis")
    blobs = BlobStore(settings.minio_endpoint, settings.minio_access_key, settings.minio_secret_key,
                      settings.minio_bucket)
    retry(blobs.ensure_bucket, "MinIO")
    publisher = Publisher(settings)
    retry(publisher.connect, "RabbitMQ")
    return JobService(store, status, blobs, publisher, settings)


def create_app(service=None) -> FastAPI:
    @asynccontextmanager
    async def lifespan(app: FastAPI):
        setup_logging()
        if app.state.service is None:
            app.state.service = build_service()
        log.info("API ready")
        yield

    app = FastAPI(title="Scalable Image Classification Service", lifespan=lifespan)
    app.state.service = service

    def svc(request: Request) -> JobService:
        return request.app.state.service

    @app.post("/jobs", status_code=202)
    def submit_job(request: Request, file: UploadFile = File(...)):
        service = svc(request)
        limit = service.settings.max_upload_mb * 1024 * 1024
        data = file.file.read(limit + 1)
        try:
            return service.submit(data, file.content_type or "application/octet-stream")
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc))
        except PayloadTooLarge as exc:
            raise HTTPException(status_code=413, detail=str(exc))
        except Exception as exc:  # broker / storage / database problem
            log.exception("submit failed")
            raise HTTPException(status_code=503, detail=f"service temporarily unavailable: {exc}")

    @app.get("/jobs/{job_id}")
    def get_job(job_id: str, request: Request):
        result = svc(request).get(job_id)
        if result is None:
            raise HTTPException(status_code=404, detail="unknown job id")
        return result

    @app.get("/health")
    def health():
        return {"status": "ok"}

    @app.get("/stats")
    def stats(request: Request):
        return svc(request).stats()

    @app.post("/admin/reset")
    def admin_reset(request: Request):
        service = svc(request)
        if not service.settings.admin_enabled:
            raise HTTPException(status_code=403, detail="admin endpoints are disabled")
        service.reset()
        return {"status": "reset"}

    @app.post("/admin/cache")
    def admin_cache(enabled: bool, request: Request):
        service = svc(request)
        if not service.settings.admin_enabled:
            raise HTTPException(status_code=403, detail="admin endpoints are disabled")
        service.set_cache(enabled)
        return {"cache_enabled": enabled}

    return app


app = create_app()
