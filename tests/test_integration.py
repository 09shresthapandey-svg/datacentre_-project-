"""Integration tests against the RUNNING stack (`docker compose up -d --build`).
Skipped automatically when the API is not reachable.

Covers the proposal's integration test: submit 20 images, verify every job reaches `done` with labels.
"""
import io
import os
import time

import pytest
import requests
from PIL import Image, ImageDraw

API = os.environ.get("API_URL", "http://localhost:8000")


def _api_up():
    try:
        return requests.get(f"{API}/health", timeout=2).status_code == 200
    except requests.RequestException:
        return False


pytestmark = [pytest.mark.integration,
              pytest.mark.skipif(not _api_up(), reason=f"stack not running at {API}")]


def synthetic_image(seed):
    img = Image.new("RGB", (224, 224), ((seed * 37) % 256, (seed * 91) % 256, (seed * 53) % 256))
    d = ImageDraw.Draw(img)
    d.ellipse((30 + seed, 30, 190, 190 - seed), fill=((seed * 11) % 256, 200, 80))
    buf = io.BytesIO()
    img.save(buf, format="JPEG")
    return buf.getvalue()


def submit(data, name="x.jpg"):
    r = requests.post(f"{API}/jobs", files={"file": (name, data, "image/jpeg")}, timeout=30)
    assert r.status_code == 202, r.text
    return r.json()["job_id"]


def wait_terminal(job_id, timeout=120):
    deadline = time.time() + timeout
    while time.time() < deadline:
        body = requests.get(f"{API}/jobs/{job_id}", timeout=10).json()
        if body["status"] in ("done", "failed"):
            return body
        time.sleep(0.3)
    raise AssertionError(f"job {job_id} did not finish in {timeout}s")


@pytest.fixture(autouse=True)
def clean_state():
    requests.post(f"{API}/admin/reset", timeout=120)
    requests.post(f"{API}/admin/cache", params={"enabled": "false"}, timeout=10)
    yield
    requests.post(f"{API}/admin/cache", params={"enabled": "true"}, timeout=10)


def test_twenty_images_all_reach_done_with_labels():
    ids = [submit(synthetic_image(i), f"{i}.jpg") for i in range(20)]
    for job_id in ids:
        body = wait_terminal(job_id)
        assert body["status"] == "done"
        assert len(body["labels"]) == 5 and body["labels"][0]["score"] >= body["labels"][-1]["score"]
    stats = requests.get(f"{API}/stats", timeout=10).json()
    assert stats["jobs_total"] == 20 and stats["results_total"] == 20


def test_corrupt_image_ends_in_failed_with_error_message():
    body = wait_terminal(submit(b"this is not an image", "bad.jpg"))
    assert body["status"] == "failed" and "invalid image" in body["error"] and body["labels"] is None


def test_unknown_job_is_404():
    assert requests.get(f"{API}/jobs/does-not-exist", timeout=10).status_code == 404


def test_cache_returns_same_labels_without_a_worker():
    data = synthetic_image(3)
    first = wait_terminal(submit(data))
    requests.post(f"{API}/admin/cache", params={"enabled": "true"}, timeout=10)
    wait_terminal(submit(data))            # fills the cache (the first copy ran while the cache was off)
    again = submit(data)
    body = wait_terminal(again)
    assert body["cached"] is True and body["labels"] == first["labels"]
