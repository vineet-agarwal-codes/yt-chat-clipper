"""
Pipeline Database & Concurrency Engine (SQLite with WAL Mode)
Provides ACID guarantees, concurrency protection, and atomic transactions
across continuous_pipeline_runner, upload_queue daemon, and web_service.
"""

from contextlib import closing
import json
import os
import sqlite3
import tempfile
import time
import uuid
from typing import Any, Dict, List, Optional

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
DB_PATH = os.path.join(BASE_DIR, "pipeline.db")
LEGACY_QUEUE_FILE = os.path.join(BASE_DIR, "upload_queue.json")
LEGACY_LEDGER_FILE = os.path.join(BASE_DIR, "channel_uploads_ledger.json")


def get_db_connection() -> sqlite3.Connection:
    conn = sqlite3.connect(DB_PATH, timeout=10.0)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA journal_mode = WAL;")
    conn.execute("PRAGMA busy_timeout = 5000;")
    conn.execute("PRAGMA foreign_keys = ON;")
    return conn


def init_db() -> None:
    """Initialize database tables and indexes, and import legacy JSON state if fresh."""
    with closing(get_db_connection()) as conn:
        conn.executescript("""
        CREATE TABLE IF NOT EXISTS queue_jobs (
            id TEXT PRIMARY KEY,
            stream_id TEXT,
            video_type TEXT DEFAULT 'short',
            video_path TEXT NOT NULL,
            title TEXT NOT NULL,
            description TEXT,
            tags TEXT,
            scheduled_epoch REAL NOT NULL,
            scheduled_utc TEXT NOT NULL,
            pinned_comment TEXT,
            privacy_status TEXT DEFAULT 'public',
            notify_subscribers INTEGER DEFAULT 0,
            thumbnail_path TEXT,
            status TEXT DEFAULT 'pending',
            created_at REAL NOT NULL,
            updated_at REAL NOT NULL,
            published_video_id TEXT,
            published_url TEXT,
            published_at REAL,
            error TEXT,
            retry_count INTEGER DEFAULT 0
        );

        CREATE INDEX IF NOT EXISTS idx_queue_status_epoch ON queue_jobs (status, scheduled_epoch);
        CREATE INDEX IF NOT EXISTS idx_queue_stream ON queue_jobs (stream_id);

        CREATE TABLE IF NOT EXISTS channel_ledger (
            video_id TEXT PRIMARY KEY,
            title TEXT,
            url TEXT,
            video_type TEXT DEFAULT 'short',
            published_at REAL NOT NULL,
            views INTEGER DEFAULT 0,
            likes INTEGER DEFAULT 0,
            comments INTEGER DEFAULT 0,
            stats_json TEXT,
            updated_at REAL NOT NULL
        );

        CREATE INDEX IF NOT EXISTS idx_ledger_pub_time ON channel_ledger (published_at);

        CREATE TABLE IF NOT EXISTS stream_pipeline_stages (
            stream_id TEXT PRIMARY KEY,
            title TEXT,
            stage TEXT NOT NULL,
            compilation_video_id TEXT,
            shorts_enqueued INTEGER DEFAULT 0,
            updated_at REAL NOT NULL,
            details_json TEXT
        );
        """)

        # Migration: ensure thumbnail_path column exists
        cols = {r["name"] for r in conn.execute("PRAGMA table_info(queue_jobs)").fetchall()}
        if "thumbnail_path" not in cols:
            conn.execute("ALTER TABLE queue_jobs ADD COLUMN thumbnail_path TEXT;")

        # Check if table is empty; if so, migrate legacy JSON data
        cursor = conn.cursor()
        cursor.execute("SELECT COUNT(*) FROM queue_jobs")
        count = cursor.fetchone()[0]
        if count == 0 and os.path.exists(LEGACY_QUEUE_FILE):
            _import_legacy_queue(conn)

        cursor.execute("SELECT COUNT(*) FROM channel_ledger")
        ledger_count = cursor.fetchone()[0]
        if ledger_count == 0 and os.path.exists(LEGACY_LEDGER_FILE):
            _import_legacy_ledger(conn)
        conn.commit()


