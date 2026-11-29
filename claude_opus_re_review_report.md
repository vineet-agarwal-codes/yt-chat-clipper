# Re-review: YouTube clipping and publishing pipeline (after the upgrades)

**Files reviewed:** `pipeline_db.py`, `upload_queue.py`, `analyzer.py`, `context_boundary_aligner.py`, `gta6_multi_stream_scheduler.py`, `thumbnail_generator.py`, `continuous_pipeline_runner.py`. I also read the parts of `youtube_publisher.py`, `video_clipper.py` and `insights_feedback_loop.py` that these files depend on.

**How I checked:**
- Ran `pyflakes` on the seven files. There are no undefined names; only unused imports and empty f-strings remain.
- Ran the real `upload_queue`, `pipeline_db` and `analyzer` code in **separate temporary copies with an empty database**. The live `pipeline.db` and JSON files were only read, never written.
- Looked at the live state: the queue and ledger rows in `pipeline.db`, the scopes in `token.json`, the running processes and the file permissions.

Findings marked **(confirmed)** were reproduced by actually running the code.

---

## Fix today

1. **🔴 Long-form videos lose their custom thumbnail (confirmed).** `enqueue_upload` builds `thumbnail_path`, but the `queue_jobs` table has no column for it. The worker gets `None` and never calls `thumbnails.set`. Any compilation the runner (started 07:25) queues this cycle will go live at 21:30 UTC with YouTube's auto-generated thumbnail.
2. **🔴 Job IDs collide and crash the stream cycle (confirmed).** The ID is `job_{int(now)}_{int(slot) % 10000}`. Two jobs queued in the same second whose slots are 50 h or 75 h apart get the same ID. In testing, the 13th enqueue failed with `IntegrityError: UNIQUE constraint failed`. The error escapes before `_save_history()`, so the same stream is picked up again and the **compilation is queued a second time**.
3. **🟠 The pipeline makes far more videos than the governor can publish.** The runner can produce about 18 videos a day (3 cycles × (1 compilation + 5 Shorts)). The grid can publish about 3–4 a day. The backlog grows by roughly 14 videos a day, Shorts go out weeks after the stream, and compilations keep getting pushed back (N3, N4).
4. **🟠 `/tmp/yt_run_cookies.txt` is readable by every user right now** (`-rw-r--r--`, left over from the 04:51 run). Delete it. The new `chmod 0600` only runs on the next copy.
5. **🟠 The OAuth token probably expires around 2026-11-29.** If the consent screen is still in Testing mode, the refresh token minted on Nov 22 stops working after 7 days. See manual action M1.

---

## 1. Status of the previous findings

✅ fixed · 🟡 partly fixed · ❌ not fixed · ⚪ not re-checked (file was outside the scope of this review)

