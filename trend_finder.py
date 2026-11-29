"""
Trending Live Streams & VOD Discovery Engine
Discovers top ongoing livestreams and recently completed stream VODs across YouTube.
Scores videos for "clippability" (verifying chat replay) and connects directly to the clipper pipeline.
"""

import argparse
import json
import os
import re
import sys
import urllib.parse
import urllib.request
from typing import Any, Dict, List, Optional

from chat_fetcher import DEFAULT_HEADERS, YouTubeLiveChatService


class YouTubeTrendFinder:
    def __init__(self, headers: Optional[Dict[str, str]] = None):
        self.headers = headers or DEFAULT_HEADERS.copy()
        self.chat_service = YouTubeLiveChatService(headers=self.headers)

    def find_live_streams(self, query: str = "gaming", limit: int = 10) -> List[Dict[str, Any]]:
        """
        Find currently active live streams sorted by viewer count.
        sp=CAMSAkAB filters for Live streams ordered by view count.
        """
        encoded_q = urllib.parse.quote_plus(query)
        url = f"https://www.youtube.com/results?search_query={encoded_q}&sp=CAMSAkAB"
        renderers = self._scrape_search_results(url)

        live_results = []
        for r in renderers:
            vid = r.get('videoId')
            if not vid:
                continue
            title = "".join(x.get('text', '') for x in r.get('title', {}).get('runs', []))
            channel = "".join(x.get('text', '') for x in r.get('ownerText', {}).get('runs', []))
            viewers_str = r.get('viewCountText', {}).get('simpleText') or "".join(
                x.get('text', '') for x in r.get('viewCountText', {}).get('runs', [])
            )
            # Parse viewer count number
            viewers_num = self._parse_count(viewers_str)
            badges = [b.get('metadataBadgeRenderer', {}).get('label', '') for b in r.get('badges', [])]

            live_results.append({
                'video_id': vid,
                'url': f"https://www.youtube.com/watch?v={vid}",
                'live_url': f"https://www.youtube.com/live/{vid}",
                'title': title,
                'channel': channel,
                'viewers_str': viewers_str,
                'viewers_count': viewers_num,
                'is_live': 'LIVE' in badges or 'watching' in viewers_str.lower(),
                'badges': badges,
            })

            if len(live_results) >= limit:
                break

        return live_results

    def find_trending_vods(
        self,
        query: str = "stream vod",
        limit: int = 10,
        verify_chat: bool = True
    ) -> List[Dict[str, Any]]:
        """
        Find recently completed livestream VODs from this week sorted by popularity.
        sp=CAMSAggD filters for videos uploaded this week / today sorted by views.
        """
        # Query filters: EgIYAw%253D%253D (Long videos >20 min), fallback to plain
        encoded_q = urllib.parse.quote_plus(query)
        url = f"https://www.youtube.com/results?search_query={encoded_q}&sp=EgIYAw%253D%253D"
        renderers = self._scrape_search_results(url)
        if not renderers:
            url = f"https://www.youtube.com/results?search_query={encoded_q}&sp=CAMSAkAB"
            renderers = self._scrape_search_results(url)

        vod_results = []
        for r in renderers:
            vid = r.get('videoId')
            if not vid:
                continue
            title = "".join(x.get('text', '') for x in r.get('title', {}).get('runs', []))
            channel = "".join(x.get('text', '') for x in r.get('ownerText', {}).get('runs', []))
            views_str = r.get('viewCountText', {}).get('simpleText') or "".join(
                x.get('text', '') for x in r.get('viewCountText', {}).get('runs', [])
            )
            published = r.get('publishedTimeText', {}).get('simpleText', '')
            views_num = self._parse_count(views_str)

            entry = {
                'video_id': vid,
                'url': f"https://www.youtube.com/watch?v={vid}",
                'title': title,
                'channel': channel,
                'views_str': views_str,
                'views_count': views_num,
                'published': published,
                'has_chat_replay': None,
            }

            if verify_chat:
                try:
                    info = self.chat_service.get_video_info(vid)
                    entry['has_chat_replay'] = info.get('has_chat_replay', False)
                except Exception:
                    entry['has_chat_replay'] = False

            vod_results.append(entry)
            if len(vod_results) >= limit:
                break

        return vod_results

    def get_youtube_trending_tab(self, section: str = "gaming", limit: int = 15) -> List[Dict[str, Any]]:
        """
        Scrapes YouTube's official Trending / Gaming tab:
        section: 'gaming', 'trending', or 'movies'
        """
        params_map = {
            'trending': 'https://www.youtube.com/feed/trending',
            'gaming': 'https://www.youtube.com/feed/trending?bp=4gINGgt5dG1hX2dhbWluZw%3D%3D',
            'music': 'https://www.youtube.com/feed/trending?bp=4gINGgt5dG1hX211c2lj',
        }
        url = params_map.get(section, params_map['gaming'])
        renderers = self._scrape_search_results(url)

        results = []
        for r in renderers:
            vid = r.get('videoId')
            if not vid:
                continue
            title = "".join(x.get('text', '') for x in r.get('title', {}).get('runs', []))
            channel = "".join(x.get('text', '') for x in r.get('ownerText', {}).get('runs', []))
            views_str = r.get('viewCountText', {}).get('simpleText') or "".join(
                x.get('text', '') for x in r.get('viewCountText', {}).get('runs', [])
            )
            results.append({
                'video_id': vid,
                'url': f"https://www.youtube.com/watch?v={vid}",
                'title': title,
                'channel': channel,
                'views_str': views_str,
                'views_count': self._parse_count(views_str),
            })
            if len(results) >= limit:
                break

        return results

    def _scrape_search_results(self, url: str) -> List[Dict[str, Any]]:
        req = urllib.request.Request(url, headers=self.headers)
        try:
            with urllib.request.urlopen(req, timeout=15) as resp:
                html = resp.read().decode('utf-8', errors='replace')
        except Exception as e:
            print(f"Scrape error for {url}: {e}", file=sys.stderr)
            return []

        m = re.search(r'ytInitialData\s*=\s*({.+?});(?:</script>|\n)', html)
        if not m:
            return []

        try:
            data = json.loads(m.group(1))
        except Exception:
            return []

        def find_renderers(obj):
            if isinstance(obj, dict):
                if 'videoRenderer' in obj:
                    yield obj['videoRenderer']
                for v in obj.values():
                    yield from find_renderers(v)
            elif isinstance(obj, list):
                for v in obj:
                    yield from find_renderers(v)

        return list(find_renderers(data))

    def _parse_count(self, count_str: str) -> int:
        if not count_str:
            return 0
        cleaned = re.sub(r'[^0-9kmKM.]', '', count_str.upper())
        try:
            if 'M' in cleaned:
                return int(float(cleaned.replace('M', '')) * 1_000_000)
            if 'K' in cleaned:
                return int(float(cleaned.replace('K', '')) * 1_000)
            if cleaned:
                return int(float(cleaned))
        except Exception:
            pass
        return 0


