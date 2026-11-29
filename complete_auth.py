"""
Completes OAuth authorization from the saved pending state and the user-supplied redirect URL.
"""

import json
import os
import sys

# Allow http for local redirect
os.environ['OAUTHLIB_INSECURE_TRANSPORT'] = '1'

from google_auth_oauthlib.flow import InstalledAppFlow
from googleapiclient.discovery import build

SCOPES = ['https://www.googleapis.com/auth/youtube.upload', 'https://www.googleapis.com/auth/youtube.readonly']


def complete_auth(redirect_url_response: str):
    state_file = "/tmp/oauth_pending.json"
    client_secrets = "client_secrets.json"
    token_file = "token.json"

    if not os.path.exists(state_file):
        raise FileNotFoundError("No pending OAuth session found.")

    with open(state_file) as f:
        saved_state = json.load(f)

    flow = InstalledAppFlow.from_client_secrets_file(
        client_secrets,
        scopes=SCOPES,
        redirect_uri='http://localhost:8080/',
        state=saved_state['state']
    )
    flow.code_verifier = saved_state['code_verifier']

    flow.fetch_token(authorization_response=redirect_url_response)
    creds = flow.credentials

    with open(token_file, 'w') as f:
        f.write(creds.to_json())

    yt = build('youtube', 'v3', credentials=creds)
    ch = yt.channels().list(part='snippet', mine=True).execute()
    channels = ch.get('items', [])
    channel_title = channels[0]['snippet']['title'] if channels else "Unknown Channel"
    channel_id = channels[0]['id'] if channels else "Unknown ID"

    return {
        'success': True,
        'channel_title': channel_title,
        'channel_id': channel_id
    }


if __name__ == "__main__":
    if len(sys.argv) < 2:
        print("Usage: python3 complete_auth.py '<redirected_url>'")
        sys.exit(1)
    res = complete_auth(sys.argv[1])
    print(f"✅ Successfully authorized for channel: '{res['channel_title']}' ({res['channel_id']})")
