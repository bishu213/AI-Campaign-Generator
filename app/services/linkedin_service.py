import os
import requests
from requests.exceptions import RequestException

# LinkedIn API Version
LINKEDIN_API_VERSION = "202601"

def _get_linkedin_headers(access_token: str):
    return {
        "Authorization": f"Bearer {access_token}",
        "Content-Type": "application/json",
        "LinkedIn-Version": LINKEDIN_API_VERSION,
        "X-Restli-Protocol-Version": "2.0.0",
    }

def get_linkedin_author_urn(access_token: str) -> str:
    """Fetches the user's LinkedIn URN using their OAuth token."""
    resp = requests.get(
        "https://api.linkedin.com/v2/userinfo",
        headers={"Authorization": f"Bearer {access_token}"},
        timeout=30,
    )
    resp.raise_for_status()
    return f"urn:li:person:{resp.json()['sub']}"

def publish_to_linkedin(access_token: str, text: str, media_paths: list = None, is_video: bool = False) -> str:
    """
    Publishes a post to LinkedIn. Handles text-only, single image, chunked video, AND Multi-Image Carousels.
    """
    author_urn = get_linkedin_author_urn(access_token)
    headers = _get_linkedin_headers(access_token)
    
    media_urns = []

    # MEDIA UPLOAD LOGIC
    if media_paths:
        if is_video and len(media_paths) > 0:
            # --- VIDEO UPLOAD FLOW (CHUNKED) ---
            media_path = media_paths[0] # Grab the single video
            if os.path.exists(media_path):
                file_size = os.path.getsize(media_path)
                
                # 1. Register Video
                reg_resp = requests.post(
                    "https://api.linkedin.com/rest/videos?action=initializeUpload",
                    headers=headers,
                    json={"initializeUploadRequest": {"owner": author_urn, "fileSizeBytes": file_size}},
                    timeout=30,
                )
                reg_resp.raise_for_status()
                upload_data = reg_resp.json()["value"]
                
                media_urn = upload_data["video"]
                upload_instructions = upload_data["uploadInstructions"]
                upload_token = upload_data.get("uploadToken", "")
                uploaded_part_ids = []
                
                # 2. Upload Video Binary in Chunks
                with open(media_path, "rb") as f:
                    for instruction in upload_instructions:
                        upload_url = instruction["uploadUrl"]
                        first_byte = instruction["firstByte"]
                        last_byte = instruction["lastByte"]
                        
                        f.seek(first_byte)
                        chunk_data = f.read(last_byte - first_byte + 1)
                        
                        upload_resp = requests.put(
                            upload_url,
                            data=chunk_data,
                            headers={"Authorization": f"Bearer {access_token}", "Content-Type": "application/octet-stream"},
                            timeout=120,
                        )
                        upload_resp.raise_for_status()
                        
                        etag = upload_resp.headers.get("ETag", upload_resp.headers.get("etag", ""))
                        if etag:
                            uploaded_part_ids.append(etag.strip('"'))

                # 3. Finalize Video
                requests.post(
                    "https://api.linkedin.com/rest/videos?action=finalizeUpload",
                    headers=headers,
                    json={"finalizeUploadRequest": {
                        "video": media_urn,
                        "uploadToken": upload_token,
                        "uploadedPartIds": uploaded_part_ids
                    }},
                    timeout=30,
                ).raise_for_status()
                
                media_urns.append(media_urn)

        else:
            # --- SINGLE IMAGE OR CAROUSEL UPLOAD FLOW ---
            for media_path in media_paths:
                if not os.path.exists(media_path):
                    continue
                    
                # 1. Register Image
                reg_resp = requests.post(
                    "https://api.linkedin.com/rest/images?action=initializeUpload",
                    headers=headers,
                    json={"initializeUploadRequest": {"owner": author_urn}},
                    timeout=30,
                )
                reg_resp.raise_for_status()
                upload_data = reg_resp.json()["value"]
                
                # 2. Upload Image Binary
                with open(media_path, "rb") as f:
                    requests.put(
                        upload_data["uploadUrl"],
                        data=f,
                        headers={"Authorization": f"Bearer {access_token}"},
                        timeout=60,
                    ).raise_for_status()
                    
                media_urns.append(upload_data["image"])


    # POST CREATION LOGIC
    body = {
        "author": author_urn,
        "commentary": text,
        "visibility": "PUBLIC",
        "distribution": {
            "feedDistribution": "MAIN_FEED",
            "targetEntities": [],
            "thirdPartyDistributionChannels": [],
        },
        "lifecycleState": "PUBLISHED",
        "isReshareDisabledByAuthor": False,
    }

    # Format the post dynamically based on the amount/type of media
    if media_urns:
        if is_video or len(media_urns) == 1:
            # Standard single media formatting
            body["content"] = {
                "media": {
                    "title": text[:100], 
                    "id": media_urns[0]
                }
            }
        else:
            # Multi-image carousel formatting
            body["content"] = {
                "multiImage": {
                    "images": [{"id": urn} for urn in media_urns]
                }
            }

    resp = requests.post(
        "https://api.linkedin.com/rest/posts",
        headers=headers,
        json=body,
        timeout=30,
    )
    
    resp.raise_for_status()
    return resp.headers.get("x-restli-id", "unknown_id")