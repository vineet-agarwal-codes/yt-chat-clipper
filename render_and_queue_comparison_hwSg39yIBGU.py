"""
Option B + Hook-First Render & Queue Script for hwSg39yIBGU (13 Clips -> 15 Uploads):
1. Runs unified multimodal director (direct_multimodal_short) on each of the 13 clips.
2. Slices 2-4s curiosity hooks -> stitches all 13 hooks into Short #1 (Hook Montage Trailer).
3. Prepends each clip's 2-4s hook to its Short (#2-#14).
4. Builds the Long-Form Compilation with Top 5 Hooks Cold-Open Montage at 0:00.
5. Enqueues 7 Pre-Release Shorts -> Compilation -> 7 Post-Release Shorts into pipeline.db.
"""

import os
import re
import subprocess
import time

from video_clipper import VideoClipper
from compilation_builder import CompilationBuilder
from llm_clip_director import LLMClipDirector
from thumbnail_generator import ThumbnailGenerator
from upload_queue import enqueue_upload

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
CMP_DIR = os.path.join(BASE_DIR, "output/comparison_hwSg39yIBGU")
SHORTS_DIR = os.path.join(CMP_DIR, "shorts")
COMP_DIR = os.path.join(CMP_DIR, "compilation")
STREAM_TAG = "hwSg39yIBGU_v2"

clipper = VideoClipper(output_dir=SHORTS_DIR)
comp_builder = CompilationBuilder(output_dir=COMP_DIR)
director = LLMClipDirector()
thumb_gen = ThumbnailGenerator(output_dir=os.path.join(BASE_DIR, "output/thumbnails"))


def get_duration(path: str) -> float:
    out = subprocess.check_output(
        ["ffprobe", "-v", "error", "-show_entries", "format=duration", "-of", "default=noprint_wrappers=1:nokey=1", path],
        text=True
    ).strip()
    return float(out)


print("=" * 75, flush=True)
print("🚀 OPTION B + HOOK-FIRST PIPELINE FOR hwSg39yIBGU (13 CLIPS -> 15 UPLOADS)", flush=True)
print("=" * 75, flush=True)

prepared_clips = []
for idx in range(1, 14):
    raw_path = os.path.join(SHORTS_DIR, f"cmp_hwSg39yIBGU_{idx}_trimmed_raw.mp4")
    if not os.path.exists(raw_path):
        raise FileNotFoundError(f"Missing clip: {raw_path}")

    dur = get_duration(raw_path)
    words = clipper.speech_refiner.transcribe_window(raw_path, 0.0, dur + 0.5)
    plan = director.direct_multimodal_short(
        wide_video_path=raw_path,
        words=words,
        channel_name="IShowSpeed",
        stream_title="PLAYING GTA 6 RIGHT NOW GET IN HERE!",
        peak_offset_sec=dur * 0.6,
        top_reactions=["LMAOOO", "NO WAY", "W", "SPEED"],
        fallback_start_sec=0.0,
        fallback_end_sec=dur,
        fallback_hook="IShowSpeed GTA 6 Highlight",
        min_duration=min(25.0, dur),
        max_duration=90.0
    )

    trimmed_res = clipper.extract_clip(
        source_url_or_file=raw_path,
        start_sec=plan["clip_start_sec"],
        end_sec=plan["clip_end_sec"],
        output_name=f"v2_hwSg39yIBGU_{idx}_trimmed",
        reencode=True,
        snap_to_speech=False,
        precomputed_words=words,
        override_bounds=True
    )
    chosen_words = [
        w for w in words
        if w["end"] >= plan["clip_start_sec"] - 0.5 and w["start"] <= plan["clip_end_sec"] + 0.5
    ]

    hook_path = clipper.slice_hook_segment(
        source_16x9_path=trimmed_res["path"],
        hook_start_sec=plan["hook_start_sec"],
        hook_end_sec=plan["hook_end_sec"],
        output_name=f"v2_hwSg39yIBGU_{idx}"
    )
    print(
        f"[{idx}/13] {plan['source']} | {plan['clip_start_sec']}s->{plan['clip_end_sec']}s | "
        f"Hook={plan['hook_start_sec']}s->{plan['hook_end_sec']}s | '{plan['overlay_badge_text']}'",
        flush=True
    )

    prepared_clips.append({
        "index": idx,
        "trimmed_path": trimmed_res["path"],
        "duration_sec": trimmed_res["duration_sec"],
        "words": chosen_words,
        "plan": plan,
        "hook_meta": {"hook_start_sec": plan["hook_start_sec"], "hook_end_sec": plan["hook_end_sec"]},
        "hook_path": hook_path,
        "orig_clip": {
            "clip_start_sec": idx * 60.0,
            "clip_end_sec": idx * 60.0 + trimmed_res["duration_sec"],
            "clip_start_str": f"{idx:02d}:00",
            "clip_end_str": f"{idx:02d}:{int(trimmed_res['duration_sec']):02d}",
            "peak_rate_per_min": 100.0 - idx,
            "composite_score": 5.0 - idx * 0.1,
            "top_reactions": ["LMAOOO", "NO WAY", "W"]
        }
    })

