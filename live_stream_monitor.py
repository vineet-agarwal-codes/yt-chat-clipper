"""
Real-Time Live Chat Stream Monitor & Spike Detector
Monitors active, ongoing YouTube live streams in real time using Innertube polling.
Emits spike events when chat velocity exceeds dynamic thresholds.
"""

from collections import deque
import json
import re
import sys
import time
import urllib.request
from typing import Any, Callable, Deque, Dict, List, Optional
from chat_fetcher import DEFAULT_HEADERS, extract_video_id, format_seconds


class LiveChatMonitor:
    def __init__(
        self,
        video_id: str,
        window_sec: int = 30,
        spike_multiplier: float = 2.5,
        min_messages_in_window: int = 15,
        cooldown_sec: int = 60,
        on_spike: Optional[Callable[[Dict[str, Any]], None]] = None
    ):
        self.video_id = video_id
        self.window_sec = window_sec
        self.spike_multiplier = spike_multiplier
        self.min_messages_in_window = min_messages_in_window
        self.cooldown_sec = cooldown_sec
        self.on_spike = on_spike

        self.headers = DEFAULT_HEADERS.copy()
        self.message_history: Deque[Dict[str, Any]] = deque()
        self.ema_velocity: float = 0.0
        self.alpha: float = 0.1  # Smoothing factor for EMA
        self.last_spike_time: float = 0.0
        self.is_running: bool = False

    def start_monitoring(self, poll_limit: Optional[int] = None):
        """
        Polls YouTube's real-time live chat endpoint indefinitely or until poll_limit.
        """
        self.is_running = True
        print(f"[*] Initializing real-time monitor for stream: {self.video_id}")
        api_key, token, stream_start_epoch = self._get_live_session()

        if not api_key or not token:
            raise ValueError(f"Could not initialize live chat stream for {self.video_id}. Is the stream live?")

        print(f"[*] Connected to live chat stream. Monitoring rolling {self.window_sec}s windows...")
        poll_count = 0

        while self.is_running:
            poll_count += 1
            if poll_limit and poll_count > poll_limit:
                break

            endpoint = f"https://www.youtube.com/youtubei/v1/live_chat/get_live_chat?key={api_key}"
            payload = {
                'context': {
                    'client': {
                        'clientName': 'WEB',
                        'clientVersion': '2.20240401.00.00',
                    }
                },
                'continuation': token
            }

            headers = self.headers.copy()
            headers['Content-Type'] = 'application/json'

            try:
                req = urllib.request.Request(endpoint, data=json.dumps(payload).encode('utf-8'), headers=headers)
                with urllib.request.urlopen(req, timeout=10) as resp:
                    resp_data = json.loads(resp.read().decode('utf-8', errors='replace'))
            except Exception as e:
                time.sleep(2.0)
                continue

            lcc = resp_data.get('continuationContents', {}).get('liveChatContinuation', {})
            actions = lcc.get('actions', [])
            now = time.time()

            new_msgs = self._process_actions(actions, now)

            # Clean up messages outside rolling window
            cutoff = now - self.window_sec
            while self.message_history and self.message_history[0]['recv_time'] < cutoff:
                self.message_history.popleft()

            # Compute current velocity (msgs / minute)
            current_count = len(self.message_history)
            current_velocity = (current_count / float(self.window_sec)) * 60.0

            # Update baseline EMA
            if self.ema_velocity == 0.0 and current_count > 0:
                self.ema_velocity = current_velocity
            elif current_velocity > 0:
                self.ema_velocity = (self.alpha * current_velocity) + ((1 - self.alpha) * self.ema_velocity)

            # Check for spike
            is_spike = (
                current_count >= self.min_messages_in_window and
                current_velocity >= (self.ema_velocity * self.spike_multiplier) and
                (now - self.last_spike_time) >= self.cooldown_sec
            )

            if is_spike:
                self.last_spike_time = now
                event = self._build_spike_event(now, current_velocity, current_count, stream_start_epoch)
                print(f"\n🚨 [SPIKE DETECTED] at {event['stream_timestamp_str']}! Velocity: {event['peak_rate_per_min']:.1f} msgs/min (Baseline: {self.ema_velocity:.1f})")
                if self.on_spike:
                    self.on_spike(event)

            # Determine next poll timeout from continuation
            next_token, timeout_ms = self._extract_next_continuation(lcc)
            if not next_token:
                print("[*] Stream chat ended or continuation expired.")
                break

            token = next_token
            sleep_sec = max(0.5, min(5.0, (timeout_ms or 1500) / 1000.0))
            time.sleep(sleep_sec)

    def _get_live_session(self) -> tuple[Optional[str], Optional[str], float]:
        """Fetch watch page and extract live chat continuation and initial timestamp."""
        url = f"https://www.youtube.com/watch?v={self.video_id}"
        req = urllib.request.Request(url, headers=self.headers)
        with urllib.request.urlopen(req, timeout=15) as resp:
            html = resp.read().decode('utf-8', errors='replace')

        api_key = re.search(r'\"INNERTUBE_API_KEY\":\"([^\"]+)\"', html)
        key = api_key.group(1) if api_key else None

        data_m = re.search(r'ytInitialData\s*=\s*({.+?});(?:</script>|\n)', html)
        data = json.loads(data_m.group(1)) if data_m else {}

        # Search for timedContinuationData or invalidationContinuationData
        def find_live_token(obj):
            if isinstance(obj, dict):
                for k in ['timedContinuationData', 'invalidationContinuationData', 'reloadContinuationData']:
                    if k in obj and 'continuation' in obj[k]:
                        return obj[k]['continuation']
                for v in obj.values():
                    res = find_live_token(v)
                    if res: return res
            elif isinstance(obj, list):
                for v in obj:
                    res = find_live_token(v)
                    if res: return res
            return None

        token = find_live_token(data)
        return key, token, time.time()

    def _extract_next_continuation(self, lcc: Dict[str, Any]) -> tuple[Optional[str], Optional[int]]:
        conts = lcc.get('continuations', [])
        for c in conts:
            for k in ['timedContinuationData', 'invalidationContinuationData']:
                if k in c:
                    return c[k].get('continuation'), c[k].get('timeoutMs')
        return None, None

    def _process_actions(self, actions: List[Dict[str, Any]], now: float) -> List[Dict[str, Any]]:
        new_msgs = []
        for a in actions:
            sub = a.get('addChatItemAction', {})
            item = sub.get('item', {})
            for rtype, rdata in item.items():
                author = rdata.get('authorName', {}).get('simpleText', '')
                runs = rdata.get('message', {}).get('runs', [])
                msg = "".join(r.get('text', '') for r in runs)
                if msg or author:
                    entry = {
                        'recv_time': now,
                        'author': author,
                        'message': msg,
                        'type': rtype
                    }
                    self.message_history.append(entry)
                    new_msgs.append(entry)
        return new_msgs

    def _build_spike_event(self, now: float, velocity: float, count: int, stream_start: float) -> Dict[str, Any]:
        offset_sec = max(0, now - stream_start)
        # Collect recent words
        words = []
        for m in list(self.message_history)[-count:]:
            words.extend(re.findall(r'\b[A-Za-z0-9_]{3,}\b', m['message'].upper()))
        from collections import Counter
        top_words = [w for w, _ in Counter(words).most_common(5)]

        return {
            'video_id': self.video_id,
            'timestamp_epoch': now,
            'stream_offset_sec': offset_sec,
            'stream_timestamp_str': format_seconds(offset_sec),
            'clip_start_sec': max(0, offset_sec - self.window_sec - 10),
            'clip_end_sec': offset_sec + 10,
            'peak_rate_per_min': round(velocity, 1),
            'baseline_velocity': round(self.ema_velocity, 1),
            'recent_message_count': count,
            'top_hype_words': top_words,
            'youtube_url': f"https://youtu.be/{self.video_id}?t={int(max(0, offset_sec - self.window_sec - 10))}s"
        }
