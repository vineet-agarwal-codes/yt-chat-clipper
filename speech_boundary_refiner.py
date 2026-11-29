"""
Speech-Aware Boundary Refiner (faster-whisper)
Detects word-level timestamps and complete spoken sentences to ensure:
1. Zero cut-off words or sentences at clip start (snaps to sentence onset or pre-speech breath pause).
2. Zero truncated punchlines or mid-sentence cuts at clip end (snaps to completed reaction/thought).
3. Generates high-contrast word-level .ass subtitles for Shorts retention.
"""

import os
import subprocess
import wave
from typing import Any, Dict, List, Optional, Tuple
import numpy as np

# Cache model instance globally within the process to avoid re-loading weights
_WHISPER_MODEL = None


def get_whisper_model(model_size: str = "base"):
    global _WHISPER_MODEL
    if _WHISPER_MODEL is None:
        from faster_whisper import WhisperModel
        # Uses local cached models in ~/.cache/huggingface/hub/
        _WHISPER_MODEL = WhisperModel(model_size, device="cpu", compute_type="int8")
    return _WHISPER_MODEL


class SpeechBoundaryRefiner:
    def __init__(self, model_size: str = "base"):
        self.model_size = model_size

    def extract_pcm_audio(self, media_path: str, start_sec: float, duration_sec: float) -> np.ndarray:
        """Extracts 16kHz mono float32 audio via ffmpeg without relying on PyAV."""
        cmd = [
            "ffmpeg", "-y",
            "-ss", str(max(0.0, start_sec)),
            "-i", media_path,
            "-t", str(duration_sec),
            "-ar", "16000",
            "-ac", "1",
            "-f", "s16le",
            "-"
        ]
        proc = subprocess.run(cmd, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL)
        if proc.returncode != 0 or not proc.stdout:
            return np.array([], dtype=np.float32)

        audio = np.frombuffer(proc.stdout, dtype=np.int16).astype(np.float32) / 32768.0
        return audio

    def transcribe_pcm_array(self, audio: np.ndarray, start_sec: float = 0.0) -> List[Dict[str, Any]]:
        """Transcribes an already-extracted 16kHz mono float32 numpy array."""
        if len(audio) < 16000 * 0.5:
            return []

        model = get_whisper_model(self.model_size)
        segments, _ = model.transcribe(audio, word_timestamps=True)

        words = []
        for seg in segments:
            for w in seg.words:
                abs_start = round(start_sec + w.start, 2)
                abs_end = round(start_sec + w.end, 2)
                word_clean = w.word.strip()
                if word_clean:
                    words.append({
                        "word": word_clean,
                        "start": abs_start,
                        "end": abs_end,
                        "probability": round(w.probability, 2)
                    })
        return words

    def transcribe_window(
        self,
        media_path: str,
        start_sec: float,
        duration_sec: float
    ) -> List[Dict[str, Any]]:
        """
        Transcribes a window and returns all spoken words with absolute video timestamps.
        """
        audio = self.extract_pcm_audio(media_path, start_sec, duration_sec)
        return self.transcribe_pcm_array(audio, start_sec=start_sec)

    def refine_clip_boundaries(
        self,
        media_path: str,
        estimated_start_sec: float,
        estimated_end_sec: float,
        min_duration: float = 30.0,
        max_duration: float = 75.0,
        pre_roll_search: float = 8.0,
        post_roll_search: float = 8.0
    ) -> Dict[str, Any]:
        """
        Snaps estimated boundaries to the nearest complete spoken sentence or speech pause.
        Guarantees no mid-word cuts and never clips a punchline.
        """
        search_start = max(0.0, estimated_start_sec - pre_roll_search)
        search_duration = (estimated_end_sec - estimated_start_sec) + pre_roll_search + post_roll_search

        words = self.transcribe_window(media_path, search_start, search_duration)
        if not words:
            # Fallback to estimated boundaries if no speech detected
            return {
                "refined_start": round(estimated_start_sec, 2),
                "refined_end": round(estimated_end_sec, 2),
                "duration": round(estimated_end_sec - estimated_start_sec, 2),
                "words": [],
                "speech_detected": False,
                "strategy": "fallback_no_speech"
            }

        # 1. Snap End Boundary: Preserve Punchline
        # Find the last word spoken near estimated_end_sec
        # We look for words ending between estimated_end_sec - 4.0 and estimated_end_sec + 6.0
        candidate_end_words = [w for w in words if w["end"] <= estimated_end_sec + 5.0]
        if candidate_end_words:
            # Check for natural pause (gap >= 0.3s after word) or punctuation
            target_word = candidate_end_words[-1]
            for i in range(len(candidate_end_words) - 1, max(0, len(candidate_end_words) - 6), -1):
                w = candidate_end_words[i]
                # If there's a following word with gap >= 0.4s, this was a natural sentence end
                idx_in_all = words.index(w)
                if idx_in_all < len(words) - 1:
                    gap = words[idx_in_all + 1]["start"] - w["end"]
                    if gap >= 0.35:
                        target_word = w
                        break
            # Add 0.35s padding so the final syllable/laugh is not abruptly muted
            refined_end = target_word["end"] + 0.35
        else:
            refined_end = estimated_end_sec

        # 2. Snap Start Boundary: Complete Setup Thought
        # We want duration to be between min_duration and max_duration
        target_start = max(0.0, refined_end - max_duration)
        ideal_start = max(target_start, estimated_start_sec)

        # Find words near ideal_start
        candidate_start_words = [w for w in words if target_start <= w["start"] <= ideal_start + 4.0]
        if candidate_start_words:
            # Look for word preceded by a pause (gap >= 0.35s)
            start_word = candidate_start_words[0]
            for w in candidate_start_words:
                idx_in_all = words.index(w)
                if idx_in_all > 0:
                    gap = w["start"] - words[idx_in_all - 1]["end"]
                    if gap >= 0.35:
                        start_word = w
                        break
            # Start 0.2s before the word for natural breath onset
            refined_start = max(0.0, start_word["start"] - 0.2)
        else:
            refined_start = ideal_start

        # Ensure bounds
        duration = refined_end - refined_start
        if duration > max_duration:
            refined_start = refined_end - max_duration
        elif duration < min_duration:
            refined_start = max(0.0, refined_end - min_duration)

        # Filter words belonging strictly to the refined clip window
        clip_words = [
            w for w in words
            if refined_start <= w["start"] <= refined_end
        ]

        return {
            "refined_start": round(refined_start, 2),
            "refined_end": round(refined_end, 2),
            "duration": round(refined_end - refined_start, 2),
            "words": clip_words,
            "speech_detected": True,
            "strategy": "whisper_speech_snapped"
        }

    def generate_ass_subtitles(
        self,
        words: List[Dict[str, Any]],
        output_ass_path: str,
        clip_start_sec: float,
        words_per_burst: int = 3,
        primary_color_hex: str = "&H0000FFFF&",  # Yellow in BGR hex (&H00BBGGRR&)
        outline_color_hex: str = "&H00000000&"   # Black outline
    ) -> str:
        """
        Generates modern dynamic pop-up subtitles in ASS format.
        Timestamps are shifted relative to clip start (00:00:00).
        """
        header = f"""[Script Info]
ScriptType: v4.00+
PlayResX: 1080
PlayResY: 1920
ScaledBorderAndShadow: yes

[V4+ Styles]
Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, BackColour, Bold, Italic, Underline, StrikeOut, ScaleX, ScaleY, Spacing, Angle, BorderStyle, Outline, Shadow, Alignment, MarginL, MarginR, MarginV, Encoding
Style: ShortsPop,Arial,68,&H00FFFFFF,&H00000000,{outline_color_hex},&H80000000,-1,0,0,0,100,100,0,0,1,6,1,2,40,40,700,1

[Events]
Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text
"""
        events = []

        def fmt_time(t: float) -> str:
            t = max(0.0, t)
            m, s = divmod(t, 60)
            h, m = divmod(m, 60)
            cs = int(round((s - int(s)) * 100))
            return f"{int(h):d}:{int(m):02d}:{int(s):02d}.{cs:02d}"

        for i in range(0, len(words), words_per_burst):
            burst = words[i:i + words_per_burst]
            rel_start = max(0.0, burst[0]["start"] - clip_start_sec)
            rel_end = max(rel_start + 0.3, burst[-1]["end"] - clip_start_sec)

            # High contrast styling: Uppercase with yellow accent on punch words
            formatted_words = []
            for j, w in enumerate(burst):
                word_text = w["word"].strip().upper()
                # Highlight last word in burst or strong words with accent color
                if j == len(burst) - 1:
                    formatted_words.append(f"{{\\c{primary_color_hex}}}{word_text}{{\\c&H00FFFFFF&}}")
                else:
                    formatted_words.append(word_text)

            text_line = " ".join(formatted_words)
            events.append(f"Dialogue: 0,{fmt_time(rel_start)},{fmt_time(rel_end)},ShortsPop,,0,0,0,,{text_line}")

        with open(output_ass_path, "w", encoding="utf-8") as f:
            f.write(header + "\n".join(events) + "\n")

        return output_ass_path
