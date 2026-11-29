"""
Autonomous Multi-Stream Continuous Pipeline Daemon
Orchestrates the entire end-to-end automation cycle continuously:
1. Automated Discovery of trending GTA 6 streams from top creators (IShowSpeed, Kai, xQc, etc.)
2. Full-timeline chat sampling across the entire broadcast
3. Strict Non-Maximum Suppression (zero overlapping clips)
4. Building 8+ min mid-roll ad compilations with chapters
5. Rendering 5 distinct vertical Shorts with Apple QuickTime flags & visual CTAs
6. Safe Global Release Queueing (2.5h spacing, max 4 shorts/day, API quota protection)
7. Automatic performance feedback collection via YouTube Analytics
"""

import argparse
import json
import os
import sys
import time
from datetime import datetime, timezone
from typing import Any, Dict, List

from multi_stream_scheduler import MultiStreamClipper
from insights_feedback_loop import ChannelInsightsEngine
from upload_queue import count_uploads_in_past_24h, load_queue

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
STATUS_FILE = os.path.join(BASE_DIR, "continuous_pipeline_status.json")

# Fallback search queries targeting top GTA 6 streamers
SEARCH_QUERIES = [
    "GTA 6 stream",
    "IShowSpeed GTA 6",
    "Kai Cenat GTA 6 stream",
    "xQc GTA 6 stream",
    "GTA 6 full stream vod",
    "Ludwig GTA 6 stream"
]


def update_status(data: Dict[str, Any]) -> None:
    data["updated_at"] = time.time()
    data["updated_utc"] = datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%S UTC")
    with open(STATUS_FILE, "w", encoding="utf-8") as f:
        json.dump(data, f, indent=2)


def run_single_pipeline_cycle(upload: bool = True, privacy: str = "public") -> Dict[str, Any]:
    print("\n" + "=" * 75)
    print("🤖 AUTONOMOUS PIPELINE CYCLE STARTED")
    print(f"Time: {datetime.now(timezone.utc).strftime('%Y-%m-%d %H:%M:%S UTC')}")
    print("=" * 75)

    # Empty-Queue Trigger: Wait until ALL pending/uploading jobs from the previous stream finish
    queue = load_queue()
    active_jobs = [item for item in queue if item.get("status") in ("pending", "uploading")]
    if len(active_jobs) > 0:
        print(f"⏸️ Queue still has {len(active_jobs)} pending/uploading jobs. Waiting until pipeline is empty before starting next stream.")
        cycle_summary = {
            "last_run_epoch": time.time(),
            "last_run_utc": datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%S UTC"),
            "status": "queue_active_waiting",
            "pending_queue_count": len(active_jobs),
            "uploads_in_past_24h": count_uploads_in_past_24h()
        }
        update_status(cycle_summary)
        return cycle_summary

    scheduler = MultiStreamClipper(base_dir=BASE_DIR)
    processed_result = None

    # Try each query until an unprocessed stream with chat replay is found
    for query in SEARCH_QUERIES:
        print(f"\n🔍 Searching candidates for query: '{query}'...")
        try:
            res = scheduler.run_next_stream_cycle(query=query, upload=upload, privacy=privacy)
            if res.get("success"):
                processed_result = res
                break
            else:
                print(f"  Query '{query}' produced no new clippable streams: {res.get('reason')}")
        except Exception as e:
            print(f"  ❌ Error processing query '{query}': {e}")
            continue

    # Run insights feedback loop to collect performance data on past uploads
    print("\n📊 Updating YouTube performance feedback loop...")
    try:
        insights = ChannelInsightsEngine(base_dir=BASE_DIR)
        insights_report = insights.fetch_all_insights()
        print(f"✅ Insights feedback cycle completed ({insights_report.get('total_videos', 0)} videos tracked, {insights_report.get('total_views', 0)} total views).")
    except Exception as e:
        print(f"  Note: Insights update warning: {e}")

    # Check status of global upload queue
    queue = load_queue()
    pending_shorts = [item for item in queue if item.get("status") == "pending"]
    past_24h_uploads = count_uploads_in_past_24h()

    cycle_summary = {
        "last_run_epoch": time.time(),
        "last_run_utc": datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%S UTC"),
        "stream_processed": processed_result.get("title") if processed_result else None,
        "channel": processed_result.get("channel") if processed_result else None,
        "compilations_built": processed_result.get("compilations_count", 0) if processed_result else 0,
        "shorts_enqueued": processed_result.get("shorts_count", 0) if processed_result else 0,
        "pending_queue_count": len(pending_shorts),
        "uploads_in_past_24h": past_24h_uploads,
        "status": "idle" if processed_result else "no_new_streams"
    }
    update_status(cycle_summary)

    print("\n" + "=" * 75)
    print(f"🏁 PIPELINE CYCLE FINISHED. Pending in Queue: {len(pending_shorts)} | Uploads (24h): {past_24h_uploads}/5")
    print("=" * 75)
    return cycle_summary


def start_continuous_runner(interval_hours: float = 72.0, upload: bool = True, privacy: str = "public") -> None:
    interval_sec = int(interval_hours * 3600)
    print(f"\n🚀 Autonomous Multi-Stream Daemon started!")
    print(f"   Cycle Interval: {interval_hours:.1f} hours ({interval_sec} seconds / 3 days)")
    print(f"   Upload Mode: {upload} (Privacy: {privacy})")
    print(f"   Global Upload Guardrails: Active (Max 4 shorts/24h, 2.5h spacing)")

    while True:
        try:
            run_single_pipeline_cycle(upload=upload, privacy=privacy)
        except Exception as e:
            print(f"❌ Unhandled error in pipeline cycle: {e}")
            update_status({"status": "error", "error": str(e)})

        print(f"\n💤 Sleeping for {interval_hours:.1f} hours (3 days) until next scheduled stream sweep...")
        time.sleep(interval_sec)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Autonomous Multi-Stream Continuous Pipeline Daemon")
    parser.add_argument("--interval", type=float, default=72.0, help="Hours between discovery sweeps (default: 72.0 = 3 days)")
    parser.add_argument("--once", action="store_true", help="Run a single cycle and exit")
    parser.add_argument("--upload", action="store_true", default=True, help="Auto-upload to YouTube")
    parser.add_argument("--privacy", default="public", choices=["public", "unlisted", "private"], help="Upload privacy")

    args = parser.parse_args()

    if args.once:
        run_single_pipeline_cycle(upload=args.upload, privacy=args.privacy)
    else:
        start_continuous_runner(interval_hours=args.interval, upload=args.upload, privacy=args.privacy)
