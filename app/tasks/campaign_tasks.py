import os
import time
import base64
import httpx
import json

from google import genai
from google.genai import types
from google.genai.errors import APIError
from PIL import Image

from app.core.encryption import decrypt_token
from app.core.celery_app import celery_app
from app.core.config import settings
from app.core.database import SessionLocal

from app.models.campaign import Campaign, CampaignStatus, SocialPost, PostStatus
from app.models.social import SocialConnection, SocialPlatform
from app.models.business import BusinessDNA

from app.models.identity import User
from app.models.identity import Organization
from app.models.notification import Notification

from app.services.linkedin_service import publish_to_linkedin
from app.services.facebook_service import publish_to_facebook
from app.services.instagram_service import publish_to_instagram

# MULTIMODAL & ASSET HELPER FUNCTIONS

def extract_and_categorize_assets(business_dna, local_upload_dir):
    """
    Automatically parses the BusinessDNA JSON to find logos and product images.
    Checks both the original filename and the saved URL path.
    """
    scraped_data = getattr(business_dna, "scraped_data", {}) or {}
    uploaded_assets = scraped_data.get("uploaded_assets", [])
    
    logo_path = None
    product_paths = []
    style_paths = []

    for asset in uploaded_assets:
        file_url = asset.get("url", "").lower()
        filename = asset.get("filename", "").lower()
        
        # Keep original casing for the actual file mapping
        raw_file_url = asset.get("url", "")
        if not raw_file_url.startswith("/uploads/"):
            continue
            
        local_filename = raw_file_url.replace("/uploads/", "")
        local_path = os.path.join(local_upload_dir, local_filename)
        
        if not os.path.exists(local_path):
            continue

        # Check both filename AND the URL path
        if "logo" in filename or "logo" in file_url:
            logo_path = local_path
        elif "style" in filename or "ref" in filename or "reference" in file_url:
            style_paths.append(local_path)
        else:
            product_paths.append(local_path)

    return logo_path, product_paths, style_paths


def build_multimodal_contents(logo_path, product_paths, style_ref_paths, campaign_brief):
    """
    Builds the interleaved [text, image, text, image] array required by Gemini
    for image-conditioned generation.
    """
    contents = []

    contents.append(
        "SYSTEM INSTRUCTION: You are generating a premium marketing campaign visual. "
        "You will be given up to three kinds of images, each labeled clearly:\n\n"
        "1. BRAND LOGO: Preserve it exactly as shown. Do not redraw, distort, "
        "or recolor it. Place it dynamically wherever it fits best without overlapping.\n"
        "2. PRODUCT IMAGE: This product MUST appear in the final banner as the centerpiece. "
        "Preserve its real shape, label text, and packaging colors faithfully.\n"
        "3. STYLE REFERENCE: Use ONLY for mood, color palette, or layout inspiration. "
        "Do not reproduce this image's literal content.\n\n"
        "Ensure the final output strictly follows the campaign brief below."
    )

    # 1. Inject Logo if available
    if logo_path:
        try:
            logo_img = Image.open(logo_path).convert("RGBA")
            contents.append("BRAND LOGO (use exactly as-is):")
            contents.append(logo_img)
        except Exception as e:
            print(f"[CELERY] Warning: Failed to load logo {logo_path}: {e}")

    # 2. Inject Product Images
    for idx, prod_path in enumerate(product_paths, start=1):
        try:
            prod_img = Image.open(prod_path).convert("RGB")
            contents.append(f"PRODUCT IMAGE {idx} (Must appear as centerpiece):")
            contents.append(prod_img)
        except Exception as e:
            print(f"[CELERY] Warning: Failed to load product {prod_path}: {e}")

    # 3. Inject Style References
    for idx, ref_path in enumerate(style_ref_paths, start=1):
        try:
            ref_img = Image.open(ref_path).convert("RGB")
            contents.append(f"STYLE REFERENCE {idx} (Mood inspiration only):")
            contents.append(ref_img)
        except Exception as e:
             print(f"[CELERY] Warning: Failed to load style ref {ref_path}: {e}")

    # 4. Append the actual user brief
    contents.append(f"\nFINAL CAMPAIGN BRIEF:\n{campaign_brief}")

    return contents


