"""
YouTube Live Chat Fetcher & Replay Extractor
Retrieves synchronized live chat data from completed YouTube Live streams (VODs).
"""

import json
import re
import sys
import time
import urllib.parse
import urllib.request
from typing import Dict, Generator, List, Optional, Tuple, Any

DEFAULT_HEADERS = {
    'User-Agent': (
        'Mozilla/5.0 (Windows NT 10.0; Win64; x64) '
        'AppleWebKit/537.36 (KHTML, like Gecko) '
        'Chrome/124.0.0.0 Safari/537.36'
    ),
    'Accept-Language': 'en-US,en;q=0.9',
}


def extract_video_id(url_or_id: str) -> Optional[str]:
    """Extract YouTube 11-character video ID from various URL formats or raw ID."""
    url_or_id = url_or_id.strip()
    if re.fullmatch(r'[a-zA-Z0-9_-]{11}', url_or_id):
        return url_or_id
    patterns = [
        r'(?:v=|\/live\/|\/v\/|youtu\.be\/|\/embed\/|\/watch\?.*v=)([a-zA-Z0-9_-]{11})',
    ]
    for p in patterns:
        m = re.search(p, url_or_id)
        if m:
            return m.group(1)
    return None


def format_seconds(seconds: float) -> str:
    """Format seconds into HH:MM:SS or MM:SS."""
    sec = max(0, int(seconds))
    h = sec // 3600
    m = (sec % 3600) // 60
    s = sec % 60
    if h > 0:
        return f"{h:02d}:{m:02d}:{s:02d}"
    return f"{m:02d}:{s:02d}"