def _import_legacy_queue(conn: sqlite3.Connection) -> None:
    try:
        with open(LEGACY_QUEUE_FILE, "r", encoding="utf-8") as f:
            queue = json.load(f)
        for item in queue:
            tags_str = json.dumps(item.get("tags", []))
            conn.execute("""
            INSERT OR IGNORE INTO queue_jobs (
                id, stream_id, video_type, video_path, title, description, tags,
                scheduled_epoch, scheduled_utc, pinned_comment, privacy_status,
                notify_subscribers, thumbnail_path, status, created_at, updated_at,
                published_video_id, published_url, published_at, error
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """, (
                item["id"],
                item.get("stream_id"),
                item.get("video_type", "short"),
                item["video_path"],
                item["title"],
                item.get("description", ""),
                tags_str,
                item["scheduled_epoch"],
                item["scheduled_utc"],
                item.get("pinned_comment"),
                item.get("privacy_status", "public"),
                1 if item.get("notify_subscribers") else 0,
                item.get("thumbnail_path"),
                item.get("status", "pending"),
                item.get("created_at", time.time()),
                time.time(),
                item.get("published_video_id"),
                item.get("published_url"),
                item.get("published_at"),
                item.get("error")
            ))
        conn.commit()
    except Exception as e:
        print(f"Note: Error importing legacy queue: {e}")


def _import_legacy_ledger(conn: sqlite3.Connection) -> None:
    try:
        with open(LEGACY_LEDGER_FILE, "r", encoding="utf-8") as f:
            ledger = json.load(f)
        for vid, item in ledger.items():
            stats = item.get("stats", {})
            conn.execute("""
            INSERT OR IGNORE INTO channel_ledger (
                video_id, title, url, video_type, published_at,
                views, likes, comments, stats_json, updated_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """, (
                vid,
                item.get("title", ""),
                item.get("url", f"https://youtu.be/{vid}"),
                item.get("type", "short"),
                item.get("published_at", time.time()),
                stats.get("views", 0),
                stats.get("likes", 0),
                stats.get("comments", 0),
                json.dumps(stats),
                time.time()
            ))
        conn.commit()
    except Exception as e:
        print(f"Note: Error importing legacy ledger: {e}")


def sync_db_to_legacy_json() -> None:
    """Exports SQLite records to JSON files using atomic renames to prevent partial reads."""
    try:
        with closing(get_db_connection()) as conn:
            # 1. Export Queue
            rows = conn.execute("SELECT * FROM queue_jobs ORDER BY scheduled_epoch ASC").fetchall()
            queue = []
            for r in rows:
                tags = []
                if r["tags"]:
                    try:
                        tags = json.loads(r["tags"])
                    except Exception:
                        tags = []
                queue.append({
                    "id": r["id"],
                    "stream_id": r["stream_id"],
                    "video_type": r["video_type"],
                    "video_path": r["video_path"],
                    "title": r["title"],
                    "description": r["description"],
                    "tags": tags,
                    "scheduled_epoch": r["scheduled_epoch"],
                    "scheduled_utc": r["scheduled_utc"],
                    "pinned_comment": r["pinned_comment"],
                    "privacy_status": r["privacy_status"],
                    "notify_subscribers": bool(r["notify_subscribers"]),
                    "thumbnail_path": r["thumbnail_path"] if "thumbnail_path" in r.keys() else None,
                    "status": r["status"],
                    "created_at": r["created_at"],
                    "published_video_id": r["published_video_id"],
                    "published_url": r["published_url"],
                    "published_at": r["published_at"],
                    "error": r["error"]
                })

            # Atomic write for queue file
            fd, tmp_queue = tempfile.mkstemp(dir=BASE_DIR, prefix="queue_tmp_", suffix=".json")
            with os.fdopen(fd, "w", encoding="utf-8") as f:
                json.dump(queue, f, indent=2)
            os.replace(tmp_queue, LEGACY_QUEUE_FILE)

            # 2. Export Ledger
            l_rows = conn.execute("SELECT * FROM channel_ledger ORDER BY published_at DESC").fetchall()
            ledger = {}
            for r in l_rows:
                stats = {"views": r["views"], "likes": r["likes"], "comments": r["comments"]}
                if r["stats_json"]:
                    try:
                        stats = json.loads(r["stats_json"])
                    except Exception:
                        pass
                ledger[r["video_id"]] = {
                    "video_id": r["video_id"],
                    "title": r["title"],
                    "url": r["url"],
                    "type": r["video_type"],
                    "published_at": r["published_at"],
                    "stats": stats
                }

            # Atomic write for ledger file
            fd, tmp_ledger = tempfile.mkstemp(dir=BASE_DIR, prefix="ledger_tmp_", suffix=".json")
            with os.fdopen(fd, "w", encoding="utf-8") as lf:
                json.dump(ledger, lf, indent=2)
            os.replace(tmp_ledger, LEGACY_LEDGER_FILE)
    except Exception as e:
        print(f"Warning syncing SQLite to legacy JSON: {e}")