# STANDARD PROMPT & DATA EXTRACTORS

def extract_dna_context(business_dna):
    scraped_json = getattr(business_dna, "scraped_data", {}) or {}
    dna_context = scraped_json.get("business_dna", {})

    colors = [
        color.get("hex")
        for color in dna_context.get("brand_colors", [])
        if color.get("hex")
    ]
    color_string = ", ".join(colors) if colors else "Brand-specific colors"

    fonts = dna_context.get("typography", {}).get("font_stack", [])
    font_string = ", ".join(fonts) if fonts else "Modern sans-serif"

    tone_of_voice      = dna_context.get("tone_of_voice", "Confident and approachable")
    brand_personality  = dna_context.get("brand_personality", "Professional")
    visual_style       = dna_context.get("visual_style", "Clean and modern")
    target_audience    = dna_context.get("target_audience", "") or getattr(business_dna, "target_audience", "Professionals and businesses")

    tagline            = dna_context.get("tagline", "")
    unique_value_prop  = dna_context.get("unique_value_proposition", "")
    imagery_style      = dna_context.get("imagery_style", "")
    competitors        = dna_context.get("competitors", [])
    competitor_string  = ", ".join(competitors) if competitors else ""

    return {
        "color_string":       color_string,
        "font_string":        font_string,
        "tone_of_voice":      tone_of_voice,
        "brand_personality":  brand_personality,
        "visual_style":       visual_style,
        "target_audience":    target_audience,
        "tagline":            tagline,
        "unique_value_prop":  unique_value_prop,
        "imagery_style":      imagery_style,
        "competitor_string":  competitor_string,
    }


def _line(label, value, width=22):
    if not value:
        return ""
    return f"{label.ljust(width)}: {value}"


def _aspect_ratio_guidance(aspect_ratio):
    ratio = (aspect_ratio or "").strip()
    mapping = {
        "9:16": "vertical, mobile-first framing (Reels / Shorts / Stories) — subject should fill the frame top-to-bottom with deliberate negative space reserved at the very top and bottom for UI overlays",
        "16:9": "widescreen cinematic framing — strong horizontal sightlines, suited for landing-page heroes, YouTube, and TV placements",
        "1:1": "square social framing — centered, symmetrical composition that reads clearly even as a small feed thumbnail",
        "4:5": "tall social framing (Instagram/Facebook feed) — vertical emphasis with the subject occupying the central two-thirds of the frame",
        "4:3": "classic standard framing — balanced horizontal composition with moderate environmental depth",
        "21:9": "ultra-wide cinematic framing — expansive environmental storytelling where the subject is one element within a larger scene",
    }
    return mapping.get(
        ratio,
        f"a {ratio or 'standard'} composition, deliberately framed for that exact format"
    )


def _video_word_budget(video_timeframe):
    if not video_timeframe:
        return "200-350 words"
    tf = video_timeframe.lower()
    if any(s in tf for s in ["6", "8", "10", "15"]):
        return "150-220 words"
    if any(s in tf for s in ["30", "45"]):
        return "220-300 words"
    return "280-380 words"


