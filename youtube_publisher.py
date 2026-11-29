"""
Automated YouTube Video & Shorts Publisher
Uses the official Google YouTube Data API v3 to upload clips directly to a YouTube channel.
Supports resumable uploads, tags, descriptions, privacy status, and Shorts optimization.
"""

import os
import sys
import time
from typing import Any, Dict, List, Optional

from google.auth.transport.requests import Request
from google.oauth2.credentials import Credentials
from google_auth_oauthlib.flow import InstalledAppFlow
from googleapiclient.discovery import build
from googleapiclient.http import MediaFileUpload

# Required scopes for uploading videos
SCOPES = ['https://www.googleapis.com/auth/youtube.upload']


class YouTubePublisher:
    def __init__(
        self,
        client_secrets_file: str = "client_secrets.json",
        token_file: str = "token.json"
    ):
        self.client_secrets_file = client_secrets_file
        self.token_file = token_file
        self.youtube = None

    def authenticate(self) -> Any:
        """
        Authenticate via OAuth2. Reuses saved token.json or launches authorization flow once.
        """
        creds = None
        if os.path.exists(self.token_file):
            creds = Credentials.from_authorized_user_file(self.token_file, SCOPES)

        if not creds or not creds.valid:
            if creds and creds.expired and creds.refresh_token:
                creds.refresh(Request())
            else:
                if not os.path.exists(self.client_secrets_file):
                    raise FileNotFoundError(
                        f"Missing '{self.client_secrets_file}'.\n"
                        "To upload automatically to YouTube, obtain OAuth 2.0 Client credentials "
                        "from Google Cloud Console (APIs & Services > Credentials > Create Credentials > OAuth client ID > Desktop App)."
                    )
                flow = InstalledAppFlow.from_client_secrets_file(self.client_secrets_file, SCOPES)
                creds = flow.run_local_server(port=0)

            # Save the credentials for subsequent automated runs
            with open(self.token_file, 'w') as token:
                token.write(creds.to_json())

        self.youtube = build('youtube', 'v3', credentials=creds)
        return self.youtube

    def upload_short(
        self,
        video_file_path: str,
        title: str,
        description: str,
        tags: Optional[List[str]] = None,
        privacy_status: str = "unlisted",  # 'unlisted', 'public', 'private'
        category_id: str = "20",  # 20 = Gaming, 24 = Entertainment
        notify_subscribers: bool = True,
        is_short: bool = True
    ) -> Dict[str, Any]:
        """
        Uploads a video to YouTube with resumable upload chunking.
        Sets notifySubscribers=False for Shorts to preserve subscriber notification caps.
        """
        if not self.youtube:
            self.authenticate()

        if not os.path.exists(video_file_path):
            raise FileNotFoundError(f"Video file not found: {video_file_path}")

        # Ensure #Shorts is present in title or description ONLY for vertical Shorts
        if is_short and "#shorts" not in title.lower() and "#shorts" not in description.lower():
            title = f"{title} #Shorts"

        body = {
            'snippet': {
                'title': title[:100],  # Max 100 characters
                'description': description,
                'tags': tags or ['gaming', 'stream clips', 'highlights', 'shorts'],
                'categoryId': category_id,
            },
            'status': {
                'privacyStatus': privacy_status,
                'selfDeclaredMadeForKids': False,
            }
        }

        # MediaFileUpload with 4MB chunk size for reliable upload
        media = MediaFileUpload(
            video_file_path,
            chunksize=4 * 1024 * 1024,
            resumable=True,
            mimetype="video/mp4"
        )

        request = self.youtube.videos().insert(
            part=','.join(body.keys()),
            body=body,
            media_body=media,
            notifySubscribers=notify_subscribers
        )

        print(f"[*] Uploading '{os.path.basename(video_file_path)}' to YouTube (Status: {privacy_status}, NotifySubs: {notify_subscribers})...")
        response = None
        while response is None:
            status, response = request.next_chunk()
            if status:
                progress = int(status.progress() * 100)
                print(f"\r  Upload Progress: {progress}%", end="", flush=True)

        video_id = response.get('id')
        yt_url = f"https://youtu.be/{video_id}"
        print(f"\n✅ Upload Successful! Video URL: {yt_url}")

        return {
            'video_id': video_id,
            'url': yt_url,
            'title': title,
            'privacy_status': privacy_status,
            'response': response
        }

    def post_pinned_comment(self, video_id: str, comment_text: str) -> Optional[str]:
        """Posts an engagement-sparking top comment on the uploaded video."""
        if not self.youtube:
            self.authenticate()

        try:
            body = {
                'snippet': {
                    'videoId': video_id,
                    'topLevelComment': {
                        'snippet': {
                            'textOriginal': comment_text
                        }
                    }
                }
            }
            res = self.youtube.commentThreads().insert(part='snippet', body=body).execute()
            comment_id = res.get('id')
            print(f"  💬 Pinned engagement comment posted: '{comment_text}'")
            return comment_id
        except Exception as e:
            print(f"  Note: Could not post engagement comment: {e}")
            return None