class YouTubeLiveChatService:
    def __init__(self, headers: Optional[Dict[str, str]] = None):
        self.headers = headers or DEFAULT_HEADERS.copy()

    def get_video_info(self, video_id: str) -> Dict[str, Any]:
        """
        Fetch video details and verify whether Live Chat Replay is available.
        """
        url = f"https://www.youtube.com/watch?v={video_id}"
        req = urllib.request.Request(url, headers=self.headers)
        try:
            with urllib.request.urlopen(req, timeout=15) as resp:
                html = resp.read().decode('utf-8', errors='replace')
        except Exception as e:
            return {
                'success': False,
                'video_id': video_id,
                'error': f"Failed to fetch video page: {e}"
            }

        # Extract API key
        key_match = re.search(r'\"INNERTUBE_API_KEY\":\"([^\"]+)\"', html)
        api_key = key_match.group(1) if key_match else None

        # Extract ytInitialData
        data_match = re.search(r'ytInitialData\s*=\s*({.+?});(?:</script>|\n)', html)
        data = {}
        if data_match:
            try:
                data = json.loads(data_match.group(1))
            except Exception:
                pass

        # Video Title & Channel
        title = "Unknown Video"
        channel_name = "Unknown Channel"
        view_count = None
        duration_seconds = None

        try:
            results = data.get('contents', {}).get('twoColumnWatchNextResults', {}).get('results', {}).get('results', {})
            contents = results.get('contents', [])
            for c in contents:
                pi = c.get('videoPrimaryInfoRenderer')
                if pi:
                    title_runs = pi.get('title', {}).get('runs', [])
                    if title_runs:
                        title = "".join(r.get('text', '') for r in title_runs)
                    vc = pi.get('viewCount', {}).get('videoViewCountRenderer', {}).get('viewCount', {})
                    view_count = vc.get('simpleText')
                si = c.get('videoSecondaryInfoRenderer')
                if si:
                    owner_runs = si.get('owner', {}).get('videoOwnerRenderer', {}).get('title', {}).get('runs', [])
                    if owner_runs:
                        channel_name = "".join(r.get('text', '') for r in owner_runs)
        except Exception:
            pass

        # Check Conversation Bar / Chat Replay availability
        cb = data.get('contents', {}).get('twoColumnWatchNextResults', {}).get('conversationBar', {})
        cbr = cb.get('conversationBarRenderer', {})
        avail_msg = None
        if 'availabilityMessage' in cbr:
            runs = cbr['availabilityMessage'].get('messageRenderer', {}).get('text', {}).get('runs', [])
            avail_msg = "".join(r.get('text', '') for r in runs)

        # Check for initial continuation token
        initial_token = self._find_token(data)
        has_chat_replay = bool(initial_token) and ('liveChatRenderer' in json.dumps(data))

        return {
            'success': True,
            'video_id': video_id,
            'url': url,
            'title': title,
            'channel_name': channel_name,
            'view_count': view_count,
            'api_key': api_key,
            'has_chat_replay': has_chat_replay,
            'availability_message': avail_msg,
            'initial_token': initial_token,
            'raw_data': data if not has_chat_replay else None,
        }

    def _find_token(self, obj: Any) -> Optional[str]:
        """Recursively search for reloadContinuationData or liveChatReplayContinuationData."""
        if isinstance(obj, dict):
            if 'reloadContinuationData' in obj:
                return obj['reloadContinuationData'].get('continuation')
            if 'liveChatReplayContinuationData' in obj:
                return obj['liveChatReplayContinuationData'].get('continuation')
            for v in obj.values():
                res = self._find_token(v)
                if res:
                    return res
        elif isinstance(obj, list):
            for v in obj:
                res = self._find_token(v)
                if res:
                    return res
        return None

    def fetch_chat_stream(
        self,
        video_id: str,
        max_messages: Optional[int] = None,
        max_duration_sec: Optional[float] = None,
        progress_callback: Optional[Any] = None
    ) -> Generator[Dict[str, Any], None, None]:
        """
        Yields individual parsed chat messages sequentially from the replay.
        """
        info = self.get_video_info(video_id)
        if not info['success']:
            raise ValueError(info['error'])

        if not info['has_chat_replay']:
            reason = info.get('availability_message') or "Live chat replay is not available for this video."
            raise ValueError(f"No chat replay found for {video_id}: {reason}")

        api_key = info['api_key']
        token = info['initial_token']
        if not api_key or not token:
            raise ValueError("Could not find Innertube API key or chat continuation token.")

        message_count = 0
        consecutive_empty = 0

        while token:
            replay_url = f"https://www.youtube.com/youtubei/v1/live_chat/get_live_chat_replay?key={api_key}"
            payload = {
                'context': {
                    'client': {
                        'clientName': 'WEB',
                        'clientVersion': '2.20240401.00.00',
                    }
                },
                'continuation': token
            }

            post_data = json.dumps(payload).encode('utf-8')
            headers = self.headers.copy()
            headers['Content-Type'] = 'application/json'

            req = urllib.request.Request(replay_url, data=post_data, headers=headers)
            try:
                with urllib.request.urlopen(req, timeout=15) as resp:
                    resp_json = json.loads(resp.read().decode('utf-8', errors='replace'))
            except Exception as e:
                # Retry once after short sleep
                time.sleep(1.0)
                try:
                    with urllib.request.urlopen(req, timeout=20) as resp:
                        resp_json = json.loads(resp.read().decode('utf-8', errors='replace'))
                except Exception as e2:
                    print(f"Warning: request error: {e2}", file=sys.stderr)
                    break

            lcc = resp_json.get('continuationContents', {}).get('liveChatContinuation', {})
            actions = lcc.get('actions', [])

            found_items = 0
            for action in actions:
                replay_action = action.get('replayChatItemAction', {})
                offset_ms = int(replay_action.get('videoOffsetTimeMsec', 0))
                offset_sec = offset_ms / 1000.0

                if max_duration_sec and offset_sec > max_duration_sec:
                    return

                sub_actions = replay_action.get('actions', [])
                for sa in sub_actions:
                    add_item = sa.get('addChatItemAction', {})
                    item = add_item.get('item', {})
                    parsed = self._parse_chat_item(item, offset_sec)
                    if parsed:
                        yield parsed
                        found_items += 1
                        message_count += 1
                        if max_messages and message_count >= max_messages:
                            return

            if progress_callback:
                progress_callback(message_count)

            if found_items == 0:
                consecutive_empty += 1
                if consecutive_empty > 5:
                    break
            else:
                consecutive_empty = 0

            # Find next continuation token
            token = self._find_token(lcc.get('continuations', []))
            time.sleep(0.05)  # slight throttle to respect rate limits

    def sample_full_stream_chat(
        self,
        video_id: str,
        total_duration_sec: float,
        num_sample_points: int = 40,
        sample_interval_sec: Optional[float] = 60.0,
        max_workers: int = 4,
        progress_callback: Optional[Any] = None
    ) -> List[Dict[str, Any]]:
        """
        Dense concurrent chat sampling across the entire stream duration (default every 60s)
        via playerOffsetMs in get_live_chat_replay. Eliminates the 50-probe blind spot.
        """
        from concurrent.futures import ThreadPoolExecutor, as_completed

        info = self.get_video_info(video_id)
        if not info['success'] or not info.get('has_chat_replay'):
            raise ValueError(f"Chat replay unavailable for {video_id}")

        api_key = info['api_key']
        initial_token = info['initial_token']

        if sample_interval_sec is not None:
            step = max(30.0, float(sample_interval_sec))
        else:
            step = max(60.0, total_duration_sec / max(1, num_sample_points))

        sample_offsets = []
        cur = 0.0
        while cur < total_duration_sec:
            sample_offsets.append(cur)
            cur += step

        def _fetch_probe(offset_sec: float) -> List[Dict[str, Any]]:
            offset_ms = int(offset_sec * 1000)
            payload = {
                'context': {
                    'client': {
                        'clientName': 'WEB',
                        'clientVersion': '2.20240401.00.00',
                    }
                },
                'continuation': initial_token,
                'currentPlayerState': {
                    'playerOffsetMs': str(offset_ms)
                }
            }
            url = f"https://www.youtube.com/youtubei/v1/live_chat/get_live_chat_replay?key={api_key}"
            headers = self.headers.copy()
            headers['Content-Type'] = 'application/json'
            req = urllib.request.Request(url, data=json.dumps(payload).encode('utf-8'), headers=headers)
            batch: List[Dict[str, Any]] = []
            try:
                with urllib.request.urlopen(req, timeout=12) as resp:
                    resp_json = json.loads(resp.read().decode('utf-8', errors='replace'))
                lcc = resp_json.get('continuationContents', {}).get('liveChatContinuation', {})
                actions = lcc.get('actions', [])
                for action in actions:
                    replay_action = action.get('replayChatItemAction', {})
                    msg_offset_ms = int(replay_action.get('videoOffsetTimeMsec', 0))
                    msg_offset_sec = msg_offset_ms / 1000.0
                    for sa in replay_action.get('actions', []):
                        parsed = self._parse_chat_item(sa.get('addChatItemAction', {}).get('item', {}), msg_offset_sec)
                        if parsed:
                            batch.append(parsed)
            except Exception:
                pass
            return batch

        all_messages: List[Dict[str, Any]] = []
        seen_keys = set()
        completed = 0

        with ThreadPoolExecutor(max_workers=max_workers) as pool:
            futures = [pool.submit(_fetch_probe, off) for off in sample_offsets]
            for fut in as_completed(futures):
                completed += 1
                for msg in fut.result():
                    dedup_key = (round(msg['offset_sec'], 2), msg.get('author', ''), msg.get('message', '')[:32])
                    if dedup_key not in seen_keys:
                        seen_keys.add(dedup_key)
                        all_messages.append(msg)
                if progress_callback and (completed % 25 == 0 or completed == len(sample_offsets)):
                    progress_callback(completed, len(sample_offsets), len(all_messages))

        all_messages.sort(key=lambda m: m['offset_sec'])
        return all_messages

    def _parse_chat_item(self, item_dict: Dict[str, Any], offset_sec: float) -> Optional[Dict[str, Any]]:
        """Parse various YouTube chat renderer types into a unified structure."""
        if not item_dict:
            return None

        # Standard text message
        if 'liveChatTextMessageRenderer' in item_dict:
            r = item_dict['liveChatTextMessageRenderer']
            author = r.get('authorName', {}).get('simpleText', 'Anonymous')
            author_id = r.get('authorExternalChannelId', '')
            text, emojis = self._parse_runs(r.get('message', {}).get('runs', []))
            badges = [b.get('liveChatAuthorBadgeRenderer', {}).get('tooltip', '') for b in r.get('authorBadges', [])]
            return {
                'offset_sec': offset_sec,
                'timestamp_str': format_seconds(offset_sec),
                'author': author,
                'author_id': author_id,
                'badges': badges,
                'message': text,
                'emojis': emojis,
                'type': 'text_message',
                'amount': None,
            }

        # SuperChat (Paid message)
        if 'liveChatPaidMessageRenderer' in item_dict:
            r = item_dict['liveChatPaidMessageRenderer']
            author = r.get('authorName', {}).get('simpleText', 'Anonymous')
            author_id = r.get('authorExternalChannelId', '')
            text, emojis = self._parse_runs(r.get('message', {}).get('runs', []))
            amount = r.get('purchaseAmountText', {}).get('simpleText', '')
            return {
                'offset_sec': offset_sec,
                'timestamp_str': format_seconds(offset_sec),
                'author': author,
                'author_id': author_id,
                'badges': ['SuperChat'],
                'message': text,
                'emojis': emojis,
                'type': 'superchat',
                'amount': amount,
            }

        # SuperSticker
        if 'liveChatPaidStickerRenderer' in item_dict:
            r = item_dict['liveChatPaidStickerRenderer']
            author = r.get('authorName', {}).get('simpleText', 'Anonymous')
            author_id = r.get('authorExternalChannelId', '')
            amount = r.get('purchaseAmountText', {}).get('simpleText', '')
            return {
                'offset_sec': offset_sec,
                'timestamp_str': format_seconds(offset_sec),
                'author': author,
                'author_id': author_id,
                'badges': ['SuperSticker'],
                'message': f"[Sticker {amount}]",
                'emojis': [],
                'type': 'super_sticker',
                'amount': amount,
            }

        # Membership / Sponsor item
        if 'liveChatMembershipItemRenderer' in item_dict:
            r = item_dict['liveChatMembershipItemRenderer']
            author = r.get('authorName', {}).get('simpleText', 'Anonymous')
            author_id = r.get('authorExternalChannelId', '')
            text, emojis = self._parse_runs(r.get('headerSubtext', {}).get('runs', []))
            return {
                'offset_sec': offset_sec,
                'timestamp_str': format_seconds(offset_sec),
                'author': author,
                'author_id': author_id,
                'badges': ['Member'],
                'message': text or "New Membership",
                'emojis': emojis,
                'type': 'membership',
                'amount': None,
            }

        return None

    def _parse_runs(self, runs: List[Dict[str, Any]]) -> Tuple[str, List[str]]:
        """Extract plain text and emoji labels from runs."""
        text_parts = []
        emojis = []
        for run in runs:
            if 'text' in run:
                text_parts.append(run['text'])
            elif 'emoji' in run:
                emoji = run['emoji']
                shortcuts = emoji.get('shortcuts', [])
                label = shortcuts[0] if shortcuts else emoji.get('image', {}).get('accessibility', {}).get('accessibilityData', {}).get('label', '')
                text_parts.append(f":{label}:" if label else " ")
                if label:
                    emojis.append(label)
        return "".join(text_parts).strip(), emojis
