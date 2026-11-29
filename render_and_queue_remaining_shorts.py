"""
Renders the remaining 4 Shorts from the 24-hour stream (Peaks #2, #3, #4, #5)
and enqueues them into the Automated Upload Queue spaced exactly 2 hours apart.
"""

import os
import shutil
import subprocess
import time
from upload_queue import enqueue_upload
from video_clipper import VideoClipper

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
SEGMENTS_DIR = os.path.join(BASE_DIR, "output/gta6_compilations/temp_segments")
SHORTS_DIR = os.path.join(BASE_DIR, "output/gta6_shorts")
WEB_SHORTS_DIR = os.path.join(BASE_DIR, "output/web_exports/shorts")
os.makedirs(SHORTS_DIR, exist_ok=True)
os.makedirs(WEB_SHORTS_DIR, exist_ok=True)

clipper = VideoClipper(output_dir=SHORTS_DIR)

# Remaining 4 peaks from hwSg39yIBGU (Peak #1 was already uploaded at ~12:02 UTC)
# Space each 2 hours apart from the previous:
# Short #1: ~12:02 UTC
# Short #2: 14:02 UTC
# Short #3: 16:02 UTC
# Short #4: 18:02 UTC
# Short #5: 20:02 UTC

SHORTS_CONFIG = [
    {
        "short_num": 2,
        "segment_file": "seg_9_35807_raw.mp4",
        "output_base": "GTA6_hwSg39yIBGU_short_2",
        "hook": "IShowSpeed Completely Lost It in GTA 6! 😭",
        "scheduled_epoch": 1795356120.0, # 14:02 UTC
        "pinned_comment": "Did Speed overreact here or was this totally justified? 💀 Full 13-min compilation on our channel!"
    },
    {
        "short_num": 3,
        "segment_file": "seg_7_54557_raw.mp4",
        "output_base": "GTA6_hwSg39yIBGU_short_3",
        "hook": "Rate This Reaction 1-10! 👇 (SLEEP)",
        "scheduled_epoch": 1795363320.0, # 16:02 UTC
        "pinned_comment": "Drop your rating 1-10 in the comments below! 👇 Watch full highlights on our channel!"
    },
    {
        "short_num": 4,
        "segment_file": "seg_1_42617_raw.mp4",
        "output_base": "GTA6_hwSg39yIBGU_short_4",
        "hook": "Bro Was NOT Ready For This in GTA 6 💀",
        "scheduled_epoch": 1795370520.0, # 18:02 UTC
        "pinned_comment": "Wait for the end 💀 Watch Part 2 for the full 13-minute compilation!"
    },
    {
        "short_num": 5,
        "segment_file": "seg_11_40907_raw.mp4",
        "output_base": "GTA6_hwSg39yIBGU_short_5",
        "hook": "GTA 6 Chat Went CRAZY! (SPEED)",
        "scheduled_epoch": 1795377720.0, # 20:02 UTC
        "pinned_comment": "Which GTA 6 moment was your favorite? Let us know in the comments!"
    }
]

print("🎬 Rendering and Scheduling Remaining 4 Shorts (Peaks 2 through 5)...")

for cfg in SHORTS_CONFIG:
    seg_path = os.path.join(SEGMENTS_DIR, cfg["segment_file"])
    if not os.path.exists(seg_path):
        print(f"❌ Segment file missing: {seg_path}")
        continue

    # 1. Trim to 45 seconds if needed
    trimmed_path = os.path.join(SHORTS_DIR, f"{cfg['output_base']}_trimmed.mp4")
    trim_cmd = [
        "ffmpeg", "-y",
        "-i", seg_path,
        "-t", "45",
        "-c", "copy",
        trimmed_path
    ]
    subprocess.run(trim_cmd, check=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)

    # 2. Convert to 9:16 vertical Short with QuickTime flags & CTA
    final_short = clipper.convert_to_vertical_short(
        input_video_path=trimmed_path,
        output_name=cfg["output_base"],
        title_hook=cfg["hook"]
    )
    print(f"✅ Rendered Short #{cfg['short_num']}: {final_short}")

    # Symlink to web exports
    web_symlink = os.path.join(WEB_SHORTS_DIR, os.path.basename(final_short))
    if os.path.exists(web_symlink) or os.path.islink(web_symlink):
        os.remove(web_symlink)
    os.symlink(final_short, web_symlink)

    # 3. Enqueue for automated 2-hour spaced upload
    enqueue_upload(
        video_path=final_short,
        title=f"{cfg['hook']} #Shorts",
        description=(
            f"Craziest GTA 6 moment #{cfg['short_num']} from IShowSpeed!\n"
            f"Watch the full 13-minute compilation on our channel: https://youtu.be/dAiQFRtwhUo\n\n"
            f"#shorts #gta6 #gtavi #ishowspeed"
        ),
        tags=["GTA 6", "GTA VI", "IShowSpeed", "Shorts", "Gaming"],
        scheduled_epoch=cfg["scheduled_epoch"],
        pinned_comment=cfg["pinned_comment"],
        privacy_status="public",
        notify_subscribers=False
    )

print("\n🎉 All 4 Shorts rendered and enqueued into 2-hour release schedule successfully!")
