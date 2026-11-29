"""
Contextual Clip Boundary Aligner
Uses multi-modal alignment (reaction lag compensation, voice activity silence detection,
and sentence boundary snapping) to prevent clipping mid-sentence or mid-action.
"""

import os
import re
import subprocess
from typing import Any, Dict, List, Optional, Tuple


class ContextBoundaryAligner:
    """
    Refines raw chat velocity spikes into contextually complete clip boundaries.
    Ensures clips start at the beginning of a sentence/thought and conclude naturally.
    """

    def __init__(
        self,
        default_reaction_lag_sec: float = 10.0,
        min_silence_duration: float = 0.35,
        noise_threshold_db: float = -32.0,
        min_short_duration: float = 25.0,
        max_short_duration: float = 58.0  # Max for YouTube Shorts is 60s
    ):
        self.reaction_lag_sec = default_reaction_lag_sec
        self.min_silence_duration = min_silence_duration
        self.noise_threshold_db = noise_threshold_db
        self.min_short_duration = min_short_duration
        self.max_short_duration = max_short_duration

    def refine_boundaries(
        self,
        peak_offset_sec: float,
        source_audio_or_video: Optional[str] = None,
        estimated_start_sec: Optional[float] = None,
        estimated_end_sec: Optional[float] = None,
        is_short: bool = True
    ) -> Dict[str, Any]:
        """
        Calculates contextually aligned start and end boundaries.
        Enforces 40-45s pre-peak setup and 12-15s post-peak resolution.
        """
        # 1. Asymmetric Reaction Lag & Context Window
        # Chat spikes lag behind the action by broadcast latency (3-5s) + human typing time (5-10s).
        inciting_event_sec = max(0.0, peak_offset_sec - self.reaction_lag_sec)

        # Post-peak resolution: viewer reaction and laughter wraps up 12-15s after chat peak
        target_post_roll = 14.0
        raw_end = peak_offset_sec + target_post_roll
        if estimated_end_sec is not None:
            # Never allow end to overshoot peak by more than 16s for Shorts
            raw_end = min(peak_offset_sec + 16.0, max(peak_offset_sec + 10.0, estimated_end_sec))

        # Pre-peak buildup: 40-44s of setup context leading up to the climax
        target_pre_roll = 42.0 if is_short else 60.0
        raw_start = max(0.0, peak_offset_sec - target_pre_roll)
        if estimated_start_sec is not None:
            raw_start = min(raw_start, estimated_start_sec)

        # 2. Silence / Voice Pause Snapping (if media is available)
        aligned_start = raw_start
        aligned_end = raw_end
        silences = []

        if source_audio_or_video and os.path.exists(source_audio_or_video):
            silences = self._detect_silences(
                source_audio_or_video,
                search_start=max(0.0, raw_start - 10.0),
                search_duration=(raw_end - raw_start) + 20.0
            )

            if silences:
                aligned_start = self._snap_start_to_silence(raw_start, inciting_event_sec, silences)
                aligned_end = self._snap_end_to_silence(raw_end, peak_offset_sec, silences)

        # 3. YouTube Shorts Duration Clamping (25s - 58s)
        if is_short:
            duration = aligned_end - aligned_start
            if duration > self.max_short_duration:
                # Retain the punchline (aligned_end) and pull start forward so total duration <= 58s
                aligned_start = max(0.0, aligned_end - self.max_short_duration)
                if silences:
                    nearby_pauses = [s[1] for s in silences if aligned_start - 4.0 <= s[1] <= aligned_start + 4.0]
                    if nearby_pauses:
                        aligned_start = min(nearby_pauses, key=lambda x: abs(x - aligned_start))
            elif duration < self.min_short_duration:
                # Expand earlier into the setup
                aligned_start = max(0.0, aligned_end - self.min_short_duration)

        return {
            'aligned_start_sec': round(aligned_start, 2),
            'aligned_end_sec': round(aligned_end, 2),
            'duration_sec': round(aligned_end - aligned_start, 2),
            'inciting_event_sec': round(inciting_event_sec, 2),
            'peak_offset_sec': round(peak_offset_sec, 2),
            'reaction_lag_compensated_sec': self.reaction_lag_sec,
            'snapped_to_audio_pause': bool(silences),
        }

    def _detect_silences(
        self,
        media_path: str,
        search_start: float,
        search_duration: float
    ) -> List[Tuple[float, float]]:
        """Runs FFmpeg silencedetect to find natural pauses between sentences/speeches."""
        cmd = [
            "ffmpeg",
            "-ss", str(search_start),
            "-t", str(search_duration),
            "-i", media_path,
            "-af", f"silencedetect=noise={self.noise_threshold_db}dB:d={self.min_silence_duration}",
            "-f", "null",
            "-"
        ]
        res = subprocess.run(cmd, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE, text=True)
        output = res.stderr

        starts = [float(x) + search_start for x in re.findall(r'silence_start:\s*([0-9.]+)', output)]
        ends = [float(x) + search_start for x in re.findall(r'silence_end:\s*([0-9.]+)', output)]

        silences = []
        for s in starts:
            following_ends = [e for e in ends if e >= s]
            if following_ends:
                silences.append((s, following_ends[0]))

        return silences

    def _snap_start_to_silence(
        self,
        target_start: float,
        incident_sec: float,
        silences: List[Tuple[float, float]]
    ) -> float:
        candidate_pauses = [end for start, end in silences if target_start - 6.0 <= end <= incident_sec - 3.0]
        if candidate_pauses:
            best_pause = min(candidate_pauses, key=lambda p: abs(p - target_start))
            return best_pause + 0.1
        return target_start

    def _snap_end_to_silence(
        self,
        target_end: float,
        peak_sec: float,
        silences: List[Tuple[float, float]]
    ) -> float:
        candidate_pauses = [start for start, end in silences if peak_sec + 5.0 <= start <= target_end + 8.0]
        if candidate_pauses:
            best_pause = min(candidate_pauses, key=lambda p: abs(p - target_end))
            return best_pause + 0.2
        return target_end
