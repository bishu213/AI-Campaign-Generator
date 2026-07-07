from __future__ import annotations

import json
import re
from collections import Counter
from dataclasses import dataclass
from typing import Any
from urllib.parse import urljoin, urlparse

import requests
from bs4 import BeautifulSoup
from requests.adapters import HTTPAdapter
from urllib3.util.retry import Retry


class ScrapeError(Exception):
    """Raised when a target website cannot be analyzed."""


USER_AGENT = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/125.0 Safari/537.36 BrandDNA-Scraper/1.0"
)

MAX_HTML_BYTES = 3_000_000
MAX_CSS_BYTES = 1_000_000
MAX_CSS_FILES = 20
REQUEST_TIMEOUT = (5, 20)

COLOR_PATTERN = re.compile(
    r"(#[0-9a-fA-F]{3,8}\b|rgba?\([^)]+\)|hsla?\([^)]+\))"
)

FONT_PATTERN = re.compile(
    r"font-family\s*:\s*([^;}{]+)", re.IGNORECASE
)

STOPWORDS = {
    "a", "about", "all", "and", "are", "as", "at", "be", "by", "can", "for",
    "from", "has", "have", "in", "is", "it", "more", "of", "on", "or", "our",
    "that", "the", "this", "to", "we", "with", "you", "your",
}

GENERIC_FONTS = {
    "serif", "sans-serif", "monospace", "cursive", "fantasy", "system-ui",
    "ui-sans-serif", "ui-serif", "ui-monospace", "emoji",
}

TONE_KEYWORDS = {
    "Luxurious": {"luxury", "premium", "exclusive", "elegant", "crafted"},
    "Professional": {"enterprise", "professional", "trusted", "secure", "reliable"},
    "Innovative": {"ai", "automation", "future", "modern", "platform", "smart"},
    "Friendly": {"simple", "easy", "support", "help", "community"},
    "Bold": {"scale", "growth", "launch", "powerful", "fast"},
    "Sophisticated": {"strategy", "insight", "precision", "design", "bespoke"},
}

AUDIENCE_KEYWORDS = {
    "creative agencies": {"agency", "creative", "studio", "designers"},
    "marketing teams": {"marketing", "campaign", "brand", "content"},
    "business owners": {"business", "founder", "owner", "startup"},
    "developers": {"developer", "api", "code", "engineering"},
    "enterprise teams": {"enterprise", "teams", "workflow", "operations"},
    "customers": {"customer", "client", "users", "audience"},
}

PERSONALITY_KEYWORDS = {
    "Premium": {"premium", "luxury", "exclusive", "elegant"},
    "AI-forward": {"ai", "intelligent", "automated", "machine"},
    "Innovative": {"innovative", "modern", "future", "new"},
    "Trustworthy": {"trusted", "secure", "reliable", "proven"},
    "Human": {"human", "friendly", "community", "support"},
}

VISUAL_KEYWORDS = {
    "minimal": {"minimal", "clean", "simple"},
    "elegant": {"elegant", "premium", "luxury"},
    "modern": {"modern", "digital", "platform", "app"},
    "editorial": {"story", "journal", "magazine"},
    "technical": {"api", "developer", "docs", "code"},
}


@dataclass
class FetchResult:
    url: str
    html: str
    css_documents: list[str]
    status_code: int
    content_type: str


def scrape_brand_dna(
    url: str,
    title: str | None = None,
    *,
    include_evidence: bool = True,
    max_links: int = 25,
    max_images: int = 20,
    max_headings: int = 12,
    max_keywords: int = 16,
) -> dict[str, Any]:
    fetched = fetch_site(url)
    soup = BeautifulSoup(fetched.html, "html.parser")
    text = extract_text(fetched.html, soup)
    css_blob = "\n".join(fetched.css_documents)
    inline_style_blob = "\n".join(tag.get("style", "") for tag in soup.find_all(style=True))
    full_style_blob = f"{css_blob}\n{inline_style_blob}"

    metadata = extract_metadata(soup, fetched.url)
    colors = extract_colors(full_style_blob, soup)
    typography = extract_typography(full_style_blob, soup)
    headings = [clean_text(tag.get_text(" ", strip=True)) for tag in soup.find_all(["h1", "h2", "h3"])]
    headings = [item for item in headings if item][:max_headings]
    keywords = extract_keywords(text, limit=max_keywords)

    tone = classify_from_keywords(text, TONE_KEYWORDS, ["Professional", "Modern", "Trustworthy"])
    audience = classify_from_keywords(text, AUDIENCE_KEYWORDS, ["business owners", "marketing teams"])
    personality = classify_from_keywords(text, PERSONALITY_KEYWORDS, ["Premium", "Innovative"])
    visual = classify_from_keywords(text, VISUAL_KEYWORDS, ["modern", "clean"])

    response = {
        "input": {"url": url, "final_url": fetched.url, "title": title or "Untitled 1"},
        "business_dna": {
            "brand_colors": colors[:6],
            "typography": typography,
            "tone_of_voice": ", ".join(tone[:3]),
            "brand_personality": ", ".join(personality[:3]),
            "target_audience": ", ".join(audience[:3]),
            "visual_style": ", ".join(visual[:4]),
        },
        "website_data": {
            "site_title": metadata.get("title"),
            "description": metadata.get("description"),
            "logo": metadata.get("logo"),
            "headings": headings,
            "keywords": keywords,
            # "links": extract_links(soup, fetched.url, limit=max_links),
            # "images": extract_images(soup, fetched.url, limit=max_images),
            # "word_count": len(text.split()),
        },
        # "crawl": {
        #     "status_code": fetched.status_code,
        #     "content_type": fetched.content_type,
        #     "css_files_loaded": len(fetched.css_documents),
        # },
    }

    if include_evidence:
        response["evidence"] = {
            "sample_text": text[:1200],
            "open_graph": metadata.get("open_graph", {}),
            "structured_data": metadata.get("structured_data", [])[:3],
        }

    return response


