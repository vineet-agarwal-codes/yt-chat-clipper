"""
Daily Gaming Clipper Master Automation
Scans YouTube for top gaming streams/VODs daily, extracts peak chat moments,
applies speech-aligned context boundaries, and builds both:
1. Monetizable 8-12 min long-form compilation with chapters
2. Vertical 9:16 teaser Short for traffic
Optionally uploads to YouTube via official API.
"""

import argparse
import json
import os
import sys
import time
from typing import Dict, Any, List

from trend_finder import YouTubeTrendFinder
from chat_fetcher import YouTubeLiveChatService
from analyzer import ChatAnalyzer
from compilation_builder import CompilationBuilder
from video_clipper import VideoClipper
from youtube_publisher import YouTubePublisher

DEFAULT_GAMING_QUERIES = [
    "gaming live stream vod",
    "minecraft stream vod",
    "gta live stream",
    "valorant stream vod",
    "fortnite stream vod"
]


class DailyGamingAutomation:
    def __init__(
        self,
        output_dir: str = "./output/daily_automation",
        client_secrets: str = "client_secrets.json",
        cookies_file: str = "cookies.txt"
    ):
        self.output_dir = output_dir
        self.client_secrets = client_secrets
        self.cookies_file = cookies_file
        self.finder = YouTubeTrendFinder()
        self.chat_service = YouTubeLiveChatService()
        self.compilation_builder = CompilationBuilder(output_dir=os.path.join(output_dir, "compilations"))
        self.clipper = VideoClipper(output_dir=os.path.join(output_dir, "shorts"))
        os.makedirs(self.output_dir, exist_ok=True)

    def run_daily_cycle(
        self,
        query: str = "gaming stream vod",
        upload: bool = False,
        privacy: str = "unlisted"
    ) -> Dict[str, Any]:
        print("\n" + "=" * 65)
        print(f"🎮 DAILY GAMING STREAM CLIPPER AUTOMATION")
        print(f"Time: {time.strftime('%Y-%m-%d %H:%M:%S UTC', time.gmtime())}")
        print("=" * 65)

        # 1. Discover top trending gaming streams with active chat replay
        print(f"\n[Phase 1/5] Scanning YouTube for top trending gaming streams ('{query}')...")
        candidates = self.finder.find_trending_vods(query=query, limit=10, verify_chat=True)

        clippable_target = None
        for c in candidates:
            if c.get('has_chat_replay'):
                clippable_target = c
                break

        if not clippable_target:
            print("❌ No candidate streams had live chat replay enabled today. Exiting.")
            return {'success': False, 'reason': 'No clippable streams with active chat'}

        video_id = clippable_target['video_id']
        print(f"\n🎯 Selected Target Stream:")
        print(f"  Title:   {clippable_target['title']}")
        print(f"  Channel: {clippable_target['channel']}")
        print(f"  Views:   {clippable_target['views_str']}")
        print(f"  URL:     {clippable_target['url']}")

        # 2. Extract chat replay & analyze velocity spikes
        print(f"\n[Phase 2/5] Extracting live chat replay & computing chat velocity...")
        messages = []
        for msg in self.chat_service.fetch_chat_stream(video_id, max_messages=4000):
            messages.append(msg)
            if len(messages) % 500 == 0:
                print(f"  Fetched {len(messages)} messages...", flush=True)

        print(f"  Retrieved {len(messages)} chat entries.")

        analyzer = ChatAnalyzer(messages, video_id=video_id, window_size_sec=30)
        clips = analyzer.detect_spikes_and_clips(top_n=6)

        print(f"\n[Phase 3/5] Identified Top {len(clips)} Peak Moments:")
        for i, clip in enumerate(clips):
            print(f"  #{i+1}: {clip['clip_start_str']} -> {clip['clip_end_str']} | Peak: {clip['peak_rate_per_min']} msg/min | Tags: {', '.join(clip['top_reactions'])}")

        # 3. Download/Stream Resolution via yt-dlp
        print(f"\n[Phase 4/5] Resolving video source stream...")
        import subprocess, shutil
        ytdlp_bin = shutil.which("yt-dlp") or os.path.join(os.path.dirname(sys.executable), "yt-dlp")
        
        ytdlp_cmd = [ytdlp_bin, "--remote-components", "ejs:github", "-g", "-f", "best[height<=1080]/best"]
        if os.path.exists(self.cookies_file):
            ytdlp_cmd.extend(["--cookies", self.cookies_file])
        ytdlp_cmd.append(clippable_target['url'])

        try:
            stream_url = subprocess.check_output(ytdlp_cmd, text=True).strip().split('\n')[0]
        except Exception as e:
            print(f"  Warning: direct video stream resolution failed ({e}).")
            stream_url = None

        results = {
            'target': clippable_target,
            'clips': clips,
            'compilation_video': None,
            'teaser_short': None
        }

        if stream_url:
            # 4. Build 8-12 min Long-Form Compilation
            print(f"\n[Phase 5/5] Building monetizable long-form compilation & teaser short...")
            comp_res = self.compilation_builder.build_longform_compilation(
                stream_video_or_url=stream_url,
                clips=clips,
                video_title=clippable_target['title'],
                channel_name=clippable_target['channel'],
                output_filename=f"{video_id}_compilation.mp4"
            )
            results['compilation_video'] = comp_res['video_path']
            print(f"  ✅ Compilation Ready: {comp_res['video_path']} (Duration: {comp_res['total_duration_str']})")

            # Build #1 Teaser Short
            top_clip = clips[0]
            raw_short_clip = self.clipper.extract_clip(
                source_url_or_file=stream_url,
                start_sec=top_clip['clip_start_sec'],
                end_sec=min(top_clip['clip_end_sec'], top_clip['clip_start_sec'] + 45.0),
                output_name=f"{video_id}_teaser_raw"
            )
            short_final = self.clipper.convert_to_vertical_short(
                input_video_path=raw_short_clip,
                output_name=f"{video_id}_teaser",
                title_hook=f"CHAT WENT CRAZY! ({top_clip['top_reactions'][0].upper()})"
            )
            results['teaser_short'] = short_final
            print(f"  ✅ Teaser Short Ready: {short_final}")

            # 5. Optional YouTube Upload
            if upload and os.path.exists(self.client_secrets):
                print(f"\n🚀 Uploading Compilation & Short to YouTube (Privacy: {privacy})...")
                publisher = YouTubePublisher(client_secrets_file=self.client_secrets)
                
                # Upload Long-Form
                pub_title = f"{clippable_target['channel']} - Best Moments & Funniest Plays ({clippable_target['title'][:40]})"
                publisher.upload_short(
                    video_file_path=comp_res['video_path'],
                    title=pub_title,
                    description=comp_res['youtube_description'],
                    privacy_status=privacy,
                    category_id="20"
                )

        else:
            print("  Video download was skipped or requires cookies.txt. Metadata & timestamps saved.")

        # Save metadata bundle
        report_path = os.path.join(self.output_dir, f"{video_id}_daily_report.json")
        with open(report_path, "w", encoding="utf-8") as f:
            json.dump({
                'stream': clippable_target,
                'clips': clips,
                'status': 'completed'
            }, f, indent=2, ensure_ascii=False)
        print(f"\n💾 Daily Automation Report saved to: {report_path}")

        return results


def main():
    parser = argparse.ArgumentParser(description="Daily Gaming Stream Clipper Automation")
    parser.add_argument("--query", "-q", default="gaming stream vod", help="Gaming query (default: 'gaming stream vod')")
    parser.add_argument("--upload", action="store_true", help="Auto-upload to YouTube channel via API")
    parser.add_argument("--privacy", default="unlisted", choices=["unlisted", "public", "private"], help="Upload status (default: unlisted)")
    parser.add_argument("--client-secrets", default="client_secrets.json", help="Google OAuth client secrets file")
    parser.add_argument("--cookies", default="cookies.txt", help="Browser cookies file for yt-dlp")

    args = parser.parse_args()
    bot = DailyGamingAutomation(
        client_secrets=args.client_secrets,
        cookies_file=args.cookies
    )
    bot.run_daily_cycle(query=args.query, upload=args.upload, privacy=args.privacy)


if __name__ == "__main__":
    main()
