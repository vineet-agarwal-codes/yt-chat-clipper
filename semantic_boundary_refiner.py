"""
Semantic & Multimodal Boundary Refiner (100% Free & Open-Source)
- Speech Recognition: Local faster-whisper (word-level timestamps, zero cost, completely offline)
- Context Alignment: Headless Antigravity CLI (/home/ubuntu/.local/bin/agy) using your existing Gemini model
Zero paid third-party APIs required.
"""

import json
import os
import re
import subprocess
import sys
from typing import Any, Dict, List, Optional


class SemanticBoundaryRefiner:
    def __init__(self, whisper_model_size: str = "base.en"):
        self.whisper_model_size = whisper_model_size
        self._whisper_model = None
        self.agy_bin = "/home/ubuntu/.local/bin/agy"

    def get_whisper_model(self):
        """Lazy load local faster-whisper model (100% free, runs offline on CPU/GPU)."""
        if self._whisper_model is None:
            from faster_whisper import WhisperModel
            # 'base.en' is extremely fast (~1-2 seconds on CPU) and highly accurate for English
            self._whisper_model = WhisperModel(self.whisper_model_size, device="cpu", compute_type="int8")
        return self._whisper_model

    def transcribe_audio_chunk(self, audio_or_video_path: str) -> List[Dict[str, Any]]:
        """
        Transcribes audio and extracts word-level timestamps down to milliseconds.
        Returns a list of dicts: [{'word': str, 'start': float, 'end': float}]
        """
        model = self.get_whisper_model()
        segments, info = model.transcribe(audio_or_video_path, word_timestamps=True)

        word_tokens = []
        for segment in segments:
            for word in segment.words:
                word_tokens.append({
                    'word': word.word.strip(),
                    'start': round(word.start, 2),
                    'end': round(word.end, 2),
                    'probability': round(word.probability, 2)
                })

        return word_tokens

    def refine_with_antigravity_gemini(
        self,
        words_with_timestamps: List[Dict[str, Any]],
        chat_peak_sec: float,
        top_chat_reactions: List[str]
    ) -> Dict[str, Any]:
        """
        Uses the local Antigravity CLI (agy) and the built-in Gemini model
        to analyze the transcript and choose the perfect narrative clip boundaries.
        Zero third-party API keys or paid services needed.
        """
        if not words_with_timestamps:
            return {
                'clip_start_sec': max(0.0, chat_peak_sec - 25.0),
                'clip_end_sec': chat_peak_sec + 20.0,
                'method': 'fallback_no_words'
            }

        # Build readable transcript with word timestamps
        transcript_lines = []
        for w in words_with_timestamps:
            transcript_lines.append(f"[{w['start']}s - {w['end']}s] {w['word']}")
        transcript_text = " ".join(transcript_lines)

        prompt = (
            f"You are a professional video editor clipping a live stream. "
            f"A major chat reaction spike occurred at {chat_peak_sec:.1f}s. "
            f"Top chat reactions were: {', '.join(top_chat_reactions)}.\n\n"
            f"Transcript with word timestamps:\n{transcript_text}\n\n"
            f"TASK:\n"
            f"1. Find where the setup/inciting story begins (must start right before a complete sentence, no mid-word cut).\n"
            f"2. Find where the reaction/punchline concludes (no mid-sentence cut).\n"
            f"3. Return ONLY a valid JSON object with keys: "
            f"'clip_start_sec' (float), 'clip_end_sec' (float), 'hook_title' (str), 'reasoning' (str)."
        )

        try:
            cmd = [
                self.agy_bin,
                "-p", prompt,
                "--output-format", "json"
            ]
            res = subprocess.run(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, timeout=30)
            if res.returncode == 0:
                raw_json = json.loads(res.stdout)
                response_text = raw_json.get("response", "")
                # Extract embedded JSON
                match = re.search(r'\{[^{}]*"clip_start_sec"[^{}]*\}', response_text)
                if match:
                    parsed = json.loads(match.group(0))
                    parsed['method'] = 'antigravity_gemini_multimodal'
                    return parsed
        except Exception as e:
            print(f"Warning: Antigravity refinement fallback: {e}", file=sys.stderr)

        # Fallback to local rule-based snapping if agy subprocess fails
        return self._local_rule_fallback(words_with_timestamps, chat_peak_sec)

    def _local_rule_fallback(self, words: List[Dict[str, Any]], chat_peak_sec: float) -> Dict[str, Any]:
        """Local rule-based speech pause snapping as offline fallback."""
        inciting_sec = max(0.0, chat_peak_sec - 12.0)
        best_start = words[0]['start']
        for i in range(len(words) - 1, 0, -1):
            w = words[i]
            prev_w = words[i - 1]
            if w['start'] <= inciting_sec and (inciting_sec - w['start']) <= 25.0:
                if (w['start'] - prev_w['end']) >= 0.35:
                    best_start = w['start']
                    break

        best_end = words[-1]['end']
        for i in range(len(words)):
            w = words[i]
            if w['end'] >= chat_peak_sec + 8.0:
                best_end = w['end']
                if (best_end - best_start) >= 30.0:
                    break

        return {
            'clip_start_sec': round(best_start, 2),
            'clip_end_sec': round(best_end, 2),
            'method': 'local_whisper_rule_fallback'
        }
