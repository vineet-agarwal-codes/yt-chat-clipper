"""
Master Clipper Workflow Orchestrator
End-to-end automation connecting:
Live Stream Monitoring / VOD Analysis -> Spike Detection -> Video Slicing -> 9:16 Short Formatting -> YouTube Direct Upload
"""

import argparse
import os
import sys
import time
from typing import Dict, Any, List

from chat_fetcher import extract_video_id, YouTubeLiveChatService
from analyzer import ChatAnalyzer
from video_clipper import VideoClipper
from youtube_publisher import YouTubePublisher


def run_vod_workflow(
    video_url: str,
    top_n: int = 3,
    window_sec: int = 30,
    upload: bool = False,
    privacy_status: str = "unlisted",
    client_secrets: str = "client_secrets.json"
):
    video_id = extract_video_id(video_url)
    print(f"\n========================================================")
    print(f"  🎬 STARTING VOD CLIPPER WORKFLOW: {video_id}")
    print(f"========================================================")

    service = YouTubeLiveChatService()
    info = service.get_video_info(video_id)
    if not info['success'] or not info['has_chat_replay']:
        print(f"❌ Cannot proceed: {info.get('availability_message') or 'No chat replay.'}")
        return

    print(f"[*] Stream: '{info['title']}' by {info['channel_name']}")

    # 1. Fetch chat replay
    print(f"\n[Step 1/4] Extracting synchronized live chat replay...")
    messages = []
    for msg in service.fetch_chat_stream(video_id, max_messages=3000):
        messages.append(msg)
        if len(messages) % 250 == 0:
            print(f"  Fetched {len(messages)} messages...", flush=True)

    print(f"  Retrieved {len(messages)} chat entries.")

    # 2. Analyze spikes
    print(f"\n[Step 2/4] Detecting peak reaction moments (window: {window_sec}s)...")
    analyzer = ChatAnalyzer(messages, video_id=video_id, window_size_sec=window_sec)
    clips = analyzer.detect_spikes_and_clips(top_n=top_n)

    print(f"\n  Found {len(clips)} high-velocity moments:")
    for idx, c in enumerate(clips):
        print(f"   #{idx+1}: {c['clip_start_str']} - {c['clip_end_str']} | Peak: {c['peak_rate_per_min']} msg/min | Keywords: {', '.join(c['top_reactions'])}")

    # 3. Video Slicing & Shorts Formatting
    print(f"\n[Step 3/4] Slicing video segments and formatting 9:16 Shorts...")
    clipper = VideoClipper(output_dir=f"./output/{video_id}_shorts")
    publisher = YouTubePublisher(client_secrets_file=client_secrets) if upload else None

    # Get stream video stream URL via yt-dlp
    import subprocess
    import shutil
    ytdlp_bin = shutil.which("yt-dlp") or os.path.join(os.path.dirname(sys.executable), "yt-dlp")
    print(f"  Retrieving stream direct video URL via {ytdlp_bin}...")
    try:
        ytdlp_cmd = [ytdlp_bin, "--remote-components", "ejs:github", "-g", "-f", "best[height<=1080]/best"]
        if os.path.exists("cookies.txt"):
            ytdlp_cmd.extend(["--cookies", "cookies.txt"])
        ytdlp_cmd.append(f"https://www.youtube.com/watch?v={video_id}")
        stream_url = subprocess.check_output(ytdlp_cmd, text=True).strip().split('\n')[0]
    except Exception as e:
        print(f"  Warning: could not get direct stream URL: {e}")
        stream_url = None

    processed_shorts = []
    for idx, c in enumerate(clips):
        clip_name = f"clip_{idx+1}_{c['clip_start_str'].replace(':', '')}"
        hook = f"Chat Went CRAZY! ({', '.join(c['top_reactions'][:2]).upper()})"

        if stream_url:
            print(f"  Rendering Short #{idx+1} ({c['clip_start_str']} to {c['clip_end_str']})...")
            try:
                raw_clip = clipper.extract_clip(
                    source_url_or_file=stream_url,
                    start_sec=c['clip_start_sec'],
                    end_sec=c['clip_end_sec'],
                    output_name=clip_name
                )
                short_video = clipper.convert_to_vertical_short(
                    input_video_path=raw_clip,
                    output_name=clip_name,
                    title_hook=hook
                )
                processed_shorts.append({
                    'file': short_video,
                    'info': c,
                    'hook': hook
                })
            except Exception as e:
                print(f"  Render error: {e}")
        else:
            print(f"  Simulated render for #{idx+1}: {clip_name}_short.mp4")

    # 4. Upload to YouTube
    if upload and publisher:
        print(f"\n[Step 4/4] Uploading {len(processed_shorts)} Shorts to YouTube...")
        for s in processed_shorts:
            title = f"{s['hook']} - {info['channel_name']} #Shorts"
            description = (
                f"Peak chat reaction moment from {info['channel_name']}'s stream!\n"
                f"Original Stream: https://youtu.be/{video_id}?t={int(s['info']['clip_start_sec'])}s\n\n"
                f"#shorts #gaming #streamhighlights #{info['channel_name'].replace(' ', '')}"
            )
            publisher.upload_short(
                video_file_path=s['file'],
                title=title,
                description=description,
                privacy_status=privacy_status
            )
    else:
        print(f"\n[Step 4/4] Upload bypassed (--upload not specified or dry run).")
        print(f"  All generated clips and metadata are stored in ./output/{video_id}_shorts")


def main():
    parser = argparse.ArgumentParser(description="End-to-End Automated YouTube Clipper Pipeline")
    parser.add_argument("url", help="YouTube stream URL or video ID")
    parser.add_argument("--top", "-n", type=int, default=3, help="Number of clips to cut and produce (default: 3)")
    parser.add_argument("--window", "-w", type=int, default=30, help="Window size in seconds (default: 30)")
    parser.add_argument("--upload", action="store_true", help="Automatically upload to YouTube via API")
    parser.add_argument("--privacy", choices=["unlisted", "public", "private"], default="unlisted", help="Upload privacy status (default: unlisted)")
    parser.add_argument("--client-secrets", default="client_secrets.json", help="Path to Google OAuth client secrets file")

    args = parser.parse_args()
    run_vod_workflow(
        args.url,
        top_n=args.top,
        window_sec=args.window,
        upload=args.upload,
        privacy_status=args.privacy,
        client_secrets=args.client_secrets
    )


if __name__ == "__main__":
    main()