def enqueue_job_db(job: Dict[str, Any]) -> None:
    tags_str = json.dumps(job.get("tags", []))
    now = time.time()
    with closing(get_db_connection()) as conn:
        conn.execute("""
        INSERT INTO queue_jobs (
            id, stream_id, video_type, video_path, title, description, tags,
            scheduled_epoch, scheduled_utc, pinned_comment, privacy_status,
            notify_subscribers, thumbnail_path, status, created_at, updated_at
        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        """, (
            job["id"],
            job.get("stream_id"),
            job.get("video_type", "short"),
            job["video_path"],
            job["title"],
            job.get("description", ""),
            tags_str,
            job["scheduled_epoch"],
            job["scheduled_utc"],
            job.get("pinned_comment"),
            job.get("privacy_status", "public"),
            1 if job.get("notify_subscribers") else 0,
            job.get("thumbnail_path"),
            "pending",
            job.get("created_at", now),
            now
        ))
        conn.commit()
    sync_db_to_legacy_json()


def claim_next_due_job(now_epoch: float) -> Optional[Dict[str, Any]]:
    """
    Atomically finds the next eligible pending job (where scheduled_epoch <= now_epoch)
    and transitions its status to 'uploading' in a single transaction.
    """
    with closing(get_db_connection()) as conn:
        cursor = conn.cursor()
        cursor.execute("""
        SELECT id FROM queue_jobs
        WHERE status = 'pending' AND scheduled_epoch <= ?
        ORDER BY scheduled_epoch ASC LIMIT 1
        """, (now_epoch,))
        row = cursor.fetchone()
        if not row:
            return None

        job_id = row["id"]
        cursor.execute("""
        UPDATE queue_jobs
        SET status = 'uploading', updated_at = ?
        WHERE id = ? AND status = 'pending'
        """, (time.time(), job_id))

        if cursor.rowcount == 0:
            return None

        cursor.execute("SELECT * FROM queue_jobs WHERE id = ?", (job_id,))
        claimed = dict(cursor.fetchone())
        conn.commit()

    sync_db_to_legacy_json()
    return claimed


def update_job_status_db(
    job_id: str,
    status: str,
    video_id: Optional[str] = None,
    url: Optional[str] = None,
    error: Optional[str] = None
) -> None:
    now = time.time()
    with closing(get_db_connection()) as conn:
        conn.execute("""
        UPDATE queue_jobs
        SET status = ?, published_video_id = coalesce(?, published_video_id),
            published_url = coalesce(?, published_url),
            published_at = CASE WHEN ? = 'published' THEN ? ELSE published_at END,
            error = ?, updated_at = ?
        WHERE id = ?
        """, (status, video_id, url, status, now, error, now, job_id))
        conn.commit()
    sync_db_to_legacy_json()


def reschedule_job_db(job_id: str, new_epoch: float, new_utc: str) -> None:
    with closing(get_db_connection()) as conn:
        conn.execute("""
        UPDATE queue_jobs
        SET scheduled_epoch = ?, scheduled_utc = ?, status = 'pending', updated_at = ?
        WHERE id = ?
        """, (new_epoch, new_utc, time.time(), job_id))
        conn.commit()
    sync_db_to_legacy_json()


def recover_stuck_uploading_jobs(timeout_sec: float = 1800.0) -> int:
    """Sets jobs stuck in 'uploading' longer than timeout to 'needs_review' to prevent duplicates."""
    cutoff = time.time() - timeout_sec
    with closing(get_db_connection()) as conn:
        cursor = conn.cursor()
        cursor.execute("""
        UPDATE queue_jobs
        SET status = 'needs_review', error = 'Stuck in uploading beyond timeout', updated_at = ?
        WHERE status = 'uploading' AND updated_at < ?
        """, (time.time(), cutoff))
        recovered = cursor.rowcount
        conn.commit()
    if recovered > 0:
        sync_db_to_legacy_json()
    return recovered


def record_ledger_entry_db(
    video_id: str,
    title: str,
    url: str,
    video_type: str,
    published_at: float,
    stats: Optional[Dict[str, Any]] = None
) -> None:
    stats = stats or {"views": 0, "likes": 0, "comments": 0}
    now = time.time()
    with closing(get_db_connection()) as conn:
        conn.execute("""
        INSERT INTO channel_ledger (
            video_id, title, url, video_type, published_at,
            views, likes, comments, stats_json, updated_at
        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        ON CONFLICT(video_id) DO UPDATE SET
            title = excluded.title,
            url = excluded.url,
            views = excluded.views,
            likes = excluded.likes,
            comments = excluded.comments,
            stats_json = excluded.stats_json,
            updated_at = excluded.updated_at
        """, (
            video_id, title, url, video_type, published_at,
            stats.get("views", 0), stats.get("likes", 0), stats.get("comments", 0),
            json.dumps(stats), now
        ))
        conn.commit()
    sync_db_to_legacy_json()


