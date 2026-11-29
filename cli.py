#!/usr/bin/env python3
"""
YouTube Chat Clipper CLI
Analyze finished YouTube live streams by chat velocity to find peak viral clip moments.
"""

import argparse
import json
import os
import sys
from chat_fetcher import YouTubeLiveChatService, extract_video_id, format_seconds
from analyzer import ChatAnalyzer
from visualizer import generate_timeline_chart, generate_html_dashboard


def main():
    parser = argparse.ArgumentParser(
        description="Extract and analyze YouTube Live Chat Replay to find peak highlight clips."
    )
    parser.add_argument("url", help="YouTube live stream URL or 11-char video ID")
    parser.add_argument("--window", "-w", type=int, default=30, help="Window size in seconds (default: 30)")
    parser.add_argument("--top", "-n", type=int, default=10, help="Number of clip recommendations (default: 10)")
    parser.add_argument("--max-messages", "-m", type=int, default=2000, help="Max chat messages to fetch (0 for all, default: 2000)")
    parser.add_argument("--max-duration", "-d", type=float, default=None, help="Max duration in seconds to fetch (e.g. 1800 for first 30 mins)")
    parser.add_argument("--output-dir", "-o", default="./output", help="Directory to save exports and reports (default: ./output)")
    parser.add_argument("--chart", action="store_true", default=True, help="Generate PNG velocity chart")
    parser.add_argument("--html", action="store_true", default=True, help="Generate interactive HTML dashboard")

    args = parser.parse_args()

    video_id = extract_video_id(args.url)
    if not video_id:
        print(f"Error: Invalid YouTube URL or video ID: {args.url}", file=sys.stderr)
        sys.exit(1)

    os.makedirs(args.output_dir, exist_ok=True)
    service = YouTubeLiveChatService()

    print(f"\n[1/4] Checking stream status for: {video_id} ...")
    info = service.get_video_info(video_id)
    if not info['success']:
        print(f"Error: {info['error']}", file=sys.stderr)
        sys.exit(1)

    print(f"  Title:   {info['title']}")
    print(f"  Channel: {info['channel_name']}")
    if info.get('view_count'):
        print(f"  Views:   {info['view_count']}")

    if not info['has_chat_replay']:
        avail = info.get('availability_message') or "Live chat replay is not available for this video."
        print(f"\n❌ Live Chat Replay Unavailable:")
        print(f"  {avail}")
        print("\nNote: YouTube live chat replay is only available if:")
        print("  1. The creator had chat replay enabled in YouTube Studio settings.")
        print("  2. YouTube has finished processing the VOD (usually 2-24 hours after stream ends).")
        print("  3. The video has not been trimmed or edited with YouTube's online editor.")
        sys.exit(2)

    print(f"  Chat Replay: Available ✅")

    # Fetch chat messages
    max_msgs = None if args.max_messages == 0 else args.max_messages
    print(f"\n[2/4] Fetching live chat replay messages (limit: {max_msgs or 'all'})...")

    messages = []
    def on_progress(count):
        print(f"\r  Fetched {count} messages...", end="", flush=True)

    try:
        for msg in service.fetch_chat_stream(
            video_id,
            max_messages=max_msgs,
            max_duration_sec=args.max_duration,
            progress_callback=on_progress
        ):
            messages.append(msg)
    except KeyboardInterrupt:
        print("\n  Download interrupted by user, proceeding with collected messages...")
    except Exception as e:
        print(f"\n  Warning: chat fetch completed or stopped: {e}")

    print(f"\n  Total messages retrieved: {len(messages)}")
    if not messages:
        print("No chat messages found.")
        sys.exit(0)

    # Save raw messages
    raw_path = os.path.join(args.output_dir, f"{video_id}_chat_raw.json")
    with open(raw_path, 'w', encoding='utf-8') as f:
        json.dump(messages, f, indent=2, ensure_ascii=False)
    print(f"  Saved raw chat data to: {raw_path}")

    # Analyze
    print(f"\n[3/4] Analyzing chat volume spikes (window size: {args.window}s)...")
    analyzer = ChatAnalyzer(messages, video_id=video_id, window_size_sec=args.window)
    timeline = analyzer.compute_timeline()
    clips = analyzer.detect_spikes_and_clips(top_n=args.top)

    print(f"\n[4/4] Top {len(clips)} Recommended Viral Clip Moments:")
    print("-" * 80)
    print(f"{'#':<3} {'Clip Window (MM:SS)':<22} {'Peak Rate':<15} {'Total Msgs':<12} {'Top Chat Reactions':<25}")
    print("-" * 80)

    for i, c in enumerate(clips):
        reactions = ", ".join(c['top_reactions'][:4]) or "none"
        rate_str = f"{c['peak_rate_per_min']} msg/min"
        window_str = f"{c['clip_start_str']} - {c['clip_end_str']}"
        print(f"{i+1:<3} {window_str:<22} {rate_str:<15} {c['total_messages']:<12} {reactions:<25}")
        print(f"    🔗 Direct Link: {c['youtube_url']}")
    print("-" * 80)

    # Save clips JSON
    clips_path = os.path.join(args.output_dir, f"{video_id}_clips.json")
    with open(clips_path, 'w', encoding='utf-8') as f:
        json.dump({
            'video_info': info,
            'summary': {
                'total_messages': len(messages),
                'stream_analyzed_duration': f"{format_seconds(messages[-1]['offset_sec'])}",
                'clips_found': len(clips),
            },
            'clips': clips
        }, f, indent=2, ensure_ascii=False)
    print(f"\n  Exported clips summary to: {clips_path}")

    # Visualizer
    if args.chart:
        chart_path = os.path.join(args.output_dir, f"{video_id}_velocity_chart.png")
        generate_timeline_chart(timeline, clips, info['title'], chart_path)
        print(f"  Generated chart: {chart_path}")

    if args.html:
        html_path = os.path.join(args.output_dir, f"{video_id}_dashboard.html")
        generate_html_dashboard(info, timeline, clips, len(messages), html_path)
        print(f"  Generated interactive HTML report: {html_path}")

    print("\n✅ Analysis complete!")


if __name__ == "__main__":
    main()