| Prev ID | Finding | Status | Evidence / what's left |
|---|---|---|---|
| Act-now #1 | Scheduler `NameError` on restart | ✅ | `format_seconds` is now imported (`gta6_multi_stream_scheduler.py:17`). Both daemons were started after the edits. |
| Act-now #2 | Short scheduled at 07:02 UTC | ✅ | That job (`job_1795353481_4`) is now set for `2026-11-23 16:00 UTC`. |
| R1 | Lost update on the queue | ✅ | The queue now lives in SQLite. |
| R2 | Queue wiped by a read during a write | ✅ / 🟡 | Fixed for the database. The JSON mirror is still written by truncating then writing (N10). |
| R3 | Lost update on the ledger | ❌ | `insights_feedback_loop.py` still reads and writes the JSON ledger directly. Its writes are now **overwritten** by the database sync (N9). |
| R4 | Two processes refreshing `token.json` at once | ❌ | Unchanged. |
| R5 | Shared temp paths | ❌ | `frame_45.jpg` (every compilation uses `timestamp_sec=45.0`), `concat_list.txt`, and the fixed `/tmp/yt_run_cookies.txt`. |
| §1.3 | Duplicate long-form uploads (history saved only at the end) | 🟡 | Compilations are now queued instead of uploaded inline. But the history is still saved last, so an error after the enqueue still queues the compilation again (N2, N11). The `stream_pipeline_stages` table is created but **never used**. |
| §1.3 | A stream that always fails blocks the pipeline | 🟡 | The runner now catches errors per query, but the failing stream is never recorded, so the next query picks it again (N11). |
| §1.3 | Jobs stuck in `uploading` | 🟡 | `recover_stuck_uploading_jobs` exists, but it puts jobs back to `pending` without checking whether the upload already went through (N8). |
| §1.3 | No retries | ❌ | `failed` is final. The `retry_count` column is never updated. |
| §1.4 | Long-form uploads skip the governor | ✅ / 🔴 | Now routed through `enqueue_upload(video_type='compilation')`, but the thumbnail is lost on the way (N1). |
| B3 / §1.5 | Sparse chat sampling (50 probes) | ❌ | `num_sample_points=50` is unchanged (`scheduler:133`). **This is still the main reason clips are chosen badly.** Everything downstream works on probe locations, not real moments. |
| §1.5 | O(W·M) timeline | ✅ | Two-pointer version. The total cost is about O(N · window/step) = O(2N), which is fine. |
| §1.5 | Disk growth | ❌ | `output/` is 2.4 GB, there is 14 GB free, and nothing is cleaned up. |
| §1.6 | FFmpeg efficiency (double encode, 60 fps, blur cost) | ⚪ / ❌ | The scheduler still calls `extract_clip` and then `convert_to_vertical_short`, which means two encodes. |
| B1 | `format_seconds` not imported | ✅ | |
| B2 | Undefined `top_clip` / `short_upload_res` | ✅ | The block was removed. The worker now writes the ledger. |
| B4 | Window math | 🟡 | The aligner now gives about 42 s before the peak and 16 s after. But the scheduler cuts Shorts to the **first** 45 s, which ends them 3 s after the peak (N6). Long-form clips still use the Shorts 58 s limit (`_build_clip` always gets `is_short=True`). The "peak" is still the middle of a 60 s window, so it can be off by up to 30 s. |
| B5 | Comments get 403 (no `youtube.force-ssl` scope) | ❌ | `token.json` scopes are `['youtube.upload']`. `youtube_publisher.SCOPES` is unchanged. The function is still named `post_pinned_comment`, and it still swallows the error. |
| B6a | Emoji in drawtext | ✅ | Stripped. |
| B6b | CTA timing | ✅ | `cta_start = video_dur - 4.5`, so the CTA shows in the last 4.5 s, close to the stated 4 s. |
| B6c | No line wrapping | ❌ | A 50-character hook at 46 px is about 1,350 px wide, wider than the 1,080 px frame. |
| B6d | Apostrophes removed (`Don't` becomes `Dont`) | ❌ | Unchanged. |
| B7 | Prime-time snapping | 🟡 | A conflict now moves to the next prime slot. New problem: the grid itself breaks the 2.5 h rule (N4). Compilations still count toward the 4-Shorts cap. After 50 iterations it still returns a slot it hasn't checked. `MAX_LONGFROM_PER_24H` and `priority` are still unused. |
| B8 | Spacing only checked at enqueue time | ✅ | The worker now checks the gap at release time against the ledger (caveats in N12). |
| B9 | 02:30 slot checked last | ✅ | Candidates are now sorted. |
| B10 | `--upload` can't be turned off from the CLI | ❌ | `continuous_pipeline_runner.py:124` is unchanged. |
| B11 | Duration silently falls back to 7200 s | ❌ | `scheduler:84`. It also still hard-codes `clientVersion` (B18) at line 65. |
| B12 | Silence snapping never runs | ❌ | `_build_clip` never passes media, so the aligner's silence snapping can never run. |
| B13 | Compilation chapters and temp files | ⚪ | Not re-checked. |
| B14 | Emoji counted twice, double colons | 🟡 | The analyzer now strips the colons. `chat_fetcher` was not re-checked. |
| B15 | Thumbnail rendering | 🟡 | The badge width is now measured with `textbbox` and emoji are removed. But the frame at 45 s now falls **inside the first clip's 42 s lead-in, before the action**. The headline still overlaps the facecam. The `[^\x00-\x7F]` filter also removes accented letters from channel names. |
| B16 | Cookie handling | 🟡 | `chmod 0600` was added. The fixed `/tmp` path and the `except: pass` are still there, and the current file is 0644. |
| B17 | Dead `bundle_into_monetizable_compilations` | ❌ | Still present. |
| B18 | Hard-coded `clientVersion` | ❌ | |
| §4.2 | `web_service` has no authentication | ❌ | `uvicorn` is still listening on `0.0.0.0:8000`. |
| §4.2 | systemd, alerting, tests | ❌ | The processes run in `pts` shells. There is no `tests/` directory, and the status file has no `last_error` or failure counter. |

