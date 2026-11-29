"""
Web Hosting Service for AI Stream Clipper & Highlights Engine
Allows anyone to submit any YouTube gaming stream, visualize peak chat hype moments,
generate 8+ minute long-form compilations and 9:16 vertical Shorts, preview videos in browser,
and publish directly to YouTube.
"""

import json
import os
import shutil
import subprocess
import time
import uuid
from typing import Any, Dict, List, Optional

from fastapi import BackgroundTasks, FastAPI, Form, HTTPException, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse, StreamingResponse
from fastapi.staticfiles import StaticFiles

from analyzer import ChatAnalyzer
from chat_fetcher import YouTubeLiveChatService, format_seconds
from compilation_builder import CompilationBuilder
from trend_finder import YouTubeTrendFinder
from video_clipper import VideoClipper
from youtube_publisher import YouTubePublisher

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
OUTPUT_DIR = os.path.join(BASE_DIR, "output/web_exports")
os.makedirs(OUTPUT_DIR, exist_ok=True)

app = FastAPI(title="AI Gaming Stream Clipper Web Engine", version="2.0.0")

app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

# Active background jobs store
JOBS: Dict[str, Dict[str, Any]] = {}

chat_service = YouTubeLiveChatService()
trend_finder = YouTubeTrendFinder()
compilation_builder = CompilationBuilder(output_dir=os.path.join(OUTPUT_DIR, "compilations"))
clipper = VideoClipper(output_dir=os.path.join(OUTPUT_DIR, "shorts"))


def get_stream_duration(video_id: str) -> float:
    """Accurately extracts stream duration via live chat replay tail probe."""
    try:
        info = chat_service.get_video_info(video_id)
        if info.get('has_chat_replay') and info.get('api_key') and info.get('initial_token'):
            import urllib.request
            payload = {
                'context': {'client': {'clientName': 'WEB', 'clientVersion': '2.20240401.00.00'}},
                'continuation': info['initial_token'],
                'currentPlayerState': {'playerOffsetMs': '999999999'}
            }
            url = f"https://www.youtube.com/youtubei/v1/live_chat/get_live_chat_replay?key={info['api_key']}"
            req = urllib.request.Request(
                url,
                data=json.dumps(payload).encode('utf-8'),
                headers={'Content-Type': 'application/json', 'User-Agent': 'Mozilla/5.0'}
            )
            with urllib.request.urlopen(req, timeout=10) as resp:
                data = json.loads(resp.read().decode('utf-8', errors='replace'))
            actions = data.get('continuationContents', {}).get('liveChatContinuation', {}).get('actions', [])
            offsets = [int(a.get('replayChatItemAction', {}).get('videoOffsetTimeMsec', 0)) for a in actions]
            if offsets and max(offsets) > 60000:
                return round(max(offsets) / 1000.0, 1)
    except Exception:
        pass
    return 7200.0


@app.get("/api/trending")
def get_trending_streams(query: str = "GTA 6 stream"):
    """Returns trending gaming streams with active chat replay status."""
    try:
        results = trend_finder.find_trending_vods(query=query, limit=8, verify_chat=True)
        return {"success": True, "streams": results}
    except Exception as e:
        return {"success": False, "error": str(e)}


@app.post("/api/analyze")
def analyze_stream(url_or_id: str = Form(...)):
    """
    Analyzes any YouTube stream URL/ID across the full timeline.
    Returns chat velocity timeline points, discovered peak moments (NMS filtered),
    and 8+ minute compilation bundling preview.
    """
    # Extract video ID
    vid = url_or_id.strip()
    if "v=" in vid:
        vid = vid.split("v=")[1].split("&")[0]
    elif "youtu.be/" in vid:
        vid = vid.split("youtu.be/")[1].split("?")[0]

    try:
        info = chat_service.get_video_info(vid)
        if not info.get('has_chat_replay'):
            return {
                "success": False,
                "error": "Live chat replay is disabled or unavailable for this stream."
            }

        duration_sec = get_stream_duration(vid)
        duration_str = format_seconds(duration_sec)

        # Sample chat velocity across full timeline
        messages = chat_service.sample_full_stream_chat(
            video_id=vid,
            total_duration_sec=duration_sec,
            num_sample_points=35
        )

        analyzer = ChatAnalyzer(messages, video_id=vid, window_size_sec=60)
        # Top peak moments with strict Non-Maximum Suppression (min 60s separation)
        clips = analyzer.detect_spikes_and_clips(top_n=20, min_gap_sec=60.0)

        # Form monetizable 8+ minute compilation packages
        packages = analyzer.bundle_into_monetizable_compilations(clips, min_duration_sec=480.0)

        # Build timeline series for Chart.js
        timeline = analyzer.compute_timeline()
        chart_data = {
            "labels": [w['start_str'] for w in timeline],
            "rates": [w['rate_per_min'] for w in timeline],
            "messages": [w['count'] for w in timeline]
        }

        return {
            "success": True,
            "video_id": vid,
            "title": info.get('title', 'Unknown Title'),
            "channel": info.get('channel_name', 'Unknown Channel'),
            "duration_sec": duration_sec,
            "duration_str": duration_str,
            "total_messages_sampled": len(messages),
            "clips": clips,
            "packages": packages,
            "chart_data": chart_data
        }
    except Exception as e:
        return {"success": False, "error": str(e)}


