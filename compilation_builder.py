"""
Long-Form Stream Compilation & Chapter Builder
Stitches multiple context-aligned clip highlights into a high-retention 8-15 minute
long-form YouTube video with:
1. Cold Open Teaser (first 5 seconds previews the craziest viral moment).
2. Broadcast-Style Lower-Third Cards (Moment #X and title displayed on-screen).
3. Accurate chapter timestamps, PTS normalization, and faststart moov atom.
"""

import json
import os
import re
import subprocess
from typing import Any, Dict, List, Optional
from chat_fetcher import format_seconds
from video_clipper import VideoClipper
from llm_clip_director import LLMClipDirector


def clean_reaction_token(token: str) -> str:
    """Clean raw emoji markup into actual emojis or readable text."""
    emoji_map = {
        'face_with_tears_of_joy': '😂',
        'loudly_crying_face': '😭',
        'skull': '💀',
        'fire': '🔥',
        'crying_face': '😢',
        'rolling_on_the_floor_laughing': '🤣',
        'smiling_face_with_heart_eyes': '😍',
        'clown_face': '🤡',
        'goat': '🐐',
        'grinning_face_with_sweat': '😅',
        'thinking_face': '🤔',
        'eyes': '👀',
        'face-green-smiling': '🟢',
        'face-blue-smiling': '🔵',
        'face-red-droopy-eyes': '🔴',
    }
    cleaned = token.strip()
    match = re.search(r'::?([a-zA-Z0-9_-]+)::?', cleaned)
    if match:
        name = match.group(1).lower()
        return emoji_map.get(name, '')
    return cleaned.upper()