---

## 2. New bugs, races and edge cases

### 2.1 Findings

| ID | Sev | Location | Bug | Concrete failure | Fix |
|---|---|---|---|---|---|
| **N1** | 🔴 | `pipeline_db.py:32` schema, `enqueue_job_db` | No `thumbnail_path` column (confirmed) | `item.get("thumbnail_path")` in the worker is always `None`, so compilations never get a custom thumbnail. | Add the column in a migration (2.2). Include it in the INSERT and the JSON export. |
| **N2** | 🔴 | `upload_queue.py:172` | Job ID collisions (confirmed) | Slots are multiples of 1,800 s. Two IDs collide when their slots differ by a multiple of 90,000 s (25 h). Slot pairs 50 h apart (Shorts at 19:30 and the compilation at 21:30 two days later) and 75 h apart (23:30 and 02:30) both exist on the grid. Six enqueues happen in the same second, so this triggers once the backlog spans about 2 days. The `IntegrityError` skips `_save_history()`, the stream is processed again, and the **compilation is duplicated**. | `item_id = f"job_{uuid.uuid4().hex}"` |
| **N3** | 🟠 | Runner interval vs. governor | Production is far above publishing capacity | About 18 videos a day are produced and about 3–4 can be published. Shorts go out weeks after the stream. After about 50 future jobs, `get_next_available_slot` runs out of its 50 iterations and returns a conflicting slot without checking it. | Use a 24 h interval and **2–3 Shorts per stream**. Skip discovery when `pending > 6`. Drop Shorts older than about 72 h. |
| **N4** | 🟠 | `PRIME_TIME_SLOTS_UTC` | The 21:30 anchor is only 2 h from 19:30 and 23:30, which breaks the 2.5 h gap (confirmed) | In the simulation, the first compilation took Mon 21:30 and blocked the Mon 19:30 and 23:30 Shorts slots. The next stream's compilation was pushed to **Wed** 21:30 because Tue 19:30 and 23:30 already had Shorts. With a backlog, compilations keep getting pushed back. | Use a grid where every slot is ≥ 2.5 h apart: `[(0,0),(2,30),(16,0),(18,30),(21,30)]`. The gaps are 2.5, 13.5, 2.5, 3 and 2.5 h. Note `abs(...) < MIN_GAP_SEC`, so exactly 9,000 s passes. That is 4 Shorts + 1 compilation = 5/day, which matches the API cap. |
| **N5** | 🟠 | Scheduler enqueue order + `get_latest_compilation_url` | Shorts publish **before** their own compilation and link to a different one (confirmed) | Simulation: the compilation got Mon 21:30 and Short #1 got Mon 16:00. At 16:00 the "latest compilation" is the previous stream's (currently `dAiQFRtwhUo`), or an empty string on a new channel, which leaves "Watch the full compilation: " with no link. | Queue Shorts with `scheduled_epoch=comp_item["scheduled_epoch"] + MIN_GAP_SEC`. Look up the URL **by `stream_id`** (2.2). |
| **N6** | 🟠 | `scheduler.py:255` | The Short keeps the **first** 45 s of a 58 s clip (confirmed) | Simulation: chat burst at 1000–1010 s, clip `948→1006`, Short ends at **993 s**, before the chat burst even starts. The payoff the aligner was designed to keep is cut off. | `start = max(clip_start, clip_end - 45.0)`. Also find the peak as the busiest 2–5 s bin inside the winning window, not the window's midpoint. |
| **N7** | 🟠 | `upload_queue.py:261–302` | A bookkeeping error after a successful upload marks the job `failed` | If `record_ledger_entry_db` throws (for example a database lock lasting more than 5 s), the outer `except` changes the job from `published` to `failed`. The ledger entry is lost, so the quota and gap checks undercount. | Write the status and the ledger entry in **one transaction**. Put upload errors and post-upload errors in separate try blocks. Never set a job with a `published_video_id` to `failed`. |
| **N8** | 🟠 | `recover_stuck_uploading_jobs` | Recovery can upload the same video twice | If the process is killed after YouTube accepted the last chunk but before the status update, the job goes back to `pending` and is uploaded again 30 minutes later. If a second daemon is ever started, its recovery can also reset an upload that is still running (there is no heartbeat). | Set the job to `needs_review`, not `pending`. Recheck it against the channel's uploads playlist by title before retrying (needs the read scope, M2). |
| **N9** | 🟠 | `insights_feedback_loop.py` vs. `sync_db_to_legacy_json` | Two writers on `channel_uploads_ledger.json` | Insights writes stats and newly found videos to the JSON file, and the next database sync overwrites them. View counts never reach the database. Both processes truncate and write the same file at the same time, which can produce a corrupt file. | Move insights to `pipeline_db.record_ledger_entry_db`. The JSON file should only ever be written by the export. |
| **N10** | 🟡 | `sync_db_to_legacy_json` | Non-atomic export, run on every write | The web UI can read a half-written file. Every claim or update rewrites both files completely. | Write to a temp file and `os.replace`, or drop the export once the web UI reads SQLite. |
| **N11** | 🟡 | Scheduler + runner | Streams that fail are never recorded | "Insufficient chat", "No peak moments" and "Stream resolution failed" all return without writing the history. The same stream is picked again every cycle and blocks that query. A stream that throws is picked again by the next query that finds it, with a full re-render each time (hours on 1 vCPU). | Write the stage to `stream_pipeline_stages` at the start (`claimed`), after each step, and on failure (`failed_attempts += 1`). Skip a stream after 2 failures. |
| **N12** | 🟢 | Worker release | Releases after downtime land off the grid, and the Shorts cap isn't checked at release | After 10 h of downtime, overdue jobs publish at 2.5 h intervals starting at 03:47, during dead hours. The 4-Shorts cap can become 5. `reschedule_job_db` exists but is never called. | If a job is more than 30 min late, reschedule it with `get_next_available_slot` instead of uploading. |
| **N13** | 🟢 | `enqueue_upload` | Two processes can pick the same slot | `get_next_available_slot` reads, then the INSERT runs in a separate transaction. Only the runner enqueues today, so the risk is low. | Run the slot search and the INSERT inside `BEGIN IMMEDIATE`. |
| **N14** | 🟢 | `pipeline_db` | `with get_db_connection() as conn` commits but **does not close** the connection | CPython closes it through reference counting, so nothing leaks today, but Python 3.13 starts warning about it. `timeout=10.0` is also overridden by `busy_timeout=5000`. | Use `contextlib.closing(...)`. Pick one timeout. |
| **N15** | 🟢 | `context_boundary_aligner._snap_end_to_silence` | The end can move to peak+22 s, past the stated peak+16 s cap | The search runs up to `target_end + 8`. This code doesn't run at the moment (B12). | Cap the search at `peak + 16`. |
| **N16** | 🟢 | `thumbnail_generator` | Small rendering issues | `fill=(0,0,0,220)` on an RGB image ignores the alpha and draws solid black. Text is placed without the `bbox[1]` offset, so it sits a little low. Lines wrap by character count instead of measured width. | Use `draw.textlength()` for wrapping. Choose the frame from the top clip's peak (compilation offset of that clip + about 40 s). |

