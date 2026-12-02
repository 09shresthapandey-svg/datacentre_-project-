"""Tests the load generator's metrics against a tiny fake HTTP server (no Docker needed)."""
import json
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import loadgen

STATE = {"jobs": {}, "n": 0}


class Server(ThreadingHTTPServer):
    request_queue_size = 128          # the default backlog of 5 makes parallel clients wait 1 s for a TCP retry
    daemon_threads = True


class Handler(BaseHTTPRequestHandler):
    def log_message(self, *a): pass

    def _send(self, code, body):
        data = json.dumps(body).encode()
        self.send_response(code)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def do_POST(self):
        self.rfile.read(int(self.headers.get("Content-Length", 0)))
        STATE["n"] += 1
        jid = f"job{STATE['n']}"
        STATE["jobs"][jid] = time.time() + 0.3             # every job "finishes" 0.3 s after submission
        self._send(202, {"job_id": jid, "status": "queued", "cached": False})

    def do_GET(self):
        jid = self.path.rsplit("/", 1)[-1]
        if time.time() >= STATE["jobs"][jid]:
            self._send(200, {"job_id": jid, "status": "done", "labels": [{"label": "x", "class_id": 0, "score": 1}],
                             "latency_ms": 300.0, "cached": False, "worker": "w"})
        else:
            self._send(200, {"job_id": jid, "status": "queued"})


def test_run_batch_measures_throughput_and_latency(tmp_path):
    for i in range(20):
        (tmp_path / f"{i}.jpg").write_bytes(b"\xff\xd8 fake")
    server = Server(("127.0.0.1", 0), Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    try:
        files = loadgen.list_images(tmp_path, 20)
        summary, records = loadgen.run_batch(f"http://127.0.0.1:{server.server_port}", files, concurrency=8, poll=0.05)
    finally:
        server.shutdown()
    assert summary["n_jobs"] == 20 and summary["done"] == 20 and summary["failed"] == 0 and summary["unfinished"] == 0
    assert 300 <= summary["p50_ms"] < 900                   # ~0.3 s plus polling granularity
    assert summary["p95_ms"] >= summary["p50_ms"]
    assert summary["server_p50_ms"] == 300.0
    assert summary["throughput_img_s"] > 0 and summary["wall_s"] > 0.3
    assert all(r["status"] == "done" for r in records)


def test_list_images_samples_deterministically_and_repeats_when_n_is_larger(tmp_path):
    for i in range(5):
        (tmp_path / f"{i}.jpg").write_bytes(b"x")
    assert loadgen.list_images(tmp_path, 3, seed=1) == loadgen.list_images(tmp_path, 3, seed=1)
    assert len(loadgen.list_images(tmp_path, 12)) == 12


def test_accuracy_evaluation_counts_top1_and_top5():
    from accuracy_check import evaluate
    recs = [
        {"status": "done", "file": "data/batch500/n01440764__a.JPEG", "labels": [{"class_id": 0}, {"class_id": 5}]},   # top1 hit
        {"status": "done", "file": "data/batch500/n01440764__b.JPEG", "labels": [{"class_id": 9}, {"class_id": 0}]},   # top5 only
        {"status": "done", "file": "data/batch500/n03888257__c.JPEG", "labels": [{"class_id": 701}]},                  # top1 hit
        {"status": "failed", "file": "data/batch500/n03888257__d.JPEG", "labels": None},                               # ignored
    ]
    out = evaluate(recs)
    assert out["n_evaluated"] == 3 and out["top1_accuracy"] == round(2 / 3, 4) and out["top5_accuracy"] == 1.0