def build_campaign_brief(business_dna, user_prompt, tone, aspect_ratio, campaign_type, video_timeframe=None):
    dna = extract_dna_context(business_dna)

    actual_tone = tone if tone else dna["tone_of_voice"]
    brand_name = getattr(business_dna, "name", None) or "the brand"
    industry = getattr(business_dna, "industry", None) or "its market category"
    is_video = campaign_type.lower() == "video"
    word_budget = _video_word_budget(video_timeframe) if is_video else "120-200 words"
    framing_guidance = _aspect_ratio_guidance(aspect_ratio)

    extra_video_instruction = ""
    if is_video and video_timeframe:
        extra_video_instruction = f"""
=== VIDEO SPECIFICATIONS ===
Duration              : {video_timeframe}
- Open with a high-impact hook in the first 3 seconds — a visual surprise, motion, or reveal that stops the scroll. Choose the hook's energy to match the brand tone ({actual_tone}), not a generic default.
- Middle section: deliver the core brand message through visual storytelling, not on-screen text. Show the product/service in a moment of real use or transformation.
- Close with a memorable CTA scene (product reveal, logo lock-up, tagline card) that feels like a natural conclusion of the story, not a bolted-on slide.
- Specify exact camera movement chosen to fit the mood — e.g. slow push-in for intimacy, whip pan for energy, locked-off static for trust/stability, aerial drone for scale.
- Specify scene transitions (hard cut, match cut, dissolve) chosen for pacing, not picked at random.
- Specify a background music mood consistent with {actual_tone} (e.g. uplifting orchestral, lo-fi minimal, driving electronic pulse) — name the mood, not a genre playlist.
- If a voiceover is implied by the brief, specify its tone (warm, authoritative, energetic, intimate) and make sure it matches {dna['brand_personality'] or 'the brand personality'}.
"""

    brand_profile_lines = "\n".join(filter(None, [
        f"Brand Name            : {brand_name}",
        f"Industry              : {industry}",
        _line("Target Audience", dna["target_audience"]),
        _line("Brand Voice", getattr(business_dna, "brand_voice", None)),
        _line("Brand Personality", dna["brand_personality"]),
        _line("Tone of Voice", dna["tone_of_voice"]),
        _line("Brand Tagline", dna["tagline"]),
        _line("Unique Value Prop", dna["unique_value_prop"]),
    ]))

    visual_identity_lines = "\n".join(filter(None, [
        _line("Brand Colors", dna["color_string"]),
        _line("Typography / Fonts", dna["font_string"]),
        _line("Visual Style", dna["visual_style"]),
        _line("Imagery Style", dna["imagery_style"]),
        _line("Avoid resembling", dna["competitor_string"]),
    ]))

    return f"""
You are a world-class Creative Director and Senior Prompt Engineer who specializes in writing generation prompts for AI image and video models. You have 20+ years of advertising experience and deep fluency in how diffusion/video AI models actually interpret language.

Your task: write ONE highly detailed, immediately-usable generation prompt for a {campaign_type.upper()} advertisement, to be fed DIRECTLY into an AI media generation model.

=== BRAND PROFILE ===
{brand_profile_lines}

=== VISUAL IDENTITY ===
{visual_identity_lines}

=== FORMAT & FRAMING ===
Aspect Ratio          : {aspect_ratio}
Framing Guidance      : {framing_guidance}
{f"Video Length          : {video_timeframe}" if video_timeframe else ""}

=== CLIENT BRIEF (the creative anchor — every visual choice must serve this directly) ===
{user_prompt}

{extra_video_instruction}
=== HOW TO WRITE THE PROMPT ===
Build the description in this exact order, blended into flowing prose (no labels in the output itself):
1. Subject and what it's doing — the literal focal action/object, stated concretely.
2. Environment / setting — where this is happening, with enough specificity to picture it.
3. Composition and framing — apply the framing guidance above; describe foreground, midground, background placement.
4. Lighting and atmosphere — pick a setup that matches the brand mood (golden hour, studio softbox, neon, overcast cinematic, etc.) and describe its visible effect (rim light, soft shadows, haze).
5. Color and material — weave brand colors ({dna["color_string"] or "the brand's palette"}) into actual objects/surfaces in the scene, not as an abstract tint slapped over the image.
6. Style reference — match {dna["visual_style"] or "the established visual style"} and the brand personality ({dna["brand_personality"] or "the brand's character"}).
7. Camera and lens — specify a lens/shot type that fits the framing guidance (e.g. 85mm portrait compression, 24mm wide environmental, macro detail, low-angle hero shot).
8. Technical quality tags — resolution/render quality descriptors (8K, photoreal, commercial-grade, clean color grade) placed at the very end.

QUALITY BAR:
- Every adjective must describe something a camera or renderer could literally show. Ban vague filler like "amazing," "stunning," or "high quality" unless immediately followed by the concrete visual detail that justifies it.
- The scene must be visually distinct from competitors ({dna["competitor_string"] or "n/a"}) — different palette logic, composition, or styling choices, not just a different subject.
- Do not default to generic stock-photo composition; ground every choice in the brand personality and the client brief above.
- Target length: {word_budget}. Enough detail to be unambiguous to the AI model, not so much that it gets diluted or truncated.

OUTPUT RULES:
- Return ONLY the final generation prompt — one continuous paragraph of flowing prose.
- No headings, no bullet points, no labels, no quotation marks, no markdown, no commentary.
- The result must feel unmistakably like a {brand_name} advertisement to anyone who knows the brand, even with no logo visible.
"""

