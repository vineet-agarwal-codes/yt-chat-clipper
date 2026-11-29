# Automated YouTube Gaming Stream Clipper Pipeline
## Comprehensive System Strategy & Technical Specification for Review
**Prepared for Review by:** Neon Model  
**Date:** November 23, 2026  
**Channel Focus:** High-Growth Gaming Streams (Specialized in GTA 6 / Top Streamers)  
**Channel ID:** `UCxhpfsns0NVNmYKeGA6lRjA` (*Gaming Stream Highlights*)

---

## 1. Executive Summary & Core Business Model

The objective of this pipeline is to build a **fully autonomous, self-healing, 24/7 video clipping, packaging, and publishing business** targeting high-traffic gaming livestreams. 

### The Funnel Model
```
┌────────────────────────────────────────────────────────────────────────┐
│                    TOP OF FUNNEL: YOUTUBE SHORTS                       │
│  • 4 to 5 vertical 9:16 Shorts per stream                              │
│  • High-tempo hooks + opinion banners + visual CTAs                    │
│  • Hard-cut punchlines for >100% Average Percentage Viewed (APV)       │
│  • Objective: Rapid algorithmic subscriber acquisition & audience seed │
└──────────────────────────────────┬─────────────────────────────────────┘
                                   │ Funneled via Related Video & End CTA
                                   ▼
┌────────────────────────────────────────────────────────────────────────┐
│                BOTTOM OF FUNNEL: LONG-FORM COMPILATIONS                │
│  • Strictly >= 8 minutes (10 to 14 minute target duration)             │
│  • Full mid-roll ad placement eligibility                              │
│  • Timestamped video chapters for watch time optimization              │
│  • Objective: Core ad revenue monetization & sustained watch time      │
└────────────────────────────────────────────────────────────────────────┘
```

---

## 2. End-to-End Technical Architecture

```mermaid
flowchart TD
    subgraph Ingestion["1. Discovery & Tail-Probe"]
        D1["Multi-Query Sweep<br/>(IShowSpeed, Kai, xQc, Ludwig)"] --> D2["De-duplication Check<br/>(processed_gta6_streams.json)"]
        D2 --> D3["Chat Tail-Probe<br/>(Continuation playerOffsetMs: 999999999)"]
        D3 --> D4["50-Probe Full Timeline Sampling<br/>(0% to 100% of duration)"]
    end

    subgraph Analysis["2. Signal Detection & Packaging"]
        D4 --> A1["Chat Velocity Calculation<br/>(msg/min in 60s windows)"]
        A1 --> A2["Strict Non-Maximum Suppression<br/>(>=60s minimum gap filter)"]
        A2 --> A3["Chronological Long-Form Bundling<br/>(Guaranteed >= 480s / 8 min)"]
        A2 --> A4["Top 5 Peak Extraction for Shorts<br/>(4:1 asymmetric windowing: 45s+15s)"]
    end

    subgraph Assembly["3. Video Assembly & Encoding"]
        A3 --> V1["FFmpeg Stream Demux / Fast Re-encode<br/>Output: Long-Form Compilations"]
        A4 --> V2["FFmpeg 9:16 Vertical Engine<br/>• Blurred background (boxblur=25:5)<br/>• Upper-third opinion banner<br/>• Bottom CTA overlay in final 4s<br/>• QuickTime compat (yuv420p + faststart)"]
    end

    subgraph Governance["4. Global Channel Velocity Governor"]
        V1 --> G1["Global Queue (upload_queue.json)"]
        V2 --> G1
        G1 --> G2{"Channel Safety Guardrails:<br/>• Max 4 Shorts / 24h<br/>• Min 2.5h spacing<br/>• Max 5 API uploads / 24h"}
        G2 -->|Safe Slot Found| G3["YouTube API (videos.insert)<br/>• Long-form: notifySubscribers=True<br/>• Shorts: notifySubscribers=False<br/>• Auto-pin engagement comment"]
        G2 -->|Quota / Spacing Conflict| G4["Automated Calendar Overflow<br/>(Shift to next open prime slot)"]
    end

    subgraph Feedback["5. Active Learning Loop"]
        G3 --> F1["insights_feedback_loop.py<br/>(Query views, likes, comments)"]
        F1 --> F2["Correlate Retention with Chat Emotes<br/>(WTF, KEKW, LUL, SPEED, etc.)"]
        F2 --> A1
    end
```

---

## 3. Detailed Component Breakdown