def main():
    parser = argparse.ArgumentParser(description="YouTube Daily Trending Live Stream & VOD Discovery Engine")
    parser.add_argument(
        "--mode",
        choices=["live", "vod", "trending-tab"],
        default="vod",
        help="Discovery mode: 'live' (active streams), 'vod' (completed streams), 'trending-tab' (official feed)"
    )
    parser.add_argument("--query", "-q", default="stream vod gaming", help="Search category/keyword (default: 'stream vod gaming')")
    parser.add_argument("--top", "-n", type=int, default=8, help="Number of results to return (default: 8)")
    parser.add_argument("--auto-clip", action="store_true", help="Automatically send the top clippable candidate to the clipper workflow")
    parser.add_argument("--output", "-o", default="./output/trending_discovered.json", help="Export path for discovered streams")

    args = parser.parse_args()
    finder = YouTubeTrendFinder()

    os.makedirs(os.path.dirname(args.output) or ".", exist_ok=True)

    print(f"\n🔍 [TREND FINDER] Scanning YouTube for '{args.query}' (Mode: {args.mode.upper()})...\n")

    candidates = []
    if args.mode == "live":
        candidates = finder.find_live_streams(query=args.query, limit=args.top)
        print(f"{'#':<3} {'Live Viewers':<16} {'Channel':<24} {'Title':<45} {'URL'}")
        print("-" * 110)
        for i, c in enumerate(candidates):
            print(f"{i+1:<3} {c['viewers_str']:<16} {c['channel'][:22]:<24} {c['title'][:43]:<45} {c['url']}")

    elif args.mode == "vod":
        candidates = finder.find_trending_vods(query=args.query, limit=args.top, verify_chat=True)
        print(f"{'#':<3} {'Chat Replay':<13} {'Views':<14} {'Channel':<22} {'Title':<40} {'URL'}")
        print("-" * 110)
        for i, c in enumerate(candidates):
            chat_status = "Available ✅" if c['has_chat_replay'] else "Disabled ❌"
            print(f"{i+1:<3} {chat_status:<13} {c['views_str']:<14} {c['channel'][:20]:<22} {c['title'][:38]:<40} {c['url']}")

    elif args.mode == "trending-tab":
        candidates = finder.get_youtube_trending_tab(section="gaming", limit=args.top)
        print(f"{'#':<3} {'Views':<14} {'Channel':<22} {'Title':<45} {'URL'}")
        print("-" * 105)
        for i, c in enumerate(candidates):
            print(f"{i+1:<3} {c['views_str']:<14} {c['channel'][:20]:<22} {c['title'][:43]:<45} {c['url']}")

    # Save to JSON
    with open(args.output, "w", encoding="utf-8") as f:
        json.dump(candidates, f, indent=2, ensure_ascii=False)
    print(f"\n💾 Saved {len(candidates)} discovered items to: {args.output}")

    # Optional Auto-Clip
    if args.auto_clip and candidates:
        # Find first candidate with chat replay available
        target = None
        for c in candidates:
            if c.get('has_chat_replay') or args.mode == 'live':
                target = c
                break

        if target:
            print(f"\n🚀 [AUTO-CLIP] Launching clipper workflow for top candidate:")
            print(f"   Target: {target['title']} ({target['url']})")
            from workflow_orchestrator import run_vod_workflow
            run_vod_workflow(target['url'], top_n=3, window_sec=30, upload=False)
        else:
            print("\n⚠️ No candidate had chat replay available for auto-clipping.")


if __name__ == "__main__":
    main()
