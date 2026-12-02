"""HTTP-level tests of the FastAPI app, with the service replaced by in-memory fakes."""
import pytest

pytest.importorskip("fastapi")
pytest.importorskip("httpx")
from fastapi.testclient import TestClient  # noqa: E402

from api.main import create_app  # noqa: E402
from api.service import JobService  # noqa: E402
from common.config import Settings  # noqa: E402
from fakes import FakeBlobs, FakePublisher, FakeStatus, FakeStore  # noqa: E402


@pytest.fixture
def client_and_parts():
    parts = dict(store=FakeStore(), status=FakeStatus(), blobs=FakeBlobs(), publisher=FakePublisher())
    service = JobService(settings=Settings(max_upload_mb=1), **parts)
    return TestClient(create_app(service)), parts


def upload(client, data=b"\xff\xd8abc", name="a.jpg"):
    return client.post("/jobs", files={"file": (name, data, "image/jpeg")})


def test_post_jobs_returns_202_and_job_id(client_and_parts):
    client, _ = client_and_parts
    r = upload(client)
    assert r.status_code == 202 and r.json()["status"] == "queued" and r.json()["job_id"]


def test_get_job_status_then_unknown_is_404(client_and_parts):
    client, _ = client_and_parts
    job_id = upload(client).json()["job_id"]
    assert client.get(f"/jobs/{job_id}").json()["status"] == "queued"
    assert client.get("/jobs/nope").status_code == 404


def test_empty_upload_is_400_and_large_upload_is_413(client_and_parts):
    client, _ = client_and_parts
    assert upload(client, b"").status_code == 400
    assert upload(client, b"x" * (1024 * 1024 + 10)).status_code == 413


def test_missing_file_field_is_422(client_and_parts):
    client, _ = client_and_parts
    assert client.post("/jobs").status_code == 422


def test_broker_down_gives_503(client_and_parts):
    client, parts = client_and_parts
    parts["publisher"].fail = True
    assert upload(client).status_code == 503


def test_health_stats_and_admin(client_and_parts):
    client, _ = client_and_parts
    assert client.get("/health").json() == {"status": "ok"}
    upload(client)
    assert client.get("/stats").json()["jobs_total"] == 1
    assert client.post("/admin/cache", params={"enabled": "false"}).json() == {"cache_enabled": False}
    assert client.post("/admin/reset").status_code == 200
    assert client.get("/stats").json()["jobs_total"] == 0