def build_caption_prompt(business_dna, campaign_type, tone, final_prompt):
    dna = extract_dna_context(business_dna)
    actual_tone = tone if tone else dna["tone_of_voice"]

    tagline_line = f"Brand Tagline         : {dna['tagline']}" if dna["tagline"] else ""
    uvp_line     = f"Unique Value Prop     : {dna['unique_value_prop']}" if dna["unique_value_prop"] else ""

    return f"""
You are an award-winning social media copywriter who specializes in high-engagement brand content. \
Your captions consistently drive clicks, saves, and shares across Instagram, LinkedIn, and Facebook.

=== BRAND CONTEXT ===
Brand Name            : {business_dna.name}
Industry              : {business_dna.industry}
Target Audience       : {dna["target_audience"]}
Brand Voice           : {getattr(business_dna, "brand_voice", "N/A")}
Brand Personality     : {dna["brand_personality"]}
Tone of Voice         : {dna["tone_of_voice"]}
{tagline_line}
{uvp_line}

=== CAMPAIGN CONTEXT ===
Campaign Type         : {campaign_type}
Tone                  : {actual_tone}

=== CREATIVE BRIEF SUMMARY ===
{final_prompt[:600]}

=== YOUR TASK ===
Write a complete social media post that includes:

1. HOOK (first line) — Must stop the scroll. Use a bold statement, surprising fact, or a question that speaks directly to the target audience: {dna["target_audience"]}.
2. BODY — 2-4 lines that connect emotionally with the audience and highlight the brand's core value.
3. CALL-TO-ACTION — One clear, compelling CTA (e.g., "Shop now", "Learn more", "Tag someone who needs this").
4. HASHTAGS — 7-10 highly relevant hashtags mixing popular and niche tags relevant to {business_dna.industry}.

RULES:
- TRANSLATE all hex color codes into descriptive visual color names.
- NEVER include literal hex codes (like #ffffff) or the '#' symbol in your final output.
- Do NOT include any explanation, commentary, or meta-text.
- Do NOT use bullet points, headings, or labels in your output.
- Return ONLY the final, clean generation prompt as a single flowing paragraph.
"""


def decode_image_bytes(image_data: any) -> bytes:
    if isinstance(image_data, str):
        return base64.b64decode(image_data)

    raw = bytes(image_data)

    if raw[:3] == b'\xff\xd8\xff' or raw[:4] == b'\x89PNG':
        return raw

    return base64.b64decode(raw)


def save_as_png(image_bytes: bytes, file_path: str):
    try:
        from PIL import Image
        import io

        img = Image.open(io.BytesIO(image_bytes))
        img = img.convert("RGBA") if img.mode in ("P", "LA") else img.convert("RGB")
        img.save(file_path, format="PNG", optimize=False)

    except Exception:
        with open(file_path, "wb") as f:
            f.write(image_bytes)


# MAIN CELERY WORKER TASK