class CompilationBuilder:
    def __init__(self, output_dir: str = "./output/compilations"):
        self.output_dir = output_dir
        os.makedirs(self.output_dir, exist_ok=True)
        self.clipper = VideoClipper(output_dir=os.path.join(self.output_dir, "temp_segments"))
        self.director = LLMClipDirector()

    def build_longform_compilation(
        self,
        stream_video_or_url: str,
        clips: List[Dict[str, Any]],
        video_title: str,
        channel_name: str,
        output_filename: str = "compilation_full.mp4",
        add_chapter_title_cards: bool = True,
        add_cold_open_teaser: bool = True
    ) -> Dict[str, Any]:
        """
        Takes ranked clip highlights, orders them chronologically, slices them with
        speech-awareness, adds broadcast lower-third cards and cold-open teaser,
        and concats them into a monetizable long-form video.
        """
        ordered_clips = sorted(clips, key=lambda c: c['clip_start_sec'])
        segment_files = []
        chapters = []
        cumulative_time = 0.0

        print(f"[*] Building high-retention compilation from {len(ordered_clips)} highlights...")

        # 1. Cold-Open Teaser (5s preview of the highest peak)
        if add_cold_open_teaser and ordered_clips:
            peak_clip = max(ordered_clips, key=lambda c: c.get('peak_rate_per_min', 0))
            teaser_start = max(0.0, peak_clip.get('peak_offset_sec', peak_clip['clip_start_sec']) - 2.0)
            teaser_raw_res = self.clipper.extract_clip(
                source_url_or_file=stream_video_or_url,
                start_sec=teaser_start,
                end_sec=teaser_start + 5.0,
                output_name="teaser_raw",
                reencode=True,
                snap_to_speech=False
            )
            raw_teaser_path = teaser_raw_res["path"]
            teaser_path = os.path.join(self.output_dir, "temp_segments", "teaser_hook.mp4")

            # Overlay teaser hook card
            teaser_vf = (
                "drawbox=x=0:y=0:w=iw:h=120:color=black@0.8:t=fill,"
                "drawtext=text='COMING UP IN THIS VIDEO...':fontcolor=yellow:fontsize=46:x=(w-text_w)/2:y=35"
            )
            t_cmd = [
                "ffmpeg", "-y", "-i", raw_teaser_path,
                "-vf", teaser_vf,
                "-c:v", "libx264", "-preset", "veryfast", "-crf", "22",
                "-force_key_frames", "expr:eq(t,0)",
                "-movflags", "+faststart",
                "-c:a", "aac", "-b:a", "128k",
                teaser_path
            ]
            t_res = subprocess.run(t_cmd, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            if t_res.returncode == 0 and os.path.exists(teaser_path) and os.path.getsize(teaser_path) > 1024:
                segment_files.append(teaser_path)
                chapters.append({
                    'timestamp_sec': 0.0,
                    'timestamp_str': "00:00",
                    'title': "Teaser: Stream Highlights Preview",
                    'original_stream_time': "Teaser",
                    'peak_velocity': peak_clip.get('peak_rate_per_min', 0)
                })
                cumulative_time += 5.0

        # 2. Extract raw speech-aligned segments first so LLM Director can title chapters & metadata cohesively
        raw_segments = []
        segment_summaries = []
        for idx, clip in enumerate(ordered_clips):
            seg_name = f"seg_{idx+1}_{int(clip['clip_start_sec'])}"
            print(f"  Extracting segment #{idx+1} ({clip['clip_start_str']} -> {clip['clip_end_str']})...")

            seg_res = self.clipper.extract_clip(
                source_url_or_file=stream_video_or_url,
                start_sec=clip['clip_start_sec'],
                end_sec=clip['clip_end_sec'],
                output_name=seg_name,
                reencode=True,
                snap_to_speech=True
            )
            words = seg_res.get("words", [])
            snippet = " ".join(w["word"] for w in words[:45])
            raw_segments.append({
                "idx": idx,
                "seg_name": seg_name,
                "clip": clip,
                "raw_seg_path": seg_res["path"],
                "duration": seg_res["duration_sec"],
            })
            segment_summaries.append({
                "index": idx + 1,
                "stream_time": clip.get('clip_start_str', ''),
                "reactions": [clean_reaction_token(t) for t in clip.get('top_reactions', [])[:3] if clean_reaction_token(t)],
                "transcript_snippet": snippet
            })

        # 2b. Single structured LLM call for long-form title, description, tags, thumbnail headline & chapter titles
        llm_plan = self.director.direct_longform_compilation(
            segment_summaries=segment_summaries,
            channel_name=channel_name,
            stream_title=video_title
        )
        print(f"  [LLMDirector Long-Form] Source={llm_plan['source']} | Title='{llm_plan['youtube_title']}'")

        # 2c. Burn broadcast lower-third title cards using LLM chapter titles
        for item in raw_segments:
            idx = item["idx"]
            seg_name = item["seg_name"]
            clip = item["clip"]
            raw_seg_path = item["raw_seg_path"]
            duration = item["duration"]

            chapter_title = llm_plan["chapter_titles"][idx]
            styled_seg_path = os.path.join(self.output_dir, "temp_segments", f"{seg_name}_styled.mp4")
            safe_title = re.sub(r'[^\x00-\x7F]+', '', chapter_title).replace("'", "").replace(":", "").replace("\\", "").replace("%", "%%").strip()

            lower_third_vf = (
                f"drawbox=x=60:y=h-160:w=660:h=95:color=black@0.75:t=fill:enable='between(t,0.3,4.3)',"
                f"drawtext=text='MOMENT #{idx+1}':fontcolor=yellow:fontsize=26:x=85:y=h-145:enable='between(t,0.3,4.3)',"
                f"drawtext=text='{safe_title[:32]}':fontcolor=white:fontsize=34:x=85:y=h-110:enable='between(t,0.3,4.3)'"
            )
            lt_cmd = [
                "ffmpeg", "-y", "-i", raw_seg_path,
                "-vf", lower_third_vf,
                "-c:v", "libx264", "-preset", "veryfast", "-crf", "22",
                "-force_key_frames", "expr:eq(t,0)",
                "-movflags", "+faststart",
                "-avoid_negative_ts", "make_zero",
                "-c:a", "aac", "-b:a", "128k",
                styled_seg_path
            ]
            res = subprocess.run(lt_cmd, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE, text=True)
            if res.returncode == 0 and os.path.exists(styled_seg_path):
                segment_files.append(styled_seg_path)
            else:
                segment_files.append(raw_seg_path)

            chapters.append({
                'timestamp_sec': cumulative_time,
                'timestamp_str': format_seconds(cumulative_time),
                'title': chapter_title,
                'original_stream_time': f"{clip['clip_start_str']} - {clip['clip_end_str']}",
                'peak_velocity': clip['peak_rate_per_min']
            })

            cumulative_time += duration

        # Concat segment files with ffmpeg concat demuxer
        concat_list_path = os.path.join(self.output_dir, "concat_list.txt")
        with open(concat_list_path, "w") as f:
            for sf in segment_files:
                f.write(f"file '{os.path.abspath(sf)}'\n")

        final_output_path = os.path.join(self.output_dir, output_filename)

        # Concat with explicit timestamp normalization and faststart moov atom
        copy_cmd = [
            "ffmpeg", "-y",
            "-f", "concat",
            "-safe", "0",
            "-i", concat_list_path,
            "-c", "copy",
            "-movflags", "+faststart",
            "-fflags", "+genpts",
            final_output_path
        ]

        print(f"[*] Concatenating {len(segment_files)} segments into final long-form video...")
        res = subprocess.run(copy_cmd, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE, text=True)
        if res.returncode != 0:
            print("  Note: stream copy concat had codec variation, falling back to fast re-encode...")
            fallback_cmd = [
                "ffmpeg", "-y",
                "-f", "concat",
                "-safe", "0",
                "-i", concat_list_path,
                "-c:v", "libx264",
                "-preset", "veryfast",
                "-crf", "22",
                "-g", "60",
                "-keyint_min", "60",
                "-c:a", "aac",
                "-b:a", "160k",
                "-movflags", "+faststart",
                final_output_path
            ]
            subprocess.run(fallback_cmd, check=True)

        # Build YouTube Description formatted chapters block
        chapter_lines = ["\nTIMESTAMPS:"]
        for ch in chapters:
            chapter_lines.append(f"{ch['timestamp_str']} - {ch['title']}")

        chapters_block = "\n".join(chapter_lines)

        metadata = {
            'video_path': final_output_path,
            'duration_sec': cumulative_time,
            'duration_formatted': format_seconds(cumulative_time),
            'total_duration_sec': cumulative_time,
            'total_duration_str': format_seconds(cumulative_time),
            'num_moments': len(ordered_clips),
            'chapters': chapters,
            'chapters_text_block': chapters_block,
            'youtube_title': llm_plan['youtube_title'],
            'youtube_description': f"{llm_plan['description_intro']}\n{chapters_block}\n\nSubscribe for daily gaming stream moments!",
            'tags': llm_plan['tags'],
            'thumbnail_headline': llm_plan['thumbnail_headline']
        }

        # Save compilation metadata
        meta_path = os.path.join(self.output_dir, f"{os.path.splitext(output_filename)[0]}_metadata.json")
        with open(meta_path, "w") as f:
            json.dump(metadata, f, indent=2)

        print(f"[✓] Long-form compilation created: {final_output_path}")
        print(f"    Total Duration: {format_seconds(cumulative_time)}")
        print(f"    Total Chapters: {len(chapters)}")
        print(chapters_block)

        return metadata

    def build_from_prepared_clips(
        self,
        prepared_clips: List[Dict[str, Any]],
        video_title: str,
        channel_name: str,
        output_filename: str = "compilation_full.mp4",
        add_chapter_title_cards: bool = True,
        add_cold_open_teaser: bool = True
    ) -> Dict[str, Any]:
        """
        Single-pass compilation builder: reuses already-extracted local 16:9 trimmed clips,
        already-transcribed Whisper words, and already-directed metadata from the shared pass.
        Zero duplicate stream downloads and zero duplicate Whisper transcriptions.
        """
        ordered = sorted(prepared_clips, key=lambda p: p['orig_clip']['clip_start_sec'])
        segment_files = []
        chapters = []
        cumulative_time = 0.0

        print(f"[*] Building compilation from {len(ordered)} pre-extracted, pre-transcribed clips (single-pass)...")

        # 1. Cold-Open Hook Montage Teaser (top 4-5 multimodal hooks ~12-15s, or 5s single fallback)
        if add_cold_open_teaser and ordered:
            teaser_path = os.path.join(self.output_dir, "temp_segments", "teaser_hook.mp4")
            teaser_vf = (
                "drawbox=x=0:y=0:w=iw:h=120:color=black@0.8:t=fill,"
                "drawtext=text='COMING UP IN THIS VIDEO...':fontcolor=yellow:fontsize=46:x=(w-text_w)/2:y=35"
            )
            hook_items = [p for p in ordered if p.get('hook_path') and os.path.exists(p['hook_path'])]
            if hook_items:
                top_hooks = sorted(
                    hook_items,
                    key=lambda p: (p.get('plan', {}).get('clip_worthiness_score', 7.0), p['orig_clip'].get('composite_score', 0.0)),
                    reverse=True
                )[:5]
                teaser_concat = os.path.join(self.output_dir, "temp_segments", "teaser_hooks_concat.txt")
                with open(teaser_concat, "w") as tf:
                    for hi in top_hooks:
                        tf.write(f"file '{os.path.abspath(hi['hook_path'])}'\n")
                t_cmd = [
                    "ffmpeg", "-y", "-f", "concat", "-safe", "0", "-i", teaser_concat,
                    "-vf", teaser_vf,
                    "-c:v", "libx264", "-preset", "veryfast", "-crf", "22",
                    "-force_key_frames", "expr:eq(t,0)",
                    "-movflags", "+faststart",
                    "-c:a", "aac", "-b:a", "128k",
                    teaser_path
                ]
                teaser_dur = sum(
                    max(1.5, hi['hook_meta']['hook_end_sec'] - hi['hook_meta']['hook_start_sec'])
                    if hi.get('hook_meta') else 3.0
                    for hi in top_hooks
                )
            else:
                peak_item = max(ordered, key=lambda p: p['orig_clip'].get('peak_rate_per_min', 0))
                teaser_src = peak_item['trimmed_path']
                teaser_dur = min(5.0, max(1.0, peak_item['duration_sec']))
                teaser_start = max(0.0, (peak_item['duration_sec'] / 2.0) - 2.5)
                t_cmd = [
                    "ffmpeg", "-y",
                    "-ss", str(teaser_start),
                    "-t", str(teaser_dur),
                    "-i", teaser_src,
                    "-vf", teaser_vf,
                    "-c:v", "libx264", "-preset", "veryfast", "-crf", "22",
                    "-force_key_frames", "expr:eq(t,0)",
                    "-movflags", "+faststart",
                    "-c:a", "aac", "-b:a", "128k",
                    teaser_path
                ]
            t_res = subprocess.run(t_cmd, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            if t_res.returncode == 0 and os.path.exists(teaser_path) and os.path.getsize(teaser_path) > 1024:
                segment_files.append(teaser_path)
                chapters.append({
                    'timestamp_sec': 0.0,
                    'timestamp_str': "00:00",
                    'title': "Teaser: Craziest Moments Coming Up",
                    'original_stream_time': "Teaser",
                    'peak_velocity': ordered[0]['orig_clip'].get('peak_rate_per_min', 0)
                })
                cumulative_time += teaser_dur

        # 2. Prepare segment summaries from already-transcribed words for cohesive long-form LLM packaging
        segment_summaries = []
        for idx, item in enumerate(ordered):
            clip = item['orig_clip']
            snippet = " ".join(w["word"] for w in item.get("words", [])[:45])
            segment_summaries.append({
                "index": idx + 1,
                "stream_time": clip.get('clip_start_str', ''),
                "reactions": [clean_reaction_token(t) for t in clip.get('top_reactions', [])[:3] if clean_reaction_token(t)],
                "transcript_snippet": snippet or item['plan'].get('overlay_badge_text', '')
            })

        llm_plan = self.director.direct_longform_compilation(
            segment_summaries=segment_summaries,
            channel_name=channel_name,
            stream_title=video_title
        )
        print(f"  [LLMDirector Long-Form] Source={llm_plan['source']} | Title='{llm_plan['youtube_title']}'")

        # 3. Burn broadcast lower-thirds onto local trimmed segments
        for idx, item in enumerate(ordered):
            clip = item['orig_clip']
            raw_seg_path = item['trimmed_path']
            duration = item['duration_sec']
            chapter_title = item['plan'].get('overlay_badge_text') or llm_plan['chapter_titles'][idx]

            if add_chapter_title_cards:
                styled_seg_path = os.path.join(self.output_dir, "temp_segments", f"comp_seg_{idx+1}_styled.mp4")
                safe_title = re.sub(r'[^\x00-\x7F]+', '', chapter_title).replace("'", "").replace(":", "").replace("\\", "").replace("%", "%%").strip()
                lower_third_vf = (
                    f"drawbox=x=60:y=h-160:w=660:h=95:color=black@0.75:t=fill:enable='between(t,0.3,4.3)',"
                    f"drawtext=text='MOMENT #{idx+1}':fontcolor=yellow:fontsize=26:x=85:y=h-145:enable='between(t,0.3,4.3)',"
                    f"drawtext=text='{safe_title[:32]}':fontcolor=white:fontsize=34:x=85:y=h-110:enable='between(t,0.3,4.3)'"
                )
                lt_cmd = [
                    "ffmpeg", "-y", "-i", raw_seg_path,
                    "-vf", lower_third_vf,
                    "-c:v", "libx264", "-preset", "veryfast", "-crf", "22",
                    "-force_key_frames", "expr:eq(t,0)",
                    "-movflags", "+faststart",
                    "-avoid_negative_ts", "make_zero",
                    "-c:a", "aac", "-b:a", "128k",
                    styled_seg_path
                ]
                res = subprocess.run(lt_cmd, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE, text=True)
                if res.returncode == 0 and os.path.exists(styled_seg_path):
                    segment_files.append(styled_seg_path)
                else:
                    segment_files.append(raw_seg_path)
            else:
                segment_files.append(raw_seg_path)

            chapters.append({
                'timestamp_sec': cumulative_time,
                'timestamp_str': format_seconds(cumulative_time),
                'title': chapter_title,
                'original_stream_time': f"{clip['clip_start_str']} - {clip['clip_end_str']}",
                'peak_velocity': clip['peak_rate_per_min']
            })
            cumulative_time += duration

        # 4. Concat into final compilation
        concat_list_path = os.path.join(self.output_dir, "concat_list.txt")
        with open(concat_list_path, "w") as f:
            for sf in segment_files:
                f.write(f"file '{os.path.abspath(sf)}'\n")

        final_output_path = os.path.join(self.output_dir, output_filename)
        copy_cmd = [
            "ffmpeg", "-y", "-f", "concat", "-safe", "0", "-i", concat_list_path,
            "-c", "copy", "-movflags", "+faststart", "-fflags", "+genpts", final_output_path
        ]
        res = subprocess.run(copy_cmd, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE, text=True)
        if res.returncode != 0:
            fallback_cmd = [
                "ffmpeg", "-y", "-f", "concat", "-safe", "0", "-i", concat_list_path,
                "-c:v", "libx264", "-preset", "veryfast", "-crf", "22",
                "-g", "60", "-keyint_min", "60", "-c:a", "aac", "-b:a", "160k",
                "-movflags", "+faststart", final_output_path
            ]
            subprocess.run(fallback_cmd, check=True)

        chapter_lines = ["\nTIMESTAMPS:"]
        for ch in chapters:
            chapter_lines.append(f"{ch['timestamp_str']} - {ch['title']}")
        chapters_block = "\n".join(chapter_lines)

        metadata = {
            'video_path': final_output_path,
            'duration_sec': cumulative_time,
            'duration_formatted': format_seconds(cumulative_time),
            'total_duration_sec': cumulative_time,
            'total_duration_str': format_seconds(cumulative_time),
            'num_moments': len(ordered),
            'chapters': chapters,
            'chapters_text_block': chapters_block,
            'youtube_title': llm_plan['youtube_title'],
            'youtube_description': f"{llm_plan['description_intro']}\n{chapters_block}\n\nSubscribe for daily gaming stream moments!",
            'tags': llm_plan['tags'],
            'thumbnail_headline': llm_plan['thumbnail_headline']
        }

        meta_path = os.path.join(self.output_dir, f"{os.path.splitext(output_filename)[0]}_metadata.json")
        with open(meta_path, "w") as f:
            json.dump(metadata, f, indent=2)

        print(f"[✓] Single-pass compilation created: {final_output_path} ({format_seconds(cumulative_time)})")
        return metadata
