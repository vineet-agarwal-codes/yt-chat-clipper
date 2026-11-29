# Architecture & Code Review: Automated YouTube Clipping & Publishing Pipeline

**Scope:** `analyzer.py`, `chat_fetcher.py`, `gta6_multi_stream_scheduler.py`, `video_clipper.py`, `compilation_builder.py`, `thumbnail_generator.py`, `upload_queue.py`, `continuous_pipeline_runner.py`. I also read `youtube_publisher.py`, `context_boundary_aligner.py` and `insights_feedback_loop.py`, because the reviewed files depend on them.

**How the findings were checked:**
- Ran `pyflakes` on all eight files.
- Ran `ChatAnalyzer` on a synthetic chat burst.
- Ran `ffprobe` on the rendered outputs and pulled frames from a published Short and from the long-form thumbnail.
- Inspected the live state files (`upload_queue.json`, `channel_uploads_ledger.json`, `token.json` scopes only, `continuous_pipeline_status.json`).
- Listed running processes and checked the host: **1 vCPU, 5.8 GB RAM (about 2.1 GB free), 14 GB disk free**.

---

## Two things to act on right now

1. **The scheduler will crash on its next run after any restart.** `gta6_multi_stream_scheduler.py` was edited at 06:16 UTC. The daemon (`continuous_pipeline_runner.py`, started 04:51) is still running the old code in memory. The new code uses `format_seconds` without importing it (lines 167 and 171). The first time a new stream is analyzed after a restart, the cycle dies with a `NameError` (see B1).
2. **Short #5 is set to publish at `2026-11-23 07:02:40 UTC`, which is 2:02 AM EST.** That is in the "dead hours" window Neon said to avoid. The governor's prime-time snapping is broken (see B7). Reschedule or hold it if that matters to you.

---

## Top findings

| # | Severity | Finding |
|---|---|---|
| 1 | 🔴 Critical | **Clip selection is mostly an artifact of where the chat was sampled.** 50 probes on a 23.7 h stream are about 28 minutes apart, and each probe returns only a short slice of chat. Every window that contains a probe looks like a "spike", so the clips are mostly sample points, not real moments. |
| 2 | 🔴 Critical | **The scheduler has undefined names**: `format_seconds` (lines 167 and 171), plus `top_clip`, `short_upload_res` and `teaser_hook` (lines 348–358). Every real run crashes or silently skips writing to the ledger. |
| 3 | 🟠 High | **Three processes read and write the same JSON files with no locking and non-atomic writes.** This can lose updates, and a read during a write can wipe the whole upload queue. |
| 4 | 🟠 High | **Long-form uploads skip the governor and are not idempotent.** A failure after the upload causes a **duplicate upload** on the next cycle. A stream that keeps failing blocks the pipeline forever. |
| 5 | 🟠 High | **Comment posting can never work**: the token only has the `youtube.upload` scope, so `commentThreads.insert` gets a 403. The error is swallowed. The Data API also has no way to pin a comment. |
| 6 | 🟠 High | **Viewer-facing rendering defects**: emojis render as `�` boxes, the "final 4 s" CTA shows from second 20 onward, and gameplay fills only about 32% of the vertical frame. |
| 7 | 🟡 Medium | **The clip window math contradicts the design.** Clips run about 13 s before the peak and 45 s after (always 58 s), not 45 s before and 15 s after. The Shorts length limit also clamps the long-form clips. |
| 8 | 🟡 Medium | **The prime-time table is not enforced**, and the gap/daily caps are only checked when a video is enqueued. After any daemon downtime, overdue videos all publish at once. |

---

## 1. Architecture & concurrency

### 1.1 Process layout (as it runs today)

```
┌───────────────────────────┐   ┌───────────────────────────┐   ┌────────────────────────┐
│ continuous_pipeline_runner│   │ upload_queue.py --daemon  │   │ uvicorn web_service    │
│ (sleep 8h loop)           │   │ (poll 30s)                │   │ 0.0.0.0:8000 + CF tunnel│
│ • discovery/scrape        │   │ • reads queue             │   │ • POST /api/render     │
│ • ffmpeg renders          │   │ • uploads Shorts          │   │   (no auth)            │
│ • uploads LONG-FORM direct│   │ • writes queue + ledger   │   │                        │
│ • enqueue_upload() → queue│   │ • refreshes token.json    │   │                        │
│ • insights → ledger       │   │                           │   │                        │
│ • refreshes token.json    │   │                           │   │                        │
└────────────┬──────────────┘   └─────────────┬─────────────┘   └───────────┬────────────┘
             └──────────── upload_queue.json / channel_uploads_ledger.json / token.json ─┘
                              (plain open('w') + json.dump, no locks, no atomic rename)
```

All three processes run on interactive terminals (`pts/0..2`), not under a service manager. If the session or host restarts, the whole pipeline stops and nothing alerts you.

### 1.2 Race conditions

