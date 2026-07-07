import requests
from requests.exceptions import RequestException

META_GRAPH_VERSION = "v19.0"

def publish_to_facebook(access_token: str, page_id: str, message: str, media_url: str = None, is_video: bool = False) -> str:
    """
    Publishes a text, image, or video post to a Facebook Page.
    Note: media_url MUST be a publicly accessible URL.
    """
    
  
    # 1. TEXT-ONLY POST
   
    if not media_url:
        url = f"https://graph.facebook.com/{META_GRAPH_VERSION}/{page_id}/feed"
        payload = {
            "message": message,
            "access_token": access_token
        }
        
        resp = requests.post(url, data=payload, timeout=30)
        resp.raise_for_status()
        return resp.json().get("id")


    # 2. VIDEO POST

    if is_video:
        url = f"https://graph.facebook.com/{META_GRAPH_VERSION}/{page_id}/videos"
        payload = {
            "description": message,
            "file_url": media_url,
            "access_token": access_token
        }
        
        # Videos take longer for Meta's servers to pull down
        resp = requests.post(url, data=payload, timeout=120)
        resp.raise_for_status()
        return resp.json().get("id")

  
    # 3. IMAGE POST
  
    else:
        url = f"https://graph.facebook.com/{META_GRAPH_VERSION}/{page_id}/photos"
        payload = {
            "message": message,
            "url": media_url,
            "access_token": access_token
        }
        
        resp = requests.post(url, data=payload, timeout=30)
        resp.raise_for_status()
        
        return resp.json().get("post_id") or resp.json().get("id")