# 1. Build Short #1: Hook-Montage Trailer of all 13 hooks & enqueue immediately!
print("\n🎬 Building Short #1 (13-Hook Montage Trailer)...", flush=True)
all_hook_paths = [p["hook_path"] for p in prepared_clips]
montage_short_path = clipper.build_hook_montage_short(
    hook_paths=all_hook_paths,
    output_name="CMP_v2_hwSg39yIBGU_short_0_montage",
    title_hook="CRAZIEST ISHOWSPEED MOMENTS COMING UP",
    cta_text="FULL VIDEO SOON - SUBSCRIBE!"
)
first_job = enqueue_upload(
    video_path=montage_short_path,
    title="Craziest Moments From IShowSpeed's GTA 6 Stream! #Shorts",
    description="Every viral moment from IShowSpeed's GTA 6 stream in 40 seconds!\n\nFull compilation dropping soon — SUBSCRIBE!",
    tags=["IShowSpeed", "GTA 6", "Stream Highlights", "Gaming", "Funny Moments", "Shorts"],
    pinned_comment="Which moment was the craziest? Full video dropping soon — SUBSCRIBE!",
    privacy_status="public",
    notify_subscribers=False,
    video_type="short",
    stream_id=STREAM_TAG,
    scheduled_epoch=time.time() + 180.0
)
next_slot = first_job.get("scheduled_epoch", time.time()) + 9000.0

# 2. Build Long-Form Compilation with Top 5 Hooks Cold-Open Montage
print("\n🎬 Building Long-Form Compilation (with Top 5 Hooks Cold-Open Montage)...", flush=True)
comp_result = comp_builder.build_from_prepared_clips(
    prepared_clips=prepared_clips,
    video_title="PLAYING GTA 6 RIGHT NOW GET IN HERE!",
    channel_name="IShowSpeed",
    output_filename="CMP_v2_IShowSpeed_hwSg39yIBGU_Compilation.mp4"
)
thumb_path = thumb_gen.create_high_ctr_thumbnail(
    source_frame_or_video=comp_result["video_path"],
    output_filename="thumb_hwSg39yIBGU_v2.jpg",
    headline=comp_result.get("thumbnail_headline", "HE LOST HIS MIND"),
    subtext="IShowSpeed GTA 6 HIGHLIGHTS",
    timestamp_sec=45.0
)