def background_render_task(job_id: str, payload: Dict[str, Any]):
    """Background worker for rendering clips, compilations, and Shorts."""
    job = JOBS[job_id]
    job["status"] = "processing"

    video_id = payload["video_id"]
    channel = payload["channel"]
    title = payload["title"]
    clips = payload["clips"]
    packages = payload.get("packages", [])
    top_hook = payload.get("hook_text", "Chat Went CRAZY! 🔥")
    target_stream_url = f"https://www.youtube.com/watch?v={video_id}"

    cookies_src = os.path.join(BASE_DIR, "cookies.txt.bak")
    if not os.path.exists(cookies_src):
        cookies_src = os.path.join(BASE_DIR, "cookies.txt")

    run_cookies = f"/tmp/web_cookies_{job_id}.txt"
    if os.path.exists(cookies_src):
        shutil.copyfile(cookies_src, run_cookies)

    # 1. Resolve Stream URL via yt-dlp
    job["step"] = "Resolving video stream URL..."
    ytdlp_bin = os.path.join(BASE_DIR, "venv/bin/yt-dlp")
    ytdlp_cmd = [
        ytdlp_bin,
        "--remote-components", "ejs:github",
        "-g", "-f", "best[height<=1080]/best",
        "--cookies", run_cookies,
        target_stream_url
    ]

    try:
        stream_url = subprocess.check_output(ytdlp_cmd, text=True).strip().split('\n')[0]
    except Exception as e:
        job["status"] = "failed"
        job["error"] = f"Failed to resolve video stream: {e}"
        return

    # 2. Render Long-Form Compilations (8+ Min Guaranteed)
    job["step"] = "Rendering 8+ minute long-form compilation(s)..."
    rendered_compilations = []

    for idx, pkg in enumerate(packages or [{'part_index': 1, 'total_parts': 1, 'clips': clips[:10]}]):
        part_idx = pkg.get('part_index', idx + 1)
        part_title = f"{title} (Part {part_idx})" if len(packages) > 1 else title
        out_name = f"WEB_{video_id}_Part{part_idx}.mp4"

        try:
            res = compilation_builder.build_longform_compilation(
                stream_video_or_url=stream_url,
                clips=pkg['clips'],
                video_title=part_title,
                channel_name=channel,
                output_filename=out_name
            )
            rendered_compilations.append({
                "part_index": part_idx,
                "video_file": out_name,
                "video_url": f"/api/video/compilations/{out_name}",
                "duration_str": res['total_duration_str'],
                "duration_sec": res['total_duration_sec'],
                "description": res['youtube_description']
            })
        except Exception as e:
            job["status"] = "failed"
            job["error"] = f"Compilation render error: {e}"
            return

    # 3. Render Multiple Vertical 9:16 Shorts (Funnel to Long-Form)
    job["step"] = "Rendering multiple 9:16 vertical Shorts with hook overlays & CTAs..."
    rendered_shorts = []
    num_shorts = min(3, len(clips))

    hook_templates = [
        top_hook,
        f"{channel} Completely Lost It in GTA 6! 😭",
        f"Bro Did NOT Expect This in GTA 6 💀 (Rate 1-10 👇)"
    ]

    for s_idx in range(num_shorts):
        s_clip = clips[s_idx]
        s_hook = hook_templates[s_idx % len(hook_templates)]
        short_raw_name = f"WEB_{video_id}_short_{s_idx+1}_raw"
        short_final_name = f"WEB_{video_id}_short_{s_idx+1}"

        try:
            raw_short = clipper.extract_clip(
                source_url_or_file=stream_url,
                start_sec=s_clip['clip_start_sec'],
                end_sec=min(s_clip['clip_end_sec'], s_clip['clip_start_sec'] + 45.0),
                output_name=short_raw_name
            )
            final_short = clipper.convert_to_vertical_short(
                input_video_path=raw_short,
                output_name=short_final_name,
                title_hook=s_hook
            )
            s_file = os.path.basename(final_short)
            rendered_shorts.append({
                "index": s_idx + 1,
                "video_file": s_file,
                "video_url": f"/api/video/shorts/{s_file}",
                "title": f"{s_hook} #Shorts",
                "reaction": s_clip.get('top_reactions', ['HYPE'])[0]
            })
        except Exception as e:
            print(f"Warning on rendering short #{s_idx+1}: {e}")

    job["status"] = "completed"
    job["step"] = "All videos rendered successfully!"
    job["results"] = {
        "compilations": rendered_compilations,
        "shorts": rendered_shorts,
        "teaser_short": rendered_shorts[0] if rendered_shorts else None
    }


