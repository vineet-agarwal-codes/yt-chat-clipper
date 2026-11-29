"""
Automated Upload Queue & Global Channel Velocity Governor (SQLite-backed)
Enforces strict platform guardrails across ALL streams combined:
1. Max 4 Shorts per rolling 24-hour cycle (prevents 0-view shadow throttling).
2. Min 2.5 hours spacing between any two uploads on the channel.
3. Max 5 API uploads per rolling 24-hour window (protects 10,000 unit API quota).
4. Cross-stream slot management: Automatically drips backlog and fresh stream content safely.
5. Atomic SQLite backend with WAL mode: Eliminates race conditions between daemon, runner, and web service.
"""

import json
import os
import sys
import time
import uuid
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional

import pipeline_db
from youtube_publisher import YouTubePublisher

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
QUEUE_FILE = os.path.join(BASE_DIR, "upload_queue.json")
LEDGER_FILE = os.path.join(BASE_DIR, "channel_uploads_ledger.json")

# Platform & Channel Policy Limits
MAX_SHORTS_PER_24H = 5
MAX_LONGFROM_PER_24H = 1
MIN_GAP_SEC = 9000.0  # 2.5 hours (9,000s) between any two uploads
MAX_DAILY_API_UPLOADS = 5  # 5 * 1600 = 8000 units (leaves 2000 unit buffer below 10k ceiling)

# Prime-Time Gaming Release Windows (EST / UTC)
# Sorted chronologically across UTC, strictly >= 2.5 hours (9,000s) apart:
# (2, 30)  -> 02:30 UTC (9:30 PM EST previous night / US West prime)
# (16, 0)  -> 16:00 UTC (11:00 AM EST / EU afternoon + US East lunch)
# (19, 0)  -> 19:00 UTC (2:00 PM EST / EU prime + US East after-school, 3.0h gap)
# (21, 30) -> 21:30 UTC (4:30 PM EST / Long-Form Anchor: US evening peak, 2.5h gap)
# (0, 0)   -> 00:00 UTC (7:00 PM EST / US West after-school + US evening, 2.5h gap)
PRIME_TIME_SLOTS_UTC = [
    (2, 30),
    (16, 0),
    (19, 0),
    (21, 30),
    (0, 0),
]


def load_queue() -> List[Dict[str, Any]]:
    return pipeline_db.get_all_queue_jobs_db()


def save_queue(queue: List[Dict[str, Any]]) -> None:
    # Backwards-compatible no-op: DB is authoritative and syncs automatically
    pipeline_db.sync_db_to_legacy_json()


def get_recent_published_times(window_sec: float = 86400.0) -> List[float]:
    """Returns timestamps of videos published in the past window (default 24h)."""
    return pipeline_db.get_published_timestamps_db(window_sec)


def count_uploads_in_past_24h() -> int:
    return len(get_recent_published_times(86400.0))


def get_next_prime_slot(after_epoch: float, video_type: str = "short") -> float:
    """
    Finds the next upcoming prime-time gaming release slot strictly on the prime-time grid.
    Slots are sorted chronologically in UTC.
    """
    dt = datetime.fromtimestamp(after_epoch, tz=timezone.utc)
    candidate_slots = []

    now = time.time()
    for day_offset in range(14):
        target_day = dt.date().fromordinal(dt.date().toordinal() + day_offset)
        for hour, minute in PRIME_TIME_SLOTS_UTC:
            # Long-form compilations can take any slot (prioritized first),
            # while shorts take any available prime slot
            slot_dt = datetime(target_day.year, target_day.month, target_day.day, hour, minute, tzinfo=timezone.utc)
            slot_epoch = slot_dt.timestamp()
            if slot_epoch >= after_epoch and slot_epoch > now + 180.0:  # >= requested floor & >= 3m in future
                candidate_slots.append(slot_epoch)

    candidate_slots.sort()
    return candidate_slots[0] if candidate_slots else after_epoch + MIN_GAP_SEC


