"""
Non-destructive comparison run on stream hwSg39yIBGU using the new pipeline:
- 0.5 Heatmap (forward kernel) + 0.4 Dense 60s Chat (backward kernel) + 0.1 Audio RMS (symmetric kernel)
- Stage 1.5 Audio-Only + faster-whisper + LLM Clip-Worthiness Scoring (1-10) over 25 candidates
- Single-pass rendering of Top 14 Winners -> 1 Compilation + 14 Shorts into output/comparison_hwSg39yIBGU/
Does NOT upload to YouTube or modify pipeline.db / processed_streams.json.
"""

import json
import os
import re
import time
import numpy as np

from chat_fetcher import YouTubeLiveChatService, format_seconds
from analyzer import SynchronizedSignalAnalyzer
from compilation_builder import CompilationBuilder
from video_clipper import VideoClipper
from llm_clip_director import LLMClipDirector
from multi_stream_scheduler import MultiStreamClipper

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
CMP_DIR = os.path.join(BASE_DIR, "output/comparison_hwSg39yIBGU")
COMP_DIR = os.path.join(CMP_DIR, "compilation")
SHORTS_DIR = os.path.join(CMP_DIR, "shorts")
os.makedirs(COMP_DIR, exist_ok=True)
os.makedirs(SHORTS_DIR, exist_ok=True)

VIDEO_ID = "hwSg39yIBGU"
VIDEO_URL = f"https://www.youtube.com/watch?v={VIDEO_ID}"

helper = MultiStreamClipper(base_dir=BASE_DIR)
chat_service = YouTubeLiveChatService()
clipper = VideoClipper(output_dir=SHORTS_DIR)
comp_builder = CompilationBuilder(output_dir=COMP_DIR)
director = LLMClipDirector()

print("=" * 75, flush=True)
print(f"🔬 COMPARISON BUILD STARTED FOR {VIDEO_ID}", flush=True)
print("=" * 75, flush=True)

print("[1/5] Resolving stream URL, duration & YouTube Heatmap...", flush=True)
stream_url, heatmap, total_duration = helper._resolve_stream_info(VIDEO_URL)
if not stream_url or not heatmap:
    raise RuntimeError(f"Failed to resolve stream_url ({bool(stream_url)}) or heatmap ({len(heatmap)})")
print(f"  Duration: {total_duration/3600:.2f}h ({int(total_duration)}s) | Heatmap segments: {len(heatmap)}", flush=True)

print("[2/5] Running Dense 60s concurrent chat sampling...", flush=True)
messages = chat_service.sample_full_stream_chat(
    video_id=VIDEO_ID,
    total_duration_sec=total_duration,
    sample_interval_sec=60.0,
    max_workers=4,
    progress_callback=lambda cur, tot, msgs: print(f"  Chat probe: {cur}/{tot} ({msgs} msgs)", flush=True) if cur % 150 == 0 or cur == tot else None
)
print(f"  Retrieved {len(messages)} deduplicated chat messages.", flush=True)

print("[3/5] Running SynchronizedSignalAnalyzer (0.5 HM + 0.4 Chat + 0.1 RMS)...", flush=True)
candidate_clips = SynchronizedSignalAnalyzer.detect_synchronized_peaks(
    total_duration_sec=total_duration,
    heatmap=heatmap,
    messages=messages,
    audio_rms_bins=None,
    top_n=25,
    min_gap_sec=60.0
)
print(f"  Found {len(candidate_clips)} top synchronized candidate peaks.", flush=True)

print("[4/5] Stage 1.5: Scoring all 25 candidates (Audio-Only RMS + Whisper + LLM Worthiness)...", flush=True)
scored = []
for idx, s_clip in enumerate(candidate_clips):
    raw_start = s_clip['clip_start_sec']
    raw_end = s_clip['clip_end_sec']
    wide_start = max(0.0, raw_start - 20.0)
    wide_dur = (raw_end - wide_start) + 15.0

    audio_pcm = clipper.speech_refiner.extract_pcm_audio(stream_url, wide_start, wide_dur)
    audio_rms = float(np.sqrt(np.mean(audio_pcm ** 2))) if len(audio_pcm) > 0 else 0.0
    wide_words = clipper.speech_refiner.transcribe_pcm_array(audio_pcm, start_sec=0.0)

    rel_peak = max(5.0, s_clip.get('peak_offset_sec', (raw_start + raw_end) / 2.0) - wide_start)
    plan = director.direct_short_clip(
        words=wide_words,
        channel_name="IShowSpeed",
        stream_title="PLAYING GTA 6 RIGHT NOW GET IN HERE!",
        peak_offset_sec=rel_peak,
        top_reactions=s_clip.get('top_reactions', []),
        fallback_start_sec=max(0.0, raw_start - wide_start),
        fallback_end_sec=min(wide_dur, raw_end - wide_start),
        fallback_hook="IShowSpeed GTA 6 Highlight",
        min_duration=30.0,
        max_duration=90.0,
        audio_rms=audio_rms,
        heatmap_score=s_clip.get('heatmap_score')
    )
    score = plan.get('clip_worthiness_score', 7.0)
    print(f"  Candidate #{idx+1:2d} @ {s_clip['peak_time_str']} | HM={s_clip['heatmap_score']:.2f} | RMS={audio_rms:.3f} | LLM={score:.1f}/10 | '{plan['overlay_badge_text']}'", flush=True)
    scored.append({
        'orig_clip': s_clip,
        'wide_start': wide_start,
        'wide_words': wide_words,
        'audio_rms': round(audio_rms, 4),
        'plan': plan,
        'worthiness': score,
        'composite': s_clip.get('composite_score', 0.0)
    })

