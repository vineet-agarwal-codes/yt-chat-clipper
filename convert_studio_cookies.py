"""
Convert browser-exported JSON cookies into Playwright storageState format.
"""

import json
import os
import sys

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
INPUT_FILE = os.path.join(BASE_DIR, "studio_cookies.json")
OUTPUT_FILE = os.path.join(BASE_DIR, "studio_state.json")


def convert_cookies(input_path: str = INPUT_FILE, output_path: str = OUTPUT_FILE) -> bool:
    if not os.path.exists(input_path):
        print(f"❌ Input cookies file not found at: {input_path}")
        print("Please export cookies from studio.youtube.com as JSON and save them to studio_cookies.json.")
        return False

    with open(input_path, "r", encoding="utf-8") as f:
        raw_cookies = json.load(f)

    playwright_cookies = []
    for c in raw_cookies:
        p_cookie = {
            "name": c.get("name"),
            "value": c.get("value"),
            "domain": c.get("domain", ".youtube.com"),
            "path": c.get("path", "/"),
            "expires": c.get("expirationDate", -1),
            "httpOnly": c.get("httpOnly", False),
            "secure": c.get("secure", True),
            "sameSite": "Lax"
        }
        # Normalize sameSite
        ss = str(c.get("sameSite", "")).lower()
        if "strict" in ss:
            p_cookie["sameSite"] = "Strict"
        elif "none" in ss:
            p_cookie["sameSite"] = "None"
        else:
            p_cookie["sameSite"] = "Lax"

        playwright_cookies.append(p_cookie)

    state = {
        "cookies": playwright_cookies,
        "origins": []
    }

    with open(output_path, "w", encoding="utf-8") as f:
        json.dump(state, f, indent=2)

    # Secure file permissions (0600)
    os.chmod(output_path, 0o600)
    print(f"✅ Successfully created Playwright session state: {output_path} ({len(playwright_cookies)} cookies)")
    return True


if __name__ == "__main__":
    src = sys.argv[1] if len(sys.argv) > 1 else INPUT_FILE
    dst = sys.argv[2] if len(sys.argv) > 2 else OUTPUT_FILE
    convert_cookies(src, dst)