def get_compilation_url_for_stream(stream_id: Optional[str]) -> Optional[str]:
    """Retrieves the published URL of the compilation specifically belonging to stream_id."""
    if not stream_id:
        return get_latest_compilation_url()
    with closing(get_db_connection()) as conn:
        row = conn.execute("""
        SELECT published_url FROM queue_jobs
        WHERE stream_id = ? AND video_type = 'compilation' AND status = 'published'
        ORDER BY published_at DESC LIMIT 1
        """, (stream_id,)).fetchone()
        if row and row["published_url"]:
            return row["published_url"]
    return get_latest_compilation_url()


def get_published_shorts_for_stream(stream_id: str) -> List[str]:
    """Returns all published Short video_ids belonging to stream_id (for retroactive linking)."""
    if not stream_id:
        return []
    with closing(get_db_connection()) as conn:
        rows = conn.execute("""
        SELECT published_video_id FROM queue_jobs
        WHERE stream_id = ? AND video_type = 'short' AND status = 'published'
          AND published_video_id IS NOT NULL
        ORDER BY published_at ASC
        """, (stream_id,)).fetchall()
        return [r["published_video_id"] for r in rows if r["published_video_id"]]


def get_latest_compilation_url() -> Optional[str]:
    """Finds the most recently published long-form compilation URL."""
    with closing(get_db_connection()) as conn:
        row = conn.execute("""
        SELECT url FROM channel_ledger
        WHERE video_type = 'compilation'
        ORDER BY published_at DESC LIMIT 1
        """).fetchone()
        if row and row["url"]:
            return row["url"]
    return None


def get_published_timestamps_db(window_sec: float = 86400.0) -> List[float]:
    cutoff = time.time() - window_sec
    with closing(get_db_connection()) as conn:
        rows = conn.execute("""
        SELECT published_at FROM channel_ledger
        WHERE published_at >= ?
        ORDER BY published_at ASC
        """, (cutoff,)).fetchall()
        return [r["published_at"] for r in rows]


def get_all_queue_jobs_db() -> List[Dict[str, Any]]:
    with closing(get_db_connection()) as conn:
        rows = conn.execute("SELECT * FROM queue_jobs ORDER BY scheduled_epoch ASC").fetchall()
        return [dict(r) for r in rows]


def record_stream_stage(stream_id: str, stage: str, title: Optional[str] = None, details: Optional[Dict[str, Any]] = None) -> None:
    """Track pipeline lifecycle stage for a stream (claimed, chat_sampled, rendering, completed, failed)."""
    now = time.time()
    details_str = json.dumps(details or {})
    with closing(get_db_connection()) as conn:
        conn.execute("""
        INSERT INTO stream_pipeline_stages (stream_id, title, stage, updated_at, details_json)
        VALUES (?, ?, ?, ?, ?)
        ON CONFLICT(stream_id) DO UPDATE SET
            stage = excluded.stage,
            title = COALESCE(excluded.title, stream_pipeline_stages.title),
            updated_at = excluded.updated_at,
            details_json = excluded.details_json
        """, (stream_id, title, stage, now, details_str))
        conn.commit()


def mark_stream_failed(stream_id: str, reason: str, title: Optional[str] = None) -> int:
    """Record a failure for a stream and return total failed attempts."""
    now = time.time()
    with closing(get_db_connection()) as conn:
        row = conn.execute("SELECT details_json FROM stream_pipeline_stages WHERE stream_id = ?", (stream_id,)).fetchone()
        details = json.loads(row["details_json"]) if row and row["details_json"] else {}
        attempts = details.get("failed_attempts", 0) + 1
        details["failed_attempts"] = attempts
        details["last_error"] = reason
        details_str = json.dumps(details)

        stage = "blacklisted" if attempts >= 2 else "failed"
        conn.execute("""
        INSERT INTO stream_pipeline_stages (stream_id, title, stage, updated_at, details_json)
        VALUES (?, ?, ?, ?, ?)
        ON CONFLICT(stream_id) DO UPDATE SET
            stage = excluded.stage,
            title = COALESCE(excluded.title, stream_pipeline_stages.title),
            updated_at = excluded.updated_at,
            details_json = excluded.details_json
        """, (stream_id, title, stage, now, details_str))
        conn.commit()
        return attempts


def is_stream_blacklisted_or_processed(stream_id: str) -> bool:
    """Check if stream is blacklisted (failed >= 2 times) or already completed."""
    with closing(get_db_connection()) as conn:
        row = conn.execute("SELECT stage, details_json FROM stream_pipeline_stages WHERE stream_id = ?", (stream_id,)).fetchone()
        if not row:
            return False
        if row["stage"] in ("completed", "blacklisted"):
            return True
        details = json.loads(row["details_json"]) if row["details_json"] else {}
        return details.get("failed_attempts", 0) >= 2


# Initialize schema and migrations on import
init_db()