scored.sort(key=lambda x: (x['worthiness'], x['composite']), reverse=True)
winners = scored[:14]

print("[5/5] Rendering Top 14 Winners -> Single-Pass Compilation + 14 Shorts...", flush=True)
prepared_clips = []
for idx, win in enumerate(winners):
    plan = win['plan']
    abs_start = win['wide_start'] + plan['clip_start_sec']
    abs_end = win['wide_start'] + plan['clip_end_sec']
    trimmed_res = clipper.extract_clip(
        source_url_or_file=stream_url,
        start_sec=abs_start,
        end_sec=abs_end,
        output_name=f"cmp_{VIDEO_ID}_{idx+1}_trimmed",
        reencode=True,
        snap_to_speech=False,
        precomputed_words=win['wide_words'],
        override_bounds=True
    )
    chosen_words = [
        w for w in win['wide_words']
        if w['end'] >= plan['clip_start_sec'] - 0.5 and w['start'] <= plan['clip_end_sec'] + 0.5
    ]
    prepared_clips.append({
        'index': idx + 1,
        'trimmed_path': trimmed_res['path'],
        'duration_sec': trimmed_res['duration_sec'],
        'words': chosen_words,
        'plan': plan,
        'orig_clip': win['orig_clip']
    })

comp_result = comp_builder.build_from_prepared_clips(
    prepared_clips=prepared_clips,
    video_title="PLAYING GTA 6 RIGHT NOW GET IN HERE!",
    channel_name="IShowSpeed",
    output_filename=f"CMP_IShowSpeed_{VIDEO_ID}_Compilation.mp4"
)

short_paths = []
for idx_pos, item in enumerate(prepared_clips):
    plan = item['plan']
    cta = "FULL VIDEO SOON - SUBSCRIBE!" if idx_pos < 7 else plan['cta_text']
    sp = clipper.convert_to_vertical_short(
        input_video_path=item['trimmed_path'],
        output_name=f"CMP_{VIDEO_ID}_short_{item['index']}",
        title_hook=plan['overlay_badge_text'],
        layout="uncropped",
        words_for_subtitles=item['words'],
        clip_start_offset=plan['clip_start_sec'],
        cta_text=cta
    )
    short_paths.append(sp)
    print(f"  Rendered Short #{item['index']}/14: {os.path.basename(sp)}", flush=True)

report = {
    'video_id': VIDEO_ID,
    'total_chat_messages': len(messages),
    'heatmap_segments': len(heatmap),
    'candidates_scored': [
        {
            'peak_time': c['orig_clip']['peak_time_str'],
            'peak_sec': c['orig_clip']['peak_offset_sec'],
            'heatmap_score': c['orig_clip']['heatmap_score'],
            'chat_rate_per_min': c['orig_clip']['peak_rate_per_min'],
            'audio_rms': c['audio_rms'],
            'llm_score': c['worthiness'],
            'score_reason': c['plan'].get('score_reason'),
            'badge': c['plan']['overlay_badge_text'],
            'title': c['plan']['youtube_title'],
        }
        for c in scored
    ],
    'compilation_path': comp_result['video_path'],
    'compilation_title': comp_result.get('youtube_title'),
    'compilation_duration': comp_result.get('total_duration_str'),
    'shorts_paths': short_paths,
}
report_path = os.path.join(CMP_DIR, "comparison_report.json")
with open(report_path, "w") as f:
    json.dump(report, f, indent=2)

print(f"\n🎉 COMPARISON BUILD COMPLETE! Report: {report_path}", flush=True)