### 2.2 Small fixes for the most serious items

```python
# pipeline_db.init_db(): migration for N1
cols = {r["name"] for r in conn.execute("PRAGMA table_info(queue_jobs)")}
if "thumbnail_path" not in cols:
    conn.execute("ALTER TABLE queue_jobs ADD COLUMN thumbnail_path TEXT")

# pipeline_db: per-stream funnel URL for N5 (replaces get_latest_compilation_url)
def get_compilation_url_for_stream(stream_id: str) -> Optional[str]:
    with closing(get_db_connection()) as conn:
        row = conn.execute(
            "SELECT published_url FROM queue_jobs "
            "WHERE stream_id = ? AND video_type = 'compilation' AND status = 'published'",
            (stream_id,)).fetchone()
    return row["published_url"] if row else None
```

In the worker: if a Short's description contains `{COMPILATION_URL}` and `get_compilation_url_for_stream` returns `None`, **reschedule the job** with `reschedule_job_db` instead of publishing it with an empty link.

### 2.3 Tests to add first (pure functions, table-driven)

| Function | Cases |
|---|---|
| `get_next_available_slot` | Empty queue; Shorts backlog of 2, 10 and 60; compilation plus backlog; published 1 h ago; all slots within the minimum gap of each other |
| Job ID | 100 enqueues in one second give unique IDs |
| `_build_clip` + Short cut | A burst at T: the Short contains T, and T+10 s if available |
| Worker | The ledger write fails after a successful upload, and the job stays `published` |

