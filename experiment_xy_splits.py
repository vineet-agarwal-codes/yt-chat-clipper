"""
Experiments with (x * global_z + y * local_z) splits (x + y = 1, no 30-min cap)
on hwSg39yIBGU to see which split gives the best balance of top bangers + full-stream spread.
"""

import json
import os
from collections import Counter

from chat_fetcher import YouTubeLiveChatService
from analyzer import SynchronizedSignalAnalyzer
from multi_stream_scheduler import MultiStreamClipper

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
CACHE_PATH = "/tmp/hwSg39yIBGU_signals.json"
VIDEO_ID = "hwSg39yIBGU"
VIDEO_URL = f"https://www.youtube.com/watch?v={VIDEO_ID}"

if os.path.exists(CACHE_PATH):
    with open(CACHE_PATH, "r") as f:
        cached = json.load(f)
    total_duration = cached["total_duration"]
    heatmap = cached["heatmap"]
    messages = cached["messages"]
else:
    helper = MultiStreamClipper(base_dir=BASE_DIR)
    chat_service = YouTubeLiveChatService()
    _, heatmap, total_duration = helper._resolve_stream_info(VIDEO_URL)
    if total_duration <= 0:
        total_duration = helper._get_stream_duration(VIDEO_ID)
    messages = chat_service.sample_full_stream_chat(
        video_id=VIDEO_ID, total_duration_sec=total_duration, sample_interval_sec=60.0, max_workers=4
    )
    with open(CACHE_PATH, "w") as f:
        json.dump({"total_duration": total_duration, "heatmap": heatmap, "messages": messages}, f)

splits = [(0.8, 0.2), (0.65, 0.35), (0.5, 0.5), (0.35, 0.65), (0.2, 0.8)]
print(f"Duration: {total_duration/3600:.2f}h | Heatmap: {len(heatmap)} | Messages: {len(messages)}")
print("=" * 80)

for gx, ly in splits:
    clips = SynchronizedSignalAnalyzer.detect_synchronized_peaks(
        total_duration_sec=total_duration,
        heatmap=heatmap,
        messages=messages,
        top_n=25,
        min_gap_sec=60.0,
        max_clips_per_30min=None,
        global_weight=gx,
        local_weight=ly
    )
    buckets = Counter(int(c["peak_offset_sec"] // 1800.0) for c in clips)
    max_in_one_bucket = max(buckets.values()) if buckets else 0
    late_count = sum(1 for c in clips if c["peak_offset_sec"] >= 18000.0)  # >= 5h mark
    avg_hm = sum(c["heatmap_score"] for c in clips) / len(clips)
    print(f"\nSplit ({gx:.2f} Global + {ly:.2f} Local):")
    print(f"  Distinct 30m buckets: {len(buckets)} | Max in single 30m: {max_in_one_bucket} | Clips >=5h: {late_count}/25 | Avg HM: {avg_hm:.2f}")
    print("  Top 13 times:", ", ".join(f"{c['peak_time_str']}(HM={c['heatmap_score']:.2f})" for c in clips[:13]))
