import time
import requests
from requests.exceptions import RequestException

META_GRAPH_VERSION = "v19.0"

def publish_to_instagram(access_token: str, ig_user_id: str, media_url: str, caption: str, is_video: bool = False) -> str:
    """
    Publishes an image or video to an Instagram Business account.
    Note: media_url MUST be a publicly accessible URL, not a local filepath.
    """
    
  
    # 1. CREATE THE MEDIA CONTAINER

    container_url = f"https://graph.facebook.com/{META_GRAPH_VERSION}/{ig_user_id}/media"
    
    container_payload = {
        "caption": caption,
        "access_token": access_token
    }

    if is_video:
        container_payload["media_type"] = "VIDEO"
        container_payload["video_url"] = media_url
    else:
        container_payload["image_url"] = media_url

    cont_resp = requests.post(container_url, data=container_payload, timeout=30)
    
    cont_resp.raise_for_status() 
    
    creation_id = cont_resp.json().get("id")

   
    # 2. CHECK STATUS (Required for Videos)

    if is_video:
        status_url = f"https://graph.facebook.com/{META_GRAPH_VERSION}/{creation_id}"
        is_ready = False
        attempts = 0
        
        while not is_ready and attempts < 10:
            time.sleep(5)
            stat_resp = requests.get(status_url, params={"fields": "status_code", "access_token": access_token})
            stat_resp.raise_for_status()
            
            status_code = stat_resp.json().get("status_code")
            if status_code == "FINISHED":
                is_ready = True
            elif status_code == "ERROR":
                raise ValueError("Instagram failed to process the video file.")
            
            attempts += 1
            
        if not is_ready:
            raise TimeoutError("Instagram took too long to process the video container.")
    else:
        time.sleep(2)

  
    # 3. PUBLISH THE CONTAINER
   
    publish_url = f"https://graph.facebook.com/{META_GRAPH_VERSION}/{ig_user_id}/media_publish"
    
    publish_payload = {
        "creation_id": creation_id,
        "access_token": access_token
    }

    pub_resp = requests.post(publish_url, data=publish_payload, timeout=30)
    pub_resp.raise_for_status()
    
    return pub_resp.json().get("id")