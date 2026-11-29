"""
Runs Stage 1 (Dense 60s Chat + Heatmap + 100% Local 30-Min Rolling Normalization + Max 5/30min)
through Stage 1.5 (Audio RMS + faster-whisper + LLM Text Scorer) on hwSg39yIBGU.
Zero 1080p video downloads or renders; compares selected segments vs previous run.
"""

import json
import os
import numpy as np

from chat_fetcher import YouTubeLiveChatService
from analyzer import SynchronizedSignalAnalyzer
from speech_boundary_refiner import SpeechBoundaryRefiner
from llm_clip_director import LLMClipDirector
from multi_stream_scheduler import MultiStreamClipper

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
VIDEO_ID = "hwSg39yIBGU"
VIDEO_URL = f"https://www.youtube.com/watch?v={VIDEO_ID}"
OUT_JSON = os.path.join(BASE_DIR, "output/comparison_hwSg39yIBGU/stage15_normalized_comparison.json")

helper = MultiStreamClipper(base_dir=BASE_DIR)
chat_service = YouTubeLiveChatService()
refiner = SpeechBoundaryRefiner()
director = LLMClipDirector()

print("[1/3] Resolving stream URL & heatmap...", flush=True)
stream_url, heatmap, total_duration = helper._resolve_stream_info(VIDEO_URL)
print(f"  Duration: {total_duration/3600:.2f}h | Heatmap segments: {len(heatmap)}", flush=True)

print("[2/3] Running dense 60s concurrent chat sampling...", flush=True)
messages = chat_service.sample_full_stream_chat(
    video_id=VIDEO_ID,
    total_duration_sec=total_duration,
    sample_interval_sec=60.0,
    max_workers=4,
    progress_callback=lambda cur, tot, msgs: print(f"  Chat probe: {cur}/{tot} ({msgs} msgs)", flush=True) if cur % 250 == 0 or cur == tot else None
)

print("[3/3] Running SynchronizedSignalAnalyzer (100% Local 30m Z-Score, Max 5/30min) + Stage 1.5...", flush=True)
candidates = SynchronizedSignalAnalyzer.detect_synchronized_peaks(
    total_duration_sec=total_duration,
    heatmap=heatmap,
    messages=messages,
    audio_rms_bins=None,
    top_n=25,
    min_gap_sec=60.0,
    max_clips_per_30min=5
)

results = []
for idx, c in enumerate(candidates):
    raw_start = c["clip_start_sec"]
    raw_end = c["clip_end_sec"]
    wide_start = max(0.0, raw_start - 20.0)
    wide_dur = (raw_end - wide_start) + 15.0

    audio_pcm = refiner.extract_pcm_audio(stream_url, wide_start, wide_dur)
    audio_rms = float(np.sqrt(np.mean(audio_pcm ** 2))) if len(audio_pcm) > 0 else 0.0
    words = refiner.transcribe_pcm_array(audio_pcm, start_sec=0.0)

    rel_peak = max(5.0, c["peak_offset_sec"] - wide_start)
    sc = director.score_candidate_clip(
        words=words,
        channel_name="IShowSpeed",
        stream_title="PLAYING GTA 6 RIGHT NOW GET IN HERE!",
        peak_offset_sec=rel_peak,
        top_reactions=c.get("top_reactions", []),
        audio_rms=audio_rms,
        heatmap_score=c.get("heatmap_score")
    )
    row = {
        "rank_stage1": idx + 1,
        "peak_time": c["peak_time_str"],
        "peak_sec": c["peak_offset_sec"],
        "bucket_30m": int(c["peak_offset_sec"] // 1800.0),
        "heatmap": c["heatmap_score"],
        "composite_z": c["composite_score"],
        "audio_rms": round(audio_rms, 4),
        "llm_score": sc["clip_worthiness_score"],
        "reason": sc["score_reason"],
        "snippet": " ".join(w["word"] for w in words[:25])
    }
    results.append(row)
    print(f"  #{idx+1:2d} @ {row['peak_time']} (B{row['bucket_30m']:02d}) | HM={row['heatmap']:.2f} | Z={row['composite_z']:.2f} | RMS={row['audio_rms']:.3f} | LLM={row['llm_score']:.1f}/10 | {row['reason'][:65]}", flush=True)

winners = sorted(results, key=lambda x: (x["llm_score"], x["composite_z"]), reverse=True)[:13]
with open(OUT_JSON, "w") as f:
    json.dump({"all_25": results, "top_13_winners": winners}, f, indent=2)

print("\n🏆 TOP 13 WINNERS (NEW 100% LOCAL NORMALIZATION):", flush=True)
for i, w in enumerate(winners, 1):
    print(f"  {i:2d}. {w['peak_time']} (30m bucket {w['bucket_30m']:2d}) | HM={w['heatmap']:.2f} | LLM={w['llm_score']:.1f}/10 | {w['reason'][:70]}", flush=True)