| ID | Where | What happens |
|---|---|---|
| **R1: Lost update on the queue** | `upload_queue.run_worker_cycle` (loads at line 209, saves at line 292) vs `enqueue_upload` (runner process) | The daemon loads the queue, then spends minutes on a resumable upload. Meanwhile the runner enqueues 5 Shorts. The daemon then saves its **stale copy** at line 292, and **the 5 new jobs disappear**. Nothing logs it. |
| **R2: Queue wiped by a read during a write** | `save_queue` (`open("w")` truncates first) + `load_queue` (`except Exception: return []`) | Process A truncates the file to write it. Process B reads the empty or partial file, gets a JSON error, and treats it as `[]`. B appends one item and saves. **The whole queue is now that one item.** |
| **R3: Lost update on the ledger** | `ChannelInsightsEngine.__init__` loads the ledger, `fetch_all_insights` makes many API calls, then `_save_ledger` writes | Any ledger entries the upload daemon writes during that window are overwritten. `count_uploads_in_past_24h()` then **undercounts**, so the 5-per-day quota guardrail stops protecting you. |
| **R4: Concurrent token refresh** | `YouTubePublisher.authenticate` and `insights._get_youtube_client` | Both processes can refresh and write `token.json` at the same time, which can corrupt it. Every later upload then fails until you re-authenticate by hand. |
| **R5: Shared temp paths** | `compilation_builder` (`concat_list.txt`, `temp_segments/seg_{idx}_{start}`), `thumbnail_generator` (`frame_{int(ts)}.jpg`), scheduler (`/tmp/yt_run_cookies.txt`) | A web-UI render (`/api/render`) running at the same time as the daemon will overwrite these files mid-job. |

**Recommended fix (small change, removes all five problems):** replace the three JSON files with one **SQLite** database in WAL mode, with a `jobs` table and an `uploads` table. Claim jobs with a single atomic update (`UPDATE jobs SET status='uploading', claimed_at=? WHERE id=? AND status='pending'`). SQLite is in the standard library and handles cross-process locking for you.

If you need a stopgap today:

```python
import fcntl, json, os, tempfile
from contextlib import contextmanager

@contextmanager
def locked_json(path, default):
    with open(path + ".lock", "w") as lk:
        fcntl.flock(lk, fcntl.LOCK_EX)              # hold across the whole read-modify-write
        data = json.load(open(path)) if os.path.exists(path) else default
        yield data
        fd, tmp = tempfile.mkstemp(dir=os.path.dirname(path))
        with os.fdopen(fd, "w") as f:
            json.dump(data, f, indent=2)
        os.replace(tmp, path)                        # atomic: readers never see a partial file
```

Never turn a JSON parse failure into an empty list. Fail loudly instead: an empty queue gets saved back and destroys real data.

### 1.3 Failure atomicity and idempotency

- **Duplicate long-form uploads.** In `run_next_stream_cycle`, the compilation is uploaded at line 284, but `history` is only saved at line 372. If anything between those lines raises (for example `enqueue_upload`, disk full, or R2), the stream is not marked as processed. Eight hours later it is picked again and **the compilation is uploaded a second time**. Fix: record `stream_id → stage` as each stage finishes (`analyzed`, `rendered`, `compilation_uploaded=<id>`), and skip stages that are already done.
- **A stream that always fails blocks the pipeline.** `run_single_pipeline_cycle` has no try/except around each query. If one stream always crashes (an ffmpeg error on one segment, or B1), every cycle dies on the same first candidate, and the insights refresh never runs. Fix: catch errors per stream, record `failed_attempts`, and skip a stream after N failures.
- **Jobs stuck in `uploading`.** The daemon sets `status="uploading"` and saves. If it is killed mid-upload, the job stays `uploading` forever. It is never retried, and it permanently occupies a governor slot (`get_next_available_slot` counts `uploading`). Fix: on startup, reset `uploading` jobs older than N minutes. Before re-uploading, check the channel's uploads playlist for a video with the same title, so a successful but unrecorded upload is not repeated.
- **No retries.** Any transient `HttpError` 5xx, socket timeout, or `next_chunk` error marks the job as `failed` permanently. Resumable uploads are designed to be resumed; add backoff around `next_chunk()` and a `retryable` status with an attempt counter.

### 1.4 The governor does not cover the long-form uploads

The governor documented in the strategy doc only controls **Shorts**. The compilation is uploaded directly from the runner (scheduler line 284). It is entered in the ledger only through `insights.record_upload`, and that call now always fails with a `NameError` (B2). So:
- Long-form uploads do not count toward the 2.5 h spacing or the 5-per-day API cap.
- The 21:30 UTC long-form anchor slot in `PRIME_TIME_SLOTS_UTC` is never used, because compilations are never enqueued.
- Only part of the quota is counted. `thumbnails.set`, `commentThreads.insert` and `videos.list` also use quota, and the governor ignores them. Check current per-method costs in Google's quota calculator; the 1,600-unit figure for `videos.insert` has changed in the past.

**Fix:** send compilations through `enqueue_upload(video_type="compilation")` as well, and move the thumbnail upload into the worker, after a successful upload.

### 1.5 Memory and CPU at multi-hour scale