### Step 1: Discovery & Zero-Bias Timeline Ingestion
* **Target Queries:** Rotating sweep across high-velocity keywords: `GTA 6 stream`, `IShowSpeed GTA 6`, `Kai Cenat GTA 6 stream`, `xQc GTA 6 stream`, `Ludwig GTA 6 stream`.
* **Instant Duration Probing:** Before downloading or parsing, the system sends an exploratory continuation request with `playerOffsetMs: '999999999'` to YouTube's `get_live_chat_replay` endpoint. YouTube returns the final replay action containing the exact broadcast length (e.g., 85,283s = 23.69 hours) with zero authentication or quota cost.
* **Uniform 50-Probe Timeline Sampling:** Eliminates early-stream sampling bias. 50 distinct checkpoints are distributed uniformly from second 0 to the final second of the stream. Each probe samples chat density to construct a true, full-broadcast velocity profile.

### Step 2: Signal Filtering & Peak Boundary Selection
* **Velocity Metrics:** Computes message velocity ($V = \text{msgs}/\text{min}$) and reaction density.
* **Strict Non-Maximum Suppression (NMS):** To prevent adjacent overlapping clips, candidate peaks are sorted by velocity. For every selected peak, any competing peak within $\pm 60\text{ seconds}$ is strictly suppressed.
* **Asymmetric 4:1 Narrative Windowing:** Rather than cutting symmetrically around a chat spike, the pipeline extracts **45 seconds before the peak** (narrative buildup/context) and **15 seconds after the peak** (streamer reaction/punchline), accounting for stream broadcast latency and user typing lag.

### Step 3: Long-Form Packaging ($\ge 8$ Minutes for Mid-Rolls)
* **Monetization Threshold:** Clips are chronologically bundled into compilations with a hard floor of $\ge 480\text{ seconds}$ (8 minutes, targeting 10–14 minutes). If a single stream produces 25 peaks, it is split into Part 1 (e.g. 10:38) and Part 2 (e.g. 13:32).
* **High-Pacing Assembly:** Compilations start immediately with high-energy action (zero static splash screens or logo intros).
* **Automated Video Chapters:** The compilation builder automatically writes timestamped video chapters in the YouTube description (e.g. `00:00 - Intro`, `01:15 - He Lost It`, etc.), which YouTube converts into interactive chapter markers on the player scrub bar.

### Step 4: Vertical Shorts Assembly & Retention Engineering
* **Visual Formatting (9:16):**
  - Horizontal 16:9 gameplay is duplicated into two layers.
  - Background: Scaled to 1080x1920 with heavy box blur (`boxblur=25:5`).
  - Foreground: Centered at full width (1080px) with original aspect ratio.
* **Opinion-Sparking Top Banners:**
  - Placed in the upper third ($y=240$) with dark semi-transparent backing.
  - Dynamic copy derived from chat sentiment (e.g. `"GTA 6 Chat Went CRAZY! (SPEED)"`, `"Rate This Reaction 1-10! 👇"`, `"Bro Was NOT Ready For This 💀"`).
* **End-Screen Visual CTA:**
  - In the final 4 seconds, a high-contrast yellow call-to-action is rendered: `"Watch Full 10-Min Video Below 👇"` pointing directly to the Related Video link.
* **Pacing & Loop Retention:** Video hard-cuts immediately after the reaction with zero fade-out or outro padding to encourage instant loop replays (>100% APV).
* **NLE & Apple QuickTime Compatibility:**
  - Encoded strictly with `-profile:v high -level 4.2 -pix_fmt yuv420p -c:a aac -b:a 192k -movflags +faststart` to guarantee seamless playback across macOS QuickTime, iOS, Premiere Pro, and Final Cut.

### Step 5: Global Channel Velocity Governor & Scheduling
To prevent spam penalties, 0-view throttling, and API exhaustion across multiple streams:
* **Global Daily Shorts Ceiling:** Strictly $\le 4$ Shorts published per rolling 24-hour cycle across the entire channel.
* **Spacing Guardrail:** Strictly $\ge 2.5\text{ hours}$ between any two video uploads.
* **API Quota Management:** Default YouTube Data API v3 limit is 10,000 units/day (`videos.insert` consumes 1,600 units). The governor enforces a hard cap of $\le 5$ API uploads per rolling 24 hours ($5 \times 1,600 = 8,000$ units), preserving a 2,000-unit emergency buffer.
* **Notification Protection:**
  - Long-form videos upload with `notifySubscribers=True`.
  - All Shorts upload with `notifySubscribers=False` to preserve YouTube's 3-notification daily limit.
* **Automated Discussion Pin:** Posts and pins an engagement-sparking discussion question via API immediately upon Short publication.
* **Cross-Stream Slot Management:** When a new stream is processed, the governor scans pending slots from older streams and automatically schedules the new videos into the next open calendar slots (e.g. tomorrow afternoon) without collisions.