@celery_app.task(bind=True, max_retries=3, default_retry_delay=60)
def publish_to_social_media_task(self, post_id: str):
    """
    Executes the actual publishing to the social platform at the scheduled ETA.
    """
    db = SessionLocal()
    
    try:
        # 1. Fetch the scheduled post and related campaign
        post = db.query(SocialPost).filter(SocialPost.id == post_id).first()
        
        if not post:
            print(f"[CELERY] Post {post_id} not found.")
            return "Post not found"
            
        if post.status == PostStatus.CANCELLED:
            print(f"[CELERY] Post {post_id} was cancelled by the user. Aborting.")
            return "Cancelled"

        campaign = db.query(Campaign).filter(Campaign.id == post.campaign_id).first()
        
        # Fetch the OAuth connection to get the access token
        social_conn = db.query(SocialConnection).filter(
            SocialConnection.organization_id == post.organization_id,
            SocialConnection.platform == post.platform,
            SocialConnection.is_active == True
        ).first()

        if not social_conn or not social_conn.encrypted_access_token:
            raise ValueError(f"No active access token found for {post.platform.value}")

        
        # DECRYPT THE TOKEN HERE
        raw_access_token = decrypt_token(social_conn.encrypted_access_token)

        # 2. Mark as processing
        post.status = PostStatus.PROCESSING
        db.commit()

        print(f"[CELERY] Publishing Campaign '{campaign.title}' to {post.platform.value}...")
        
        # 3. Locate the physical media file
        local_media_paths = []
        is_video_campaign = (campaign.campaign_type.lower() == "video")

        if campaign.output_artifact_url:
            if campaign.campaign_type.lower() == "carousel":
                # DECODE THE JSON ARRAY
                urls = json.loads(campaign.output_artifact_url)
                for url in urls:
                    filename = url.replace("/uploads/", "").lstrip("/")
                    local_media_paths.append(os.path.join(settings.LOCAL_UPLOAD_DIR, filename))
            else:
                # STANDARD SINGLE STRING
                filename = campaign.output_artifact_url.replace("/uploads/", "").lstrip("/")
                local_media_paths.append(os.path.join(settings.LOCAL_UPLOAD_DIR, filename))

        # 4. EXECUTE THE ACTUAL API POST
        post_network_id = None
        
        if post.platform == SocialPlatform.LINKEDIN:
            post_network_id = publish_to_linkedin(
                access_token=raw_access_token,
                text=campaign.caption, 
                media_paths=local_media_paths,
                is_video=is_video_campaign
            )

        elif post.platform == SocialPlatform.FACEBOOK:
            # Extract the first public URL to prevent crashes
            public_media_url = None
            if local_media_paths:
                base_url = getattr(settings, "API_BASE_URL", settings.FRONTEND_URL)
                
                target_url = json.loads(campaign.output_artifact_url)[0] if campaign.campaign_type.lower() == "carousel" else campaign.output_artifact_url
                public_media_url = f"{base_url.rstrip('/')}{target_url}"

            post_network_id = publish_to_facebook(
                access_token=raw_access_token,
                page_id=social_conn.platform_account_id,
                message=campaign.caption,
                media_url=public_media_url,
                is_video=is_video_campaign
            )

        elif post.platform == SocialPlatform.INSTAGRAM:
            public_media_url = None
            if local_media_paths:
                base_url = getattr(settings, "API_BASE_URL", settings.FRONTEND_URL)
                target_url = json.loads(campaign.output_artifact_url)[0] if campaign.campaign_type.lower() == "carousel" else campaign.output_artifact_url
                public_media_url = f"{base_url.rstrip('/')}{target_url}"

            post_network_id = publish_to_instagram(
                access_token=raw_access_token,
                ig_user_id=social_conn.platform_account_id,
                media_url=public_media_url, 
                caption=campaign.caption,
                is_video=is_video_campaign
            )

        else:
            raise NotImplementedError(f"Publishing to {post.platform.value} is not yet supported.")

        # 5. Mark as Published and save the network's ID
        post.status = PostStatus.PUBLISHED
        post.network_post_id = post_network_id
        db.commit()
        
        print(f"[CELERY] SUCCESS: Post {post_id} published to {post.platform.value}! ID: {post_network_id}")
        return "Published"

    except httpx.RequestError as e:
        # This catches network errors, 500s, or rate limits from LinkedIn
        db.rollback()
        print(f"[CELERY HTTP ERROR] Failed to publish post {post_id}: {str(e)}")
        
        # Automatically retry the task via Celery (up to max_retries)
        raise self.retry(exc=e)

    except Exception as e:
        # Hard system errors (missing files, DB disconnects, missing tokens)
        db.rollback()
        post.status = PostStatus.FAILED
        post.error_log = str(e)
        db.commit()
        
        print(f"[CELERY ERROR] Failed to publish post {post_id}: {str(e)}")
        return "Failed"

    finally:
        db.close()