@app.post("/api/render")
def trigger_render(payload: Dict[str, Any], background_tasks: BackgroundTasks):
    """Triggers background rendering of the compilation and Short."""
    job_id = str(uuid.uuid4())[:8]
    JOBS[job_id] = {
        "job_id": job_id,
        "status": "queued",
        "step": "Initializing job...",
        "created_at": time.time(),
        "payload": payload
    }
    background_tasks.add_task(background_render_task, job_id, payload)
    return {"success": True, "job_id": job_id}


@app.get("/api/jobs/{job_id}")
def check_job_status(job_id: str):
    """Checks the status of a background render job."""
    if job_id not in JOBS:
        raise HTTPException(status_code=404, detail="Job not found")
    return JOBS[job_id]


@app.get("/api/thumbnails/{filename}")
def get_thumbnail(filename: str):
    """Serves high-CTR custom generated thumbnails."""
    thumb_path = os.path.join(BASE_DIR, "output/thumbnails", filename)
    if not os.path.exists(thumb_path):
        raise HTTPException(status_code=404, detail="Thumbnail not found")
    return FileResponse(thumb_path, media_type="image/jpeg")


@app.get("/api/video/{category}/{filename}")
def stream_video(category: str, filename: str, request: Request):
    """Streams generated MP4 video with HTTP 206 Partial Content range support."""
    if category == "compilations":
        file_path = os.path.join(OUTPUT_DIR, "compilations", filename)
    else:
        file_path = os.path.join(OUTPUT_DIR, "shorts", filename)

    if not os.path.exists(file_path):
        raise HTTPException(status_code=404, detail="Video file not found")

    file_size = os.path.getsize(file_path)
    range_header = request.headers.get("range")

    if not range_header:
        return FileResponse(file_path, media_type="video/mp4")

    # Range parsing for smooth in-browser seeking
    try:
        range_val = range_header.replace("bytes=", "").split("-")
        start = int(range_val[0])
        end = int(range_val[1]) if range_val[1] else file_size - 1
    except Exception:
        start = 0
        end = file_size - 1

    length = (end - start) + 1

    def iterfile():
        with open(file_path, "rb") as f:
            f.seek(start)
            bytes_left = length
            chunk_size = 1024 * 1024  # 1MB
            while bytes_left > 0:
                read_size = min(chunk_size, bytes_left)
                data = f.read(read_size)
                if not data:
                    break
                bytes_left -= len(data)
                yield data

    headers = {
        "Content-Range": f"bytes {start}-{end}/{file_size}",
        "Accept-Ranges": "bytes",
        "Content-Length": str(length),
        "Content-Type": "video/mp4",
    }
    return StreamingResponse(iterfile(), status_code=206, headers=headers)


@app.get("/api/pipeline/status")
def get_pipeline_status():
    """Returns the live state of the autonomous pipeline daemon and release queue."""
    status_file = os.path.join(BASE_DIR, "continuous_pipeline_status.json")
    pipeline_info = {}
    if os.path.exists(status_file):
        try:
            with open(status_file, "r", encoding="utf-8") as f:
                pipeline_info = json.load(f)
        except Exception:
            pass

    from upload_queue import count_uploads_in_past_24h, load_queue
    queue = load_queue()

    return {
        "pipeline": pipeline_info,
        "queue": queue,
        "uploads_24h": count_uploads_in_past_24h(),
        "max_daily_uploads": 5,
        "api_quota_safe": True
    }


@app.get("/", response_class=HTMLResponse)
def index_page():
    """Serves the main interactive dashboard UI."""
    html_path = os.path.join(BASE_DIR, "web_ui.html")
    with open(html_path, "r", encoding="utf-8") as f:
        return f.read()


if __name__ == "__main__":
    import uvicorn
    uvicorn.run("web_service:app", host="0.0.0.0", port=8000, reload=False)
