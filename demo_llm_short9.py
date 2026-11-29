"""
Demo: Runs the new LLMClipDirector + VideoClipper pipeline on an unused segment
from IShowSpeed's GTA 6 stream (hwSg39yIBGU) to produce and upload Short #9.
"""

import json
import os
import time

from speech_boundary_refiner import SpeechBoundaryRefiner
from llm_clip_director import LLMClipDirector
from video_clipper import VideoClipper
from youtube_publisher import YouTubePublisher
import pipeline_db

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
SEG_PATH = os.path.join(BASE_DIR, "output/gta6_compilations/temp_segments/seg_10_64787_raw.mp4")
OUTPUT_DIR = os.path.join(BASE_DIR, "output/gta6_shorts")
COMP_URL = "https://youtu.be/dAiQFRtwhUo"

refiner = SpeechBoundaryRefiner()
director = LLMClipDirector()
clipper = VideoClipper(output_dir=OUTPUT_DIR)

print("1. Transcribing full 58s segment window with faster-whisper...")
words = refiner.transcribe_window(SEG_PATH, start_sec=0.0, duration_sec=58.0)
print(f"   Transcribed {len(words)} words.")

print("2. Calling LLMClipDirector for structured boundaries, overlay, title, description, tags, CTA...")
plan = director.direct_short_clip(
    words=words,
    channel_name="IShowSpeed",
    stream_title="PLAYING GTA 6 RIGHT NOW GET IN HERE!",
    peak_offset_sec=35.0,
    top_reactions=["LMAOOO", "NO WAY", "W", "SPEED"],
    fallback_start_sec=2.0,
    fallback_end_sec=56.0,
    fallback_hook="IShowSpeed GTA 6 Moment",
    min_duration=25.0,
    max_duration=90.0
)
print("   LLM Director JSON Output:")
print(json.dumps(plan, indent=2))

print("3. Slicing audio-aligned clip...")
raw_res = clipper.extract_clip(
    source_url_or_file=SEG_PATH,
    start_sec=plan["clip_start_sec"],
    end_sec=plan["clip_end_sec"],
    output_name="GTA6_hwSg39yIBGU_short_9_raw",
    reencode=False,
    snap_to_speech=False,
    precomputed_words=words,
    override_bounds=True
)

print("4. Rendering uncropped 9:16 vertical Short with LLM overlay, subtitles, and CTA...")
final_short = clipper.convert_to_vertical_short(
    input_video_path=raw_res["path"],
    output_name="GTA6_hwSg39yIBGU_short_9",
    title_hook=plan["overlay_badge_text"],
    layout="uncropped",
    words_for_subtitles=raw_res.get("words", []),
    clip_start_offset=raw_res.get("start_sec", plan["clip_start_sec"]),
    cta_text=plan["cta_text"]
)
print(f"   Rendered Short: {final_short}")

print("5. Uploading Short #9 to YouTube...")
desc = plan["youtube_description"].replace("{COMPILATION_URL}", COMP_URL)
publisher = YouTubePublisher(client_secrets_file=os.path.join(BASE_DIR, "client_secrets.json"))
res = publisher.upload_short(
    video_file_path=final_short,
    title=plan["youtube_title"],
    description=desc,
    tags=plan["tags"],
    privacy_status="public",
    category_id="20",
    notify_subscribers=False,
    is_short=True
)

if res and "video_id" in res:
    vid_id = res["video_id"]
    pub_url = f"https://youtu.be/{vid_id}"
    print(f"   Upload Successful! URL: {pub_url}")
    pipeline_db.record_ledger_entry_db(
        video_id=vid_id,
        title=plan["youtube_title"],
        url=pub_url,
        video_type="short",
        published_at=time.time()
    )
else:
    print(f"   Upload failed or missing video_id: {res}")