---

## 3. How to build the remaining P2 items

**Step 0, needed by all three:** download each Short's source window **once** to a local file (`yt-dlp --download-sections "*{start-60}-{end+15}"`, or `ffmpeg -ss … -i URL -c copy window.mp4`). Then run everything below on that file and encode a single time. Whisper, Demucs and face detection all need local media, and today the clips are cut straight from an HTTP URL (B12).

Order per Short:
**window.mp4 → wav → (music check → Demucs if needed) → Whisper on the vocals → word-snapped cut → facecam detection → one ffmpeg pass that does the layout, the ASS captions, the audio mix and loudness normalization.**

### 3.1 faster-whisper: word-level cuts and animated ASS captions

**Model and settings for 1 vCPU / about 2 GB free:** `small.en`, `int8`, `cpu_threads=1`, about 0.5 GB of RAM. Transcribe only the 5 padded windows (about 75 s each), never the whole stream. Time one window first. If it takes more than about 90 s, switch to `base.en`.

```python
# transcriber.py
from faster_whisper import WhisperModel
_model = None

def transcribe_words(wav_path: str, prompt: str):
    global _model
    _model = _model or WhisperModel("small.en", device="cpu", compute_type="int8", cpu_threads=1)
    segments, _ = _model.transcribe(
        wav_path, word_timestamps=True, vad_filter=True, beam_size=1,
        condition_on_previous_text=False, initial_prompt=prompt)  # e.g. "IShowSpeed, GTA 6, Vice City"
    return [w for s in segments for w in s.words]  # w.start, w.end, w.word, w.probability
```

Extract the audio with `ffmpeg -i window.mp4 -vn -ac 1 -ar 16000 win.wav`. If Demucs ran, transcribe `vocals.wav` instead.

