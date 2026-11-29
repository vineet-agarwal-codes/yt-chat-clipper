"""
Automated YouTube Studio "Related Video" Linker via Playwright
Enables 100% automated linking of 9:16 Shorts to 16:9 Long-Form Compilations
using an authenticated Playwright session state.
"""

import os
import sys
import time

from playwright.sync_api import sync_playwright

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
STATE_FILE = os.path.join(BASE_DIR, "studio_state.json")
SCREENSHOT_DIR = os.path.join(BASE_DIR, "output/studio_screenshots")
os.makedirs(SCREENSHOT_DIR, exist_ok=True)


def link_related_video(
    short_video_id: str,
    compilation_keyword: str = "IShowSpeed PLAYING GTA 6 (Part 2)"
) -> bool:
    """
    Automates setting the 'Related video' field in YouTube Studio for a published Short.
    """
    if not os.path.exists(STATE_FILE):
        print(f"❌ Playwright studio state file not found: {STATE_FILE}")
        return False

    edit_url = f"https://studio.youtube.com/video/{short_video_id}/edit"
    print(f"\n🌐 [Studio Automation] Opening Short editor: {edit_url}")

    with sync_playwright() as p:
        browser = p.chromium.launch(
            headless=True,
            args=["--no-sandbox", "--disable-dev-shm-usage", "--disable-gpu"]
        )
        context = browser.new_context(
            storage_state=STATE_FILE,
            viewport={"width": 1440, "height": 900},
            user_agent="Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
        )
        page = context.new_page()

        try:
            page.goto(edit_url, wait_until="networkidle", timeout=30000)

            # Check if session redirected to sign-in
            if "accounts.google.com" in page.url:
                print("❌ Session expired. Redirected to Google sign-in.")
                return False

            # Check if unsupported browser banner appeared and dismiss if so
            skip_btn = page.locator("text=SKIP TO YOUTUBE STUDIO, text=Skip to YouTube Studio, #dismiss-button")
            if skip_btn.count() > 0 and skip_btn.first.is_visible():
                skip_btn.first.click()
                page.wait_for_timeout(3000)

            page.wait_for_selector("#linked-video-editor-link", timeout=15000)
            current_link = page.locator("#linked-video-editor-link").inner_text().replace("\n", " | ")
            print(f"ℹ️ Current Related Video status: {current_link}")

            # Check if already linked to the target compilation
            if compilation_keyword in current_link:
                print("✅ Related video is ALREADY linked to this compilation. Skipping.")
                return True

            print("🖱️ Clicking #linked-video-editor-link...")
            page.click("#linked-video-editor-link")
            page.wait_for_timeout(2000)

            print(f"🎯 Selecting compilation matching '{compilation_keyword}' in picker dialog...")
            card = page.locator(f"ytcp-entity-card[aria-label*='{compilation_keyword}']").first
            if not card.is_visible():
                # Fallback to searching if not in top list
                search_input = page.locator("ytcp-dialog input[type='text'], input[placeholder*='Search']").last
                if search_input.is_visible():
                    search_input.fill(compilation_keyword)
                    page.wait_for_timeout(1500)
                    card = page.locator("ytcp-entity-card").first

            if not card.is_visible():
                print(f"⚠️ Could not find compilation card matching '{compilation_keyword}'")
                page.screenshot(path=os.path.join(SCREENSHOT_DIR, f"{short_video_id}_card_missing.png"))
                return False

            card.evaluate("el => el.click()")
            page.wait_for_timeout(2000)

            # Click Save button
            save_btn = page.locator("ytcp-button#save")
            save_btn.evaluate("el => el.click()")
            page.wait_for_timeout(3000)

            # Confirm update
            updated_text = page.locator("#linked-video-editor-link").inner_text().replace("\n", " | ")
            print(f"🎉 Updated Related Video: {updated_text}")

            screenshot_path = os.path.join(SCREENSHOT_DIR, f"{short_video_id}_linked.png")
            page.screenshot(path=screenshot_path)
            print(f"📸 Screenshot saved: {screenshot_path}")
            return True

        except Exception as e:
            print(f"❌ Error linking Short {short_video_id}: {e}")
            page.screenshot(path=os.path.join(SCREENSHOT_DIR, f"{short_video_id}_error.png"))
            return False
        finally:
            context.close()
            browser.close()


def link_all_existing_shorts():
    shorts = [
        ("tAtVJG8k-vQ", "IShowSpeed Completely Lost It in GTA 6!"),
        ("i4lTy_1nw9I", "Rate This Reaction 1-10!"),
        ("K53ooDz8_Pc", "Bro Was NOT Ready For This in GTA 6"),
        ("khI4H53_Zfg", "GTA 6 Chat Went CRAZY!")
    ]
    compilation_target = "IShowSpeed PLAYING GTA 6 (Part 2)"

    print("=" * 70)
    print("🚀 BATCH LINKING RELATED VIDEOS ON ALL PUBLISHED SHORTS")
    print(f"Target Anchor: {compilation_target}")
    print("=" * 70)

    results = {}
    for vid, title in shorts:
        print(f"\nProcessing Short: {vid} ('{title}')...")
        ok = link_related_video(vid, compilation_target)
        results[vid] = ok
        time.sleep(2)

    print("\n" + "=" * 70)
    print("📊 BATCH LINKING RESULTS:")
    for vid, ok in results.items():
        status = "✅ Linked" if ok else "❌ Failed"
        print(f" - {vid}: {status}")
    print("=" * 70)


if __name__ == "__main__":
    if len(sys.argv) > 1:
        s_id = sys.argv[1]
        kw = sys.argv[2] if len(sys.argv) > 2 else "IShowSpeed PLAYING GTA 6 (Part 2)"
        link_related_video(s_id, kw)
    else:
        link_all_existing_shorts()