# 3. Render & Enqueue 6 Pre-Release Hook-Prepended Shorts
print("\n📥 Rendering & Enqueueing 6 Pre-Release Hook-Prepended Shorts...", flush=True)
for item in prepared_clips[:6]:
    plan = item["plan"]
    with_hook_path, adj_words = clipper.prepend_hook_to_clip(
        hook_path=item["hook_path"],
        main_16x9_path=item["trimmed_path"],
        output_name=f"v2_hwSg39yIBGU_{item['index']}",
        words_main=item["words"],
        hook_start_sec=item["hook_meta"]["hook_start_sec"],
        hook_end_sec=item["hook_meta"]["hook_end_sec"],
        main_clip_start_offset=plan["clip_start_sec"]
    )
    sp = clipper.convert_to_vertical_short(
        input_video_path=with_hook_path,
        output_name=f"CMP_v2_hwSg39yIBGU_short_{item['index']}",
        title_hook=plan["overlay_badge_text"],
        layout="uncropped",
        words_for_subtitles=adj_words,
        clip_start_offset=0.0,
        cta_text="FULL VIDEO SOON - SUBSCRIBE!"
    )
    pre_desc = re.sub(r'\{COMPILATION_URL\}', 'Full video dropping soon — SUBSCRIBE so you do not miss it!', plan["youtube_description"])
    pre_comment = "Full highlights video dropping soon! Subscribe & turn on notifications so you don't miss it!"
    job = enqueue_upload(
        video_path=sp,
        title=plan["youtube_title"],
        description=pre_desc,
        tags=plan["tags"],
        pinned_comment=pre_comment,
        privacy_status="public",
        notify_subscribers=False,
        video_type="short",
        stream_id=STREAM_TAG,
        scheduled_epoch=next_slot
    )
    next_slot = job.get("scheduled_epoch", next_slot) + 9000.0

# 4. Enqueue Compilation
print("\n📥 Enqueueing Long-Form Compilation...", flush=True)
comp_job = enqueue_upload(
    video_path=comp_result["video_path"],
    title=comp_result["youtube_title"],
    description=comp_result["youtube_description"],
    tags=comp_result["tags"],
    privacy_status="public",
    notify_subscribers=True,
    video_type="compilation",
    stream_id=STREAM_TAG,
    priority="high",
    scheduled_epoch=next_slot,
    thumbnail_path=thumb_path
)
post_slot = comp_job.get("scheduled_epoch", next_slot) + 9000.0

# 5. Render & Enqueue 7 Post-Release Hook-Prepended Shorts
print("\n📥 Rendering & Enqueueing 7 Post-Release Hook-Prepended Shorts...", flush=True)
for item in prepared_clips[6:]:
    plan = item["plan"]
    with_hook_path, adj_words = clipper.prepend_hook_to_clip(
        hook_path=item["hook_path"],
        main_16x9_path=item["trimmed_path"],
        output_name=f"v2_hwSg39yIBGU_{item['index']}",
        words_main=item["words"],
        hook_start_sec=item["hook_meta"]["hook_start_sec"],
        hook_end_sec=item["hook_meta"]["hook_end_sec"],
        main_clip_start_offset=plan["clip_start_sec"]
    )
    sp = clipper.convert_to_vertical_short(
        input_video_path=with_hook_path,
        output_name=f"CMP_v2_hwSg39yIBGU_short_{item['index']}",
        title_hook=plan["overlay_badge_text"],
        layout="uncropped",
        words_for_subtitles=adj_words,
        clip_start_offset=0.0,
        cta_text=plan["cta_text"]
    )
    job = enqueue_upload(
        video_path=sp,
        title=plan["youtube_title"],
        description=plan["youtube_description"],
        tags=plan["tags"],
        pinned_comment=plan["pinned_comment"],
        privacy_status="public",
        notify_subscribers=False,
        video_type="short",
        stream_id=STREAM_TAG,
        scheduled_epoch=post_slot
    )
    post_slot = job.get("scheduled_epoch", post_slot) + 9000.0

print("\n🎉 ALL 15 HOOK-FIRST VIDEOS RENDERED & ENQUEUED!", flush=True)