def build_session() -> requests.Session:
    retry = Retry(
        total=2,
        connect=2,
        read=2,
        backoff_factor=0.4,
        status_forcelist=(429, 500, 502, 503, 504),
        allowed_methods=("GET", "HEAD"),
        raise_on_status=False,
    )
    adapter = HTTPAdapter(max_retries=retry, pool_connections=20, pool_maxsize=20)
    session = requests.Session()
    session.headers.update(
        {
            "User-Agent": USER_AGENT,
            "Accept": "text/html,application/xhtml+xml",
            "Accept-Language": "en-US,en;q=0.9",
        }
    )
    session.mount("http://", adapter)
    session.mount("https://", adapter)
    return session


def fetch_site(url: str) -> FetchResult:
    parsed = urlparse(url)
    if parsed.scheme not in {"http", "https"}:
        raise ScrapeError("Only http and https URLs are supported.")

    session = build_session()
    try:
        response = session.get(url, timeout=REQUEST_TIMEOUT, allow_redirects=True, stream=True)
        response.raise_for_status()
    except requests.RequestException as exc:
        raise ScrapeError(f"Could not fetch website: {exc}") from exc

    content_type = response.headers.get("content-type", "").lower()
    if "text/html" not in content_type:
        raise ScrapeError("The URL did not return an HTML page.")

    html = read_limited_response(response, MAX_HTML_BYTES)
    soup = BeautifulSoup(html, "html.parser")
    css_documents: list[str] = []
    for link in soup.find_all("link", rel=lambda value: value and "stylesheet" in value):
        if len(css_documents) >= MAX_CSS_FILES:
            break
        href = link.get("href")
        if not href:
            continue
        css_url = urljoin(response.url, href)
        try:
            css_response = session.get(css_url, timeout=REQUEST_TIMEOUT, stream=True)
            if css_response.ok and "text/css" in css_response.headers.get("content-type", "").lower():
                css_documents.append(read_limited_response(css_response, MAX_CSS_BYTES))
        except requests.RequestException:
            continue
    css_documents.extend(style.get_text("\n", strip=True) for style in soup.find_all("style"))
    return FetchResult(response.url, html, css_documents, response.status_code, content_type)


def read_limited_response(response: requests.Response, max_bytes: int) -> str:
    chunks: list[bytes] = []
    total = 0
    for chunk in response.iter_content(chunk_size=64_000):
        if not chunk:
            continue
        total += len(chunk)
        if total > max_bytes:
            raise ScrapeError(f"Response body exceeded {max_bytes} bytes.")
        chunks.append(chunk)
    encoding = response.encoding or response.apparent_encoding or "utf-8"
    return b"".join(chunks).decode(encoding, errors="replace")


def extract_text(html: str, soup: BeautifulSoup) -> str:
    readable_soup = BeautifulSoup(html, "html.parser")
    for tag in readable_soup(["script", "style", "noscript", "svg", "header", "footer", "nav"]):
        tag.decompose()
    main = readable_soup.find("main") or readable_soup.find("article") or readable_soup.body or readable_soup
    return clean_text(main.get_text(" ", strip=True))


def extract_metadata(soup: BeautifulSoup, base_url: str) -> dict[str, Any]:
    metadata: dict[str, Any] = {
        "title": clean_text(soup.title.string) if soup.title and soup.title.string else None,
        "description": None,
        "logo": None,
        "open_graph": {},
        "structured_data": [],
    }

    for tag in soup.find_all("meta"):
        key = tag.get("property") or tag.get("name")
        content = tag.get("content")
        if not key or not content:
            continue
        key = key.lower()
        if key in {"description", "og:description", "twitter:description"} and not metadata["description"]:
            metadata["description"] = clean_text(content)
        if key.startswith("og:"):
            metadata["open_graph"][key] = content

    icon = soup.find("link", rel=lambda value: value and any(item in value for item in ["icon", "apple-touch-icon"]))
    if icon and icon.get("href"):
        metadata["logo"] = urljoin(base_url, icon["href"])

    for script in soup.find_all("script", type="application/ld+json"):
        try:
            data = json.loads(script.string or "")
            metadata["structured_data"].append(data)
            logo = find_logo_in_json(data)
            if logo and not metadata["logo"]:
                metadata["logo"] = urljoin(base_url, logo)
        except json.JSONDecodeError:
            continue
    return metadata


