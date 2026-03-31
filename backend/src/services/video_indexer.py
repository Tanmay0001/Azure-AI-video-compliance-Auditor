'''
Connector: Python and Azure Video Indexer
Stable version used with short video (dT7S75eYhcQ)
'''

import os
import logging
import requests
import time
import yt_dlp
import urllib.parse
import json
from datetime import datetime, timedelta, timezone

from azure.storage.blob import BlobServiceClient, generate_blob_sas, BlobSasPermissions
from azure.identity import DefaultAzureCredential

logger = logging.getLogger("video-indexer")


class VideoIndexerService:
    def __init__(self):
        self.account_id = os.getenv("AZURE_VI_ACCOUNT_ID")
        self.location = os.getenv("AZURE_VI_LOCATION")
        self.subscription_id = os.getenv("AZURE_SUBSCRIPTION_ID")
        self.resource_group = os.getenv("AZURE_RESOURCE_GROUP")
        self.vi_name = os.getenv("AZURE_VI_NAME", "project-brand-guardian-001")

        self.blob_connection_string = os.getenv("AZURE_STORAGE_CONNECTION_STRING")
        self.container_name = os.getenv("AZURE_BLOB_CONTAINER", "videos")

        self.credential = DefaultAzureCredential()

    def download_youtube_video(self, url, output_path="temp_video.mp4"):
        logger.info(f"Downloading YouTube video: {url}")

        ydl_opts = {
            'format': 'best[ext=mp4]/best',
            'outtmpl': output_path,
            'quiet': False,
            'no_warnings': False,
            'http_headers': {'User-Agent': 'Mozilla/5.0'},
        }

        with yt_dlp.YoutubeDL(ydl_opts) as ydl:
            ydl.download([url])

        logger.info("Download complete")
        return output_path

    def upload_to_blob(self, local_path, blob_name):
        if not self.blob_connection_string:
            raise Exception("AZURE_STORAGE_CONNECTION_STRING not found in .env")

        blob_service_client = BlobServiceClient.from_connection_string(self.blob_connection_string)
        container_client = blob_service_client.get_container_client(self.container_name)

        try:
            container_client.create_container()
        except Exception:
            pass

        blob_client = container_client.get_blob_client(blob_name)

        with open(local_path, "rb") as data:
            blob_client.upload_blob(data, overwrite=True)

        # Generate SAS Token
        sas_token = generate_blob_sas(
            account_name=blob_service_client.account_name,
            container_name=self.container_name,
            blob_name=blob_name,
            account_key=blob_service_client.credential.account_key,
            permission=BlobSasPermissions(read=True),
            expiry=datetime.now(timezone.utc) + timedelta(hours=24)
        )

        encoded_sas = urllib.parse.quote(sas_token, safe='')
        sas_url = f"{blob_client.url}?{encoded_sas}"

        logger.info("Generated SAS URL for Video Indexer")
        return sas_url

    def upload_video(self, video_path, video_name):
        blob_name = f"{video_name}.mp4"
        blob_url = self.upload_to_blob(video_path, blob_name)

        arm_token = self.get_access_token()
        vi_token = self.get_account_token(arm_token)

        api_url = f"https://api.videoindexer.ai/{self.location}/Accounts/{self.account_id}/Videos"

        params = {
            "accessToken": vi_token,
            "name": video_name,
            "privacy": "Private",
            "indexingPreset": "AudioOnly",
            "language": "en-US",
            "videoUrl": blob_url
        }

        logger.info("Triggering Video Indexer...")
        logger.info(f"Video URL: {blob_url}")

        response = requests.post(api_url, params=params)
        if response.status_code not in (200, 202):
            raise Exception(f"Video Indexer upload failed: {response.text}")

        data = response.json()
        video_id = data.get("id") or data.get("videoId")
        logger.info(f"Video Indexer job started. Video ID: {video_id}")
        return video_id

    def get_access_token(self):
        token_object = self.credential.get_token("https://management.azure.com/.default")
        logger.info("ARM token acquired successfully")
        return token_object.token

    def get_account_token(self, arm_access_token):
        if not self.resource_group:
            raise Exception("AZURE_RESOURCE_GROUP is missing in .env")

        url = (
            f"https://management.azure.com/subscriptions/{self.subscription_id}"
            f"/resourceGroups/{self.resource_group}"
            f"/providers/Microsoft.VideoIndexer/accounts/{self.vi_name}"
            f"/generateAccessToken?api-version=2024-01-01"
        )

        headers = {"Authorization": f"Bearer {arm_access_token}"}
        payload = {"permissionType": "Contributor", "scope": "Account"}

        response = requests.post(url, headers=headers, json=payload)
        if response.status_code != 200:
            raise Exception(f"Failed to get VI Account token: {response.text}")

        return response.json().get("accessToken")

    def wait_for_processing(self, video_id):
        logger.info(f"Waiting for video {video_id} to be processed...")

        for attempt in range(30):
            arm_token = self.get_access_token()
            vi_token = self.get_account_token(arm_token)

            url = f"https://api.videoindexer.ai/{self.location}/Accounts/{self.account_id}/Videos/{video_id}/Index"
            params = {"accessToken": vi_token}

            response = requests.get(url, params=params)
            data = response.json()
            state = data.get("state")

            if state == "Processed":
                logger.info("✅ Video processing completed successfully!")
                return data
            elif state in ("Failed", "Quarantined"):
                logger.error(f"Video Indexer FAILED. State: {state}")
                logger.error(f"Full response:\n{json.dumps(data, indent=2)}")
                raise Exception(f"Video indexing failed. State: {state}.")

            logger.info(f"Status: {state}... waiting 30s (attempt {attempt+1}/30)")
            time.sleep(30)

        raise Exception("Video processing timed out")

    def extract_data(self, vi_json):
        transcript_lines = []
        ocr_lines = []

        for video in vi_json.get("videos", []):
            for item in video.get("insights", {}).get("transcript", []):
                if isinstance(item, dict) and "text" in item:
                    transcript_lines.append(item.get("text", ""))
            for item in video.get("insights", {}).get("ocr", []):
                if isinstance(item, dict) and "text" in item:
                    ocr_lines.append(item.get("text", ""))

        return {
            "transcript": " ".join(transcript_lines).strip(),
            "ocr_text": ocr_lines,
            "video_metadata": {
                "duration": vi_json.get("summarizedInsights", {}).get("durationSeconds"),
                "platform": "youtube"
            }
        }