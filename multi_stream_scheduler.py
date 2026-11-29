"""
Multi-Stream Daily Clipper & Highlights Scheduler (Single-Pass Architecture)
Scans for trending gaming streams, tracks processed streams to avoid duplicates,
and produces a curated long-form compilation + 14 vertical Shorts from ONE shared
extraction, transcription, and LLM-direction pass (zero duplicate downloads or Whisper runs).
"""

import argparse
import json
import os
import re
import shutil
import subprocess
import sys
import time
import urllib.request
from typing import Any, Dict, List, Optional

from trend_finder import YouTubeTrendFinder
from chat_fetcher import YouTubeLiveChatService, format_seconds
from analyzer import ChatAnalyzer, SynchronizedSignalAnalyzer
from compilation_builder import CompilationBuilder
from video_clipper import VideoClipper
from llm_clip_director import LLMClipDirector
import pipeline_db


class MultiStreamClipper:
    def __init__(
        self,
        base_dir: str = "/home/ubuntu/work/yt-chat-clipper",
        history_file: str = "processed_streams.json"
    ):
        self.base_dir = base_dir
        self.history_path = os.path.join(base_dir, history_file)
        self.legacy_history_path = os.path.join(base_dir, "processed_gta6_streams.json")
        self.finder = YouTubeTrendFinder()
        self.chat_service = YouTubeLiveChatService()
        self.compilation_builder = CompilationBuilder(output_dir=os.path.join(base_dir, "output/compilations"))
        self.clipper = VideoClipper(output_dir=os.path.join(base_dir, "output/shorts"))
        self.director = LLMClipDirector()
        self.client_secrets = os.path.join(base_dir, "client_secrets.json")
        self.cookies_file = os.path.join(base_dir, "cookies.txt")
        self.history = self._load_history()

    def _load_history(self) -> Dict[str, Any]:
        merged: Dict[str, Any] = {}
        for path in (self.legacy_history_path, self.history_path):
            if os.path.exists(path):
                try:
                    with open(path, "r", encoding="utf-8") as f:
                        data = json.load(f)
                        if isinstance(data, dict):
                            merged.update(data)
                except Exception:
                    pass
        return merged

    def _save_history(self):
        with open(self.history_path, "w", encoding="utf-8") as f:
            json.dump(self.history, f, indent=2, ensure_ascii=False)

    def _get_stream_duration(self, video_id: str) -> float:
        """Determines true stream duration by querying the chat replay tail."""
        try:
            info = self.chat_service.get_video_info(video_id)
            if info.get('has_chat_replay') and info.get('api_key') and info.get('initial_token'):
                api_key = info['api_key']
                token = info['initial_token']
                payload = {
                    'context': {'client': {'clientName': 'WEB', 'clientVersion': '2.20240401.00.00'}},
                    'continuation': token,
                    'currentPlayerState': {'playerOffsetMs': '999999999'}
                }
                url = f"https://www.youtube.com/youtubei/v1/live_chat/get_live_chat_replay?key={api_key}"
                req = urllib.request.Request(
                    url,
                    data=json.dumps(payload).encode('utf-8'),
                    headers={'Content-Type': 'application/json', 'User-Agent': 'Mozilla/5.0'}
                )
                with urllib.request.urlopen(req, timeout=10) as resp:
                    data = json.loads(resp.read().decode('utf-8', errors='replace'))
                actions = data.get('continuationContents', {}).get('liveChatContinuation', {}).get('actions', [])
                offsets = [int(a.get('replayChatItemAction', {}).get('videoOffsetTimeMsec', 0)) for a in actions]
                if offsets and max(offsets) > 60000:
                    return round(max(offsets) / 1000.0, 1)
        except Exception as e:
            print(f"  Note: chat tail duration probe: {e}")
        return 7200.0

    def _resolve_stream_info(self, target_url: str) -> tuple[Optional[str], List[Dict[str, Any]], float]:
        """Resolves stream URL, YouTube 'Most Replayed' heatmap, and duration in a single yt-dlp -J call."""
        ytdlp_bin = os.path.join(self.base_dir, "venv/bin/yt-dlp")
        if not os.path.exists(ytdlp_bin):
            ytdlp_bin = shutil.which("yt-dlp")

        run_cookies = "/tmp/yt_run_cookies.txt"
        cookie_src = self.cookies_file if os.path.exists(self.cookies_file) else os.path.join(self.base_dir, "cookies.txt.bak")
        if os.path.exists(cookie_src):
            try:
                shutil.copyfile(cookie_src, run_cookies)
                os.chmod(run_cookies, 0o600)
            except Exception:
                pass

        ytdlp_cmd = [
            ytdlp_bin,
            "--remote-components", "ejs:github",
            "-J", "-f", "best[height<=1080]/best",
            "--cookies", run_cookies,
            target_url
        ]
        try:
            raw_json = subprocess.check_output(ytdlp_cmd, text=True)
            info = json.loads(raw_json)
            stream_url = info.get("url")
            if not stream_url:
                fmts = info.get("formats") or []
                for f in reversed(fmts):
                    if f.get("url") and f.get("vcodec") != "none" and f.get("acodec") != "none":
                        stream_url = f["url"]
                        break
            heatmap = info.get("heatmap") or []
            duration = float(info.get("duration") or 0.0)
            return stream_url, heatmap, duration
        except Exception as e:
            print(f"  Error resolving stream info: {e}")
            return None, [], 0.0

    def _extract_timeline_audio_rms(self, stream_url: str, bin_sec: float = 5.0) -> List[float]:
        """Extracts 8kHz mono PCM audio and returns 5-second RMS energy bins for the full video."""
        import numpy as np
        cmd = [
            "ffmpeg", "-y", "-i", stream_url,
            "-vn", "-ac", "1", "-ar", "8000", "-f", "s16le", "-"
        ]
        try:
            proc = subprocess.run(cmd, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, timeout=90)
            if proc.returncode != 0 or not proc.stdout:
                return []
            samples = np.frombuffer(proc.stdout, dtype=np.int16).astype(np.float32) / 32768.0
            samples_per_bin = int(8000 * bin_sec)
            bins = []
            for start in range(0, len(samples), samples_per_bin):
                chunk = samples[start:start + samples_per_bin]
                if len(chunk) > 0:
                    bins.append(float(np.sqrt(np.mean(chunk ** 2))))
            return bins
        except Exception as e:
            print(f"  Note: Full-timeline audio RMS scan skipped ({e})")
            return []

    def run_next_stream_cycle(
        self,
        query: str = "gaming live stream vod",
        upload: bool = False,
        privacy: str = "public",
        target_shorts_count: int = 13,
        min_clips_required: int = 8
    ) -> Dict[str, Any]:
        print("\n" + "=" * 70)
        print("🎬 STREAM HIGHLIGHTS AUTOMATION (SINGLE-PASS PIPELINE)")
        print(f"Time: {time.strftime('%Y-%m-%d %H:%M:%S UTC', time.gmtime())}")
        print("=" * 70)

        # 1. Discover trending videos/streams (only process videos that have a YouTube 'Most Replayed' heatmap)
        print(f"\n[1/5] Searching for trending videos with Heatmap ('{query}')...")
        candidates = self.finder.find_trending_vods(query=query, limit=12, verify_chat=True)

        target_stream = None
        stream_url = None
        heatmap: List[Dict[str, Any]] = []
        yt_duration = 0.0

        for c in candidates:
            vid = c['video_id']
            if vid in self.history or pipeline_db.is_stream_blacklisted_or_processed(vid):
                print(f"  Skipping {c['channel']} - {vid} (Already processed or blacklisted).")
                continue
            s_url, hm, dur = self._resolve_stream_info(c['url'])
            if not s_url:
                print(f"  Skipping {c['channel']} - {vid} (Stream URL resolution failed).")
                continue
            if not hm:
                print(f"  Skipping {c['channel']} - {vid} (No YouTube heatmap available).")
                continue
            target_stream = c
            stream_url = s_url
            heatmap = hm
            yt_duration = dur
            break

        if not target_stream or not stream_url:
            print("⚠️ No new unprocessed videos with YouTube heatmap found in this run.")
            return {'success': False, 'reason': 'No new heatmap-enabled videos'}

        video_id = target_stream['video_id']
        channel = target_stream['channel']
        title = target_stream['title']
        has_chat = bool(target_stream.get('has_chat_replay'))
        safe_channel = re.sub(r'[^A-Za-z0-9_-]+', '_', channel).strip('_') or "Creator"
        pipeline_db.record_stream_stage(video_id, stage="claimed", title=title)

        print(f"\n🎯 Selected Video:")
        print(f"  Channel: {channel} | Title: {title} | Heatmap Segments: {len(heatmap)} | Chat Replay: {has_chat}")

        # 2. Gather optional Chat + optional Full-Timeline Audio RMS (for videos <= 45 min)
        total_duration = yt_duration if yt_duration > 0 else self._get_stream_duration(video_id)
        messages: List[Dict[str, Any]] = []
        if has_chat:
            print(f"\n[2/5] Dense 60s concurrent chat sampling across {total_duration/3600:.2f}h timeline...")
            try:
                messages = self.chat_service.sample_full_stream_chat(
                    video_id=video_id,
                    total_duration_sec=total_duration,
                    sample_interval_sec=60.0,
                    max_workers=4,
                    progress_callback=lambda cur, tot, msgs: print(f"  Sampling: {cur}/{tot} ({msgs} msgs)...", flush=True)
                )
            except Exception as ce:
                print(f"  Note: Chat sampling unavailable ({ce}), proceeding with Heatmap + Audio RMS.")
                messages = []
        else:
            print(f"\n[2/5] No chat replay on this video — using Heatmap + Audio RMS synchronization.")

        audio_rms_bins: List[float] = []
        if total_duration <= 2700.0:
            print(f"\n[3/5] Scanning full-timeline 5s Audio RMS energy ({int(total_duration)}s)...")
            audio_rms_bins = self._extract_timeline_audio_rms(stream_url, bin_sec=5.0)
        else:
            print(f"\n[3/5] Video > 45 min ({total_duration/60:.0f}m) — skipping full-file RMS scan (per-candidate RMS runs in Stage 1.5).")

        candidate_clips = SynchronizedSignalAnalyzer.detect_synchronized_peaks(
            total_duration_sec=total_duration,
            heatmap=heatmap,
            messages=messages,
            audio_rms_bins=audio_rms_bins,
            top_n=20,
            min_gap_sec=60.0,
            max_clips_per_30min=None,
            global_weight=0.20,
            local_weight=0.80
        )
        if not candidate_clips or len(candidate_clips) < min_clips_required:
            reason = f"Insufficient distinct peak moments ({len(candidate_clips) if candidate_clips else 0} < {min_clips_required})"
            pipeline_db.mark_stream_failed(video_id, reason=reason, title=title)
            return {'success': False, 'reason': reason}

        # 4. Single Unified Multimodal Call per Candidate (480x270@4fps preview -> score + cut + hook + metadata)
        print(f"\n[4/5] Multimodal Scoring & Directing {len(candidate_clips)} candidates (0.20 Global / 0.80 Local) -> Top {target_shorts_count}...")
        scored_candidates: List[Dict[str, Any]] = []
        for idx, s_clip in enumerate(candidate_clips):
            raw_start = s_clip['clip_start_sec']
            raw_end = s_clip['clip_end_sec']
            if (raw_end - raw_start) > 95.0:
                raw_start = max(raw_start, raw_end - 85.0)

            wide_start = max(0.0, raw_start - 20.0)
            wide_dur = (raw_end - wide_start) + 15.0

            wide_words = self.clipper.speech_refiner.transcribe_window(stream_url, wide_start, wide_dur)
            # Make word timestamps relative to wide_start = 0.0 to match the downsampled probe
            rel_words = [
                {
                    'word': w['word'],
                    'start': round(max(0.0, w['start'] - wide_start), 2),
                    'end': round(max(0.05, w['end'] - wide_start), 2),
                    'probability': w.get('probability', 1.0)
                }
                for w in wide_words
            ]
            rel_peak = max(5.0, s_clip.get('peak_offset_sec', (raw_start + raw_end) / 2.0) - wide_start)

            plan = self.director.direct_multimodal_short(
                wide_video_path=stream_url,
                words=rel_words,
                channel_name=channel,
                stream_title=title,
                peak_offset_sec=rel_peak,
                top_reactions=s_clip.get('top_reactions', []),
                fallback_start_sec=max(0.0, raw_start - wide_start),
                fallback_end_sec=min(wide_dur, raw_end - wide_start),
                fallback_hook=f"{channel} Stream Highlight",
                min_duration=30.0,
                max_duration=90.0,
                window_start_sec=wide_start,
                window_duration_sec=wide_dur
            )
            score = plan.get('clip_worthiness_score', 7.0)
            is_explicit = bool(plan.get('is_explicit_nudity', False))
            if is_explicit:
                print(f"  🚫 [Safety Filter] Candidate #{idx+1} flagged explicit/nudity (Score={score:.1f}/10) — excluded.")
                continue
            print(f"  [Candidate #{idx+1}/{len(candidate_clips)}] Score={score:.1f}/10 ({plan['source']}) | '{plan['overlay_badge_text']}'")

            scored_candidates.append({
                'orig_clip': s_clip,
                'wide_start': wide_start,
                'wide_words': rel_words,
                'plan': plan,
                'worthiness': score,
                'composite': s_clip.get('composite_score', 0.0)
            })

        # Keep top 13 highest-scoring clips (leaving slot #1 for Hook-Montage Trailer Short -> 15 total uploads)
        scored_candidates.sort(key=lambda x: (x['worthiness'], x['composite']), reverse=True)
        strong_pool = [c for c in scored_candidates if c['worthiness'] >= 6.0]
        winners = strong_pool[:target_shorts_count] if len(strong_pool) >= min_clips_required else scored_candidates[:min(target_shorts_count, len(scored_candidates))]
        pre_individual_count = min(6, len(winners) // 2) if len(winners) < 13 else 6

        print(f"  Selected {len(winners)} winning clips (1 Hook-Montage + {pre_individual_count} Pre-Release -> Compilation -> {len(winners) - pre_individual_count} Post-Release).")

        # Download & trim 1080p video ONLY for the 13 winning clips!
        prepared_clips: List[Dict[str, Any]] = []
        for idx, win in enumerate(winners):
            plan = win['plan']
            abs_start = win['wide_start'] + plan['clip_start_sec']
            abs_end = win['wide_start'] + plan['clip_end_sec']

            trimmed_res = self.clipper.extract_clip(
                source_url_or_file=stream_url,
                start_sec=abs_start,
                end_sec=abs_end,
                output_name=f"clip_{video_id}_{idx+1}_trimmed",
                reencode=True,
                snap_to_speech=False,
                precomputed_words=win['wide_words'],
                override_bounds=True
            )

            chosen_words = [
                w for w in win['wide_words']
                if w['end'] >= plan['clip_start_sec'] - 0.5 and w['start'] <= plan['clip_end_sec'] + 0.5
            ]

            hook_meta = {
                'hook_start_sec': plan['hook_start_sec'],
                'hook_end_sec': plan['hook_end_sec'],
                'source': plan['source']
            }
            hook_path = self.clipper.slice_hook_segment(
                source_16x9_path=trimmed_res['path'],
                hook_start_sec=hook_meta['hook_start_sec'],
                hook_end_sec=hook_meta['hook_end_sec'],
                output_name=f"clip_{video_id}_{idx+1}"
            )
            print(f"  [Winner #{idx+1}] {plan['clip_start_sec']}s->{plan['clip_end_sec']}s | Hook={hook_meta['hook_start_sec']}s->{hook_meta['hook_end_sec']}s | '{plan['overlay_badge_text']}'")

            prepared_clips.append({
                'index': idx + 1,
                'trimmed_path': trimmed_res['path'],
                'duration_sec': trimmed_res['duration_sec'],
                'words': chosen_words,
                'plan': plan,
                'hook_meta': hook_meta,
                'hook_path': hook_path,
                'orig_clip': win['orig_clip']
            })

        # 5. Build Long-Form Compilation (with Top 5 Hooks Cold-Open Montage) & 14 Vertical Shorts
        print(f"\n[5/5] Building Compilation (with Hook-Montage Intro) & {len(prepared_clips) + 1} Vertical Shorts...")
        comp_filename = f"Stream_{safe_channel}_{video_id}_Compilation.mp4"
        comp_result = self.compilation_builder.build_from_prepared_clips(
            prepared_clips=prepared_clips,
            video_title=title,
            channel_name=channel,
            output_filename=comp_filename
        )

        produced_shorts = []

        # Short #1: Fast-paced Hook-Montage Trailer of all 13 hooks
        all_hook_paths = [p['hook_path'] for p in prepared_clips]
        montage_short_path = self.clipper.build_hook_montage_short(
            hook_paths=all_hook_paths,
            output_name=f"Stream_{video_id}_short_0_montage",
            title_hook=f"CRAZIEST {channel.upper()} MOMENTS COMING UP",
            cta_text="FULL VIDEO SOON - SUBSCRIBE!"
        )
        produced_shorts.append({
            'short_path': montage_short_path,
            'plan': {
                'youtube_title': f"Craziest Moments From {channel}'s Stream! #Shorts",
                'youtube_description': f"Every viral moment from {channel}'s latest stream in 40 seconds!\n\nFull compilation dropping soon — SUBSCRIBE!",
                'tags': [channel, 'Stream Highlights', 'Gaming', 'Funny Moments', 'Shorts'],
                'pinned_comment': f"Which moment was the craziest? Full video dropping soon — SUBSCRIBE!",
            },
            'is_pre_release': True
        })

        # Individual Shorts (each prepended with its own 2-4s curiosity hook!)
        for idx_pos, item in enumerate(prepared_clips):
            plan = item['plan']
            is_pre_release = (idx_pos < pre_individual_count)
            short_cta = (
                "FULL VIDEO SOON - SUBSCRIBE!"
                if is_pre_release
                else plan['cta_text']
            )
            with_hook_path, adj_words = self.clipper.prepend_hook_to_clip(
                hook_path=item['hook_path'],
                main_16x9_path=item['trimmed_path'],
                output_name=f"Stream_{video_id}_short_{item['index']}",
                words_main=item['words'],
                hook_start_sec=item['hook_meta']['hook_start_sec'],
                hook_end_sec=item['hook_meta']['hook_end_sec'],
                main_clip_start_offset=plan['clip_start_sec']
            )
            final_short = self.clipper.convert_to_vertical_short(
                input_video_path=with_hook_path,
                output_name=f"Stream_{video_id}_short_{item['index']}",
                title_hook=plan['overlay_badge_text'],
                layout="uncropped",
                words_for_subtitles=adj_words,
                clip_start_offset=0.0,
                cta_text=short_cta
            )
            produced_shorts.append({
                'short_path': final_short,
                'plan': plan,
                'is_pre_release': is_pre_release
            })

        # 6. Enqueue 7 Pre-Release Shorts (Subscriber Funnel) -> Compilation -> 7 Post-Release Shorts (Video Funnel)
        if upload and os.path.exists(self.client_secrets):
            from thumbnail_generator import ThumbnailGenerator
            from upload_queue import enqueue_upload
            thumb_gen = ThumbnailGenerator(output_dir=os.path.join(self.base_dir, "output/thumbnails"))

            pre_shorts = [s for s in produced_shorts if s['is_pre_release']]
            post_shorts = [s for s in produced_shorts if not s['is_pre_release']]

            next_slot_epoch = time.time() + 120.0
            print(f"\n📥 [Phase A] Enqueueing {len(pre_shorts)} Pre-Release Shorts (Subscribe Funnel)...")
            for s_item in pre_shorts:
                plan = s_item['plan']
                pre_desc = re.sub(r'\{COMPILATION_URL\}', 'Full video dropping soon — SUBSCRIBE so you do not miss it!', plan['youtube_description'])
                pre_comment = "Full highlights video dropping soon! Subscribe & turn on notifications so you don't miss it!"
                job = enqueue_upload(
                    video_path=s_item['short_path'],
                    title=plan['youtube_title'],
                    description=pre_desc,
                    tags=plan['tags'],
                    pinned_comment=pre_comment,
                    privacy_status=privacy,
                    notify_subscribers=False,
                    video_type='short',
                    stream_id=video_id,
                    scheduled_epoch=next_slot_epoch
                )
                next_slot_epoch = job.get('scheduled_epoch', next_slot_epoch) + 9000.0

            thumb_file = None
            try:
                thumb_file = thumb_gen.create_high_ctr_thumbnail(
                    source_frame_or_video=comp_result['video_path'],
                    output_filename=f"thumb_{video_id}.jpg",
                    headline=comp_result.get('thumbnail_headline', 'STREAM HIGHLIGHTS'),
                    subtext=f"{channel} HIGHLIGHTS",
                    timestamp_sec=45.0
                )
            except Exception as e:
                print(f"  Warning: Thumbnail pre-generation: {e}")

            print(f"\n📥 [Phase B] Enqueueing Long-Form Compilation (triggers retroactive linking on pre-release Shorts)...")
            comp_job = enqueue_upload(
                video_path=comp_result['video_path'],
                title=comp_result.get('youtube_title', title),
                description=comp_result['youtube_description'],
                tags=comp_result.get('tags', [channel, 'Gaming', 'Stream Highlights']),
                privacy_status=privacy,
                notify_subscribers=True,
                video_type='compilation',
                stream_id=video_id,
                priority='high',
                scheduled_epoch=next_slot_epoch,
                thumbnail_path=thumb_file
            )
            post_earliest = comp_job.get('scheduled_epoch', next_slot_epoch) + 9000.0

            print(f"\n📥 [Phase C] Enqueueing {len(post_shorts)} Post-Release Shorts (Full Video Funnel)...")
            for s_item in post_shorts:
                plan = s_item['plan']
                post_job = enqueue_upload(
                    video_path=s_item['short_path'],
                    title=plan['youtube_title'],
                    description=plan['youtube_description'],
                    tags=plan['tags'],
                    pinned_comment=plan['pinned_comment'],
                    privacy_status=privacy,
                    notify_subscribers=False,
                    video_type='short',
                    stream_id=video_id,
                    scheduled_epoch=post_earliest
                )
                post_earliest = post_job.get('scheduled_epoch', post_earliest) + 9000.0

        self.history[video_id] = {
            'channel': channel,
            'title': title,
            'clips_count': len(prepared_clips),
            'compilations': [comp_result['video_path']],
            'shorts': [s['short_path'] for s in produced_shorts],
            'timestamp': time.time()
        }
        self._save_history()
        pipeline_db.record_stream_stage(
            video_id,
            stage="completed",
            title=title,
            clips_count=len(prepared_clips),
            compilations_count=1,
            shorts_count=len(produced_shorts)
        )

        return {
            'success': True,
            'video_id': video_id,
            'channel': channel,
            'title': title,
            'compilations_count': 1,
            'shorts_count': len(produced_shorts)
        }


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Multi-Stream Single-Pass Highlights Clipper")
    parser.add_argument("--query", default="gaming live stream vod")
    parser.add_argument("--upload", action="store_true")
    parser.add_argument("--privacy", default="public")
    args = parser.parse_args()
    clipper = MultiStreamClipper()
    print(json.dumps(clipper.run_next_stream_cycle(query=args.query, upload=args.upload, privacy=args.privacy), indent=2))
