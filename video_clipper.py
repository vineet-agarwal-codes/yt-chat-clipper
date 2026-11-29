"""
Video Slicer & YouTube Shorts Formatter
Transforms 16:9 stream footage into high-retention 9:16 vertical YouTube Shorts:
1. Speech-aware word snapping via faster-whisper.
2. Modern High-Retention Stacked Facecam & Gameplay Layout.
3. High-resolution Pillow-rendered graphic badges (zero '' or tofu boxes).
4. Auto-wrapped clean typography using Bricolage Grotesque ExtraBold.
5. Persistent high-contrast 'WATCH FULL VIDEO BELOW' pill button.
6. Burned-in animated word subtitles via libass.
"""

import os
import re
import subprocess
import sys
from typing import Any, Dict, List, Optional, Tuple

from context_boundary_aligner import ContextBoundaryAligner
from speech_boundary_refiner import SpeechBoundaryRefiner
from graphic_overlay_builder import create_hook_badge_png, create_cta_button_png


class VideoClipper:
    def __init__(self, output_dir: str = "./output/clips"):
        self.output_dir = output_dir
        os.makedirs(self.output_dir, exist_ok=True)
        self.speech_refiner = SpeechBoundaryRefiner()

    def extract_clip(
        self,
        source_url_or_file: str,
        start_sec: float,
        end_sec: float,
        output_name: str,
        reencode: bool = True,
        snap_to_speech: bool = True,
        min_duration: float = 30.0,
        max_duration: float = 90.0,
        precomputed_words: Optional[List[Dict[str, Any]]] = None,
        override_bounds: bool = False
    ) -> Dict[str, Any]:
        """
        Extract a time range from source video or stream URL into an MP4 file.
        Uses faster-whisper to snap start and end boundaries to complete sentences/words,
        or uses LLM-directed bounds + precomputed words directly when provided.
        """
        out_path = os.path.join(self.output_dir, f"{output_name}_raw.mp4")

        final_start = start_sec
        final_end = end_sec
        detected_words = []

        if override_bounds and precomputed_words is not None:
            detected_words = [
                w for w in precomputed_words
                if w["end"] >= final_start - 0.5 and w["start"] <= final_end + 0.5
            ]
        elif snap_to_speech and source_url_or_file:
            try:
                refinement = self.speech_refiner.refine_clip_boundaries(
                    media_path=source_url_or_file,
                    estimated_start_sec=start_sec,
                    estimated_end_sec=end_sec,
                    min_duration=min_duration,
                    max_duration=max_duration
                )
                final_start = refinement["refined_start"]
                final_end = refinement["refined_end"]
                detected_words = refinement.get("words", [])
                print(f"  [SpeechRefiner] Snapped boundaries: {start_sec:.1f}s-{end_sec:.1f}s -> {final_start:.2f}s-{final_end:.2f}s ({final_end-final_start:.1f}s)")
            except Exception as e:
                print(f"  [SpeechRefiner] Warning: whisper snapping failed ({e}), using fallback")

        duration = max(1.0, final_end - final_start)

        cmd = [
            "ffmpeg", "-y",
            "-ss", str(final_start),
            "-i", source_url_or_file,
            "-t", str(duration),
        ]

        if reencode:
            cmd.extend([
                "-c:v", "libx264",
                "-preset", "ultrafast",
                "-crf", "22",
                "-force_key_frames", "expr:eq(t,0)",
                "-movflags", "+faststart",
                "-avoid_negative_ts", "make_zero",
                "-c:a", "aac",
                "-b:a", "128k",
            ])
        else:
            cmd.extend(["-c", "copy"])

        cmd.append(out_path)

        res = subprocess.run(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
        if res.returncode != 0:
            raise RuntimeError(f"FFmpeg extraction failed: {res.stderr[-400:]}")

        return {
            "path": out_path,
            "start_sec": final_start,
            "end_sec": final_end,
            "duration_sec": round(duration, 2),
            "words": detected_words
        }

    def convert_to_vertical_short(
        self,
        input_video_path: str,
        output_name: str,
        target_width: int = 1080,
        target_height: int = 1920,
        layout: str = "stacked",
        facecam_box: Optional[Tuple[int, int, int, int]] = (20, 140, 340, 340),
        title_hook: Optional[str] = None,
        words_for_subtitles: Optional[List[Dict[str, Any]]] = None,
        clip_start_offset: float = 0.0,
        cta_text: str = "WATCH FULL 10-MIN VIDEO BELOW"
    ) -> str:
        """
        Converts horizontal footage into modern vertical Short:
        - Layout 'stacked': Facecam top 37.5%, gameplay bottom 62.5%.
        - High-resolution PNG badges: no character glitches or text truncation.
        - Persistent 'WATCH FULL VIDEO BELOW' button.
        """
        out_path = os.path.join(self.output_dir, f"{output_name}_short.mp4")

        # 1. Generate hook badge PNG
        hook_png_path = None
        if title_hook:
            hook_png_path = os.path.join(self.output_dir, f"{output_name}_hook_badge.png")
            create_hook_badge_png(title_hook, hook_png_path)

        # 2. Generate persistent CTA button PNG
        cta_png_path = os.path.join(self.output_dir, f"{output_name}_cta_btn.png")
        create_cta_button_png(cta_text or "WATCH FULL 10-MIN VIDEO BELOW", cta_png_path)

        # 3. Generate subtitles ASS if words provided
        ass_path = None
        if words_for_subtitles:
            ass_path = os.path.join(self.output_dir, f"{output_name}_subtitles.ass")
            self.speech_refiner.generate_ass_subtitles(
                words=words_for_subtitles,
                output_ass_path=ass_path,
                clip_start_sec=clip_start_offset
            )

        # 4. Build inputs & filtergraph
        input_args = ["-i", input_video_path]
        next_input_idx = 1

        hook_input_idx = None
        if hook_png_path and os.path.exists(hook_png_path):
            input_args.extend(["-i", hook_png_path])
            hook_input_idx = next_input_idx
            next_input_idx += 1

        cta_input_idx = None
        if os.path.exists(cta_png_path):
            input_args.extend(["-i", cta_png_path])
            cta_input_idx = next_input_idx
            next_input_idx += 1

        if layout == "stacked" and facecam_box is not None:
            fx, fy, fw, fh = facecam_box
            filtergraph = (
                f"[0:v]split=2[cam_in][game_in];"
                f"[cam_in]crop={fw}:{fh}:{fx}:{fy},scale={target_width}:720:force_original_aspect_ratio=increase,crop={target_width}:720[top_cam];"
                f"[game_in]crop=1440:1080:240:0,scale={target_width}:1200:force_original_aspect_ratio=increase,crop={target_width}:1200[bottom_game];"
                f"[top_cam][bottom_game]vstack=inputs=2[base_canvas]"
            )
        else:
            # Full 16:9 Uncropped Layout with fast ambient blurred backdrop:
            # Preserves 100% of the streamer's video, webcam, minimap, and HUD with zero cut-off edges.
            filtergraph = (
                f"[0:v]scale=270:480:force_original_aspect_ratio=increase,"
                f"crop=270:480,"
                f"boxblur=4:2,"
                f"scale={target_width}:{target_height}[bg];"
                f"[0:v]scale={target_width}:-1[fg];"
                f"[bg][fg]overlay=0:(H-h)/2[base_canvas]"
            )

        current_stream = "[base_canvas]"

        # Overlay Hook Badge in upper ambient zone (safe from phone notch)
        if hook_input_idx is not None:
            filtergraph += f";{current_stream}[{hook_input_idx}:v]overlay=(W-w)/2:200[with_hook]"
            current_stream = "[with_hook]"

        # Burn ASS Subtitles if provided
        if ass_path and os.path.exists(ass_path):
            filtergraph += f";{current_stream}ass={ass_path}[with_subs]"
            current_stream = "[with_subs]"

        # Overlay Persistent CTA Button in lower ambient zone (safe from YouTube player UI)
        if cta_input_idx is not None:
            filtergraph += f";{current_stream}[{cta_input_idx}:v]overlay=(W-w)/2:1380[outv]"
        else:
            filtergraph += f";{current_stream}null[outv]"

        cmd = [
            "ffmpeg", "-y",
            *input_args,
            "-filter_complex", filtergraph,
            "-map", "[outv]",
            "-map", "0:a?",
            "-c:v", "libx264",
            "-profile:v", "high",
            "-level", "4.2",
            "-pix_fmt", "yuv420p",
            "-preset", "ultrafast",
            "-crf", "21",
            "-c:a", "aac",
            "-b:a", "192k",
            "-movflags", "+faststart",
            out_path
        ]

        res = subprocess.run(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
        if res.returncode != 0:
            raise RuntimeError(f"FFmpeg vertical conversion failed: {res.stderr[-400:]}")

        return out_path

    def slice_hook_segment(
        self,
        source_16x9_path: str,
        hook_start_sec: float,
        hook_end_sec: float,
        output_name: str
    ) -> str:
        """Slices a clean 2-4s 16:9 hook segment with a keyframe at t=0 for seamless concat."""
        out_path = os.path.join(self.output_dir, f"{output_name}_hook.mp4")
        dur = max(1.5, hook_end_sec - hook_start_sec)
        cmd = [
            "ffmpeg", "-y",
            "-ss", str(max(0.0, hook_start_sec)),
            "-i", source_16x9_path,
            "-t", str(dur),
            "-c:v", "libx264", "-preset", "ultrafast", "-crf", "21",
            "-force_key_frames", "expr:eq(t,0)",
            "-c:a", "aac", "-b:a", "128k",
            "-movflags", "+faststart",
            "-avoid_negative_ts", "make_zero",
            out_path
        ]
        res = subprocess.run(cmd, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE, text=True)
        if res.returncode != 0:
            raise RuntimeError(f"Hook slice failed: {res.stderr[-300:]}")
        return out_path

    def prepend_hook_to_clip(
        self,
        hook_path: str,
        main_16x9_path: str,
        output_name: str,
        words_main: Optional[List[Dict[str, Any]]] = None,
        hook_start_sec: float = 0.0,
        hook_end_sec: float = 3.0,
        main_clip_start_offset: float = 0.0
    ) -> tuple[str, List[Dict[str, Any]]]:
        """
        Prepends a 2-4s hook segment to the start of a 16:9 clip and returns
        (combined_16x9_path, adjusted_words_starting_at_0).
        """
        out_path = os.path.join(self.output_dir, f"{output_name}_with_hook.mp4")
        concat_txt = os.path.join(self.output_dir, f"{output_name}_hook_concat.txt")
        with open(concat_txt, "w") as f:
            f.write(f"file '{os.path.abspath(hook_path)}'\n")
            f.write(f"file '{os.path.abspath(main_16x9_path)}'\n")

        cmd = [
            "ffmpeg", "-y", "-f", "concat", "-safe", "0", "-i", concat_txt,
            "-c", "copy", "-movflags", "+faststart", "-fflags", "+genpts", out_path
        ]
        res = subprocess.run(cmd, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE, text=True)
        if res.returncode != 0:
            raise RuntimeError(f"Hook prepend concat failed: {res.stderr[-300:]}")

        hook_dur = max(0.0, hook_end_sec - hook_start_sec)
        adjusted_words: List[Dict[str, Any]] = []
        if words_main:
            # 1. Words occurring inside the hook window -> shifted to [0..hook_dur]
            abs_h_start = main_clip_start_offset + hook_start_sec
            abs_h_end = main_clip_start_offset + hook_end_sec
            for w in words_main:
                if w["end"] >= abs_h_start and w["start"] <= abs_h_end:
                    adjusted_words.append({
                        "word": w["word"],
                        "start": round(max(0.0, w["start"] - abs_h_start), 2),
                        "end": round(min(hook_dur, max(0.05, w["end"] - abs_h_start)), 2),
                    })
            # 2. Main clip words -> shifted by +hook_dur
            for w in words_main:
                adjusted_words.append({
                    "word": w["word"],
                    "start": round(max(0.0, w["start"] - main_clip_start_offset) + hook_dur, 2),
                    "end": round(max(0.05, w["end"] - main_clip_start_offset) + hook_dur, 2),
                })

        return out_path, adjusted_words

    def build_hook_montage_short(
        self,
        hook_paths: List[str],
        output_name: str,
        title_hook: str,
        cta_text: str = "FULL VIDEO SOON - SUBSCRIBE!"
    ) -> str:
        """Stitches all 2-4s hooks into a fast-paced montage Short #1."""
        montage_16x9 = os.path.join(self.output_dir, f"{output_name}_16x9.mp4")
        concat_txt = os.path.join(self.output_dir, f"{output_name}_concat.txt")
        with open(concat_txt, "w") as f:
            for hp in hook_paths:
                if os.path.exists(hp):
                    f.write(f"file '{os.path.abspath(hp)}'\n")

        cmd = [
            "ffmpeg", "-y", "-f", "concat", "-safe", "0", "-i", concat_txt,
            "-c", "copy", "-movflags", "+faststart", "-fflags", "+genpts", montage_16x9
        ]
        res = subprocess.run(cmd, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE, text=True)
        if res.returncode != 0:
            raise RuntimeError(f"Hook montage concat failed: {res.stderr[-300:]}")

        words = self.speech_refiner.transcribe_window(montage_16x9, 0.0, 90.0)
        return self.convert_to_vertical_short(
            input_video_path=montage_16x9,
            output_name=output_name,
            title_hook=title_hook,
            layout="uncropped",
            words_for_subtitles=words,
            clip_start_offset=0.0,
            cta_text=cta_text
        )
