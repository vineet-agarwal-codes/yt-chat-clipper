"""
Live Chat Volume & Spike Analyzer for YouTube Clippers
Detects peak reaction moments, clusters adjacent spikes into clip segments,
and extracts top reaction keywords and timestamps.
"""

from collections import Counter
import math
import re
from typing import Any, Dict, List, Optional
from chat_fetcher import format_seconds
from context_boundary_aligner import ContextBoundaryAligner

# Common words to filter out when extracting hype words
STOP_WORDS = {
    'the', 'a', 'an', 'and', 'or', 'to', 'in', 'on', 'at', 'is', 'it', 'for',
    'of', 'with', 'this', 'that', 'i', 'you', 'he', 'she', 'we', 'they', 'me',
    'my', 'your', 'be', 'are', 'was', 'were', 'have', 'has', 'had', 'do', 'does',
    'did', 'so', 'just', 'like', 'not', 'no', 'but', 'can', 'if', 'what', 'who',
    'how', 'when', 'why', 'where', 'all', 'any', 'up', 'out', 'as', 'there',
    'them', 'about', 'from', 'get', 'got', 'its', 'im', 'ur', 'u', 'r'
}


class ChatAnalyzer:
    def __init__(
        self,
        messages: List[Dict[str, Any]],
        video_id: str,
        window_size_sec: int = 30,
        slide_step_sec: Optional[int] = None
    ):
        self.messages = sorted(messages, key=lambda m: m['offset_sec'])
        self.video_id = video_id
        self.window_size_sec = window_size_sec
        # Default step: half the window size for sliding window, or discrete
        self.slide_step_sec = slide_step_sec or (window_size_sec // 2 if window_size_sec > 15 else window_size_sec)

    def compute_timeline(self) -> List[Dict[str, Any]]:
        """
        Divide the stream into time windows and compute chat metrics for each window.
        Uses an efficient O(N + W) two-pointer sliding window algorithm.
        """
        if not self.messages:
            return []

        start_time = 0.0
        max_time = self.messages[-1]['offset_sec']

        windows = []
        cur_start = start_time
        num_msgs = len(self.messages)
        left_idx = 0
        right_idx = 0

        while cur_start <= max_time:
            cur_end = cur_start + self.window_size_sec

            # Advance left pointer to cur_start
            while left_idx < num_msgs and self.messages[left_idx]['offset_sec'] < cur_start:
                left_idx += 1

            # Advance right pointer to cur_end
            if right_idx < left_idx:
                right_idx = left_idx
            while right_idx < num_msgs and self.messages[right_idx]['offset_sec'] < cur_end:
                right_idx += 1

            window_msgs = [
                m for m in self.messages[left_idx:right_idx]
                if not m.get('message', '').strip().startswith('!')
            ]

            count = len(window_msgs)
            unique_authors = len(set(m['author'] for m in window_msgs))
            superchats = [m for m in window_msgs if m.get('type') == 'superchat']
            # True probe-span velocity (avoids saturation when a probe batch spans < 60s)
            if count >= 2:
                span = max(2.0, window_msgs[-1]['offset_sec'] - window_msgs[0]['offset_sec'])
                effective_span = min(float(self.window_size_sec), span) if span < self.window_size_sec else float(self.window_size_sec)
                rate_per_sec = count / effective_span
            else:
                rate_per_sec = count / float(self.window_size_sec)

            # Analyze top keywords & reactions in this window
            words = []
            for m in window_msgs:
                text = m['message'].lower()
                tokens = re.findall(r'[a-zA-Z0-9_\?!]{2,}', text)
                for t in tokens:
                    if t not in STOP_WORDS:
                        words.append(t)
                for emo in m.get('emojis', []):
                    clean_emo = emo.strip(":")
                    if clean_emo:
                        words.append(clean_emo.upper())

            top_words = [w for w, _ in Counter(words).most_common(5)]

            windows.append({
                'start_sec': cur_start,
                'end_sec': cur_end,
                'start_str': format_seconds(cur_start),
                'end_str': format_seconds(cur_end),
                'count': count,
                'rate_per_sec': round(rate_per_sec, 2),
                'rate_per_min': round(rate_per_sec * 60, 1),
                'unique_authors': unique_authors,
                'superchat_count': len(superchats),
                'top_words': top_words,
            })

            cur_start += self.slide_step_sec

        return windows

    @staticmethod
    def apply_non_maximum_suppression(
        clips: List[Dict[str, Any]],
        min_gap_sec: float = 60.0
    ) -> List[Dict[str, Any]]:
        """
        Enforce strict Non-Maximum Suppression (NMS).
        Ensures NO two clips overlap in time, and every clip is separated by at least min_gap_sec.
        Clips with higher peak chat velocity are given priority.
        """
        # Sort by peak velocity descending so the highest impact hype moments win
        ranked = sorted(clips, key=lambda c: c.get('peak_rate_per_min', 0), reverse=True)
        selected: List[Dict[str, Any]] = []

        for candidate in ranked:
            c_start = candidate['clip_start_sec']
            c_end = candidate['clip_end_sec']

            # Check overlap or proximity with already accepted clips
            conflict = False
            for accepted in selected:
                a_start = accepted['clip_start_sec']
                a_end = accepted['clip_end_sec']

                # Overlap condition with buffer:
                # Two intervals [S1, E1] and [S2, E2] conflict if
                # max(S1, S2) < min(E1, E2) + min_gap_sec
                if max(c_start, a_start) < min(c_end, a_end) + min_gap_sec:
                    conflict = True
                    break

            if not conflict:
                selected.append(candidate)

        return selected

    @staticmethod
    def bundle_into_monetizable_compilations(
        clips: List[Dict[str, Any]],
        min_duration_sec: float = 480.0,  # 8 minutes minimum for YouTube mid-roll ads
        target_duration_sec: float = 600.0 # 10 minutes optimal
    ) -> List[Dict[str, Any]]:
        """
        Groups non-overlapping clips chronologically into one or more 8+ minute compilations.
        Guarantees every long-form video produced is at least min_duration_sec (8 mins)
        so YouTube mid-roll ad monetization can be activated.
        """
        # Sort chronologically for narrative continuity
        chrono_clips = sorted(clips, key=lambda c: c['clip_start_sec'])
        if not chrono_clips:
            return []

        total_runtime = sum(c['duration_sec'] for c in chrono_clips)
        if total_runtime < min_duration_sec:
            # Proportionally expand context buffers (pre/post-roll) so the video reaches >= 8 minutes
            needed_expansion = (min_duration_sec - total_runtime) / len(chrono_clips)
            for c in chrono_clips:
                c['clip_start_sec'] = max(0.0, c['clip_start_sec'] - needed_expansion / 2.0)
                c['clip_end_sec'] = c['clip_end_sec'] + (needed_expansion / 2.0)
                c['duration_sec'] = round(c['clip_end_sec'] - c['clip_start_sec'], 1)
                c['clip_start_str'] = format_seconds(c['clip_start_sec'])
                c['clip_end_str'] = format_seconds(c['clip_end_sec'])
            total_runtime = sum(c['duration_sec'] for c in chrono_clips)
            return [{
                'part_index': 1,
                'total_parts': 1,
                'clips': chrono_clips,
                'total_duration_sec': round(total_runtime, 1),
                'total_duration_str': format_seconds(total_runtime),
                'meets_8min_threshold': True
            }]

        packages = []
        cur_package_clips = []
        cur_duration = 0.0

        for clip in chrono_clips:
            cur_package_clips.append(clip)
            cur_duration += clip['duration_sec']

            # Check if current package has met target duration
            # and remaining clips can still form another >= 8 min package
            remaining_duration = sum(
                c['duration_sec'] for c in chrono_clips[len(packages) * len(cur_package_clips) + len(cur_package_clips):]
            )

            if cur_duration >= min_duration_sec:
                # If we have enough remaining for another 8 min package, seal this one
                if remaining_duration >= min_duration_sec and cur_duration >= target_duration_sec:
                    packages.append({
                        'part_index': len(packages) + 1,
                        'clips': cur_package_clips,
                        'total_duration_sec': round(cur_duration, 1),
                        'total_duration_str': format_seconds(cur_duration),
                        'meets_8min_threshold': True
                    })
                    cur_package_clips = []
                    cur_duration = 0.0

        if cur_package_clips:
            # If leftover doesn't meet 8 mins, merge it into the previous package
            if cur_duration < min_duration_sec and packages:
                packages[-1]['clips'].extend(cur_package_clips)
                packages[-1]['total_duration_sec'] = round(packages[-1]['total_duration_sec'] + cur_duration, 1)
                packages[-1]['total_duration_str'] = format_seconds(packages[-1]['total_duration_sec'])
            else:
                packages.append({
                    'part_index': len(packages) + 1,
                    'clips': cur_package_clips,
                    'total_duration_sec': round(cur_duration, 1),
                    'total_duration_str': format_seconds(cur_duration),
                    'meets_8min_threshold': cur_duration >= min_duration_sec
                })

        # Update total parts count
        for pkg in packages:
            pkg['total_parts'] = len(packages)

        return packages

    def detect_spikes_and_clips(
        self,
        top_n: int = 15,
        z_threshold: float = 1.2,
        pre_roll_sec: int = 15,
        post_roll_sec: int = 15,
        min_messages: int = 5,
        min_gap_sec: float = 60.0,
        heatmap: Optional[List[Dict[str, Any]]] = None
    ) -> List[Dict[str, Any]]:
        """
        Identify peak moments using true chat velocity + YouTube 'Most Replayed' heatmap
        (0.6*z(chat_rate) + 0.4*z(heatmap)), apply Non-Maximum Suppression, and rank.
        """
        windows = self.compute_timeline()
        if not windows:
            return []

        rates = [w['rate_per_min'] for w in windows]
        mean_rate = sum(rates) / len(rates)
        var_rate = sum((r - mean_rate) ** 2 for r in rates) / max(1, len(rates) - 1)
        std_rate = math.sqrt(var_rate) if var_rate > 0 else 1.0

        # Map YouTube 'Most Replayed' heatmap values to each window if provided
        hm_vals = []
        if heatmap:
            for w in windows:
                mid = (w['start_sec'] + w['end_sec']) / 2.0
                val = 0.0
                for h in heatmap:
                    if h.get('start_time', 0) <= mid <= h.get('end_time', 0):
                        val = float(h.get('value', 0.0))
                        break
                w['heatmap_value'] = val
                hm_vals.append(val)
        else:
            for w in windows:
                w['heatmap_value'] = 0.0
                hm_vals.append(0.0)

        has_heatmap = any(v > 0 for v in hm_vals)
        mean_hm = sum(hm_vals) / len(hm_vals) if has_heatmap else 0.0
        var_hm = sum((v - mean_hm) ** 2 for v in hm_vals) / max(1, len(hm_vals) - 1) if has_heatmap else 1.0
        std_hm = math.sqrt(var_hm) if var_hm > 0 else 1.0

        # Candidate clips from all local peak windows
        candidates = []
        for w in windows:
            z_chat = (w['rate_per_min'] - mean_rate) / std_rate if std_rate > 0 else 0.0
            z_hm = (w['heatmap_value'] - mean_hm) / std_hm if (has_heatmap and std_hm > 0) else 0.0
            composite_z = (0.6 * z_chat + 0.4 * z_hm) if has_heatmap else z_chat
            w['z_score'] = round(z_chat, 2)
            w['composite_z'] = round(composite_z, 2)
            if (composite_z >= z_threshold or w['rate_per_min'] >= mean_rate * 1.5) and w['count'] >= min_messages:
                c = self._build_clip([w], pre_roll_sec, post_roll_sec)
                c['composite_score'] = round(composite_z, 3)
                c['heatmap_score'] = round(w['heatmap_value'], 3)
                candidates.append(c)

        # Fallback to top composite/volume windows if statistical threshold yielded too few
        if len(candidates) < top_n:
            sorted_by_score = sorted(windows, key=lambda x: (x.get('composite_z', 0), x['rate_per_min']), reverse=True)
            for top_w in sorted_by_score:
                if len(candidates) >= top_n * 2:
                    break
                if top_w['count'] >= min_messages:
                    c = self._build_clip([top_w], pre_roll_sec, post_roll_sec)
                    c['composite_score'] = round(top_w.get('composite_z', 0.0), 3)
                    c['heatmap_score'] = round(top_w.get('heatmap_value', 0.0), 3)
                    candidates.append(c)

        # Apply strict Non-Maximum Suppression (NMS) to eliminate overlaps
        deduplicated = self.apply_non_maximum_suppression(candidates, min_gap_sec=min_gap_sec)

        # Rank by composite score (chat + heatmap) then velocity
        deduplicated.sort(key=lambda c: (c.get('composite_score', 0.0), c['peak_rate_per_min']), reverse=True)
        return deduplicated[:top_n]


class SynchronizedSignalAnalyzer:
    """
    Synchronizes Heatmap (leading), Live Chat (lagging), and Audio RMS (in-phase)
    onto a unified 5-second event timeline using asymmetric distribution kernels:
    - Heatmap (weight 0.5): forward-skewed impact (viewers scrub slightly before climax)
    - Chat (weight 0.4 if available): backward-skewed impact (chat lags 5-15s behind event)
    - Audio RMS (weight 0.1): symmetric in-phase impact
    """

    BIN_SEC = 5.0

    # Offset (seconds from signal bin -> true event bin): weight
    HEATMAP_KERNEL = {-5: 0.10, 0: 0.25, 5: 0.30, 10: 0.20, 15: 0.10, 20: 0.05}
    CHAT_KERNEL = {-20: 0.05, -15: 0.15, -10: 0.30, -5: 0.25, 0: 0.15, 5: 0.07, 10: 0.03}
    RMS_KERNEL = {-5: 0.25, 0: 0.50, 5: 0.25}

    @classmethod
    def _project_kernel(cls, raw_bins: List[float], kernel: Dict[int, float]) -> List[float]:
        n = len(raw_bins)
        projected = [0.0] * n
        for i, val in enumerate(raw_bins):
            if val <= 0.0:
                continue
            for offset_sec, weight in kernel.items():
                target_idx = i + int(round(offset_sec / cls.BIN_SEC))
                if 0 <= target_idx < n:
                    projected[target_idx] += val * weight
        return projected

    @staticmethod
    def _z_normalize(series: List[float]) -> List[float]:
        n = len(series)
        if n == 0:
            return []
        mean_v = sum(series) / n
        var_v = sum((x - mean_v) ** 2 for x in series) / max(1, n - 1)
        std_v = math.sqrt(var_v)
        if std_v <= 1e-9:
            return [0.0] * n
        return [(x - mean_v) / std_v for x in series]

    @staticmethod
    def _local_rolling_z(series: List[float], window_bins: int = 360) -> List[float]:
        """O(N) local rolling z-score over a centered window (default 360 * 5s = 30 min)."""
        n = len(series)
        if n == 0:
            return []
        half = max(1, window_bins // 2)
        pref_sum = [0.0] * (n + 1)
        pref_sq = [0.0] * (n + 1)
        for i, v in enumerate(series):
            pref_sum[i + 1] = pref_sum[i] + v
            pref_sq[i + 1] = pref_sq[i] + (v * v)

        out = [0.0] * n
        for i in range(n):
            lo = max(0, i - half)
            hi = min(n, i + half + 1)
            cnt = hi - lo
            s = pref_sum[hi] - pref_sum[lo]
            sq = pref_sq[hi] - pref_sq[lo]
            mean_v = s / cnt
            var_v = max(0.0, (sq / cnt) - (mean_v * mean_v))
            std_v = math.sqrt(var_v)
            out[i] = (series[i] - mean_v) / std_v if std_v > 1e-9 else 0.0
        return out

    @classmethod
    def _blended_z(
        cls,
        series: List[float],
        window_bins: int = 360,
        global_weight: float = 0.20,
        local_weight: float = 0.80
    ) -> List[float]:
        """Blends global_weight * global_z + local_weight * local_30m_z."""
        if global_weight <= 0.0:
            return cls._local_rolling_z(series, window_bins=window_bins)
        if local_weight <= 0.0:
            return cls._z_normalize(series)
        g_z = cls._z_normalize(series)
        l_z = cls._local_rolling_z(series, window_bins=window_bins)
        return [global_weight * g + local_weight * l for g, l in zip(g_z, l_z)]

    @classmethod
    def detect_synchronized_peaks(
        cls,
        total_duration_sec: float,
        heatmap: List[Dict[str, Any]],
        messages: Optional[List[Dict[str, Any]]] = None,
        audio_rms_bins: Optional[List[float]] = None,
        top_n: int = 25,
        min_gap_sec: float = 60.0,
        max_clips_per_30min: Optional[int] = None,
        global_weight: float = 0.20,
        local_weight: float = 0.80
    ) -> List[Dict[str, Any]]:
        if not heatmap or total_duration_sec <= 0:
            return []

        num_bins = max(1, int(math.ceil(total_duration_sec / cls.BIN_SEC)))

        # 1. Populate raw 5s Heatmap bins
        hm_raw = [0.0] * num_bins
        for h in heatmap:
            s_idx = max(0, int(h.get('start_time', 0.0) / cls.BIN_SEC))
            e_idx = min(num_bins - 1, int(h.get('end_time', 0.0) / cls.BIN_SEC))
            val = float(h.get('value', 0.0))
            for idx in range(s_idx, e_idx + 1):
                if val > hm_raw[idx]:
                    hm_raw[idx] = val

        # 2. Populate raw 5s Chat bins (filtering !bot commands)
        chat_raw = [0.0] * num_bins
        clean_msgs = [
            m for m in (messages or [])
            if not m.get('message', '').strip().startswith('!')
        ]
        for m in clean_msgs:
            idx = min(num_bins - 1, max(0, int(m['offset_sec'] / cls.BIN_SEC)))
            chat_raw[idx] += 1.0
        has_chat = len(clean_msgs) >= 50 and any(v > 0 for v in chat_raw)

        # 3. Populate raw 5s Audio RMS bins if provided
        rms_raw = [0.0] * num_bins
        has_rms = bool(audio_rms_bins) and any(v > 0 for v in audio_rms_bins)
        if has_rms and audio_rms_bins:
            for idx in range(min(num_bins, len(audio_rms_bins))):
                rms_raw[idx] = float(audio_rms_bins[idx])

        # 4. Project asymmetric distribution kernels onto unified event timeline + blend global/local z-scores
        hm_dist = cls._blended_z(cls._project_kernel(hm_raw, cls.HEATMAP_KERNEL), global_weight=global_weight, local_weight=local_weight)
        chat_dist = cls._blended_z(cls._project_kernel(chat_raw, cls.CHAT_KERNEL), global_weight=global_weight, local_weight=local_weight) if has_chat else [0.0] * num_bins
        rms_dist = cls._blended_z(cls._project_kernel(rms_raw, cls.RMS_KERNEL), global_weight=global_weight, local_weight=local_weight) if has_rms else [0.0] * num_bins

        # 5. Dynamic weights: 0.5 Heatmap, 0.4 Chat (if available), 0.1 Audio RMS (if available)
        w_hm = 0.5
        w_chat = 0.4 if has_chat else 0.0
        w_rms = 0.1 if has_rms else 0.0
        total_w = w_hm + w_chat + w_rms
        w_hm /= total_w
        w_chat /= total_w
        w_rms /= total_w

        composite = [
            (w_hm * hm_dist[i]) + (w_chat * chat_dist[i]) + (w_rms * rms_dist[i])
            for i in range(num_bins)
        ]

        # 6. Find local maxima on the synchronized composite curve
        candidates = []
        for i in range(num_bins):
            left_ok = (i == 0) or (composite[i] >= composite[i - 1])
            right_ok = (i == num_bins - 1) or (composite[i] >= composite[i + 1])
            if not (left_ok and right_ok) or composite[i] <= 0.25:
                continue

            peak_sec = i * cls.BIN_SEC
            clip_start = max(0.0, peak_sec - 38.0)
            clip_end = min(total_duration_sec, peak_sec + 18.0)
            if (clip_end - clip_start) < 20.0:
                continue

            # Gather top chat reactions near peak if chat exists
            top_reactions: List[str] = []
            msg_count = 0
            if has_chat:
                near_msgs = [m for m in clean_msgs if peak_sec - 10.0 <= m['offset_sec'] <= peak_sec + 25.0]
                msg_count = len(near_msgs)
                words = []
                for m in near_msgs:
                    for t in re.findall(r'[a-zA-Z0-9_\?!]{2,}', m['message'].lower()):
                        if t not in STOP_WORDS:
                            words.append(t)
                    for emo in m.get('emojis', []):
                        ce = emo.strip(':')
                        if ce:
                            words.append(ce.upper())
                top_reactions = [w for w, _ in Counter(words).most_common(5)]

            candidates.append({
                'clip_start_sec': round(clip_start, 2),
                'clip_end_sec': round(clip_end, 2),
                'clip_start_str': format_seconds(clip_start),
                'clip_end_str': format_seconds(clip_end),
                'duration_sec': round(clip_end - clip_start, 1),
                'peak_offset_sec': round(peak_sec, 2),
                'peak_time_str': format_seconds(peak_sec),
                'peak_rate_per_min': round((msg_count / 35.0) * 60.0, 1) if has_chat else 0.0,
                'composite_score': round(composite[i], 3),
                'heatmap_score': round(hm_raw[i], 3),
                'rms_score': round(rms_raw[i], 4) if has_rms else 0.0,
                'top_reactions': top_reactions,
            })

        # 7. Apply strict Non-Maximum Suppression (with optional 30-min cap if configured)
        ranked = sorted(candidates, key=lambda c: c['composite_score'], reverse=True)
        selected: List[Dict[str, Any]] = []
        bucket_counts: Dict[int, int] = {}
        for cand in ranked:
            if max_clips_per_30min is not None:
                bucket_idx = int(cand['peak_offset_sec'] // 1800.0)
                if bucket_counts.get(bucket_idx, 0) >= max_clips_per_30min:
                    continue
            conflict = any(
                max(cand['clip_start_sec'], acc['clip_start_sec']) < min(cand['clip_end_sec'], acc['clip_end_sec']) + min_gap_sec
                for acc in selected
            )
            if not conflict:
                selected.append(cand)
                if max_clips_per_30min is not None:
                    bucket_idx = int(cand['peak_offset_sec'] // 1800.0)
                    bucket_counts[bucket_idx] = bucket_counts.get(bucket_idx, 0) + 1
            if len(selected) >= top_n:
                break

        return selected

    def _build_clip(
        self,
        cluster: List[Dict[str, Any]],
        pre_roll_sec: int,
        post_roll_sec: int,
        is_short: bool = True
    ) -> Dict[str, Any]:
        """Aggregate a cluster of windows into a finalized context-aligned clip recommendation."""
        cluster_start = min(w['start_sec'] for w in cluster)
        cluster_end = max(w['end_sec'] for w in cluster)

        # Peak window in cluster
        peak_window = max(cluster, key=lambda w: w['count'])
        peak_time_sec = (peak_window['start_sec'] + peak_window['end_sec']) / 2.0

        # Apply ContextBoundaryAligner to compensate for reaction lag & sentence flow
        aligner = ContextBoundaryAligner()
        refined = aligner.refine_boundaries(
            peak_offset_sec=peak_time_sec,
            estimated_start_sec=max(0, cluster_start - pre_roll_sec),
            estimated_end_sec=cluster_end + post_roll_sec,
            is_short=is_short
        )

        clip_start = refined['aligned_start_sec']
        clip_end = refined['aligned_end_sec']

        # Collect all top reaction words across the cluster
        word_counter = Counter()
        total_msgs = 0
        total_unique = 0
        total_superchats = 0
        for w in cluster:
            word_counter.update(w['top_words'])
            total_msgs += w['count']
            total_unique = max(total_unique, w['unique_authors'])
            total_superchats += w['superchat_count']

        top_reactions = [w for w, _ in word_counter.most_common(5)]

        # Direct clickable YouTube timestamp link
        yt_link = f"https://youtu.be/{self.video_id}?t={int(clip_start)}s"

        return {
            'clip_start_sec': clip_start,
            'clip_end_sec': clip_end,
            'clip_start_str': format_seconds(clip_start),
            'clip_end_str': format_seconds(clip_end),
            'duration_sec': round(clip_end - clip_start, 1),
            'peak_time_str': format_seconds(peak_window['start_sec']),
            'peak_rate_per_min': peak_window['rate_per_min'],
            'total_messages': total_msgs,
            'unique_authors': total_unique,
            'superchats': total_superchats,
            'top_reactions': top_reactions,
            'youtube_url': yt_link,
            'context_meta': {
                'inciting_event_str': format_seconds(refined['inciting_event_sec']),
                'reaction_delay_offset': f"{refined['reaction_lag_compensated_sec']}s",
                'shorts_ready': 25.0 <= (clip_end - clip_start) <= 58.0
            }
        }
