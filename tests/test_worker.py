"""Component tests for the worker's per-job logic, including the corrupt-image and redelivery cases."""
import threading

from fakes import FakeBlobs, FakeClassifier, FakeStatus, FakeStore
from worker.processor import JobProcessor


def setup(data=b"good-image", cache=True):
    store, status, blobs, clf = FakeStore(), FakeStatus(cache), FakeBlobs(), FakeClassifier()
    store.create_job("j1", "h" * 64, "images/j1")
    blobs.put("images/j1", data)
    return store, status, blobs, clf


def msg(job="j1", key="images/j1", h="h" * 64):
    return {"job_id": job, "object_key": key, "image_hash": h}


def test_happy_path_stores_labels_marks_done_and_fills_cache():
    store, status, blobs, clf = setup()
    out = JobProcessor(store, status, blobs, clf, "w1").process(msg())
    assert out == "done"
    assert store.get_job("j1")["status"] == "done" and store.results["j1"][0]["label"] == "tench"
    assert status.get_status("j1") == "done"
    assert status.get_cached("h" * 64) == store.results["j1"]


def test_cache_not_filled_when_disabled():
    store, status, blobs, clf = setup(cache=False)
    JobProcessor(store, status, blobs, clf, "w1").process(msg())
    assert status.get_cached("h" * 64) is None


def test_corrupt_image_marks_job_failed_not_crashed():
    store, status, blobs, clf = setup(data=b"BAD bytes")
    out = JobProcessor(store, status, blobs, clf, "w1").process(msg())
    job = store.get_job("j1")
    assert out == "failed" and job["status"] == "failed" and "invalid image" in job["error"]
    assert "j1" not in store.results and status.get_status("j1") == "failed"


def test_missing_object_marks_job_failed():
    store, status, blobs, clf = setup()
    blobs.objects.clear()
    assert JobProcessor(store, status, blobs, clf, "w1").process(msg()) == "failed"


def test_unknown_job_is_dropped_without_error():
    store, status, blobs, clf = setup()
    assert JobProcessor(store, status, blobs, clf, "w1").process(msg(job="nope")) == "unknown_job"


def test_redelivery_after_completion_is_skipped_and_never_duplicates():
    """Worker 1 wrote the result but died before the ack; RabbitMQ redelivers to worker 2."""
    store, status, blobs, clf = setup()
    JobProcessor(store, status, blobs, clf, "w1").process(msg())
    calls_before = clf.calls
    out = JobProcessor(store, status, blobs, clf, "w2").process(msg())
    assert out == "skipped" and clf.calls == calls_before          # not even classified again
    assert len(store.results) == 1 and store.stats()["results_total"] == 1


def test_redelivery_while_first_worker_still_running_cannot_create_duplicate_rows():
    """Two workers classify the same job at the same time: the primary key keeps exactly one result."""
    store, status, blobs, clf = setup()
    procs = [JobProcessor(store, status, blobs, clf, f"w{i}") for i in range(2)]
    threads = [threading.Thread(target=p.process, args=(msg(),)) for p in procs for _ in range(5)]
    [t.start() for t in threads]
    [t.join() for t in threads]
    st = store.stats()
    assert st["results_total"] == st["results_distinct"] == 1
    assert st["by_status"] == {"done": 1} and st["done_without_result"] == 0


def test_job_that_was_in_processing_when_worker_died_is_finished_by_next_worker():
    store, status, blobs, clf = setup()
    store.mark_processing("j1", "dead-worker")           # state left behind by the killed worker
    status.set_status("j1", "processing")
    assert JobProcessor(store, status, blobs, clf, "w2").process(msg()) == "done"
    job = store.get_job("j1")
    assert job["status"] == "done" and job["worker"] == "w2"
