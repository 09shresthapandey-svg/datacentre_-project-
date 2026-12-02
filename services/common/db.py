"""PostgreSQL: the durable record of jobs and predicted labels.

Duplicate protection: `results.job_id` is the PRIMARY KEY and the worker inserts with
ON CONFLICT DO NOTHING, so a job that is redelivered (for example after a worker crash)
can never create a second result row.
"""
import logging
import threading
from contextlib import contextmanager

log = logging.getLogger("db")

SCHEMA = """
CREATE TABLE IF NOT EXISTS jobs (
    job_id      TEXT PRIMARY KEY,
    image_hash  CHAR(64) NOT NULL,
    object_key  TEXT NOT NULL,
    status      TEXT NOT NULL,
    error       TEXT,
    cached      BOOLEAN NOT NULL DEFAULT FALSE,
    worker      TEXT,
    created_at  TIMESTAMPTZ NOT NULL DEFAULT clock_timestamp(),
    finished_at TIMESTAMPTZ
);
CREATE TABLE IF NOT EXISTS results (
    job_id     TEXT PRIMARY KEY REFERENCES jobs(job_id) ON DELETE CASCADE,
    labels     JSONB NOT NULL,
    created_at TIMESTAMPTZ NOT NULL DEFAULT clock_timestamp()
);
CREATE INDEX IF NOT EXISTS jobs_status_idx ON jobs(status);
"""


class JobStore:
    def __init__(self, dsn: str, minconn: int = 1, maxconn: int = 10):
        from psycopg2.pool import ThreadedConnectionPool
        self._pool = ThreadedConnectionPool(minconn, maxconn, dsn)
        # ThreadedConnectionPool raises "pool exhausted" instead of waiting. Under a burst of requests
        # that surfaced as HTTP 503 errors, so callers wait for a free connection here instead.
        self._slots = threading.BoundedSemaphore(maxconn)

    @contextmanager
    def _cursor(self):
        self._slots.acquire()                      # wait for a free connection slot
        try:
            conn = self._pool.getconn()
            try:
                with conn.cursor() as cur:
                    yield cur
                conn.commit()
            except Exception:
                try:
                    conn.rollback()
                except Exception:  # connection already broken
                    pass
                raise
            finally:
                self._pool.putconn(conn, close=bool(conn.closed))
        finally:
            self._slots.release()

    # ---- schema ---------------------------------------------------------------
    def init_schema(self) -> None:
        with self._cursor() as cur:
            cur.execute("SELECT pg_advisory_xact_lock(727)")  # API and workers may start together
            cur.execute(SCHEMA)

    # ---- writes ---------------------------------------------------------------
    def create_job(self, job_id: str, image_hash: str, object_key: str, status: str = "queued") -> None:
        with self._cursor() as cur:
            cur.execute(
                "INSERT INTO jobs (job_id, image_hash, object_key, status) VALUES (%s, %s, %s, %s)",
                (job_id, image_hash, object_key, status),
            )

    def mark_processing(self, job_id: str, worker: str) -> None:
        with self._cursor() as cur:
            cur.execute(
                "UPDATE jobs SET status = 'processing', worker = %s "
                "WHERE job_id = %s AND status IN ('queued', 'processing')",
                (worker, job_id),
            )

    def complete_job(self, job_id: str, labels: list, worker: str, cached: bool = False) -> bool:
        """Store the labels and mark the job done in ONE transaction.

        Returns True if this call wrote the result row, False if a result already existed
        (a duplicate delivery), in which case nothing is changed.
        """
        from psycopg2.extras import Json
        with self._cursor() as cur:
            cur.execute(
                "INSERT INTO results (job_id, labels) VALUES (%s, %s) ON CONFLICT (job_id) DO NOTHING",
                (job_id, Json(labels)),
            )
            inserted = cur.rowcount == 1
            cur.execute(
                "UPDATE jobs SET status = 'done', error = NULL, worker = %s, cached = %s, "
                "finished_at = clock_timestamp() WHERE job_id = %s AND status <> 'done'",
                (worker, cached, job_id),
            )
        return inserted

    def fail_job(self, job_id: str, error: str, worker: str = None) -> None:
        with self._cursor() as cur:
            cur.execute(
                "UPDATE jobs SET status = 'failed', error = %s, worker = COALESCE(%s, worker), "
                "finished_at = clock_timestamp() WHERE job_id = %s AND status <> 'done'",
                (error[:500], worker, job_id),
            )

    # ---- reads ----------------------------------------------------------------
    def get_job_status(self, job_id: str):
        with self._cursor() as cur:
            cur.execute("SELECT status FROM jobs WHERE job_id = %s", (job_id,))
            row = cur.fetchone()
        return row[0] if row else None

    def get_job(self, job_id: str):
        with self._cursor() as cur:
            cur.execute(
                "SELECT j.job_id, j.status, j.error, j.cached, j.worker, "
                "  CASE WHEN j.finished_at IS NULL THEN NULL "
                "       ELSE EXTRACT(EPOCH FROM (j.finished_at - j.created_at)) * 1000 END AS latency_ms, "
                "  r.labels "
                "FROM jobs j LEFT JOIN results r ON r.job_id = j.job_id WHERE j.job_id = %s",
                (job_id,),
            )
            row = cur.fetchone()
        if row is None:
            return None
        return {
            "job_id": row[0], "status": row[1], "error": row[2], "cached": row[3], "worker": row[4],
            "latency_ms": float(row[5]) if row[5] is not None else None, "labels": row[6],
        }

    def stats(self) -> dict:
        with self._cursor() as cur:
            cur.execute("SELECT status, count(*) FROM jobs GROUP BY status")
            by_status = {s: int(n) for s, n in cur.fetchall()}
            cur.execute("SELECT count(*), count(DISTINCT job_id) FROM jobs")
            jobs_total, jobs_distinct = cur.fetchone()
            cur.execute("SELECT count(*), count(DISTINCT job_id) FROM results")
            results_total, results_distinct = cur.fetchone()
            cur.execute("SELECT count(*) FROM jobs WHERE cached")
            cached = cur.fetchone()[0]
            cur.execute("SELECT count(*) FROM jobs j LEFT JOIN results r ON r.job_id = j.job_id "
                        "WHERE j.status = 'done' AND r.job_id IS NULL")
            done_without_result = cur.fetchone()[0]
        return {
            "jobs_total": int(jobs_total), "jobs_distinct": int(jobs_distinct),
            "results_total": int(results_total), "results_distinct": int(results_distinct),
            "by_status": by_status, "cached_jobs": int(cached),
            "done_without_result": int(done_without_result),
        }

    def reset(self) -> None:
        with self._cursor() as cur:
            cur.execute("TRUNCATE results, jobs")
