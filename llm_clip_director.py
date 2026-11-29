"""
LLM Creative & Boundary Director
Uses the local Antigravity CLI (/home/ubuntu/.local/bin/agy) in a single structured JSON call
per Short to decide from a wider speech transcript window:
1. Exact narrative start & end timestamps (setup -> punchline/reaction).
2. Top overlay badge text (concise, curiosity-driven, ASCII-safe).
3. High-CTR YouTube Short title, description, tags, pinned comment, and CTA pill text.

Falls back cleanly to rule-based values if the LLM call fails or times out.
"""

import json
import re
import subprocess
import sys
from typing import Any, Dict, List, Optional


class LLMClipDirector:
    """Structured LLM director for YouTube Shorts boundaries, overlays, and metadata."""

    def __init__(self, agy_bin: str = "/home/ubuntu/.local/bin/agy", timeout_sec: int = 45):
        self.agy_bin = agy_bin
        self.timeout_sec = timeout_sec

    @staticmethod
    def _format_transcript(words: List[Dict[str, Any]], max_words: int = 450) -> str:
        """Formats word-level timestamps into compact [t] phrase chunks for the LLM."""
        if not words:
            return ""
        clipped = words[:max_words]
        lines = []
        chunk: List[str] = []
        chunk_start = clipped[0]["start"]
        for w in clipped:
            chunk.append(w["word"])
            if len(chunk) >= 10 or w["word"].endswith((".", "!", "?")):
                lines.append(f"[{chunk_start:.2f}s - {w['end']:.2f}s] {' '.join(chunk)}")
                chunk = []
                chunk_start = w["end"]
        if chunk:
            lines.append(f"[{chunk_start:.2f}s - {clipped[-1]['end']:.2f}s] {' '.join(chunk)}")
        return "\n".join(lines)

    @staticmethod
    def _snap_to_word_boundaries(
        words: List[Dict[str, Any]],
        target_start: float,
        target_end: float,
        min_duration: float,
        max_duration: float
    ) -> tuple[float, float]:
        """Snaps LLM-chosen timestamps to exact word boundaries and clamps duration."""
        if not words:
            return target_start, max(target_start + min_duration, target_end)

        win_start = words[0]["start"]
        win_end = words[-1]["end"]

        s = max(win_start, min(target_start, win_end - 5.0))
        e = min(win_end, max(target_end, s + 5.0))

        # Snap start to nearest word start and end to nearest word end
        best_start_word = min(words, key=lambda w: abs(w["start"] - s))
        best_end_word = min(words, key=lambda w: abs(w["end"] - e))
        snapped_start = max(0.0, best_start_word["start"] - 0.15)
        snapped_end = best_end_word["end"] + 0.30

        dur = snapped_end - snapped_start
        if dur > max_duration:
            # Preserve the punchline at the end and pull start forward
            snapped_start = max(win_start, snapped_end - max_duration)
            nearest_w = min(words, key=lambda w: abs(w["start"] - snapped_start))
            snapped_start = max(0.0, nearest_w["start"] - 0.15)
        elif dur < min_duration and (win_end - win_start) >= min_duration:
            snapped_end = min(win_end, snapped_start + min_duration)
            if (snapped_end - snapped_start) < min_duration:
                snapped_start = max(0.0, snapped_end - min_duration)

        return round(snapped_start, 2), round(snapped_end, 2)

    @staticmethod
    def _extract_json_object(text: str) -> Optional[Dict[str, Any]]:
        """Extracts a JSON object from LLM response text (handles code fences)."""
        cleaned = text.strip()
        if "```" in cleaned:
            cleaned = re.sub(r"^```(?:json)?\s*|\s*```$", "", cleaned, flags=re.IGNORECASE | re.DOTALL).strip()
        try:
            obj = json.loads(cleaned)
            if isinstance(obj, dict):
                return obj
        except Exception:
            pass

        start_idx = cleaned.find("{")
        end_idx = cleaned.rfind("}")
        if start_idx != -1 and end_idx > start_idx:
            try:
                obj = json.loads(cleaned[start_idx:end_idx + 1])
                if isinstance(obj, dict):
                    return obj
            except Exception:
                return None
        return None

    def direct_short_clip(
        self,
        words: List[Dict[str, Any]],
        channel_name: str,
        stream_title: str,
        peak_offset_sec: float,
        top_reactions: List[str],
        fallback_start_sec: float,
        fallback_end_sec: float,
        fallback_hook: str,
        min_duration: float = 30.0,
        max_duration: float = 90.0,
        audio_rms: Optional[float] = None,
        heatmap_score: Optional[float] = None
    ) -> Dict[str, Any]:
        """
        Generates a structured creative + boundary plan for a Short from a wider transcript.
        """
        fallback_tags = [
            "Gaming", "Stream Highlights", "shorts", channel_name,
            f"{channel_name} Highlights", "Gaming Clips", "Live Stream Clips"
        ]
        fallback_desc = (
            f"Craziest moment from {channel_name}!\n"
            f"👉 Watch the full 10-minute compilation: {{COMPILATION_URL}}\n\n"
            f"#shorts #gaming #{channel_name.replace(' ', '')}"
        )
        fallback_comment = (
            f"Did {channel_name} take an L or was this a massive W? 💀\n"
            f"Watch full compilation: {{COMPILATION_URL}}"
        )
        fallback = {
            "clip_start_sec": round(fallback_start_sec, 2),
            "clip_end_sec": round(fallback_end_sec, 2),
            "overlay_badge_text": fallback_hook,
            "youtube_title": f"{fallback_hook} #Shorts",
            "youtube_description": fallback_desc,
            "tags": fallback_tags,
            "pinned_comment": fallback_comment,
            "cta_text": "WATCH FULL 10-MIN VIDEO BELOW",
            "clip_worthiness_score": 6.5,
            "score_reason": "Fallback rule-based score",
            "source": "fallback"
        }

        if not words:
            return fallback

        transcript_text = self._format_transcript(words)
        win_start = words[0]["start"]
        win_end = words[-1]["end"]
        extra_signals = []
        if audio_rms is not None:
            extra_signals.append(f"audio_rms={audio_rms:.3f}")
        if heatmap_score is not None:
            extra_signals.append(f"youtube_rewatch_heatmap={heatmap_score:.2f}")
        signals_line = f"Signals: {', '.join(extra_signals)}\n" if extra_signals else ""

        prompt = (
            f"You are an expert YouTube Shorts editor and growth strategist.\n"
            f"Creator: {channel_name}\n"
            f"Stream Title: {stream_title}\n"
            f"Chat spike happened around {peak_offset_sec:.1f}s with top chat words: {', '.join(top_reactions[:5]) or 'HYPE'}.\n"
            f"{signals_line}"
            f"Available transcript window: {win_start:.2f}s to {win_end:.2f}s.\n\n"
            f"TRANSCRIPT WITH TIMESTAMPS:\n{transcript_text}\n\n"
            f"Return ONLY a single valid JSON object (no markdown fences, no commentary) with these exact keys:\n"
            f"- \"clip_worthiness_score\": float 1.0 to 10.0 rating how viral/funny/hype this moment is (score <= 5.0 if it is boring banter, donation/raid spam, or sponsor read).\n"
            f"- \"score_reason\": string, 1 short sentence explaining the score.\n"
            f"- \"clip_start_sec\": float between {win_start:.2f} and {win_end:.2f} where the setup/joke/story cleanly begins (never mid-sentence).\n"
            f"- \"clip_end_sec\": float between {win_start:.2f} and {win_end:.2f} right after the reaction/punchline finishes (duration {int(min_duration)}s to {int(max_duration)}s).\n"
            f"- \"overlay_badge_text\": string, 3 to 7 punchy uppercase-ready words for the top video banner (ASCII only, no emojis, specific to what happened).\n"
            f"- \"youtube_title\": string, high-CTR Short title under 85 chars (include #Shorts at the end).\n"
            f"- \"youtube_description\": string, 1-2 engaging sentences about the moment + relevant hashtags (do not invent URLs).\n"
            f"- \"tags\": array of 8 to 12 specific YouTube search tags.\n"
            f"- \"pinned_comment\": string, short engaging question for viewers about this exact clip.\n"
            f"- \"cta_text\": string, short 4-5 word CTA button text like \"WATCH FULL 10-MIN VIDEO BELOW\" (max 32 chars, ASCII only)."
        )

        try:
            res = subprocess.run(
                [self.agy_bin, "-p", prompt, "--output-format", "json"],
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                text=True,
                timeout=self.timeout_sec
            )
            if res.returncode != 0:
                return fallback

            outer = json.loads(res.stdout)
            parsed = self._extract_json_object(outer.get("response", ""))
            if not parsed:
                return fallback

            raw_start = float(parsed.get("clip_start_sec", fallback_start_sec))
            raw_end = float(parsed.get("clip_end_sec", fallback_end_sec))
            final_start, final_end = self._snap_to_word_boundaries(
                words, raw_start, raw_end, min_duration=min_duration, max_duration=max_duration
            )

            badge = str(parsed.get("overlay_badge_text") or fallback_hook).strip()
            yt_title = str(parsed.get("youtube_title") or f"{badge} #Shorts").strip()
            if "#shorts" not in yt_title.lower():
                yt_title = f"{yt_title[:88]} #Shorts"
            yt_title = yt_title[:98]

            raw_desc = str(parsed.get("youtube_description") or "").strip()
            if "{COMPILATION_URL}" not in raw_desc:
                yt_desc = (
                    f"{raw_desc}\n\n"
                    f"👉 Watch the full 10-minute compilation: {{COMPILATION_URL}}\n\n"
                    f"#shorts #gta6 #{channel_name.replace(' ', '')}"
                ).strip()
            else:
                yt_desc = raw_desc

            raw_comment = str(parsed.get("pinned_comment") or "").strip()
            if "{COMPILATION_URL}" not in raw_comment:
                pinned_comment = f"{raw_comment}\nWatch full compilation: {{COMPILATION_URL}}".strip()
            else:
                pinned_comment = raw_comment

            tags_raw = parsed.get("tags")
            if isinstance(tags_raw, list) and tags_raw:
                tags = [str(t).strip() for t in tags_raw if str(t).strip()][:12]
            else:
                tags = fallback_tags

            cta_text = str(parsed.get("cta_text") or "WATCH FULL 10-MIN VIDEO BELOW").strip()[:34]
            try:
                worthiness = max(1.0, min(10.0, float(parsed.get("clip_worthiness_score", 7.5))))
            except Exception:
                worthiness = 7.5
            score_reason = str(parsed.get("score_reason") or "").strip()[:160]

            return {
                "clip_start_sec": final_start,
                "clip_end_sec": final_end,
                "overlay_badge_text": badge,
                "youtube_title": yt_title,
                "youtube_description": yt_desc,
                "tags": tags,
                "pinned_comment": pinned_comment,
                "cta_text": cta_text,
                "clip_worthiness_score": round(worthiness, 1),
                "score_reason": score_reason,
                "source": "llm_director"
            }
        except Exception as e:
            print(f"  [LLMDirector] Fallback triggered ({e})", file=sys.stderr)
            return fallback

    def direct_longform_compilation(
        self,
        segment_summaries: List[Dict[str, Any]],
        channel_name: str,
        stream_title: str
    ) -> Dict[str, Any]:
        """
        Generates a structured creative package for a full long-form compilation
        in a single LLM call: YouTube title, description intro, tags, thumbnail headline,
        and punchy chapter titles (used for both YouTube Chapters and lower-third cards).
        """
        num_segs = len(segment_summaries)
        fallback_chapters = [
            f"Moment #{i+1}: Epic Highlight" for i in range(num_segs)
        ]
        fallback = {
            "youtube_title": f"{channel_name} Best Stream Moments! (Funniest Highlights)",
            "description_intro": f"Best moments and wildest chat reactions from {channel_name}'s stream!",
            "tags": ["Gaming", "Stream Highlights", channel_name, f"{channel_name} Highlights", "Funny Moments"],
            "thumbnail_headline": "HE COULD NOT BELIEVE THIS",
            "chapter_titles": fallback_chapters,
            "source": "fallback"
        }

        if not segment_summaries:
            return fallback

        segs_text = "\n".join(
            f"- Segment #{s['index']} ({s.get('stream_time', '')}, chat: {', '.join(s.get('reactions', [])[:3])}): "
            f"{s.get('transcript_snippet') or '[Gameplay / Reaction]'}"
            for s in segment_summaries
        )

        prompt = (
            f"You are an expert YouTube gaming editor packaging a 10-minute highlights compilation.\n"
            f"Creator: {channel_name}\n"
            f"Original Stream Title: {stream_title}\n"
            f"Number of highlight segments: {num_segs}\n\n"
            f"SEGMENTS IN CHRONOLOGICAL ORDER:\n{segs_text}\n\n"
            f"Return ONLY a single valid JSON object (no markdown fences) with these exact keys:\n"
            f"- \"youtube_title\": string, high-CTR long-form YouTube title under 90 chars.\n"
            f"- \"description_intro\": string, 2 engaging sentences summarizing the highlights for SEO.\n"
            f"- \"tags\": array of 10 to 15 specific YouTube search tags.\n"
            f"- \"thumbnail_headline\": string, 3 to 5 punchy uppercase-ready words for the thumbnail (ASCII only, no emojis).\n"
            f"- \"chapter_titles\": array of EXACTLY {num_segs} concise 3-6 word chapter titles (ASCII only, no emojis, matching each segment)."
        )

        try:
            res = subprocess.run(
                [self.agy_bin, "-p", prompt, "--output-format", "json"],
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                text=True,
                timeout=self.timeout_sec
            )
            if res.returncode != 0:
                return fallback

            outer = json.loads(res.stdout)
            parsed = self._extract_json_object(outer.get("response", ""))
            if not parsed:
                return fallback

            yt_title = str(parsed.get("youtube_title") or fallback["youtube_title"]).strip()[:98]
            desc_intro = str(parsed.get("description_intro") or fallback["description_intro"]).strip()
            thumb_headline = str(parsed.get("thumbnail_headline") or fallback["thumbnail_headline"]).strip()[:40]

            tags_raw = parsed.get("tags")
            tags = (
                [str(t).strip() for t in tags_raw if str(t).strip()][:15]
                if isinstance(tags_raw, list) and tags_raw
                else fallback["tags"]
            )

            ch_raw = parsed.get("chapter_titles")
            chapters: List[str] = []
            if isinstance(ch_raw, list):
                chapters = [str(c).strip() for c in ch_raw if str(c).strip()]
            # Pad or trim to exact segment count
            while len(chapters) < num_segs:
                chapters.append(fallback_chapters[len(chapters)])
            chapters = chapters[:num_segs]

            return {
                "youtube_title": yt_title,
                "description_intro": desc_intro,
                "tags": tags,
                "thumbnail_headline": thumb_headline,
                "chapter_titles": chapters,
                "source": "llm_director"
            }
        except Exception as e:
            print(f"  [LLMDirector] Long-form fallback triggered ({e})", file=sys.stderr)
            return fallback

    def extract_multimodal_hook(
        self,
        video_path: str,
        duration_sec: float,
        channel_name: str = "Streamer",
        overlay_badge: str = ""
    ) -> Dict[str, Any]:
        """
        Watches a downsampled preview of the clip (video + audio) via agy read_file
        to pinpoint the sharpest 2.0-4.0s curiosity-generating hook segment.
        """
        import os
        fb_start = round(max(0.0, duration_sec - 10.0), 2)
        fb_end = round(min(duration_sec, fb_start + 3.0), 2)
        fallback = {
            "hook_start_sec": fb_start,
            "hook_end_sec": fb_end,
            "hook_quote_or_action": overlay_badge or f"{channel_name} viral reaction",
            "why_curious": "Fallback climax window",
            "source": "fallback"
        }

        if not os.path.exists(video_path) or duration_sec < 4.0:
            return fallback

        probe_path = f"/tmp/hook_probe_{os.getpid()}_{os.path.basename(video_path)}"
        try:
            ff_cmd = [
                "ffmpeg", "-y", "-i", video_path,
                "-vf", "scale=480:270,fps=4",
                "-c:v", "libx264", "-preset", "ultrafast", "-crf", "28",
                "-c:a", "aac", "-b:a", "64k",
                probe_path
            ]
            subprocess.run(ff_cmd, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=90)
            if not os.path.exists(probe_path) or os.path.getsize(probe_path) < 1024:
                return fallback

            prompt = (
                f"Use read_file to watch {probe_path} (and listen to its audio). "
                f"Find the single most curiosity-generating, shocking, or funny 2.0 to 4.0 second hook segment "
                f"from this clip to put at the very beginning of the Short. "
                f"Return ONLY valid JSON: {{\"hook_start_sec\": float, \"hook_end_sec\": float, \"hook_quote_or_action\": str, \"why_curious\": str}}"
            )
            res = subprocess.run(
                [self.agy_bin, "-p", prompt, "--output-format", "json"],
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                text=True,
                timeout=max(self.timeout_sec, 180)
            )
            if res.returncode != 0:
                return fallback

            outer = json.loads(res.stdout)
            parsed = self._extract_json_object(outer.get("response", ""))
            if not parsed:
                return fallback

            hs = max(0.0, min(float(parsed.get("hook_start_sec", fb_start)), max(0.0, duration_sec - 2.0)))
            he = max(hs + 2.0, min(float(parsed.get("hook_end_sec", hs + 3.0)), duration_sec))
            if (he - hs) > 4.2:
                he = min(duration_sec, hs + 3.8)

            return {
                "hook_start_sec": round(hs, 2),
                "hook_end_sec": round(he, 2),
                "hook_quote_or_action": str(parsed.get("hook_quote_or_action") or "").strip()[:160],
                "why_curious": str(parsed.get("why_curious") or "").strip()[:200],
                "source": "llm_multimodal"
            }
        except Exception as e:
            print(f"  [LLMDirector] Multimodal hook fallback ({e})", file=sys.stderr)
            return fallback
        finally:
            if os.path.exists(probe_path):
                try:
                    os.remove(probe_path)
                except OSError:
                    pass

    def score_candidate_clip(
        self,
        words: List[Dict[str, Any]],
        channel_name: str,
        stream_title: str,
        peak_offset_sec: float,
        top_reactions: List[str],
        audio_rms: Optional[float] = None,
        heatmap_score: Optional[float] = None
    ) -> Dict[str, Any]:
        """
        Lightweight Stage 1.5 content-only filter (25 candidates -> Top 13 winners).
        Scores clip-worthiness 1-10 purely from transcript + vocal energy (no heatmap bias).
        """
        if not words:
            return {"clip_worthiness_score": 5.5, "score_reason": "No speech detected", "source": "fallback"}

        transcript_text = self._format_transcript(words, max_words=350)
        energy_hint = f" | Vocal energy (RMS): {audio_rms:.3f}" if audio_rms is not None else ""

        prompt = (
            f"Rate how funny, chaotic, surprising, or entertaining this stream moment is for a YouTube Short (1.0-10.0) "
            f"based ONLY on what is happening/said in the transcript and vocal energy.\n"
            f"Creator: {channel_name} | Stream: {stream_title}{energy_hint}\n"
            f"Score <= 5.0 if it is boring banter, routine navigation, dead air, donation/raid spam, or a sponsor read.\n"
            f"Set is_explicit_nudity=true and score <= 2.0 if it clearly involves nudity, strip clubs, or explicit sexual content.\n\n"
            f"TRANSCRIPT:\n{transcript_text}\n\n"
            f"Return ONLY valid JSON: {{\"clip_worthiness_score\": float, \"is_explicit_nudity\": bool, \"score_reason\": str}}"
        )
        try:
            res = subprocess.run(
                [self.agy_bin, "-p", prompt, "--output-format", "json"],
                stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, timeout=self.timeout_sec
            )
            if res.returncode != 0:
                return {"clip_worthiness_score": 6.5, "is_explicit_nudity": False, "score_reason": "Score fallback", "source": "fallback"}
            outer = json.loads(res.stdout)
            parsed = self._extract_json_object(outer.get("response", ""))
            if not parsed:
                return {"clip_worthiness_score": 6.5, "is_explicit_nudity": False, "score_reason": "Parse fallback", "source": "fallback"}
            is_explicit = bool(parsed.get("is_explicit_nudity", False))
            score = max(1.0, min(10.0, float(parsed.get("clip_worthiness_score", 6.5))))
            if is_explicit:
                score = min(score, 2.0)
            return {
                "clip_worthiness_score": round(score, 1),
                "is_explicit_nudity": is_explicit,
                "score_reason": str(parsed.get("score_reason") or "").strip()[:160],
                "source": "llm_scorer"
            }
        except Exception as e:
            return {"clip_worthiness_score": 6.5, "is_explicit_nudity": False, "score_reason": f"Fallback ({e})", "source": "fallback"}

    def direct_multimodal_short(
        self,
        wide_video_path: str,
        words: List[Dict[str, Any]],
        channel_name: str,
        stream_title: str,
        peak_offset_sec: float,
        top_reactions: List[str],
        fallback_start_sec: float,
        fallback_end_sec: float,
        fallback_hook: str,
        min_duration: float = 30.0,
        max_duration: float = 90.0,
        window_start_sec: float = 0.0,
        window_duration_sec: Optional[float] = None
    ) -> Dict[str, Any]:
        """
        Unified Multimodal Director (1 call per candidate clip):
        Watches the downsampled 480x270@4fps video + listens to audio + reads the transcript
        to return:
        1. Unbiased clip_worthiness_score (1.0-10.0) & score_reason (no heatmap/chat bias)
        2. Narrative boundaries (clip_start_sec, clip_end_sec)
        3. 2-4s curiosity hook (hook_start_sec, hook_end_sec)
        4. Visually grounded overlay_badge_text, title, description, tags, pinned_comment, cta_text
        Accepts either a local video file or a remote stream URL + window_start_sec/window_duration_sec.
        """
        import os
        fb_plan = self.direct_short_clip(
            words=words,
            channel_name=channel_name,
            stream_title=stream_title,
            peak_offset_sec=peak_offset_sec,
            top_reactions=top_reactions,
            fallback_start_sec=fallback_start_sec,
            fallback_end_sec=fallback_end_sec,
            fallback_hook=fallback_hook,
            min_duration=min_duration,
            max_duration=max_duration
        )
        fb_dur = max(4.0, fb_plan["clip_end_sec"] - fb_plan["clip_start_sec"])
        fb_plan["hook_start_sec"] = round(max(0.0, fb_dur - 10.0), 2)
        fb_plan["hook_end_sec"] = round(min(fb_dur, fb_plan["hook_start_sec"] + 3.0), 2)

        is_local = os.path.exists(wide_video_path)
        if (not is_local and not str(wide_video_path).startswith("http")) or not words:
            return fb_plan

        probe_path = f"/tmp/mm_direct_{os.getpid()}_{abs(hash(wide_video_path)) % 100000}.mp4"
        try:
            ff_cmd = ["ffmpeg", "-y"]
            if window_start_sec > 0:
                ff_cmd.extend(["-ss", str(window_start_sec)])
            ff_cmd.extend(["-i", wide_video_path])
            if window_duration_sec is not None:
                ff_cmd.extend(["-t", str(window_duration_sec)])
            ff_cmd.extend([
                "-vf", "scale=480:270,fps=4",
                "-c:v", "libx264", "-preset", "ultrafast", "-crf", "28",
                "-c:a", "aac", "-b:a", "64k",
                probe_path
            ])
            subprocess.run(ff_cmd, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=120)
            if not os.path.exists(probe_path) or os.path.getsize(probe_path) < 1024:
                return fb_plan

            transcript_text = self._format_transcript(words)
            win_start = words[0]["start"]
            win_end = words[-1]["end"]

            prompt = (
                f"Use read_file to watch {probe_path} (and listen to its audio).\n"
                f"Creator: {channel_name} | Stream: {stream_title}\n"
                f"Transcript window ({win_start:.2f}s to {win_end:.2f}s):\n{transcript_text}\n\n"
                f"Return ONLY a single valid JSON object with these exact keys:\n"
                f"- \"is_explicit_nudity\": boolean, true if the video shows exposed nudity (breasts, genitals, buttocks), strip-club scenes, or explicit sexual acts that risk a YouTube Community Guidelines strike/age-restriction; otherwise false.\n"
                f"- \"clip_worthiness_score\": float 1.0-10.0 rating how genuinely funny, shocking, or viral this clip is based ONLY on watching the video and listening to the audio (score <= 2.0 if is_explicit_nudity is true, or <= 5.0 if dull, routine banter, or dead air).\n"
                f"- \"score_reason\": string, 1 short sentence explaining the score.\n"
                f"- \"clip_start_sec\": float ({win_start:.2f}..{win_end:.2f}) where the setup cleanly starts (never mid-sentence).\n"
                f"- \"clip_end_sec\": float ({win_start:.2f}..{win_end:.2f}) right after the punchline/reaction ends (duration {int(min_duration)}s..{int(max_duration)}s).\n"
                f"- \"hook_start_sec\": float inside [clip_start_sec, clip_end_sec] for the sharpest 2.0-4.0s curiosity hook.\n"
                f"- \"hook_end_sec\": float inside [hook_start_sec+2.0, min(clip_end_sec, hook_start_sec+4.0)].\n"
                f"- \"overlay_badge_text\": string, 3-7 punchy uppercase-ready words grounded in what is visible on screen (ASCII only, no emojis).\n"
                f"- \"youtube_title\": string, high-CTR Short title under 85 chars ending with #Shorts.\n"
                f"- \"youtube_description\": string, 1-2 engaging sentences about the visible scene + hashtags.\n"
                f"- \"tags\": array of 8-12 specific search tags.\n"
                f"- \"pinned_comment\": string, engaging question about the clip.\n"
                f"- \"cta_text\": string, short CTA pill text (max 32 chars, ASCII only)."
            )
            res = subprocess.run(
                [self.agy_bin, "-p", prompt, "--output-format", "json"],
                stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
                timeout=max(self.timeout_sec, 180)
            )
            if res.returncode != 0:
                return fb_plan

            outer = json.loads(res.stdout)
            parsed = self._extract_json_object(outer.get("response", ""))
            if not parsed:
                return fb_plan

            raw_start = float(parsed.get("clip_start_sec", fb_plan["clip_start_sec"]))
            raw_end = float(parsed.get("clip_end_sec", fb_plan["clip_end_sec"]))
            final_start, final_end = self._snap_to_word_boundaries(
                words, raw_start, raw_end, min_duration=min_duration, max_duration=max_duration
            )
            clip_dur = max(4.0, final_end - final_start)

            # Hook relative to trimmed clip [0..clip_dur]
            abs_hs = float(parsed.get("hook_start_sec", final_start + max(0.0, clip_dur - 10.0)))
            abs_he = float(parsed.get("hook_end_sec", abs_hs + 3.0))
            rel_hs = max(0.0, min(abs_hs - final_start, clip_dur - 2.0))
            rel_he = max(rel_hs + 2.0, min(abs_he - final_start, min(clip_dur, rel_hs + 4.0)))

            badge = str(parsed.get("overlay_badge_text") or fallback_hook).strip()
            yt_title = str(parsed.get("youtube_title") or f"{badge} #Shorts").strip()
            if "#shorts" not in yt_title.lower():
                yt_title = f"{yt_title[:88]} #Shorts"
            yt_title = yt_title[:98]

            raw_desc = str(parsed.get("youtube_description") or "").strip()
            if "{COMPILATION_URL}" not in raw_desc:
                yt_desc = (
                    f"{raw_desc}\n\n"
                    f"👉 Watch the full 10-minute compilation: {{COMPILATION_URL}}\n\n"
                    f"#shorts #gaming #{channel_name.replace(' ', '')}"
                ).strip()
            else:
                yt_desc = raw_desc

            raw_comment = str(parsed.get("pinned_comment") or "").strip()
            if "{COMPILATION_URL}" not in raw_comment:
                pinned_comment = f"{raw_comment}\nWatch full compilation: {{COMPILATION_URL}}".strip()
            else:
                pinned_comment = raw_comment

            tags_raw = parsed.get("tags")
            tags = (
                [str(t).strip() for t in tags_raw if str(t).strip()][:12]
                if isinstance(tags_raw, list) and tags_raw
                else fb_plan["tags"]
            )
            cta_text = str(parsed.get("cta_text") or "WATCH FULL 10-MIN VIDEO BELOW").strip()[:34]
            is_explicit = bool(parsed.get("is_explicit_nudity", False))
            try:
                mm_score = max(1.0, min(10.0, float(parsed.get("clip_worthiness_score", fb_plan.get("clip_worthiness_score", 7.5)))))
            except Exception:
                mm_score = float(fb_plan.get("clip_worthiness_score", 7.5))
            if is_explicit:
                mm_score = min(mm_score, 2.0)
            mm_reason = str(parsed.get("score_reason") or "").strip()[:160]

            return {
                "clip_start_sec": final_start,
                "clip_end_sec": final_end,
                "hook_start_sec": round(rel_hs, 2),
                "hook_end_sec": round(rel_he, 2),
                "overlay_badge_text": badge,
                "youtube_title": yt_title,
                "youtube_description": yt_desc,
                "tags": tags,
                "pinned_comment": pinned_comment,
                "cta_text": cta_text,
                "is_explicit_nudity": is_explicit,
                "clip_worthiness_score": round(mm_score, 1),
                "score_reason": mm_reason,
                "source": "llm_multimodal_unified"
            }
        except Exception as e:
            print(f"  [LLMDirector] Unified multimodal fallback ({e})", file=sys.stderr)
            return fb_plan
        finally:
            if os.path.exists(probe_path):
                try:
                    os.remove(probe_path)
                except OSError:
                    pass