**Snapping the cut to words** (this replaces the fixed 42/16 split; all times are in the window's own timeline):
- **Start:** the first word that comes after a pause of at least 0.6 s or after `.?!`, and that is at or before `peak − lag − 30 s`. Subtract 0.15 s.
- **End:** the end of the first sentence that finishes inside `[peak + 4, peak + 16]`, plus 0.35 s. If there is none, use `peak + 14`.
- Keep the Short between 18 and 45 s by moving the **start**, never the end (see N6).

**Grouping words into caption chunks:**

```python
def chunk_words(words, max_words=3, max_chars=16, max_gap=0.35):
    chunks, cur = [], []
    for w in words:
        text = w.word.strip()
        if cur and (len(cur) == max_words or w.start - cur[-1].end > max_gap
                    or len(" ".join(x.word.strip() for x in cur) + " " + text) > max_chars):
            chunks.append(cur); cur = []
        cur.append(w)
        if text[-1:] in ".?!,":
            chunks.append(cur); cur = []
    return chunks + ([cur] if cur else [])
```

**Writing the ASS file.** Write one event per word, so the word being spoken is highlighted. The chunk scales up from 70% to 100% when it first appears. ASS colors are written as `&HBBGGRR&`.

```python
HEADER = """[Script Info]
ScriptType: v4.00+
PlayResX: 1080
PlayResY: 1920
WrapStyle: 2
ScaledBorderAndShadow: yes

[V4+ Styles]
Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, BackColour, Bold, Italic, Underline, StrikeOut, ScaleX, ScaleY, Spacing, Angle, BorderStyle, Outline, Shadow, Alignment, MarginL, MarginR, MarginV, Encoding
Style: Pop,Anton,96,&H00FFFFFF,&H00FFFFFF,&H00000000,&H80000000,0,0,0,0,100,100,0,0,1,7,2,5,60,60,0,1

[Events]
Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text
"""

def ts(t):
    cs = max(0, round(t * 100))
    return f"{cs // 360000}:{cs // 6000 % 60:02d}:{cs // 100 % 60:02d}.{cs % 100:02d}"

def clean(s):
    return s.strip().upper().replace("\\", "").replace("{", "").replace("}", "")

def build_ass(chunks, clip_start, y=672):
    lines = [HEADER]
    for chunk in chunks:
        for i, w in enumerate(chunk):
            start = (chunk[0].start if i == 0 else w.start) - clip_start
            end = (chunk[i + 1].start if i + 1 < len(chunk) else chunk[-1].end + 0.12) - clip_start
            pop = r"\fscx70\fscy70\t(0,90,\fscx100\fscy100)" if i == 0 else ""
            text = " ".join(
                (r"{\c&H00E6FF&}" + clean(x.word) + r"{\c&HFFFFFF&}") if j == i else clean(x.word)
                for j, x in enumerate(chunk))
            lines.append(f"Dialogue: 0,{ts(start)},{ts(end)},Pop,,0,0,0,,{{\\an5\\pos(540,{y}){pop}}}{text}")
    return "\n".join(lines)
```

- **Burning in:** add `,subtitles=filename=/abs/captions.ass:fontsdir=/abs/fonts` to the end of the vertical filtergraph. Ship `Anton-Regular.ttf` in `fonts/` with the project so rendering doesn't depend on system fonts.
- **Placement:** put the captions on the seam between the facecam and the gameplay (y ≈ 672) when the split layout is used. Use y ≈ 1350 for the fallback layout.
- **Profanity:** mask a small word list in the captions (`F**K`) and in the first 3 s of the title and hook.
- **Done when:** the table test shows every chunk has ≤ 3 words and breaks on pauses and punctuation; one rendered Short has captions that match the speech within ±100 ms (checked on frames); and the Short starts on a sentence boundary.

### 3.2 Dynamic 9:16 facecam split

**Detection order:** a per-streamer preset first, then YuNet auto-detection, then the fallback layout.

```python
FACECAM_PRESETS = {"IShowSpeed": (0, 410, 400, 300)}  # x, y, w, h in 1920x1080; measured from short_4

def detect_facecam(path, t0, dur, samples=6):
    import cv2, numpy as np
    det = cv2.FaceDetectorYN.create("models/face_detection_yunet_2023mar.onnx", "", (960, 540), 0.7)
    cap, boxes = cv2.VideoCapture(path), []
    for k in range(samples):
        cap.set(cv2.CAP_PROP_POS_MSEC, (t0 + dur * (k + 0.5) / samples) * 1000)
        ok, frame = cap.read()
        if not ok:
            continue
        _, faces = det.detect(cv2.resize(frame, (960, 540)))
        if faces is not None:
            best = max(faces, key=lambda f: f[14])          # column 14 = confidence
            boxes.append(best[:4] * 2)                      # back to 1920x1080
    if len(boxes) < 0.7 * samples:
        return None
    b = np.array(boxes); med = np.median(b, axis=0)
    if b[:, :2].std(axis=0).max() > 0.15 * med[2]:          # moving face = in-game NPC, not a webcam overlay
        return None
    cx, cy, fw = med[0] + med[2] / 2, med[1] + med[3] / 2, med[2]
    cw = min(1920, 3.2 * fw); ch = cw / (1080 / 672)
    x = int(min(max(0, cx - cw / 2), 1920 - cw)); y = int(min(max(0, cy - ch / 2), 1080 - ch))
    return x, y, int(cw), int(ch)
```

The stability check is important for GTA 6: the game is full of NPC faces. A webcam overlay stays in a fixed position, and in-game faces don't.

**Filtergraph** (facecam on the top 35%, gameplay on the bottom 65%). The gameplay crop is `1080 × 1080/1248 ≈ 934` px wide. Move `gx` so the crop doesn't include the facecam:

```
[0:v]split=2[c][g];
[c]crop={cw}:{ch}:{cx}:{cy},scale=1080:672:force_original_aspect_ratio=increase,crop=1080:672[top];
[g]crop=934:1080:{gx}:0,scale=1080:1248[bot];
[top][bot]vstack=inputs=2,subtitles=...[outv]
```

- **"Dynamic"** should mean deciding per clip, not per frame. If detection fails on any third of the clip (the streamer turned the camera off or moved it), use the fallback layout for the **whole** clip. Switching layouts mid-clip is jarring.
- **Fallback layout:** the existing blur background with the cheaper blur (`scale=270:480,boxblur=10:2,scale=1080:1920`).
- Store the layout in a new `queue_jobs.layout` column so insights can compare retention between layouts.
- **Done when:** a Speed VOD uses the preset, an unknown streamer with a webcam is auto-detected, and a gameplay-only VOD falls back cleanly. `detect_facecam` should take under 3 s per clip on this machine.

### 3.3 Surgical Demucs vocal isolation

**Rule: check cheaply first, run Demucs only when needed, and apply the result only where there is music.**

1. **Music check on the original mix.** Use PANNs CNN14 (`panns_inference`, PyTorch, which you need for Demucs anyway; about 300 MB RAM) at 1 s steps. Look up the label with `labels.index("Music")`, not a hard-coded index. If no 2 consecutive seconds score above 0.3, **ship the original audio** with no Demucs artifacts.
2. **When music is found:** run Demucs on the cut clip only (≤ 60 s):
   ```bash
   python -m demucs.separate -n htdemucs --two-stems vocals -d cpu -j 1 --segment 7 -o sep/ clip.wav
   ```
   Install the CPU-only build of torch (`pip install torch --index-url https://download.pytorch.org/whl/cpu`) to save disk. Expect roughly 1–3 minutes per clip on 1 vCPU and about 1–1.5 GB of RAM, so run only one at a time.
3. **Re-run PANNs on `no_vocals.wav`** to get accurate music windows (the voice no longer masks the music). Merge gaps shorter than 1 s.
4. **Remix.** Keep the vocals at full volume and turn down the background stem only inside the music windows. This keeps game sound effects everywhere else.
   ```
   -i vocals.wav -i no_vocals.wav -filter_complex
   "[1:a]volume='if(between(t,12.0,19.5)+between(t,31.0,40.0),0.06,1)':eval=frame[bg];
    [0:a][bg]amix=inputs=2:normalize=0,loudnorm=I=-14:TP=-1.5:LRA=11[a]"
   ```
5. **Avoid music first:** when there are more candidate clips than Shorts needed, rank clips that contain music lower before you ever run Demucs.

- **Validating it:** the Data API does not report Content ID claims for normal channels. Upload a few processed clips as **private**, and check Studio → Content → **Checks / Copyright** before you rely on this.
- **Done when:** a clip with radio music shows no claim in Studio Checks, and a clip without music goes through untouched (`demucs_applied = false` is logged).

---

## 4. Manual actions for the channel owner

| # | Action | Where | Why | When |
|---|---|---|---|---|
| **M1** | Change the OAuth consent screen from **Testing** to **In production** | GCP Console → Google Auth Platform → Audience → *Publish app* | In Testing mode, refresh tokens expire after 7 days. The token from Nov 22 would fail around **Nov 29** with `invalid_grant`, and every queued upload would then fail. | **This week** |
| **M2** | Re-authorize with scopes `youtube.upload`, `youtube.force-ssl` (and `yt-analytics.readonly` if you want retention data) | First make `SCOPES` the same in `youtube_publisher.py`, `insights_feedback_loop.py`, `auth_setup.py` and `complete_auth.py`. Then delete `token.json` and run `auth_setup.py`. | Comments need `force-ssl` (B5). Insights asks for `youtube.readonly`, which the current token doesn't have. `force-ssl` also covers read access. | With the B5 code change |
| **M3** | Check that the API project's videos are really public | Open `https://youtu.be/K53ooDz8_Pc` in an incognito window. Check the audit status in GCP. | Videos uploaded through an **unaudited** API project created after July 2020 are locked to private. If yours are, submit the *YouTube API Services Audit and Quota Extension* form. | Today, 1 minute |
| **M4** | Turn on intermediate features (phone verification) | `youtube.com/verify`; Studio → Settings → Channel → *Feature eligibility* | `thumbnails.set` fails without it. `upload_thumbnail` returns `False` and nobody checks the result. | Before the next compilation |
| **M5** | Set the **Related video** on every Short to its stream's compilation | Studio → Content → Shorts → Details → *Related video* | This is the only clickable link from a Short to long-form. Links in Shorts descriptions haven't been clickable since 2023, and the Data API can't set this field. Do it once the compilation is live. | For each Short |
| **M6** | Pin the engagement comment by hand (optional) | Studio → Comments, or the mobile app | The Data API has no endpoint for pinning comments. | For each video |
| **M7** | Refresh `cookies.txt` with a **separate throwaway Google account** | Sign in from a private window, export the cookies, then close the window *without* signing out. `cookies.txt` is mode 0444, so `chmod u+w` before replacing it. | yt-dlp fails with "Sign in to confirm you're not a bot" or "cookies are no longer valid". Using the channel owner's account puts the channel at risk. | When the "Stream resolution failed" error appears |
| **M8** | `rm /tmp/yt_run_cookies.txt` now | Shell | The current copy is world-readable (0644). | **Now** |
| **M9** | Decide on compilation **#1** | Studio | If the current runner cycle queues a compilation before N1 is fixed, it goes live at 21:30 UTC without its thumbnail. Either fix N1 and restart before then, or upload `output/thumbnails/thumb_*` by hand. | Before 21:30 UTC today |
| **M10** | Set channel defaults: audience "Not made for kids", category Gaming, comments on | Studio → Settings → Channel / Upload defaults | The code sets `selfDeclaredMadeForKids=False` on each upload, but a channel-level default helps the videos you upload by hand. | Once |
| **M11** | Plan for monetization review | YPP application, ad settings ("automatic" mid-rolls) | Mid-rolls on 8+ minute videos need YPP. Clip compilations are reviewed under the **reused content** policy. Getting permission from the streamers, or adding commentary and editing, decides whether you are approved. | Before applying |
| **M12** | Put `web_service` behind Cloudflare Access, or stop the tunnel | Cloudflare Zero Trust | `POST /api/render` has no authentication and can max out the single CPU. | This week |
| **M13** | Run the three processes as systemd units with `Restart=always` (needs sudo) | `/etc/systemd/system/*.service` | Today they run in terminal shells, so a crash or reboot stops publishing without any alert. | This week |
| **M14** | Restart both daemons **on purpose** after each fix | Shell or systemd | Running processes keep the old code in memory. | After each change |

---

## 5. Suggested order of work

| Step | Change | Done when |
|---|---|---|
| 1 | N1 (thumbnail column), N2 (uuid IDs), N6 (keep the end of the clip), M8 | The table tests in §2.3 pass, and a queued compilation keeps its `thumbnail_path`. |
| 2 | N4 (new grid), N5 (Shorts after their compilation, per-stream URL), N3 (24 h interval, 2–3 Shorts per stream, backlog limit) | Simulated backlog of 60 jobs: no gap under 2.5 h, and every Short is scheduled after its compilation. |
| 3 | N7, N8, N11 (stage table, failure counter), N9 (insights writes to the database) | Killing the worker mid-upload leaves the job `needs_review` and never uploads it twice. A stream that always fails is skipped after 2 attempts. |
| 4 | B3 dense chat probing (still the main quality problem), B5 + M1/M2 | The top 10 peaks on a known VOD match YouTube's "most replayed" heatmap. |
| 5 | Step 0 (download each window once) | Each Short is encoded once, and render time is logged. |
| 6–8 | §3.1 captions, then §3.2 facecam split, then §3.3 Demucs | The "done when" criteria in each section. |