def find_logo_in_json(value: Any) -> str | None:
    if isinstance(value, dict):
        logo = value.get("logo")
        if isinstance(logo, str):
            return logo
        if isinstance(logo, dict) and isinstance(logo.get("url"), str):
            return logo["url"]
        for item in value.values():
            found = find_logo_in_json(item)
            if found:
                return found
    if isinstance(value, list):
        for item in value:
            found = find_logo_in_json(item)
            if found:
                return found
    return None


def extract_colors(style_blob: str, soup: BeautifulSoup) -> list[dict[str, Any]]:
    colors: Counter[str] = Counter()
    for raw in COLOR_PATTERN.findall(style_blob):
        normalized = normalize_color(raw)
        if normalized:
            colors[normalized] += 1

    for meta in soup.find_all("meta", attrs={"name": "theme-color"}):
        normalized = normalize_color(meta.get("content", ""))
        if normalized:
            colors[normalized] += 8

    ranked = []
    for color, count in colors.most_common(24):
        if color.lower() in {"#fff", "#ffffff", "#000", "#000000", "transparent"}:
            count = max(1, count - 4)
        ranked.append({"hex": color, "usage_count": count})
    return ranked or [{"hex": "#0f172a", "usage_count": 1}, {"hex": "#ef4444", "usage_count": 1}]


def normalize_color(value: str) -> str | None:
    value = value.strip().lower()
    if value.startswith("#"):
        if len(value) == 5:
            alpha = value[4]
            if alpha == "0":
                return None
            return "#" + "".join(char * 2 for char in value[1:4])
        if len(value) >= 9 and value[7:9] == "00":
            return None
        hex_value = value[:7] if len(value) >= 7 else value
        if len(hex_value) == 4:
            return "#" + "".join(char * 2 for char in hex_value[1:])
        return hex_value
    if value.startswith("rgb"):
        nums = [int(float(item)) for item in re.findall(r"[\d.]+", value)[:3]]
        if len(nums) == 3:
            return "#" + "".join(f"{max(0, min(255, num)):02x}" for num in nums)
    return None


def extract_typography(style_blob: str, soup: BeautifulSoup) -> dict[str, str]:
    fonts: Counter[str] = Counter()
    for declaration in FONT_PATTERN.findall(style_blob):
        for font in declaration.split(","):
            cleaned = font.strip().strip("'\"")
            if cleaned and not cleaned.startswith("var(") and cleaned.lower() not in GENERIC_FONTS:
                fonts[cleaned] += 1

    for tag_name, weight in [("h1", 5), ("h2", 4), ("h3", 3), ("body", 2), ("p", 1)]:
        for tag in soup.find_all(tag_name)[:10]:
            style = tag.get("style", "")
            match = FONT_PATTERN.search(style)
            if match:
                fonts[match.group(1).split(",")[0].strip().strip("'\"")] += weight

    ranked = [font for font, _ in fonts.most_common(5)]
    heading = ranked[0] if ranked else "Inter"
    body = ranked[1] if len(ranked) > 1 else heading
    return {"headings": heading, "body": body, "font_stack": ranked}


def extract_links(soup: BeautifulSoup, base_url: str, limit: int = 25) -> list[dict[str, str]]:
    links = []
    seen = set()
    for anchor in soup.find_all("a", href=True):
        href = urljoin(base_url, anchor["href"])
        label = clean_text(anchor.get_text(" ", strip=True))
        if href in seen or href.startswith(("mailto:", "tel:", "javascript:")):
            continue
        seen.add(href)
        links.append({"label": label or href, "url": href})
        if len(links) >= limit:
            break
    return links


def extract_images(soup: BeautifulSoup, base_url: str, limit: int = 20) -> list[dict[str, str]]:
    images = []
    seen = set()
    for image in soup.find_all("img"):
        src = image.get("src") or image.get("data-src")
        if not src:
            continue
        src = urljoin(base_url, src)
        if src in seen:
            continue
        seen.add(src)
        images.append({"alt": clean_text(image.get("alt", "")), "url": src})
        if len(images) >= limit:
            break
    return images


def extract_keywords(text: str, limit: int = 16) -> list[str]:
    words = re.findall(r"[a-zA-Z][a-zA-Z-]{2,}", text.lower())
    counts = Counter(word for word in words if word not in STOPWORDS)
    return [word for word, _ in counts.most_common(limit)]


def classify_from_keywords(text: str, groups: dict[str, set[str]], fallback: list[str]) -> list[str]:
    lowered = text.lower()
    scores = []
    for label, words in groups.items():
        score = sum(lowered.count(word) for word in words)
        if score:
            scores.append((label, score))
    scores.sort(key=lambda item: item[1], reverse=True)
    labels = [label for label, _ in scores]
    return labels or fallback


def clean_text(value: str | None) -> str:
    return re.sub(r"\s+", " ", value or "").strip()
