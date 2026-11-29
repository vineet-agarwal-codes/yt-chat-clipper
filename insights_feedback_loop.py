"""
YouTube Insights & Feedback Loop Engine
Tracks performance of all published compilations & Shorts (views, likes, comments),
correlates audience retention with stream reaction tags, and feeds optimization parameters
back into the clipping selection engine.
"""

import json
import os
import sys
import time
from typing import Any, Dict, List
from google.oauth2.credentials import Credentials
from googleapiclient.discovery import build

SCOPES = ['https://www.googleapis.com/auth/youtube.upload', 'https://www.googleapis.com/auth/youtube.readonly']


class ChannelInsightsEngine:
    def __init__(
        self,
        base_dir: str = "/home/ubuntu/work/yt-chat-clipper",
        ledger_file: str = "channel_uploads_ledger.json"
    ):
        self.base_dir = base_dir
        self.token_file = os.path.join(base_dir, "token.json")
        self.ledger_file = os.path.join(base_dir, ledger_file)
        self.youtube = self._get_youtube_client()
        self.ledger = self._load_ledger()

    def _get_youtube_client(self):
        if not os.path.exists(self.token_file):
            raise FileNotFoundError("token.json not found. Please authenticate first.")
        creds = Credentials.from_authorized_user_file(self.token_file, SCOPES)
        return build('youtube', 'v3', credentials=creds)

    def _load_ledger(self) -> Dict[str, Any]:
        if os.path.exists(self.ledger_file):
            try:
                with open(self.ledger_file, 'r', encoding='utf-8') as f:
                    return json.load(f)
            except Exception:
                return {}
        return {}

    def _save_ledger(self):
        with open(self.ledger_file, 'w', encoding='utf-8') as f:
            json.dump(self.ledger, f, indent=2, ensure_ascii=False)

    def record_upload(
        self,
        video_id: str,
        title: str,
        video_type: str,  # 'compilation' or 'short'
        streamer_channel: str,
        reactions: List[str],
        duration_sec: float
    ):
        """Record newly uploaded video into tracking ledger."""
        self.ledger[video_id] = {
            'video_id': video_id,
            'title': title,
            'url': f"https://youtu.be/{video_id}",
            'type': video_type,
            'streamer': streamer_channel,
            'top_reactions': reactions,
            'duration_sec': duration_sec,
            'published_at': time.time(),
            'last_updated': time.time(),
            'stats': {
                'views': 0,
                'likes': 0,
                'comments': 0
            }
        }
        self._save_ledger()

    def fetch_all_insights(self) -> Dict[str, Any]:
        """Fetch updated analytics for all tracked videos from YouTube Data API."""
        if not self.ledger:
            # If ledger is empty, populate from channel's recent uploads
            self._sync_channel_uploads()

        video_ids = list(self.ledger.keys())
        if not video_ids:
            return {
                'total_videos': 0,
                'total_views': 0,
                'total_likes': 0,
                'insights': [],
                'summary': 'Channel is fresh! No uploads yet.',
                'feedback_recommendations': [
                    'Ready for first batch of GTA 6 highlight uploads!',
                    'Post 2-4 videos daily at peak slots',
                    'Link Shorts to long-form compilations using Related Video'
                ]
            }

        # Query YouTube API in batches of up to 50 IDs
        for i in range(0, len(video_ids), 50):
            chunk = video_ids[i:i + 50]
            resp = self.youtube.videos().list(
                part='statistics,snippet',
                id=','.join(chunk)
            ).execute()

            for item in resp.get('items', []):
                vid = item['id']
                stats = item.get('statistics', {})
                if vid in self.ledger:
                    self.ledger[vid]['stats'] = {
                        'views': int(stats.get('viewCount', 0)),
                        'likes': int(stats.get('likeCount', 0)),
                        'comments': int(stats.get('commentCount', 0))
                    }
                    self.ledger[vid]['last_updated'] = time.time()

        self._save_ledger()
        return self._generate_feedback_analysis()

    def _sync_channel_uploads(self):
        """Discovers any existing videos on the channel and populates the ledger."""
        channels_resp = self.youtube.channels().list(part='contentDetails', mine=True).execute()
        for ch in channels_resp.get('items', []):
            uploads_id = ch['contentDetails']['relatedPlaylists']['uploads']
            playlist_items = self.youtube.playlistItems().list(
                part='snippet',
                playlistId=uploads_id,
                maxResults=20
            ).execute()

            for item in playlist_items.get('items', []):
                vid = item['snippet']['resourceId']['videoId']
                title = item['snippet']['title']
                is_short = "#shorts" in title.lower() or "#short" in title.lower()
                if vid not in self.ledger:
                    self.ledger[vid] = {
                        'video_id': vid,
                        'title': title,
                        'url': f"https://youtu.be/{vid}",
                        'type': 'short' if is_short else 'compilation',
                        'streamer': 'Unknown',
                        'top_reactions': [],
                        'duration_sec': 0,
                        'published_at': time.time(),
                        'last_updated': time.time(),
                        'stats': {'views': 0, 'likes': 0, 'comments': 0}
                    }
        self._save_ledger()

    def _generate_feedback_analysis(self) -> Dict[str, Any]:
        """Analyzes performance patterns to feed back into future clip selection."""
        videos = list(self.ledger.values())
        if not videos:
            return {'total_videos': 0, 'summary': 'No video data available yet.'}

        total_views = sum(v['stats']['views'] for v in videos)
        total_likes = sum(v['stats']['likes'] for v in videos)

        # Rank videos by engagement
        ranked = sorted(videos, key=lambda v: (v['stats']['views'], v['stats']['likes']), reverse=True)

        # Compute reaction tag performance
        tag_performance: Dict[str, List[int]] = {}
        for v in videos:
            views = v['stats']['views']
            for tag in v.get('top_reactions', []):
                tag_performance.setdefault(tag.lower(), []).append(views)

        tag_avg_views = {
            tag: sum(counts) / len(counts)
            for tag, counts in tag_performance.items() if len(counts) > 0
        }

        # Recommendations for future clip selections
        top_tags = sorted(tag_avg_views.items(), key=lambda x: x[1], reverse=True)

        return {
            'total_videos': len(videos),
            'total_views': total_views,
            'total_likes': total_likes,
            'top_performing_videos': ranked[:5],
            'top_reaction_tags': top_tags[:5],
            'feedback_recommendations': [
                f"Prioritize streams featuring {top_tags[0][0].upper()} moments" if top_tags else "Continue balanced clipping across top streams",
                "Maintain Shorts at 30-45s duration for maximum swipe-through retention",
                "Ensure compilation videos are 8+ minutes to preserve mid-roll ad monetization eligibility"
            ]
        }


def main():
    engine = ChannelInsightsEngine()
    print("\n📊 Updating YouTube Channel Insights & Feedback Loop...")
    res = engine.fetch_all_insights()

    print(f"  Tracked Videos: {res['total_videos']}")
    print(f"  Total Views:    {res['total_views']}")
    print(f"  Total Likes:    {res['total_likes']}")

    if res.get('top_performing_videos'):
        print("\n🏆 Top Performing Uploads:")
        for idx, v in enumerate(res['top_performing_videos']):
            print(f"  #{idx+1}: {v['title'][:45]} | Views: {v['stats']['views']} | Likes: {v['stats']['likes']}")

    print("\n💡 Feedback Loop Recommendations:")
    for rec in res.get('feedback_recommendations', []):
        print(f"  • {rec}")


if __name__ == "__main__":
    main()
