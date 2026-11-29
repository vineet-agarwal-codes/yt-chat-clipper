"""
Automated High-CTR YouTube Thumbnail Generator
Generates eye-catching, high-contrast, saturated gaming thumbnails:
1. Extracts high-action keyframe from the peak reaction timestamp.
2. Applies color saturation (+30%) and contrast (+25%) enhancement.
3. Renders a cinematic dark border vignette.
4. Draws high-impact bold typography with dark drop-shadows and bright yellow/white accents.
5. Uploads directly to YouTube via thumbnails().set.
"""

import os
import subprocess
from typing import Optional
from PIL import Image, ImageDraw, ImageEnhance, ImageFont, ImageFilter
from googleapiclient.http import MediaFileUpload

FONT_PATH = "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf"
if not os.path.exists(FONT_PATH):
    FONT_PATH = "/usr/share/fonts/truetype/liberation/LiberationSans-Bold.ttf"


class ThumbnailGenerator:
    def __init__(self, output_dir: str = "output/thumbnails"):
        self.output_dir = output_dir
        os.makedirs(output_dir, exist_ok=True)

    def extract_keyframe(self, video_path: str, timestamp_sec: float = 15.0, output_path: Optional[str] = None) -> str:
        if not output_path:
            output_path = os.path.join(self.output_dir, f"frame_{int(timestamp_sec)}.jpg")
        cmd = [
            "ffmpeg", "-y",
            "-ss", str(timestamp_sec),
            "-i", video_path,
            "-vframes", "1",
            "-q:v", "2",
            output_path
        ]
        subprocess.run(cmd, check=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        return output_path

    def create_high_ctr_thumbnail(
        self,
        source_frame_or_video: str,
        output_filename: str,
        headline: str = "HE LOST HIS MIND 💀",
        subtext: str = "GTA 6 CRAZIEST MOMENTS",
        timestamp_sec: float = 30.0
    ) -> str:
        """
        Builds a 1280x720 thumbnail with visual punch:
        - Enhanced saturation & contrast
        - Vignette lighting
        - Bold typography with drop shadow
        """
        output_path = os.path.join(self.output_dir, output_filename)
        if not output_path.lower().endswith(".jpg") and not output_path.lower().endswith(".jpeg"):
            output_path += ".jpg"

        # If a video was passed, extract keyframe first
        if source_frame_or_video.lower().endswith((".mp4", ".mkv", ".mov")):
            frame_path = self.extract_keyframe(source_frame_or_video, timestamp_sec=timestamp_sec)
        else:
            frame_path = source_frame_or_video

        img = Image.open(frame_path).convert("RGB")
        img = img.resize((1280, 720), Image.Resampling.LANCZOS)

        # 1. Image Enhancements (Saturation +30%, Contrast +25%)
        enhancer = ImageEnhance.Color(img)
        img = enhancer.enhance(1.35)
        enhancer = ImageEnhance.Contrast(img)
        img = enhancer.enhance(1.25)

        # 2. Add Dark Vignette / Shadow gradient to left and bottom for text readability
        overlay = Image.new("RGBA", (1280, 720), (0, 0, 0, 0))
        draw_ov = ImageDraw.Draw(overlay)

        # Left dark gradient box for text
        for x in range(700):
            alpha = int(180 * (1.0 - (x / 700.0)))
            draw_ov.line([(x, 0), (x, 720)], fill=(0, 0, 0, alpha))

        # Bottom subtle gradient
        for y in range(520, 720):
            alpha = int(140 * ((y - 520) / 200.0))
            draw_ov.line([(0, y), (1280, y)], fill=(0, 0, 0, alpha))

        img = Image.alpha_composite(img.convert("RGBA"), overlay).convert("RGB")

        # 3. Typography
        draw = ImageDraw.Draw(img)
        try:
            headline_font = ImageFont.truetype(FONT_PATH, 74)
            badge_font = ImageFont.truetype(FONT_PATH, 32)
        except Exception:
            headline_font = ImageFont.load_default()
            badge_font = ImageFont.load_default()

        # Sanitize non-ASCII emojis from PIL text to avoid missing glyph square boxes
        import re
        clean_headline = re.sub(r'[^\x00-\x7F]+', '', headline).strip()
        clean_subtext = re.sub(r'[^\x00-\x7F]+', '', subtext).strip()

        # Category Badge with dynamic width calculated from text bounding box
        badge_text = f" {clean_subtext.upper()} "
        badge_x, badge_y = 50, 70
        bbox = draw.textbbox((0, 0), badge_text, font=badge_font)
        badge_width = max(200, (bbox[2] - bbox[0]) + 30)
        badge_height = max(45, (bbox[3] - bbox[1]) + 22)
        draw.rectangle([badge_x, badge_y, badge_x + badge_width, badge_y + badge_height], fill=(220, 20, 60))  # Crimson Red
        draw.text((badge_x + 15, badge_y + 10), badge_text, font=badge_font, fill="white")

        # Main Punchy Headline (e.g. "HE COULD NOT BELIEVE THIS")
        words = clean_headline.split()
        lines = []
        cur_line = []
        for w in words:
            test_line = " ".join(cur_line + [w])
            if len(test_line) > 18 and cur_line:
                lines.append(" ".join(cur_line))
                cur_line = [w]
            else:
                cur_line.append(w)
        if cur_line:
            lines.append(" ".join(cur_line))

        text_y = 155
        for line in lines[:3]:
            text_x = 50
            # Draw thick black outline / drop shadow
            for dx, dy in [(-4, -4), (-4, 4), (4, -4), (4, 4), (-4, 0), (4, 0), (0, -4), (0, 4), (6, 6)]:
                draw.text((text_x + dx, text_y + dy), line, font=headline_font, fill=(0, 0, 0))
            # Bright Yellow Text for maximum contrast and eye-tracking
            draw.text((text_x, text_y), line, font=headline_font, fill=(255, 230, 0))
            text_y += 88

        # Quality indicator at bottom left
        callout_text = "FULL STREAM COMPILATION"
        c_bbox = draw.textbbox((0, 0), callout_text, font=badge_font)
        c_w = (c_bbox[2] - c_bbox[0]) + 30
        c_h = (c_bbox[3] - c_bbox[1]) + 22
        draw.rectangle([50, 620, 50 + c_w, 620 + c_h], fill=(0, 0, 0, 220))
        draw.text((65, 630), callout_text, font=badge_font, fill=(255, 215, 0))

        img.save(output_path, "JPEG", quality=92)
        print(f"🎨 Generated High-CTR Thumbnail: {output_path}")
        return output_path

    def upload_thumbnail(self, youtube_client, video_id: str, thumbnail_path: str) -> bool:
        """Uploads custom thumbnail to YouTube via Data API."""
        try:
            request = youtube_client.thumbnails().set(
                videoId=video_id,
                media_body=MediaFileUpload(thumbnail_path, mimetype="image/jpeg")
            )
            request.execute()
            print(f"✅ Successfully uploaded custom thumbnail for video {video_id}!")
            return True
        except Exception as e:
            print(f"⚠️ Could not set thumbnail via API (may require channel phone verification in YouTube Studio): {e}")
            return False
