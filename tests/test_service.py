"""Component tests for the API logic (POST /jobs and GET /jobs/{id}) using in-memory fakes."""
import pytest

from api.service import JobService
from common.config import Settings
from common.errors import PayloadTooLarge, PublishError
from fakes import FakeBlobs, FakePublisher, FakeStatus, FakeStore

JPEG = b"\xff\xd8 pretend-image-bytes"


def make(cache=True, fail_publish=False, max_mb=10):
    s = dict(store=FakeStore(), status=FakeStatus(cache), blobs=FakeBlobs(), publisher=FakePublisher(fail_publish))
    return JobService(settings=Settings(max_upload_mb=max_mb), **s), s


def test_submit_returns_job_id_immediately_and_queues_job():
    svc, d = make()
    out = svc.submit(JPEG)
    assert out["status"] == "queued" and out["cached"] is False
    assert len(d["publisher"].messages) == 1
    msg = d["publisher"].messages[0]
    assert msg["job_id"] == out["job_id"] and msg["object_key"] in d["blobs"].objects
    assert len(msg["image_hash"]) == 64                                  # SHA-256 hex
    assert d["store"].get_job_status(out["job_id"]) == "queued"          # durable record exists
    assert d["status"].get_status(out["job_id"]) == "queued"


def test_queue_message_is_small_and_carries_no_image_bytes():
    svc, d = make()
    svc.submit(JPEG * 10000)
    assert len(str(d["publisher"].messages[0])) < 400


def test_get_unknown_job_is_none():
    svc, _ = make()
    assert svc.get("does-not-exist") is None


def test_get_pending_job_reports_queued_without_labels():
    svc, _ = make()
    job = svc.submit(JPEG)["job_id"]
    assert svc.get(job) == {"job_id": job, "status": "queued", "labels": None, "error": None}


def test_cache_hit_completes_job_without_queueing():
    svc, d = make(cache=True)
    first = svc.submit(JPEG)
    msg = d["publisher"].messages[0]
    labels = [{"label": "tench", "class_id": 0, "score": 0.9}]
    d["store"].complete_job(first["job_id"], labels, "w1")               # a worker finished the first copy
    d["status"].set_cached(msg["image_hash"], labels)

    second = svc.submit(JPEG)                                            # same bytes -> same hash
    assert second["status"] == "done" and second["cached"] is True
    assert len(d["publisher"].messages) == 1                             # nothing new was queued
    got = svc.get(second["job_id"])
    assert got["status"] == "done" and got["labels"] == labels and got["cached"] is True


def test_cache_disabled_always_queues():
    svc, d = make(cache=False)
    msg_hash = svc.submit(JPEG) and d["publisher"].messages[0]["image_hash"]
    d["status"].set_cached(msg_hash, [{"label": "x", "class_id": 1, "score": 1.0}])
    out = svc.submit(JPEG)
    assert out["status"] == "queued" and len(d["publisher"].messages) == 2


def test_empty_upload_rejected():
    svc, _ = make()
    with pytest.raises(ValueError):
        svc.submit(b"")


def test_oversized_upload_rejected():
    svc, _ = make(max_mb=1)
    with pytest.raises(PayloadTooLarge):
        svc.submit(b"x" * (1024 * 1024 + 1))


def test_broker_failure_marks_job_failed_and_raises():
    svc, d = make(fail_publish=True)
    with pytest.raises(PublishError):
        svc.submit(JPEG)
    (job_id,) = d["store"].jobs.keys()
    assert d["store"].get_job_status(job_id) == "failed"


def test_reset_clears_everything_but_keeps_cache_setting():
    svc, d = make(cache=False)
    svc.submit(JPEG)
    svc.reset()
    assert d["store"].jobs == {} and d["blobs"].objects == {} and d["publisher"].messages == []
    assert d["status"].cache_enabled() is False


def test_stats_include_queue_depth_and_cache_flag():
    svc, _ = make()
    svc.submit(JPEG)
    st = svc.stats()
    assert st["jobs_total"] == 1 and st["queue_depth"] == 1 and st["cache_enabled"] is True
