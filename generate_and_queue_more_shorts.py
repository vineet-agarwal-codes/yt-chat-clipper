"""
One-Off Generator & Scheduler for Additional High-Retention Shorts
Pulls unused segments from IShowSpeed's GTA 6 Stream (hwSg39yIBGU) and renders:
1. Speech-aware word snapping via faster-whisper.
2. Full 16:9 uncropped width with ambient backdrop.
3. Bricolage Grotesque ExtraBold title badges.
4. Persistent yellow CTA button.
5. Exact hardcoded compilation links (Part 1: c1vs8AJFJ70, Part 2: dAiQFRtwhUo).
6. Enqueues into pipeline.db for automated prime-time release by the 15-min cron governor.
"""

import os
import sys
import time
from datetime import datetime, timezone

from video_clipper import VideoClipper
from speech_boundary_refiner import SpeechBoundaryRefiner
from upload_queue import enqueue_upload
import pipeline_db

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
OUTPUT_DIR = os.path.join(BASE_DIR, "output/gta6_shorts")
SEGMENTS_DIR = os.path.join(BASE_DIR, "output/gta6_compilations/temp_segments")
os.makedirs(OUTPUT_DIR, exist_ok=True)

clipper = VideoClipper(output_dir=OUTPUT_DIR)
refiner = SpeechBoundaryRefiner()

# Define the candidate segments to convert to high-retention Shorts
SHORTS_SPECS = [
    {
        "short_index": 6,
        "raw_segment_file": "seg_8_32387_raw.mp4",
        "title_hook": "IShowSpeed Finds The Strongest NPC In GTA 6",
        "part_compilation_id": "c1vs8AJFJ70",
        "part_label": "Part 1",
        "search_start": 3.0,
        "search_end": 56.0,
        "slot_time": "2026-11-24 16:00:00 UTC",
        "slot_epoch": datetime(2026, 11, 24, 16, 0, tzinfo=timezone.utc).timestamp()
    },
    {
        "short_index": 7,
        "raw_segment_file": "seg_10_37487_raw.mp4",
        "title_hook": "When You Ask Speed For Help In GTA 6",
        "part_compilation_id": "c1vs8AJFJ70",
        "part_label": "Part 1",
        "search_start": 2.5,
        "search_end": 56.5,
        "slot_time": "2026-11-24 19:00:00 UTC",
        "slot_epoch": datetime(2026, 11, 24, 19, 0, tzinfo=timezone.utc).timestamp()
    },
    {
        "short_index": 8,
        "raw_segment_file": "seg_6_52847_raw.mp4",
        "title_hook": "Bro Was Escaping For His Life In GTA 6",
        "part_compilation_id": "dAiQFRtwhUo",
        "part_label": "Part 2",
        "search_start": 3.0,
        "search_end": 54.5,
        "slot_time": "2026-11-24 21:30:00 UTC",
        "slot_epoch": datetime(2026, 11, 24, 21, 30, tzinfo=timezone.utc).timestamp()
    }
]


def generate_and_queue():
    print("======================================================================")
    print(f"🎬 GENERATING & ENQUEUEING 3 ADDITIONAL SHORTS FOR STREAM hwSg39yIBGU")
    print("======================================================================")

    for spec in SHORTS_SPECS:
        s_idx = spec["short_index"]
        seg_path = os.path.join(SEGMENTS_DIR, spec["raw_segment_file"])
        hook = spec["title_hook"]
        comp_id = spec["part_compilation_id"]
        comp_url = f"https://youtu.be/{comp_id}"
        out_name = f"GTA6_hwSg39yIBGU_short_{s_idx}"

        print(f"\n[Short #{s_idx}] Processing '{hook}' from {spec['raw_segment_file']}...")
        if not os.path.exists(seg_path):
            print(f"  ❌ Raw segment missing: {seg_path}")
            continue

        # 1. Speech boundary refinement
        print("  1. Snapping speech boundaries with faster-whisper...")
        boundary_res = refiner.refine_clip_boundaries(
            media_path=seg_path,
            estimated_start_sec=spec["search_start"],
            estimated_end_sec=spec["search_end"],
            min_duration=30.0,
            max_duration=65.0
        )
        clip_words = boundary_res.get("words", [])
        actual_start = boundary_res.get("refined_start", spec["search_start"])
        actual_end = boundary_res.get("refined_end", spec["search_end"])
        dur = boundary_res.get("duration", actual_end - actual_start)
        print(f"     Refined boundaries: {actual_start:.2f}s -> {actual_end:.2f}s (Duration: {dur:.1f}s)")

        # 2. Extract snapped clip (lossless fast copy)
        print("  2. Slicing audio-aligned clip (fast copy)...")
        snapped_raw = os.path.join(OUTPUT_DIR, f"{out_name}_raw.mp4")
        extract_cmd = [
            "ffmpeg", "-y",
            "-ss", str(actual_start),
            "-i", seg_path,
            "-t", str(dur),
            "-c", "copy",
            snapped_raw
        ]
        import subprocess
        subprocess.run(extract_cmd, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, check=True)

        # 3. Convert to Uncropped 16:9 Vertical Short with Ambient Backdrop and Badges
        print("  3. Rendering vertical 9:16 layout with Bricolage Grotesque badge & CTA...")
        rendered_short = clipper.convert_to_vertical_short(
            input_video_path=snapped_raw,
            output_name=out_name,
            title_hook=hook,
            layout="uncropped",
            words_for_subtitles=clip_words,
            clip_start_offset=actual_start
        )
        print(f"     ✅ Rendered Short: {rendered_short}")

        # 4. Enqueue into SQLite upload governor
        print(f"  4. Enqueueing into governor for {spec['slot_time']}...")
        short_desc = (
            f"{hook} in GTA 6!\n\n"
            f"👉 Watch the full {spec['part_label']} Stream Compilation here: {comp_url}\n\n"
            f"#shorts #gta6 #gtavi #IShowSpeed"
        )
        pinned_comment = (
            f"Rate this reaction from 1 to 10! 👇\n\n"
            f"Full {spec['part_label']} stream compilation linked here: {comp_url}"
        )

        job = enqueue_upload(
            video_path=rendered_short,
            title=f"{hook} #Shorts",
            description=short_desc,
            tags=["GTA 6", "GTA VI", "IShowSpeed", "shorts", "gaming highlights"],
            scheduled_epoch=spec["slot_epoch"],
            pinned_comment=pinned_comment,
            privacy_status="public",
            notify_subscribers=False,
            video_type="short",
            stream_id="hwSg39yIBGU"
        )
        print(f"     ✅ Successfully Enqueued Job: {job['id']} scheduled for {job['scheduled_utc']}")

    print("\n======================================================================")
    print("🎉 ALL 3 SHORTS GENERATED AND ENQUEUED SUCCESSFULLY!")
    print("======================================================================")


if __name__ == "__main__":
    generate_and_queue()
