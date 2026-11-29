"""
Standalone One-Time YouTube OAuth Authentication Helper
Handles Google OAuth authentication for both local and remote environments.
Generates token.json for permanent, automated unattended execution.
"""

import os
import sys
import urllib.parse
from google_auth_oauthlib.flow import InstalledAppFlow
from googleapiclient.discovery import build

SCOPES = ['https://www.googleapis.com/auth/youtube.upload', 'https://www.googleapis.com/auth/youtube.readonly']


def run_auth():
    client_secrets = "client_secrets.json"
    token_file = "token.json"

    if not os.path.exists(client_secrets):
        print(f"Error: '{client_secrets}' not found.")
        return

    # Check if existing token is already valid
    if os.path.exists(token_file):
        try:
            from google.oauth2.credentials import Credentials
            creds = Credentials.from_authorized_user_file(token_file, SCOPES)
            if creds.valid:
                print("✅ Found existing valid token.json! Verifying channel access...")
                yt = build('youtube', 'v3', credentials=creds)
                ch = yt.channels().list(part='snippet', mine=True).execute()
                for item in ch.get('items', []):
                    print(f"  Connected Channel: {item['snippet']['title']} (ID: {item['id']})")
                return
        except Exception:
            pass

    flow = InstalledAppFlow.from_client_secrets_file(
        client_secrets,
        scopes=SCOPES,
        redirect_uri='http://localhost:8080/'
    )

    auth_url, _ = flow.authorization_url(
        access_type='offline',
        include_granted_scopes='true',
        prompt='consent'
    )

    print("\n" + "=" * 70)
    print("🔐 ONE-TIME YOUTUBE CHANNEL AUTHENTICATION")
    print("=" * 70)
    print("\nPlease follow these 3 simple steps:\n")
    print("1. Open this link in your browser:")
    print(f"\n{auth_url}\n")
    print("2. Sign in with Google and SELECT YOUR CLIPPING CHANNEL.")
    print("   (Click 'Continue' / 'Advanced -> Go to ClipperBot' if Google shows a testing warning).")
    print("3. After clicking 'Allow', your browser will redirect to a page starting with:")
    print("   http://localhost:8080/?state=...&code=...")
    print("   (Even if the page says 'This site can’t be reached', that's normal!)")
    print("\nCopy that ENTIRE URL from your browser's address bar and paste it below.")
    print("=" * 70 + "\n")

    redirect_response = input("Paste the full redirected URL here: ").strip()

    if not redirect_response:
        print("Error: No URL provided.")
        return

    # Extract code or fetch token
    try:
        flow.fetch_token(authorization_response=redirect_response)
        creds = flow.credentials

        with open(token_file, 'w') as token:
            token.write(creds.to_json())

        print("\n✅ Successfully authenticated and generated token.json!")

        # Verify which channel is connected
        yt = build('youtube', 'v3', credentials=creds)
        ch = yt.channels().list(part='snippet', mine=True).execute()
        for item in ch.get('items', []):
            print(f"🎉 Connected Channel: '{item['snippet']['title']}' (ID: {item['id']})")
        print("Your automation is now permanently authorized to publish to this channel!")

    except Exception as e:
        print(f"\n❌ Authentication failed: {e}")


if __name__ == "__main__":
    run_auth()