**Chat coverage (the core problem behind finding #1).** `sample_full_stream_chat` runs `num_sample_points=50` probes, so `step = 85,283 / 50 ≈ 1,706 s` (28.4 min). Each `get_live_chat_replay` response contains one batch of chat, which covers seconds to tens of seconds of stream time. Overall you observe on the order of **1–5% of the stream**. Two consequences follow:

- In `ChatAnalyzer.detect_spikes_and_clips`, almost every 60 s window has zero messages. The mean is close to zero, so **every window that contains a probe passes** the `z ≥ 1.2 or count ≥ 1.5×mean` test. The top 25 "peaks" are just the 25 probes with the densest batches.
- The count per window **saturates at the batch size**. A batch spanning 5 s of chaos and a batch spanning 50 s of calm chat can produce similar counts, so the ranking barely reflects real velocity.

**Algorithmic cost once coverage is fixed.** `compute_timeline` rebuilds a list comprehension over **all messages for every window**, which is O(W·M). A full 24 h chat log for a top streamer (hundreds of thousands of messages, at 30 s steps = 2,880 windows) means more than 10⁹ comparisons on a single core, and the message dicts alone use hundreds of MB. Use a histogram instead:

```python
import numpy as np
ts = np.fromiter((m["offset_sec"] for m in messages), dtype=np.int64)
per_sec = np.bincount(ts, minlength=int(total_sec) + 1)          # O(M), ~700 KB for 24 h
rate_10s = np.convolve(per_sec, np.ones(10), mode="same")        # smoothed velocity
```

Keep message text only for the windows you plan to cut (for keywords and LLM context), and keep timestamps for everything else.

**Disk.** `output/` is 2.4 GB after one stream, and `temp_segments/`, `*_raw_raw.mp4` and `*_trimmed.mp4` are never deleted. At one stream every 8 h, the 14 GB of free space lasts about two weeks. Delete intermediates once the upload succeeds, and keep final files for 7 days.

### 1.6 FFmpeg efficiency (this matters on one vCPU)

| Current behavior | Cost | Change |
|---|---|---|
| Each Short is encoded **twice** (`extract_clip` with `libx264`, then `convert_to_vertical_short` with `libx264`) | 2× CPU plus generation loss | Cut with stream copy and decode once in the final filtergraph |
| The top-5 clips are fetched over the network **twice** (once for the compilation, once for the Shorts) | Double bandwidth, and the signed URL can expire (about 6 h) partway through a long single-core render | Download a padded source window once per candidate (see §3.1), then work locally |
| `boxblur=25:5` at 1080×1920 | Very expensive per frame | If you keep the blur fallback: `scale=270:480,boxblur=10:2,scale=1080:1920` (roughly 16× cheaper) |
| 60 fps output (confirmed `60/1` by ffprobe) | 2× encode cost | `-r 30` for Shorts; keep 60 fps for long-form only if CPU allows |
| ffmpeg competes with the upload daemon and web service | Uploads time out | Run renders with `nice -n 10` and pass `-threads 1` explicitly |
| `-ss` before `-i` on an HTTP URL, then `-c copy` concat | Timestamp offsets can break the copy-concat silently (it "succeeds" with A/V drift) | Add `-avoid_negative_ts make_zero` on segments; check with `ffprobe` that the output duration matches the sum of segments |
| No loudness normalization | Volume jumps between clips | `loudnorm=I=-14:TP=-1.5:LRA=11` in the final pass |

---

## 2. Code-level bugs, edge cases and fragility

### 2.1 Bugs

| ID | Sev | Location | Bug | Concrete failure |
|---|---|---|---|---|
| **B1** | 🔴 | `gta6_multi_stream_scheduler.py:167, 171` | `format_seconds` is not imported | Every stream with at least one clip raises `NameError` before rendering. The history is not saved, so the same stream is retried and crashes every cycle (§1.3). Fix: `from chat_fetcher import format_seconds`. |
| **B2** | 🟠 | `gta6_multi_stream_scheduler.py:348–358` | `top_clip`, `short_upload_res`, `teaser_hook` are undefined (left over from the old single-teaser flow) | Python evaluates `reactions=top_clip...` before calling `record_upload`. The surrounding `except` prints a warning, the compilation is **never written to the ledger**, and the governor never sees it. |
| **B3** | 🔴 | `chat_fetcher.sample_full_stream_chat` + `analyzer.detect_spikes_and_clips` | Sparse sampling, and "velocity" saturates at batch size | Peaks are probe locations (§1.5). This is the main quality bug and is upstream of everything Neon asked for. |
| **B4** | 🟠 | `analyzer._build_clip` → `ContextBoundaryAligner.refine_boundaries` | Window math | With `window_size_sec=60`, the clip is `[s−15, s+75]`, clamped to 58 s by trimming the **start**, which gives `[s+17, s+75]`. The peak is at `s+30`, so you get about 13 s of setup and 45 s after the peak. That is the reverse of the documented 45/15 split. Synthetic test: a burst at 1000 s produced the clip `977→1035`. The Shorts clamp (`max_short_duration=58`) also applies to **long-form** clips, so 14 × 58 s = 812 s, exactly the 13:32 of Part 2. |
| **B5** | 🟠 | `youtube_publisher.SCOPES = [youtube.upload]` (`token.json` confirms only this scope) | `commentThreads.insert` requires `youtube.force-ssl` | Every "pinned comment" returns 403, and `post_pinned_comment` swallows it. The ledger agrees: the Shorts with queued comments show 0 comments. The Data API v3 also has **no pin endpoint**, so "auto-pin" cannot be done through the API at all. |
| **B6** | 🟠 | `video_clipper.convert_to_vertical_short:108–119` | drawtext problems | (a) **Emojis render as `�`** (confirmed in a frame from `short_4`). drawtext cannot draw color emoji. (b) The CTA uses `enable='gte(t,20)'`, so it **covers 25 of the 45 seconds**, not the final 4 s; use `gte(t, DUR-4)`. (c) No line wrapping, so 50-character hooks at 46 px run past 1080 px. (d) `%` is not escaped (drawtext treats `%{…}` as an expansion), and apostrophes are removed ("Don't" becomes "Dont"). |
| **B7** | 🟡 | `upload_queue.get_next_available_slot` | Prime-time snapping only applies to the **first** candidate | A conflict moves the candidate to `occupied + 9000`, which is off the grid. The pending job at **07:02:40 UTC** is the live example. The 24 h check also only looks **backward** (`[cand−24h, cand]`), so future-scheduled jobs can push a rolling window over 4. It counts compilations against the Shorts cap. `MAX_LONGFROM_PER_24H` (typo) and `priority` are never used. After 336 iterations it returns an **invalid** candidate without signaling failure. |
| **B8** | 🟡 | `upload_queue.run_worker_cycle` | Spacing is only checked at enqueue time | After the daemon has been down for 10 h, every overdue job publishes in the same 30 s poll, because the loop does not `break` after an upload. The 2.5 h gap must also be checked **at release time**, against the latest `published_at`. |
| **B9** | 🟡 | `upload_queue.get_next_prime_slot` | The 02:30 slot is checked last within each day | For a start time of 01:00 UTC, it returns 16:00 and skips the 02:30 slot that is sooner. Sort candidate datetimes before choosing. |
| **B10** | 🟡 | `continuous_pipeline_runner.py` (argparse) | `--upload` is `action="store_true", default=True` | Uploads cannot be turned off from the CLI, and the default privacy is `public`. A dry-run test publishes for real. |
| **B11** | 🟡 | `scheduler._get_stream_duration` | Silently falls back to `7200.0` | If the tail probe fails, a 24 h stream is treated as 2 h, so only the first 2 h are sampled and nothing is logged as an error. `videoDetails.lengthSeconds` is in the watch page you already fetch, and `yt-dlp -J` also returns `duration`. |
| **B12** | 🟡 | `video_clipper.extract_clip` | Silence snapping only runs for local files | `stream_url` is always HTTP, so `snap_to_silence` never runs. Output names end up as `*_raw_raw.mp4`. |
| **B13** | 🟡 | `compilation_builder.build_longform_compilation` | Chapters and temp files | Chapter titles are built from emoji tokens (`"Moment #2: SPEED, ::GRINNING_FACE_WITH_SWEAT::, LATE Highlight"`). Times accumulate from the *requested* durations, not the actual encoded ones. `concat_list.txt` and `seg_{idx}_{start}` are not namespaced by stream (R5). Segments are never deleted. |
| **B14** | 🟢 | `chat_fetcher._parse_runs` + `analyzer.compute_timeline` | Emojis are counted twice and wrapped in double colons | Shortcuts already include colons, and the analyzer wraps them again (`f":{emo}:"`). The token regex also captures `:` from the text. The result leaks into Short titles such as `"Rate This Reaction 1-10! 👇 (SLEEP)"`. |
| **B15** | 🟡 | `thumbnail_generator` | Rendering issues | `👇` renders as a box (confirmed on `thumb_Part2.jpg`; DejaVu has 😭 but not 👇). The badge is a fixed 550 px wide whatever the text length. The frame is an arbitrary one at 45 s, not the peak. The headline overlaps the facecam. Wrapping happens only *after* a line passes 16 characters. |
| **B16** | 🟡 | `scheduler:180–188` | Cookie handling | **Google session cookies are copied to `/tmp` with mode `0644`**, so any local user can read them. A failed copy is silently ignored (`except: pass`) and yt-dlp then fails with a misleading "cookies refresh required". Use `0600` and a per-run `tempfile.mkstemp`. |
| **B17** | 🟢 | `analyzer.bundle_into_monetizable_compilations` | Dead code with a broken slice | `chrono_clips[len(packages)*len(cur)+len(cur):]` is not the remaining range. It also mutates the input clips. The scheduler no longer calls it; delete it. |
| **B18** | 🟢 | `chat_fetcher` (all requests) | `clientVersion: '2.20240401.00.00'` is hard-coded and 2.5 years old | It will eventually be rejected. Read `INNERTUBE_CONTEXT_CLIENT_VERSION` from the page the same way you already read the API key. |

### 2.2 Silent-failure catalog (every place an error is swallowed)

| Location | What gets hidden |
|---|---|
| `chat_fetcher.sample_full_stream_chat:315` (`except Exception: pass`) | Rate limiting or 403s become "low chat", which then changes which peaks are chosen |
| `chat_fetcher.fetch_chat_stream:204` (`break` after one retry) | The chat log is silently cut short |
| `scheduler._load_history` (returns `{}`) | A corrupt history file makes **every stream "new"**, so everything is reprocessed and re-uploaded |
| `upload_queue.load_queue` / `get_recent_published_times` | R2, and quota undercounting |
| `insights._load_ledger` | Same issue for the ledger |
| `scheduler:304–307` (thumbnail) | Long-form videos go live with auto-generated thumbnails |
| `publisher.post_pinned_comment` | B5 |
| `thumbnail_generator.upload_thumbnail` (returns `False`, nobody checks) | Same as above |
| `scheduler:360` | B2 |

**Rule:** anything that affects what gets published (history, queue, ledger, chat sampling) must fail loudly. Only cosmetic steps should fall back silently, and they should log at WARN with a counter that the status file reports.

---

## 3. Implementing Neon's feedback

> **Do this first:** fix B3 and B4. Captions, a facecam layout and clean audio on badly chosen 58 s windows will not improve retention.

### 3.0 Better signal for little cost (do before Whisper)

1. **Dense probing with real velocity.** Probe every 60 s instead of 50 times total, and measure velocity as messages per span:
   ```python
   def probe_rate(batch, offset_sec):
       ts = sorted(m["offset_sec"] for m in batch if m["offset_sec"] >= offset_sec)
       return len(ts) / max(ts[-1] - ts[0], 1.0) * 60 if len(ts) >= 2 else 0.0
   ```
   That is 1,423 probes for 23.7 h. These are I/O-bound, so a `ThreadPoolExecutor(max_workers=4)` finishes in a few minutes. Keep 4 workers to stay under rate limits.
2. **Use YouTube's "Most Replayed" heatmap.** It is viewer rewatch density, which is very close to "the clip-worthy bit", and it is free. `yt-dlp -J URL` returns `heatmap: [{start_time, end_time, value}]` for videos with enough views; big streamer VODs usually qualify. Score = `0.6·z(chat_rate) + 0.4·z(heatmap)`.
3. **A fine second pass for the top ~30 coarse peaks only.** Read chat sequentially with `fetch_chat_stream` over `[peak−120 s, peak+60 s]`, build a per-second histogram, and find the **burst onset**, not the window midpoint. Shift back by the reaction lag (around 8–12 s) to get the inciting event.

### 3.1 Restructure the render stage: download once, analyze locally, encode once

```
candidate peaks ──► fetch padded source window (stream copy, ±20 s) ──► local .mp4
                         │
                         ├─► audio.wav (16 kHz mono)     → faster-whisper → words.json
                         ├─► audio.wav (44.1 kHz stereo) → Demucs → music detector → clean.wav
                         ├─► sampled frames              → facecam detector → cam_rect
                         └─► LLM (transcript + chat)     → score, start/end words, title, banner
                                                  │
                                                  ▼
                           ONE ffmpeg pass: trim + layout + captions + audio + loudnorm
```

```bash
# Window fetch: no decoding, seconds per clip, removes the URL-expiry risk
ffmpeg -ss {start-20} -i "$STREAM_URL" -t {dur+40} -c copy -avoid_negative_ts make_zero win_{id}.mp4
```

Once the files are local, silence snapping (B12) starts working, and every later stage reads from disk.

### 3.2 faster-whisper: word-level cuts and animated captions

`faster_whisper 1.2.1` is already installed in the venv.

**Model choice for 1 vCPU / 2 GB free:** use `small.en` with `compute_type="int8"` and `cpu_threads=1` (about 0.5 GB RAM). Neon's "about 2 minutes per stream" assumes a multi-core machine. On this box, plan for roughly real time down to a few times faster than real time. For 30 candidates × 90 s, that is tens of minutes. Time one 60 s clip first, and fall back to `base.en` if it is too slow. `distil-large-v3` is not practical on this host.

```python
from faster_whisper import WhisperModel

MODEL = WhisperModel("small.en", device="cpu", compute_type="int8", cpu_threads=1)  # load once per run

def transcribe_words(wav_16k_mono: str, streamer: str) -> list[dict]:
    segments, _ = MODEL.transcribe(
        wav_16k_mono,
        word_timestamps=True,
        vad_filter=True,                      # skips game-noise stretches, cuts hallucinations
        condition_on_previous_text=False,     # prevents repetition loops on noisy audio
        initial_prompt=f"{streamer}, GTA 6, Vice City, Leonida, Lucia, Jason, chat",
    )
    return [{"w": w.word.strip(), "s": w.start, "e": w.end, "p": w.probability}
            for seg in segments for w in seg.words]   # segments is a lazy generator, so consume it
```

**Snapping clip boundaries to words** (this replaces the fixed 45/15 split):
- **Start:** the first word of the sentence that contains, or comes just before, `inciting_event − 3 s`. A sentence start is a word after a gap of 0.6 s or more, or after `.?!`. Then subtract 0.15 s.
- **End:** `last_word.e + 0.35 s` of the punchline sentence, where the LLM picks the anchor word and the code finds its timestamp. Hard cap at 35 s for Shorts, per Neon's 18–35 s guidance.
- Store the words. They also give you chapter titles, Short titles, and the LLM's input.

**Animated "pop" captions in ASS format.** libass is available (`ass` and `subtitles` filters confirmed). ASS gives per-word timing, scale-in animation and outlines without any image rendering:

```python
HEADER = """[Script Info]
ScriptType: v4.00+
PlayResX: 1080
PlayResY: 1920

[V4+ Styles]
Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, BackColour, Bold, Italic, Underline, StrikeOut, ScaleX, ScaleY, Spacing, Angle, BorderStyle, Outline, Shadow, Alignment, MarginL, MarginR, MarginV, Encoding
Style: Pop,Montserrat Black,96,&H00FFFFFF,&H0000E5FF,&H00000000,&H64000000,-1,0,0,0,100,100,0,0,1,7,3,5,40,40,0,1

[Events]
Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text
"""
YELLOW, WHITE = r"{\c&H00E5FF&}", r"{\c&HFFFFFF&}"     # ASS colours are BGR

def ts(t): h, r = divmod(max(t, 0), 3600); m, s = divmod(r, 60); return f"{int(h)}:{int(m):02d}:{s:05.2f}"

def chunks(words, max_words=3, gap=0.4):
    cur = []
    for w in words:
        if cur and (len(cur) == max_words or w["s"] - cur[-1]["e"] > gap or cur[-1]["w"][-1:] in ".?!"):
            yield cur; cur = []
        cur.append(w)
    if cur: yield cur

def write_ass(words, path, y=672, censor=lambda s: s):
    lines = [HEADER]
    for ch in chunks(words):
        toks = [censor(w["w"]).upper().replace("{", "").replace("}", "") for w in ch]
        for i, w in enumerate(ch):                       # one event per word: the active word is yellow
            end = ch[i + 1]["s"] if i + 1 < len(ch) else w["e"] + 0.15
            pop = r"{\fscx80\fscy80\t(0,90,\fscx100\fscy100)}" if i == 0 else ""
            text = " ".join(f"{YELLOW}{t}{WHITE}" if j == i else t for j, t in enumerate(toks))
            lines.append(f"Dialogue: 0,{ts(w['s'])},{ts(end)},Pop,,0,0,0,,{{\\pos(540,{y})}}{pop}{text}")
    open(path, "w", encoding="utf-8").write("\n".join(lines))
```

Notes:
- **Placement:** in the split layout (§3.3), put captions on the seam between the facecam and the gameplay (y ≈ 672). That is where viewers are already looking.
- **Fonts:** ship a TTF with the project (for example Montserrat Black or Anton) and pass `fontsdir=`, so rendering does not depend on what the system fontconfig finds.
- **Profanity:** mask strong profanity in captions, titles and the first few seconds (`f**k`). This matters for ad suitability.
- **Emoji:** do not put emoji in drawtext or ASS. If you want them, overlay a pre-rendered Noto Color Emoji PNG with `overlay`.

### 3.3 Dynamic facecam split-screen

**What the frame shows.** In `short_4`, Speed's facecam is a fixed overlay at the left middle of the frame (about x 0–400, y 410–710 in 1920×1080). A center 935 px crop of the gameplay naturally excludes both that overlay and the stream-chat overlay at the top right. The layout works for this streamer.

**Detection, in order of preference:**
1. **A per-streamer config wins.** Add `streamers.yaml: {IShowSpeed: {cam: [x, y, w, h]}}`. Streamer layouts rarely change, and this is the most reliable option.
2. **Auto-detection with OpenCV YuNet** (`cv2.FaceDetectorYN` with an ONNX model of about 300 KB; fast on CPU). The key check is **temporal stability**, because GTA 6 NPC faces will also be detected:

```python
import cv2, numpy as np

DET = cv2.FaceDetectorYN.create("face_detection_yunet_2023mar.onnx", "", (0, 0), score_threshold=0.7)

def detect_facecam(path: str, samples: int = 24):
    cap = cv2.VideoCapture(path)
    n = int(cap.get(cv2.CAP_PROP_FRAME_COUNT))
    boxes, W, H = [], None, None
    for idx in np.linspace(0, n - 1, samples).astype(int):
        cap.set(cv2.CAP_PROP_POS_FRAMES, idx)
        ok, frame = cap.read()
        if not ok:
            continue
        H, W = frame.shape[:2]
        DET.setInputSize((W, H))
        _, faces = DET.detect(frame)
        if faces is not None:
            boxes.append(max(faces, key=lambda f: f[14])[:4])     # [x, y, w, h], index 14 = score
    if len(boxes) < 0.7 * samples:
        return None                                                # no persistent face: no cam overlay
    b = np.array(boxes)
    if (b[:, :2].std(axis=0) > 0.03 * W).any():
        return None                                                # face moves around: NPC or IRL cam
    x, y, w, h = np.median(b, axis=0)
    cw, ch = w * 2.6, w * 2.6 * 672 / 1080                          # expand face to cam box at 1080:672 aspect
    cx = np.clip(x + w / 2 - cw / 2, 0, W - cw); cy = np.clip(y + h / 2 - ch / 2, 0, H - ch)
    return [int(v) // 2 * 2 for v in (cx, cy, cw, ch)]             # even values for yuv420
```

**Filtergraph: facecam on the top 35% (1080×672), gameplay on the bottom 65% (1080×1248):**

```text
[0:v]split=2[c][g];
[c]crop={cw}:{ch}:{cx}:{cy},scale=1080:672:force_original_aspect_ratio=increase,crop=1080:672,setsar=1[cam];
[g]crop=ih*1080/1248:ih,scale=1080:1248,setsar=1[game];
[cam][game]vstack=inputs=2,subtitles=caps.ass:fontsdir=fonts[v]
```

**Fallback:** when `detect_facecam` returns `None` (IRL streams, no cam, an unstable face), use a gameplay-only zoomed crop with captions, or the current blur layout using the cheaper blur from §1.6. Log which layout each Short used so the analytics can compare them.

### 3.4 Surgical vocal isolation (Demucs + music detection)

**Why the order matters.** Neon's objections (CPU cost, metallic-sounding vocals) are about *applying* the separated mix everywhere, not about *computing* the separation. Two practical constraints follow:
- inaSpeechSegmenter labels the **dominant** class. "Streamer talking over the radio" comes back as `speech`, and that is exactly the case Content ID still matches.
- So on this box: **separate only the audio that ships** (5 Shorts × about 30 s plus about 12 min of compilation, roughly 15 min in total). Run the music detector on the **`no_vocals` stem**, where speech no longer hides the music. Then **change the audio only in flagged windows**, and keep the original mix everywhere else.

**Policy: avoid first, repair second.**
1. If more than 40% of a clip is music and you have spare candidates, **drop it** (this keeps comedic timing for free).
2. Otherwise, duck `no_vocals` by −24 to −30 dB inside the flagged windows only, with 150 ms ramps.
3. Optionally add a quiet royalty-free bed under the ducked windows so the gap is not noticeable.

```python
import numpy as np, soundfile as sf, torch
from demucs.pretrained import get_model
from demucs.apply import apply_model

torch.set_num_threads(1)
DEMUCS = get_model("htdemucs").eval()        # load once; check RSS on this 5.8 GB host

def separate(wav_44k_stereo: str):
    x, sr = sf.read(wav_44k_stereo, dtype="float32", always_2d=True)   # (n, 2), sr must be 44100
    mix = torch.from_numpy(x.T)
    ref = mix.mean(0)
    norm = (mix - ref.mean()) / ref.std()
    with torch.no_grad():
        out = apply_model(DEMUCS, norm[None], split=True, overlap=0.1, progress=False)[0]
    out = out * ref.std() + ref.mean()
    vocals = out[DEMUCS.sources.index("vocals")].numpy().T
    return x, vocals, x - vocals, sr                                    # original, vocals, no_vocals

def music_windows(no_vocals_wav: str, min_len: float = 2.0):
    from inaSpeechSegmenter import Segmenter                            # pulls in TensorFlow: see note
    seg = Segmenter(vad_engine="smn", detect_gender=False)
    return [(s, e) for label, s, e in seg(no_vocals_wav) if label == "music" and e - s >= min_len]

def surgical_mix(orig, vocals, no_vocals, sr, windows, gain_db=-26.0, ramp=0.15):
    w = np.zeros(len(orig), dtype=np.float32)                           # 1 inside flagged windows
    r = int(ramp * sr)
    for s, e in windows:
        a, b = int(s * sr), int(e * sr)
        w[a:b] = 1.0
        w[max(0, a - r):a] = np.linspace(0, 1, a - max(0, a - r))
        w[b:b + r] = np.linspace(1, 0, len(w[b:b + r]))
    repaired = vocals + no_vocals * 10 ** (gain_db / 20)
    return orig * (1 - w[:, None]) + repaired * w[:, None]              # untouched audio outside windows
```

Then remux in the single final pass (`-i win.mp4 -i clean.wav -map 0:v -map 1:a … -af loudnorm=I=-14:TP=-1.5`).

**Resource notes for this host:**
- Plan for Demucs on 1 vCPU taking **about 1–3× clip duration**. Time it on one 60 s clip before enabling it in the daemon.
- **inaSpeechSegmenter needs TensorFlow, and Demucs needs PyTorch.** Two deep-learning frameworks on 1 vCPU with 2 GB free and 14 GB of disk is a lot. If memory is tight, use a PyTorch-only music classifier instead (PANNs CNN14 "Music" class).
- For precision on *known commercial tracks*, which is what Content ID matches, you can add Chromaprint `fpcalc` with an AcoustID lookup on 15 s windows of the `no_vocals` stem.
- Content ID is robust to volume changes. −12 dB often still matches; −24 to −30 dB usually does not, but it is not guaranteed. Track claims per clip so you can tune `gain_db` from real data.

### 3.5 Build order (smallest diffs first, each one testable)

| Step | Change | Done when |
|---|---|---|
| 1 | B1, B2, B5 (add `youtube.force-ssl` scope, re-auth), B6b/c (CTA timing, wrap) | `pyflakes` is clean; a dry run renders 1 Short with the CTA only in the last 4 s |
| 2 | SQLite state, idempotent stages, compilations go through the governor, release-time gap check | Table-driven tests: slot finder (backlog, downtime burst, prime grid), 2-process enqueue stress test with no lost jobs |
| 3 | Dense probing + heatmap + fine pass (§3.0); histogram analyzer | On one known VOD, the top 10 peaks overlap the heatmap peaks; analyzer runtime under 5 s for 24 h |
| 4 | Window fetch + single-pass render (§3.1) | Each Short encoded once; total render time measured and logged |
| 5 | Whisper word snapping + ASS captions | Test that caption chunks have ≤3 words and break on gaps and punctuation; clips start on a sentence boundary |
| 6 | Facecam split | Speed VOD gets the split layout; a no-cam VOD falls back cleanly |
| 7 | Demucs + music windows | One clip with radio music: no claim after upload as **unlisted** |

---

## 4. Channel growth & pipeline resilience

### 4.1 Growth (the funnel as built vs. how YouTube behaves)

1. **The Shorts-to-long-form funnel has no working link.**
   - **Links in Shorts descriptions and comments have not been clickable since 2023.**
   - The only clickable route is the **Related Video** field. As far as I know it is not exposed in the Data API v3; check that. If it is not, it is a 30-second manual step in Studio per Short.
   - Until that is set, "Watch Full 10-Min Video Below 👇" (which also renders as `�`) points at nothing.
2. **Copyright strikes, not territorial claims, are the existential risk.** A claim blocked in BY/RU is minor. **Three copyright strikes end the channel**, and the YPP "reused content" review is the main obstacle to monetization. "All content clipped under fair use" in the description gives no protection. Before scaling:
   - Get explicit permission from streamers or join their clipping programs, and keep a per-streamer allowlist in config.
   - Make the transformative layers (word captions, facecam layout, cold-open context, curated thematic edits) the **default**, not a later phase.
3. **Freshness matters more than spacing in streamer-clip niches.**
   - Today, discovery every 8 h plus about 2.5 h spacing plus a cap of 4 per day spreads one stream's Shorts over 1–2 days. Competing clippers post within hours.
   - Publish the **best 1–2 Shorts right away** (the unused `priority="high"` parameter was meant for this) and drip the rest.
   - The 4-per-day cap is self-imposed, not a documented YouTube rule. Gate on quality, not count.
4. **Titles and hooks.**
   - The same templates are reused on every stream, and some make claims the clip may not support ("When The Entire Chat Warns You…"). That lowers satisfaction signals.
   - Generate titles from the transcript (the actual quote or event), drop the `(SLEEP)` and `#Shorts` suffixes, and keep long-form titles specific and curiosity-driven (Neon's Track 1).
   - Thumbnails: crop the face from the facecam at the peak frame, use 2–4 words, no emoji in PIL, and no "WATCH TILL THE END".
5. **Measure the right thing.** Five videos with 2–7 views each is noise. Add the `yt-analytics.readonly` scope and track average view percentage and duration per archetype (layout, length, theme). Do not change weights until each arm has about 30 or more uploads.

### 4.2 Resilience

| Area | Recommendation |
|---|---|
| **Process supervision** | Run the three processes as `systemd` units with `Restart=always`, instead of `pts` shells. Replace the 8 h `sleep` loop with a `systemd` timer so a crash does not cost a cycle. |
| **OAuth** | (1) If the GCP consent screen is in **Testing** mode, **refresh tokens expire after 7 days**, and every queued upload will start failing with `RefreshError`. Move it to Production. (2) Have one token owner, with the other processes reading only. (3) Scopes: `youtube.upload`, `youtube.force-ssl`, `yt-analytics.readonly`. |
| **API project audit** | Videos uploaded by an **unaudited** API project created after July 2020 are locked to private. Spend 30 seconds checking that a published Short plays in an incognito window, and confirm the audit status in GCP. |
| **Scraping risk** | Use a **separate throwaway Google account** for the yt-dlp cookies, not the channel owner's. Detect cookie expiry (yt-dlp exit code and stderr) and alert. Update yt-dlp daily, because YouTube changes break it often. |
| **Alerting** | Write `last_error`, `consecutive_failures` and `last_successful_upload` to the status file, and push a notification (webhook or phone) when a stage fails twice or no upload happens in 24 h. |
| **Idempotency** | Use key `(stream_id, clip_start_ms, format)` → `youtube_video_id`. Check it before every upload, including after a crash in `uploading`. |
| **Disk** | Delete intermediates after a confirmed upload, keep finals 7 days, and refuse to start a render below 3 GB free. |
| **Exposed surface (outside the requested files, but serious)** | `web_service.py` listens on `0.0.0.0:8000` and is published through Cloudflare Tunnel with an **unauthenticated `POST /api/render`**. Anyone with the URL can saturate the single CPU. Put Cloudflare Access or a bearer token in front of it. |
| **Tests** | There are none. Start with table-driven tests for `get_next_available_slot`, NMS, clip window math (B4), and the ASS chunker. These are pure functions and are where the bugs above live. |

---

## 5. Prioritized checklist

**P0 (today)**
- [ ] Import `format_seconds`; remove the dead `top_clip`/`short_upload_res` block (B1, B2); restart the runner deliberately.
- [ ] Decide what to do with the 07:02 UTC Short; fix prime-slot snapping and the release-time gap check (B7, B8).
- [ ] Add the `youtube.force-ssl` scope; stop calling the comment a "pin" (B5).
- [ ] CTA `enable='gte(t,DUR-4)'`; remove emoji from drawtext and PIL (B6, B15).
- [ ] Cookies `0600`; check the OAuth publishing status and the API audit status.

**P1 (this week)**
- [ ] SQLite state, stage idempotency, and compilations go through the governor (§1.2–1.4).
- [ ] Dense probing + heatmap + histogram analyzer; correct window math (§3.0, B3, B4).
- [ ] Download windows once and encode once (§3.1, §1.6).
- [ ] Run under systemd, add alerting, add disk cleanup.

**P2 (next sprint)**
- [ ] faster-whisper word snapping + ASS pop captions (§3.2).
- [ ] Facecam split with per-streamer config + YuNet fallback (§3.3).
- [ ] Surgical Demucs on shipped audio only, with music detection on the `no_vocals` stem (§3.4).
- [ ] YouTube Analytics retention metrics; thematic supercuts once enough tagged clips exist.