### Step 6: Insights Feedback Engine
* [insights_feedback_loop.py](file:///home/ubuntu/.gemini/antigravity-cli/scratch/yt-chat-clipper/insights_feedback_loop.py) runs on a recurring schedule to query the YouTube Data API for view count, like count, and comment count across all published videos.
* Correlates performance against the chat keywords and emotes present in each clip.
* Updates the scoring matrix in [analyzer.py](file:///home/ubuntu/.gemini/antigravity-cli/scratch/yt-chat-clipper/analyzer.py) to prioritize clip archetypes that achieve higher view-through rates.

### Step 7: Web Studio Dashboard
* Built with FastAPI and served locally on port 8000, exposed globally via Cloudflare Tunnel.
* Features interactive Chart.js velocity graphs, in-browser MP4 video streaming with HTTP 206 partial-range seeking, and real-time pipeline status tracking.

---

## 4. Current Channel Upload Portfolio (Live Proof of Execution)

| Video Title | Type | Duration | YouTube URL |
| :--- | :---: | :---: | :--- |
| **IShowSpeed PLAYING GTA 6 (Part 1)** | Long-Form | **10:38** | [Watch on YouTube](https://youtu.be/c1vs8AJFJ70) |
| **IShowSpeed PLAYING GTA 6 (Part 2)** | Long-Form | **13:32** | [Watch on YouTube](https://youtu.be/dAiQFRtwhUo) |
| **Short #1: GTA 6 Chat Went CRAZY! (SPEED)** | Short | **00:45** | [Watch on YouTube](https://youtu.be/khI4H53_Zfg) |
| **Short #2: IShowSpeed Completely Lost It! 😭** | Short | **00:45** | [Watch on YouTube](https://youtu.be/tAtVJG8k-vQ) |
| **Short #3: Rate This Reaction 1-10! 👇** | Short | **00:45** | [Watch on YouTube](https://youtu.be/i4lTy_1nw9I) |
| **Short #4: Bro Was NOT Ready For This 💀** | Short | **00:45** | [Watch on YouTube](https://youtu.be/K53ooDz8_Pc) |
| **Short #5: GTA 6 Chat Went CRAZY! #Shorts** | Short | **00:45** | Scheduled via Governor |

---

## 5. Areas for Neon Model Review & Strategic Questions

We request Neon Model's evaluation, critique, and improvement proposals on the following specific areas:

### Question 1: Audio Copyright & Content ID Defense Layer
* **Context:** In our recent 24-hour stream run, Part 2 received a territorial Content ID claim on Belarus (BY) and Russia (RU) due to in-game radio music. While there is no channel strike and the video remains 100% public in 190+ countries, commercial music threatens ad monetization share.
* **Options Under Consideration:**
  - *Option A:* Integrate an automated pre-upload stem-separation layer (e.g. Meta's open-source `Demucs` or `Spleeter`) to isolate the streamer's voice and mute the background music stem whenever commercial music is detected.
  - *Option B:* Use acoustic fingerprinting (`Chromaprint` / AcoustID) to flag music and duck game audio by -12dB or replace it with royalty-free lo-fi beats.
  - *Option C:* Rely on YouTube Studio's post-upload cloud "Erase Song" feature.
* **Neon Feedback Requested:** What is the most cost-effective and computationally viable audio pipeline to make gaming compilations 100% Content ID proof without degrading comedic timing?

### Question 2: Two-Stage LLM Funnel vs. Deterministic Signal Detection
* **Context:** Currently, peak detection is 100% deterministic (chat velocity + emote density + Non-Maximum Suppression).
* **Neon's Initial Proposal:** Neon previously recommended a 2-stage LLM funnel (Stage 1: fast text STT on candidate windows $\rightarrow$ Stage 2: multimodal verification at 0.5–1 FPS for the top 15%).
* **Neon Feedback Requested:** At our current volume (processing 1 stream every 8–12 hours), does adding an STT filter (`faster-whisper`) significantly improve retention over chat velocity alone, or does chat velocity already capture 90%+ of viral streamer moments? What is the recommended cutoff threshold?

### Question 3: Long-Form Packaging Archetypes
* **Context:** Currently, we package long-form compilations chronologically (Part 1 = Hours 0–11, Part 2 = Hours 11–23).
* **Alternative:** Thematic grouping (e.g. *"Every Time IShowSpeed Rage Quit in GTA 6"*, *"Funniest Cop Chases"*).
* **Neon Feedback Requested:** How do thematic compilations compare to chronological highlights in terms of Long-Form Click-Through Rate (CTR) and Average View Duration (AVD)? Is it worth clustering clips by chat sentiment tags before assembling the compilation?

### Question 4: Upload Cadence & Scheduling Strategy
* **Context:** Our Global Velocity Governor currently enforces max 4 Shorts/day spaced $\ge 2.5\text{ hours}$ apart, with 1 daily long-form video.
* **Neon Feedback Requested:** Are there specific daily release windows (e.g., peak US gaming hours: 16:00 to 22:00 EST / 21:00 to 03:00 UTC) that yield demonstrably higher seed impression velocity for new channels compared to uniform 24-hour spacing?