@celery_app.task(bind=True, max_retries=0)
def generate_campaign_asset(
    self,
    campaign_id: str,
    business_dna_id: str,
    prompt: str,
    tone: str,
    aspect_ratio: str,
    campaign_type: str,
    video_timeframe: str | None = None,
    number_of_posts: int = 0,
    reference_image_url: list | str | None = None,
):
    db = SessionLocal()

    try:
        campaign = db.query(Campaign).filter(Campaign.id == campaign_id).first()
        if not campaign:
            return "Campaign not found"

        campaign.status = CampaignStatus.PROCESSING
        db.commit()

        business_dna = db.query(BusinessDNA).filter(BusinessDNA.id == business_dna_id).first()
        if not business_dna:
            raise Exception("Business DNA not found")

        ai_client = genai.Client(api_key=settings.GEMINI_API_KEY)

        os.makedirs(settings.LOCAL_UPLOAD_DIR, exist_ok=True)

        final_prompt = prompt

        print("\n========== FINAL PROMPT ==========")
        print(final_prompt)
        print("==================================\n")


        # GENERATE CAPTION

        caption_response = ai_client.models.generate_content(
            model=settings.TEXT_GENERATION_MODEL,
            contents=build_caption_prompt(
                business_dna=business_dna,
                campaign_type=campaign_type,
                tone=tone,
                final_prompt=final_prompt,
            ),
        )

        generated_caption = caption_response.text.strip()
        campaign.caption = generated_caption
        db.commit()


        # NORMALIZE REFERENCE IMAGES

        campaign_refs = []
        if reference_image_url:
            if isinstance(reference_image_url, str):
                campaign_refs = [reference_image_url]
            elif isinstance(reference_image_url, list):
                for item in reference_image_url:
                    if isinstance(item, dict) and "url" in item:
                        campaign_refs.append(item["url"])
                    elif isinstance(item, str):
                        campaign_refs.append(item)


        # IMAGE GENERATION (With Multimodal Auto-Fallback)

        if campaign_type.lower() == "image":
            clean_ar = aspect_ratio.split(" ")[0] if aspect_ratio else "1:1"

            # 1. Automatically extract and categorize local assets
            logo_path, product_paths, style_paths = extract_and_categorize_assets(
                business_dna, 
                settings.LOCAL_UPLOAD_DIR
            )

            for ref_url in campaign_refs:
                ref_filename = ref_url.split("/")[-1]
                local_ref_path = os.path.join(settings.LOCAL_UPLOAD_DIR, "reference", ref_filename)
                
                if os.path.exists(local_ref_path):
                    style_paths.append(local_ref_path)
                    print(f"[CELERY] Injected specific campaign reference image: {local_ref_path}")
                else:
                    print(f"[CELERY] Warning: Reference image not found on disk at {local_ref_path}")
            
            # 2. Check if we have visual assets to condition the generation
            has_assets = bool(logo_path or product_paths or style_paths)

            if has_assets:
                print(f"[CELERY] Assets found. Using multimodal generation. Logo: {bool(logo_path)}, Products: {len(product_paths)}, Styles: {len(style_paths)}")
                
                contents = build_multimodal_contents(
                    logo_path=logo_path,
                    product_paths=product_paths,
                    style_ref_paths=style_paths,
                    campaign_brief=final_prompt
                )

                response = ai_client.models.generate_content(
                    model=settings.IMAGE_MODEL_ID,
                    contents=contents,
                )

                # Extract the image bytes from the multimodal response schema
                raw_data = None
                if response.candidates and response.candidates[0].content.parts:
                    for part in response.candidates[0].content.parts:
                        if part.inline_data is not None:
                            raw_data = part.inline_data.data
                            break
                
                if not raw_data:
                    raise Exception("Multimodal model completed but returned no image data (possible safety block).")

            else:
                # Fallback: Standard Text-to-Image Generation if user didn't upload files
                print("[CELERY] No visual assets found. Proceeding with standard text-to-image generation.")
                response = ai_client.models.generate_images(
                    model=settings.IMAGE_GENERATION_MODEL,
                    prompt=final_prompt,
                    config=types.GenerateImagesConfig(
                        number_of_images=1,
                        aspect_ratio=clean_ar,
                        output_mime_type="image/png"
                    )
                )
                raw_data = response.generated_images[0].image.image_bytes

            # Decode and Save the image
            clean_image_bytes = decode_image_bytes(raw_data)
            file_name = f"asset_{campaign_id}.png"
            file_path = os.path.join(settings.LOCAL_UPLOAD_DIR, file_name)

            save_as_png(clean_image_bytes, file_path)


        # VIDEO GENERATION

        elif campaign_type.lower() == "video":

            video_prompt = final_prompt
            if video_timeframe:
                video_prompt = (
                    f"Create a {video_timeframe} long video advertisement based on the following campaign brief. "
                    f"marketing advertisement.\n\n"
                    f"{final_prompt}"
                )

            video_prompt += """
            AUDIO REQUIREMENTS:
            - Include natural ambient sound matching each scene
            - Include background music that is cinematic and brand-aligned
            - Include subtle sound effects (wind, room ambience, footsteps if relevant)
            - Ensure audio is synchronized with visuals
            """

            clean_ar = aspect_ratio.split(" ")[0] if aspect_ratio else "16:9"

            operation = ai_client.models.generate_videos(
                model=settings.VIDEO_GENERATION_MODEL,
                prompt=video_prompt,
                config=types.GenerateVideosConfig(
                    aspect_ratio=clean_ar
                )
            )

            while not operation.done:
                time.sleep(15)
                operation = ai_client.operations.get(operation=operation)
                print(f"[CELERY] Video {campaign_id} still rendering...")

            if operation.error:
                error_msg = operation.error.message if hasattr(operation.error, 'message') else str(operation.error)
                raise Exception(f"Google Veo API failed to render video: {error_msg}")

            if not operation.response or not hasattr(operation.response, 'generated_videos') or not operation.response.generated_videos:
                raise Exception("Google Veo API completed but returned an empty response.")

            video_uri = operation.response.generated_videos[0].video.uri
            file_name = f"asset_{campaign_id}.mp4"
            file_path = os.path.join(settings.LOCAL_UPLOAD_DIR, file_name)

            headers = {"x-goog-api-key": settings.GEMINI_API_KEY}

            with httpx.Client(timeout=300, follow_redirects=True, headers=headers) as http_client:
                video_response = http_client.get(video_uri)
                video_response.raise_for_status()

                with open(file_path, "wb") as f:
                    f.write(video_response.content)


        # CAROUSEL GENERATION

        elif campaign_type.lower() == "carousel":

            if number_of_posts < 2:
                raise Exception("Carousel requires at least 2 slides")
            if number_of_posts > 10:
                raise Exception("Maximum 10 slides allowed")

            image_urls = []
            carousel_folder_name = f"carousel_{campaign_id}"
            carousel_dir = os.path.join(settings.LOCAL_UPLOAD_DIR, carousel_folder_name)
            os.makedirs(carousel_dir, exist_ok=True)
            clean_ar = aspect_ratio.split(" ")[0] if aspect_ratio else "1:1"

            # 1. Extract assets once for the whole carousel
            logo_path, product_paths, style_paths = extract_and_categorize_assets(
                business_dna, 
                settings.LOCAL_UPLOAD_DIR
            )

            for ref_url in campaign_refs:
                ref_filename = ref_url.split("/")[-1]
                local_ref_path = os.path.join(settings.LOCAL_UPLOAD_DIR, "reference", ref_filename)
                
                if os.path.exists(local_ref_path):
                    style_paths.append(local_ref_path)
                    print(f"[CELERY] Injected specific carousel reference image: {local_ref_path}")


            has_assets = bool(logo_path or product_paths or style_paths)

            for slide_number in range(1, number_of_posts + 1):
                slide_prompt = f"""
                    Instagram carousel slide {slide_number} of {number_of_posts}.

                    {final_prompt}

                    Make this slide visually distinct while maintaining brand consistency.
                """

                if has_assets:
                    # Dynamically inject uploaded assets into each slide
                    contents = build_multimodal_contents(
                        logo_path=logo_path,
                        product_paths=product_paths,
                        style_ref_paths=style_paths,
                        campaign_brief=slide_prompt
                    )
                     
                    response = ai_client.models.generate_content(
                        model=settings.IMAGE_MODEL_ID,
                        contents=contents,
                    )

                    raw_data = None
                    if response.candidates and response.candidates[0].content.parts:
                        for part in response.candidates[0].content.parts:
                            if part.inline_data is not None:
                                raw_data = part.inline_data.data
                                break

                    if not raw_data:
                        raise Exception(f"Carousel Slide {slide_number} returned no image data.")

                else:
                    # Fallback to Text-Only for Carousels
                    response = ai_client.models.generate_images(
                        model=settings.IMAGE_GENERATION_MODEL,
                        prompt=slide_prompt,
                        config=types.GenerateImagesConfig(
                            number_of_images=1,
                            aspect_ratio=clean_ar,
                            output_mime_type="image/png"
                        )
                    )
                    raw_data = response.generated_images[0].image.image_bytes

                # Decode and Save Slide
                clean_image_bytes = decode_image_bytes(raw_data)
                file_name = f"asset_{campaign_id}_slide_{slide_number}.png"
                file_path = os.path.join(carousel_dir, file_name)
                save_as_png(clean_image_bytes, file_path)

                image_urls.append(f"/uploads/{carousel_folder_name}/{file_name}")

            campaign.output_artifact_url = json.dumps(image_urls)

        else:
            raise Exception(f"Unsupported campaign type: {campaign_type}")


        # SUCCESS & NOTIFICATION

        campaign.status = CampaignStatus.COMPLETED

        if campaign_type.lower() != "carousel":
            campaign.output_artifact_url = f"/uploads/{file_name}"

        success_notif = Notification(
                user_id=campaign.user_id,
                title="Campaign Ready!",
                message=f"Your {campaign_type} campaign '{campaign.title}' has finished generating."
        )
        db.add(success_notif)

        db.commit() 
        print(f"[CELERY] SUCCESS! Generated {campaign_type} for campaign {campaign_id}")

    except APIError as e:
        db.rollback()
        campaign.status = CampaignStatus.FAILED
        campaign.error_log = f"Google API Error: {str(e)}"
        
        error_notif = Notification(
            user_id=campaign.user_id,
            title="Generation Failed!",
            message=f"We couldn't generate your {campaign_type} campaign. Credits have been refunded."
        )
        db.add(error_notif)
        db.commit()
        print(f"[CELERY ERROR] Google API Error: {str(e)}")

    except Exception as e:
        db.rollback()
        print(f"[CELERY ERROR] System Error: {str(e)}")
        campaign.status = CampaignStatus.FAILED
        campaign.error_log = f"System Error: {str(e)}"
        db.commit()

    finally:
        db.close()