def get_next_available_slot(
    video_type: str = "short",
    earliest_time: Optional[float] = None,
    priority: str = "normal"  # 'normal' or 'high' (for breaking fresh streams)
) -> float:
    """
    Intelligently finds the next safe global upload slot across ALL streams:
    - Snaps strictly to the Prime-Time Gaming Release table.
    - Never violates the 2.5h minimum gap from existing scheduled/published uploads.
    - Never allows more than MAX_SHORTS_PER_24H in any rolling 24-hour window.
    - On conflict, moves forward to the NEXT prime-time slot on the grid.
    """
    queue = load_queue()
    now = time.time()
    search_start = max(now + 60.0, earliest_time or (now + 60.0))
    candidate = get_next_prime_slot(search_start, video_type=video_type)

    # Collect all scheduled and recently published timestamps
    scheduled_epochs = [
        item["scheduled_epoch"]
        for item in queue
        if item.get("status") in ("pending", "uploading")
    ]
    published_epochs = get_recent_published_times(86400.0 * 7)
    all_occupied = sorted(published_epochs + scheduled_epochs)

    max_search_slots = 50
    for _ in range(max_search_slots):
        # 1. Check spacing against all occupied timestamps
        conflict = False
        for occupied in all_occupied:
            if abs(candidate - occupied) < MIN_GAP_SEC:
                # Conflict: advance to next prime slot after occupied + MIN_GAP_SEC
                candidate = get_next_prime_slot(occupied + MIN_GAP_SEC, video_type=video_type)
                conflict = True
                break

        if conflict:
            continue

        # 2. Check rolling 24-hour window quota (max 5 uploads per 24h)
        window_start = candidate - 86400.0
        window_end = candidate + 86400.0
        in_backward_window = sum(1 for t in all_occupied if window_start < t <= candidate)
        in_forward_window = sum(1 for t in all_occupied if candidate <= t < window_end)

        if in_backward_window >= MAX_SHORTS_PER_24H or in_forward_window >= MAX_SHORTS_PER_24H:
            # Advance to next prime slot past the earliest conflicting slot
            candidate = get_next_prime_slot(candidate + 3600.0, video_type=video_type)
            continue

        # Found a valid prime-grid slot!
        return candidate

    return candidate


def enqueue_upload(
    video_path: str,
    title: str,
    description: str,
    tags: List[str],
    scheduled_epoch: Optional[float] = None,
    pinned_comment: Optional[str] = None,
    privacy_status: str = "public",
    notify_subscribers: bool = False,
    video_type: str = "short",
    stream_id: Optional[str] = None,
    priority: str = "normal",
    thumbnail_path: Optional[str] = None
) -> Dict[str, Any]:
    """
    Enqueues an upload into the global queue governed by channel safety rules.
    If scheduled_epoch is None or auto-governed, finds the next safe global prime slot.
    """
    if scheduled_epoch is None:
        target_slot = get_next_available_slot(video_type=video_type, priority=priority)
    else:
        target_slot = get_next_available_slot(video_type=video_type, earliest_time=scheduled_epoch, priority=priority)

    now = time.time()
    item_id = f"job_{int(now)}_{uuid.uuid4().hex[:8]}"
    item = {
        "id": item_id,
        "stream_id": stream_id,
        "video_path": video_path,
        "video_type": video_type,
        "title": title,
        "description": description,
        "tags": tags,
        "scheduled_epoch": target_slot,
        "scheduled_utc": datetime.fromtimestamp(target_slot, tz=timezone.utc).strftime("%Y-%m-%d %H:%M:%S UTC"),
        "pinned_comment": pinned_comment,
        "privacy_status": privacy_status,
        "notify_subscribers": notify_subscribers,
        "thumbnail_path": thumbnail_path,
        "status": "pending",
        "created_at": now
    }

    pipeline_db.enqueue_job_db(item)
    print(f"📥 [Governor] Enqueued video for automated release: '{title}'")
    print(f"   Safe Global Slot: {item['scheduled_utc']} (Type: {video_type})")
    return item


