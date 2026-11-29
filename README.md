# YouTube Live Chat Clipper & Highlight Finder

A service and CLI tool designed for YouTube clippers to automatically extract synchronized chat replay logs and discover high-velocity viral reaction moments.

---

## 🚀 Quick Start

### 1. Activate Environment
```bash
cd /home/ubuntu/.gemini/antigravity-cli/scratch/yt-chat-clipper
source venv/bin/activate
```

### 2. Run Clipper Analysis
```bash
python3 cli.py "https://www.youtube.com/watch?v=VIDEO_ID"
```

### 3. Custom Window & Clips
```bash
# Analyze with 60-second windows and get the top 15 peak moments
python3 cli.py "https://www.youtube.com/watch?v=VIDEO_ID" --window 60 --top 15

# Fetch up to 5,000 messages or set -m 0 for full stream
python3 cli.py "https://www.youtube.com/watch?v=VIDEO_ID" -m 5000 -w 30 -n 10
```

---

## 📊 Output Artifacts

All outputs are saved to `./output/` (or `--output-dir <path>`):
- **`<video_id>_chat_raw.json`**: Complete message log including author name, channel ID, exact video timestamp offset, badges, superchat amounts, and message body.
- **`<video_id>_clips.json`**: Ranked list of clip intervals with peak messages/min, reaction keywords, and direct clickable YouTube timestamp URLs (`&t=Xs`).
- **`<video_id>_velocity_chart.png`**: Visual timeline showing chat rate curve and highlighted clip bands.
- **`<video_id>_dashboard.html`**: Interactive dark-mode dashboard with timeline graph and direct clip action links.

---

## ❓ Frequently Asked Questions

### Can I get chat replay for ANY finished livestream?
**Yes, IF Live Chat Replay is enabled by the creator and processed by YouTube.**
- When a livestream ends, YouTube archives the chat replay synchronized with video playback.
- If the creator disables chat replay in YouTube Studio, or if the video was trimmed with YouTube Video Editor, YouTube shows `"Live chat replay is not available for this video."`
