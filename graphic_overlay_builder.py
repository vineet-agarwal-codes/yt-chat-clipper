"""
High-Resolution Graphic Overlay & Badge Builder (PIL-based)
Replaces primitive FFmpeg drawtext with professional, modern YouTube graphic design:
1. Ultra-clean typography using Bricolage Grotesque ExtraBold.
2. Auto-wrapping text so titles NEVER get cut off or truncated.
3. Complete emoji / special character sanitization (eliminates '' and tofu boxes).
4. Modern rounded-corner pill cards with subtle border accents and drop shadows.
5. High-contrast persistent CTA buttons that appear cleanly across all frames and thumbnails.
"""

import os
import re
import textwrap
from typing import Optional, Tuple
from PIL import Image, ImageDraw, ImageFont

FONT_BOLD = "/home/ubuntu/.local/share/fonts/mise_bold.ttf"
FONT_MEDIUM = "/home/ubuntu/.local/share/fonts/mise_medium.ttf"


def sanitize_text_for_graphics(text: str) -> str:
    """
    Strips raw emojis or replaces common emote tokens with readable text,
    guaranteeing zero '' or missing glyph boxes.
    """
    # Replace common stream emojis with clean text if desired or strip
    t = text.replace("💀", "").replace("😭", "").replace("😂", "").replace("🔥", "")
    t = t.replace("🚗", "").replace("💥", "").replace("👇", "").replace("🟢", "").replace("🔵", "")
    # Remove any remaining non-ASCII or unprintable chars
    t = re.sub(r'[^\x20-\x7E]', '', t)
    # Clean up excess spaces
    t = re.sub(r'\s+', ' ', t).strip()
    return t


def create_hook_badge_png(
    title_text: str,
    output_png_path: str,
    max_canvas_width: int = 1000,
    accent_color: Tuple[int, int, int, int] = (255, 60, 60, 240)
) -> str:
    """
    Renders a top curiosity hook card as a transparent PNG.
    Auto-wraps long text across multiple balanced lines.
    """
    clean_text = sanitize_text_for_graphics(title_text).upper()
    if not clean_text:
        clean_text = "STREAM HIGHLIGHT"

    font_size = 44 if len(clean_text) < 40 else 38
    font = ImageFont.truetype(FONT_BOLD, font_size)

    # Wrap to ~26-28 characters per line to fit 1080p width comfortably
    wrap_width = 24 if font_size == 44 else 28
    lines = textwrap.wrap(clean_text, width=wrap_width)
    if not lines:
        lines = [clean_text]

    dummy = Image.new("RGBA", (1, 1))
    draw = ImageDraw.Draw(dummy)

    bboxes = [draw.textbbox((0, 0), line, font=font) for line in lines]
    max_line_w = max(b[2] - b[0] for b in bboxes)
    line_h = max(b[3] - b[1] for b in bboxes)
    line_spacing = 10
    total_text_h = len(lines) * line_h + (len(lines) - 1) * line_spacing

    pad_x = 36
    pad_y = 20
    card_w = min(max_canvas_width, max(360, max_line_w + pad_x * 2))
    card_h = total_text_h + pad_y * 2

    badge = Image.new("RGBA", (card_w, card_h), (0, 0, 0, 0))
    b_draw = ImageDraw.Draw(badge)

    # Outer pill card (dark charcoal translucent with accent outline)
    b_draw.rounded_rectangle(
        [(0, 0), (card_w, card_h)],
        radius=20,
        fill=(12, 14, 20, 220),
        outline=accent_color,
        width=3
    )

    curr_y = pad_y
    for line, bbox in zip(lines, bboxes):
        w = bbox[2] - bbox[0]
        x = (card_w - w) // 2
        # Drop shadow for readability against bright stream backgrounds
        b_draw.text((x + 2, curr_y + 2), line, font=font, fill=(0, 0, 0, 240))
        # Crisp white text
        b_draw.text((x, curr_y), line, font=font, fill=(255, 255, 255, 255))
        curr_y += line_h + line_spacing

    os.makedirs(os.path.dirname(os.path.abspath(output_png_path)), exist_ok=True)
    badge.save(output_png_path, "PNG")
    return output_png_path


def create_cta_button_png(
    text: str = "WATCH FULL 10-MIN VIDEO BELOW",
    output_png_path: str = "/tmp/cta_btn.png"
) -> str:
    """
    Renders a broadcast-style call-to-action pill button as a transparent PNG.
    High-contrast yellow background with bold black typography.
    """
    clean_text = sanitize_text_for_graphics(text).upper()
    font = ImageFont.truetype(FONT_BOLD, 36)

    dummy = Image.new("RGBA", (1, 1))
    draw = ImageDraw.Draw(dummy)
    bbox = draw.textbbox((0, 0), clean_text, font=font)
    text_w = bbox[2] - bbox[0]
    text_h = bbox[3] - bbox[1]

    pad_x = 32
    pad_y = 16
    btn_w = text_w + pad_x * 2
    btn_h = text_h + pad_y * 2

    btn = Image.new("RGBA", (btn_w, btn_h), (0, 0, 0, 0))
    b_draw = ImageDraw.Draw(btn)

    # High-contrast vibrant yellow pill button with black border
    b_draw.rounded_rectangle(
        [(0, 0), (btn_w, btn_h)],
        radius=btn_h // 2,
        fill=(255, 215, 0, 245),
        outline=(0, 0, 0, 255),
        width=3
    )

    # Centered bold black text
    x = pad_x
    y = pad_y - 2
    b_draw.text((x, y), clean_text, font=font, fill=(10, 10, 10, 255))

    os.makedirs(os.path.dirname(os.path.abspath(output_png_path)), exist_ok=True)
    btn.save(output_png_path, "PNG")
    return output_png_path