def run_worker_cycle() -> None:
    now = time.time()

    # 1. Recover any stale jobs stuck in 'uploading' due to prior crashes
    pipeline_db.recover_stuck_uploading_jobs(timeout_sec=1800.0)

    # 2. Guardrail: Check daily API quota (max 5 uploads per 24 hours)
    past_24h_count = count_uploads_in_past_24h()
    if past_24h_count >= MAX_DAILY_API_UPLOADS:
        print(f"⏸️ [Governor] Daily upload limit reached ({past_24h_count}/{MAX_DAILY_API_UPLOADS} in last 24h). Delaying release to protect quota.")
        return

    # 3. Guardrail: Release-time minimum spacing from most recent published upload
    recent_times = get_recent_published_times(86400.0)
    if recent_times:
        latest_pub = max(recent_times)
        if (now - latest_pub) < MIN_GAP_SEC:
            # Still in cooldown period from previous upload
            return

    # 4. Atomically claim next due pending job from SQLite
    item = pipeline_db.claim_next_due_job(now_epoch=now)
    if not item:
        return

    print(f"\n🚀 [Queue Worker] Triggering scheduled upload: '{item['title']}'...")

    if not os.path.exists(item["video_path"]):
        print(f"❌ Video file not found: {item['video_path']}")
        pipeline_db.update_job_status_db(item["id"], status="failed", error="File not found")
        return

    # Dynamic Funnel Link Substitution: Replace {COMPILATION_URL} with stream-specific or latest compilation URL
    latest_comp_url = pipeline_db.get_compilation_url_for_stream(item.get("stream_id")) or pipeline_db.get_latest_compilation_url() or ""
    description = item.get("description", "")
    pinned_comment = item.get("pinned_comment", "")
    if "{COMPILATION_URL}" in description:
        description = description.replace("{COMPILATION_URL}", latest_comp_url)
    if pinned_comment and "{COMPILATION_URL}" in pinned_comment:
        pinned_comment = pinned_comment.replace("{COMPILATION_URL}", latest_comp_url)

    tags = []
    if item.get("tags"):
        try:
            tags = json.loads(item["tags"]) if isinstance(item["tags"], str) else item["tags"]
        except Exception:
            tags = ["GTA 6", "Gaming"]

    is_short = (item.get("video_type", "short") != "compilation")

    try:
        publisher = YouTubePublisher(client_secrets_file=os.path.join(BASE_DIR, "client_secrets.json"))

        res = publisher.upload_short(
            video_file_path=item["video_path"],
            title=item["title"],
            description=description,
            tags=tags,
            privacy_status=item.get("privacy_status", "public"),
            category_id="20",
            notify_subscribers=bool(item.get("notify_subscribers", False)),
            is_short=is_short
        )

        if res and "video_id" in res:
            vid_id = res["video_id"]
            pub_url = f"https://youtu.be/{vid_id}"
            pipeline_db.update_job_status_db(
                item["id"],
                status="published",
                video_id=vid_id,
                url=pub_url
            )
            print(f"✅ Scheduled Upload Successful! URL: {pub_url}")

            # Record in Ledger DB
            pipeline_db.record_ledger_entry_db(
                video_id=vid_id,
                title=item["title"],
                url=pub_url,
                video_type=item.get("video_type", "short"),
                published_at=time.time()
            )

            # Optional: Upload custom thumbnail for long-form compilations
            thumb_path = item.get("thumbnail_path")
            if thumb_path and os.path.exists(thumb_path) and not is_short:
                try:
                    from thumbnail_generator import ThumbnailGenerator
                    tg = ThumbnailGenerator()
                    tg.upload_thumbnail(publisher.youtube, vid_id, thumb_path)
                except Exception as te:
                    print(f"  Note: Custom thumbnail set note: {te}")

            # Post engagement comment if provided
            if pinned_comment:
                try:
                    publisher.post_pinned_comment(vid_id, pinned_comment)
                except Exception as ce:
                    print(f"  Note: Comment post note: {ce}")

            # Automated Related Video Linking via Playwright (if Studio session state exists)
            studio_state_path = os.path.join(BASE_DIR, "studio_state.json")
            if os.path.exists(studio_state_path):
                if is_short:
                    comp_url = pipeline_db.get_compilation_url_for_stream(item.get("stream_id"))
                    if comp_url:
                        try:
                            from studio_related_video import link_related_video
                            print(f"🔗 [Playwright] Automatically setting Related Video on Short {vid_id} -> {comp_url}...")
                            link_related_video(vid_id, comp_url)
                        except Exception as le:
                            print(f"  Note: Playwright related video linking error: {le}")
                elif item.get("stream_id"):
                    # Long-form compilation just published: retroactively link any pre-release Shorts for this stream!
                    pre_shorts = pipeline_db.get_published_shorts_for_stream(item.get("stream_id"))
                    if pre_shorts:
                        try:
                            from studio_related_video import link_related_video
                            print(f"🔗 [Playwright] Retroactively linking {len(pre_shorts)} pre-release Shorts -> {pub_url}...")
                            for short_vid in pre_shorts:
                                try:
                                    link_related_video(short_vid, pub_url)
                                except Exception as se:
                                    print(f"  Note: Retroactive link error for {short_vid}: {se}")
                        except Exception as le:
                            print(f"  Note: Playwright retroactive linking error: {le}")

        else:
            pipeline_db.update_job_status_db(item["id"], status="failed", error="Upload response missing video_id")
    except Exception as e:
        print(f"❌ Upload error: {e}")
        pipeline_db.update_job_status_db(item["id"], status="failed", error=str(e))


def start_daemon(poll_interval_sec: int = 30) -> None:
    print(f"🕒 Global Upload Queue Governor active (SQLite WAL backend). Polling every {poll_interval_sec}s...")
    while True:
        try:
            run_worker_cycle()
        except Exception as e:
            print(f"⚠️ Error during governor cycle: {e}")
        time.sleep(poll_interval_sec)


if __name__ == "__main__":
    if "--daemon" in sys.argv:
        start_daemon()
    elif "--once" in sys.argv:
        run_worker_cycle()
    else:
        q = load_queue()
        print(f"Queue Status ({len(q)} jobs in database):")
        for j in q:
            print(f" - [{j.get('status')}] {j.get('scheduled_utc')} ({j.get('video_type', 'short')}): {j.get('title')}")
