#!/usr/bin/env python3
"""
Convert a web article (from a URL or saved HTML file) into a valid EPUB 3.0 file.

Usage:
    # Fetch directly with browser-like headers:
    python3 epubber.py https://example.com/article

    # Use HTML already captured by Playwright (e.g. from OpenCode / Playwright MCP):
    python3 epubber.py --html page.html --base-url https://example.com/article

    # Optional: fetch with local Playwright (if installed in this venv):
    python3 epubber.py --playwright https://example.com/article
"""

from __future__ import annotations

import argparse
import base64
import html
import mimetypes
import os
import re
import subprocess
import sys
import uuid
import warnings
import xml.etree.ElementTree as ET
import zipfile
from datetime import datetime, timezone
from pathlib import Path
from typing import Dict, List, Optional, Tuple
from urllib.parse import urljoin, urlparse

warnings.filterwarnings("ignore", message=".*urllib3 v2 only supports OpenSSL.*")
import requests
from bs4 import BeautifulSoup, Comment, NavigableString, Tag
from lxml import etree

USER_AGENT = (
    "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) "
    "AppleWebKit/537.36 (KHTML, like Gecko) "
    "Chrome/131.0.0.0 Safari/537.36"
)

DEFAULT_HEADERS = {
    "User-Agent": USER_AGENT,
    "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,image/avif,image/webp,*/*;q=0.8",
    "Accept-Language": "en-US,en;q=0.9",
    "Accept-Encoding": "gzip, deflate",
    "Upgrade-Insecure-Requests": "1",
}

ARTICLE_SELECTORS = [
    ".article-content",
    ".entry-content",
    "article",
    "main",
    "[role='main']",
]

REMOVE_SELECTORS = [
    # Scripts, embeds, interactive chrome, structural page furniture
    "script",
    "style",
    "noscript",
    "iframe",
    "form",
    "button",
    "input",
    "select",
    "textarea",
    "header",
    "footer",
    "nav",
    "aside",
    # Dark-mode / UI toggles
    ".ht-dm-article-toggle-wrap",
    "[class*='dark-mode-toggle']",
    "[class*='theme-toggle']",
    # Ads, sponsored blocks, WordPress Ad Inserter, inline promo banners
    "[class*='gpt-ad']",
    "[id*='gpt-ad']",
    "[class*='google-ad']",
    "[id*='google_ads']",
    "ins.adsbygoogle",
    ".code-block",
    "[class*='inline-promo']",
    "[class*='promo-box']",
    "[class*='promo-banner']",
    "[class*='promo-card']",
    "[class*='promo-unit']",
    "[class*='sponsored']",
    "[class*='advert']",
    "[id*='advert']",
    "[class*='ad-container']",
    "[class*='ad-wrapper']",
    "[class*='ad-slot']",
    "[class*='ad-unit']",
    "[class*='ad-banner']",
    "[class*='ad-box']",
    "[class*='ad-block']",
    "[class*='taboola']",
    "[id*='taboola']",
    "[class*='outbrain']",
    "[id*='outbrain']",
    "[class*='mgid']",
    "[class*='revcontent']",
    "[class*='mediavine']",
    "[class*='adthrive']",
    "[class*='raptive']",
    "[class*='ezoic']",
    "[class*='freestar']",
    "[class*='monumetric']",
    ".ads",
    # Social share buttons, share counts, follow bars
    "[class*='pk-share']",
    "[class*='share-button']",
    "[class*='share-bar']",
    "[class*='share-box']",
    "[class*='share-wrap']",
    "[class*='share-links']",
    "[class*='share-tools']",
    "[class*='share-count']",
    "[class*='share-icons']",
    "[class*='share-container']",
    "[class*='post-share']",
    "[class*='article-share']",
    "[class*='entry-share']",
    "[class*='social-share']",
    "[class*='social-bar']",
    "[class*='social-links']",
    "[class*='social-icons']",
    "[class*='social-buttons']",
    "[class*='social-follow']",
    "[class*='sharedaddy']",
    "[class*='addtoany']",
    "[class*='addthis']",
    "[class*='sharethis']",
    "[class*='heateor']",
    "[class*='dpsp-']",
    "[class*='mashsb']",
    "[class*='swp_social']",
    "[class*='a2a_']",
    "[id*='share-buttons']",
    "[id*='social-share']",
    # Newsletter signup, subscribe boxes, related/recommended recirc, comments, tags
    "[class*='newsletter']",
    "[class*='subscribe-box']",
    "[class*='subscription-box']",
    "[class*='signup-box']",
    "[class*='sign-up-box']",
    "[class*='optin']",
    "[class*='mailchimp']",
    "[class*='convertkit']",
    "[class*='jp-relatedposts']",
    "[class*='related-post']",
    "[class*='related-article']",
    "[class*='recommended-post']",
    "[class*='read-next']",
    "[class*='more-stories']",
    "[class*='trending-posts']",
    "[class*='popular-posts']",
    "[class*='recirc']",
    "[id*='recirc']",
    "[class*='recirculation']",
    "[id*='recirculation']",
    "[data-event-module*='recirc']",
    "[data-event-module*='related']",
    "[data-event-module*='recommended']",
    "[data-testid*='recirc']",
    "[data-testid*='related']",
    "[data-testid*='recommended']",
    "[data-testid*='topics']",
    "[aria-label='Advertisement' i]",
    "[class*='post-tags']",
    "[class*='entry-tags']",
    "[class*='article-tags']",
    "[class*='tag-links']",
    "[class*='breadcrumb']",
    "[class*='post-navigation']",
    "[class*='nav-links']",
    ".comments",
    "#comments",
    "[class*='comment-section']",
    "[class*='disqus']",
    # Embedded audio/video players and listen-to-article bars
    "audio",
    "video",
    "[class*='audio-player']",
    "[class*='video-player']",
    "[class*='media-player']",
    "[class*='listen-player']",
    "[class*='article-audio']",
    "[class*='speechkit']",
    "[class*='trinity-audio']",
    "[class*='beyondwords']",
    "[data-testid*='audio-player']",
    "[data-testid*='video-player']",
]

# Exact class/id tokens (split on non-alphanumeric chars) that identify non-article widgets
CLUTTER_CLASS_TOKENS = {
    "ad", "ads", "advert", "advertisement", "adunit", "adslot", "adbox",
    "adwrap", "adsense", "adthrive", "mediavine", "taboola", "outbrain",
    "sponsor", "sponsored", "promo", "promobox", "leaderboard", "billboard",
    "dfp", "gpt",
    "share", "sharer", "sharing", "sharedaddy", "social", "socials",
    "tweet", "pinterest", "addtoany", "addthis", "sharethis",
    "newsletter", "subscribe", "signup", "optin",
    "recirc", "recirculation", "related", "recommended", "recommendation",
    "recommendations", "disqus", "comments", "breadcrumbs",
    "cookie", "consent",
}

RELATED_SECTION_HEADINGS = {
    "recommended reading",
    "recommended",
    "recommended for you",
    "related",
    "related content",
    "related reading",
    "related stories",
    "related articles",
    "related posts",
    "related news",
    "related topics",
    "more stories",
    "more articles",
    "more on this topic",
    "more to explore",
    "explore more topics",
    "explore more",
    "read next",
    "read more",
    "further reading",
    "you may also like",
    "you might also like",
    "popular",
    "most popular",
    "most read",
    "trending",
    "trending now",
    "up next",
    "keep reading",
    "don't miss",
    "don’t miss",
    "editors' picks",
    "editors’ picks",
    "editor's picks",
    "editor’s picks",
    "topics",
    "tags",
    "filed under",
    "listen to this article",
    "watch next",
    "featured video",
}

RELATED_HEADING_PREFIXES = (
    "more from ",
    "more in ",
    "more on ",
    "sign up for ",
    "subscribe to ",
)

RECIRC_PARAGRAPH_PREFIX_RE = re.compile(
    r"^(?:read(?:\s+more)?|related|see\s+also|also\s+read|more|watch|listen|"
    r"from\s+the\s+[a-z0-9/\-\s]{2,35}\s+issue)\s*:",
    re.IGNORECASE,
)

PLAYER_TIMESTAMP_RE = re.compile(r"\b\d{1,2}:\d{2}(?::\d{2})?\b")
PLAYER_KEYWORDS = {
    "listen", "seek", "play", "pause", "mute", "unmute", "rewind",
    "1.0x", "1.25x", "1.5x", "2.0x", "audio", "transcript", "captions",
    "fullscreen", "playback", "speed",
}

SHARE_URL_SUBSTRINGS = (
    "facebook.com/sharer",
    "fb.com/sharer",
    "twitter.com/intent/",
    "twitter.com/share",
    "x.com/intent/",
    "x.com/share",
    "pinterest.com/pin/create",
    "linkedin.com/sharearticle",
    "linkedin.com/sharing/",
    "reddit.com/submit",
    "api.whatsapp.com/send",
    "wa.me/",
    "t.me/share",
    "bsky.app/intent/compose",
    "threads.net/intent/post",
    "tumblr.com/widgets/share",
    "getpocket.com/save",
    "flipboard.com/bookmarklet",
    "news.ycombinator.com/submitlink",
    "mailto:?subject=",
)

AD_LINK_SUBSTRINGS = (
    "doubleclick.net",
    "googlesyndication.com",
    "googleadservices.com",
    "amazon-adsystem.com",
    "utm_medium=banner",
    "utm_medium=display",
    "utm_medium=ad",
    "utm_campaign=display",
)

ALLOWED_TAGS = {
    "div", "section", "p", "span", "br", "hr",
    "h1", "h2", "h3", "h4", "h5", "h6",
    "blockquote", "pre", "code", "kbd", "samp",
    "ul", "ol", "li", "dl", "dt", "dd",
    "table", "caption", "thead", "tbody", "tfoot", "tr", "th", "td",
    "figure", "figcaption", "img",
    "a", "em", "strong", "i", "b", "u", "s", "del", "ins",
    "sub", "sup", "small", "mark", "abbr", "cite", "q", "time",
}

ALLOWED_ATTRS = {
    "a": {"href", "title"},
    "img": {"src", "alt", "title"},
    "th": {"colspan", "rowspan", "scope"},
    "td": {"colspan", "rowspan"},
    "ol": {"start", "type"},
    "abbr": {"title"},
    "blockquote": {"cite"},
    "q": {"cite"},
}

GLOBAL_ALLOWED_ATTRS = {"id", "lang", "dir"}

STYLE_CSS = """\
@charset "UTF-8";

body {
    font-family: Georgia, "Times New Roman", Times, serif;
    font-size: 1em;
    line-height: 1.7;
    margin: 5% 6%;
    color: #1a1a1a;
}

h1, h2, h3, h4, h5, h6 {
    font-family: Georgia, "Times New Roman", Times, serif;
    line-height: 1.3;
    margin-top: 1.6em;
    margin-bottom: 0.6em;
    page-break-after: avoid;
    break-after: avoid;
}

h1 {
    font-size: 1.8em;
    text-align: center;
    margin-top: 0.5em;
    margin-bottom: 0.8em;
}

h2 {
    font-size: 1.35em;
}

h3 {
    font-size: 1.15em;
}

p {
    text-align: justify;
    margin-top: 0;
    margin-bottom: 1em;
    hyphens: auto;
    -webkit-hyphens: auto;
}

img {
    max-width: 100%;
    height: auto;
    display: block;
    margin: 1.2em auto;
}

figure {
    margin: 1.5em 0;
    text-align: center;
    page-break-inside: avoid;
    break-inside: avoid;
}

figcaption {
    font-size: 0.88em;
    font-style: italic;
    color: #555555;
    margin-top: 0.4em;
    text-align: center;
}

blockquote {
    margin: 1.2em 1.5em;
    padding-left: 1em;
    border-left: 3px solid #cccccc;
    font-style: italic;
    color: #333333;
}

pre, code {
    font-family: Menlo, Consolas, "Courier New", monospace;
    font-size: 0.88em;
}

pre {
    background-color: #f5f5f5;
    padding: 0.8em 1em;
    overflow-x: auto;
    white-space: pre-wrap;
    word-wrap: break-word;
    line-height: 1.45;
}

ul, ol {
    margin: 0.8em 0 1em 1.4em;
}

li {
    margin-bottom: 0.4em;
}

table {
    border-collapse: collapse;
    width: 100%;
    margin: 1.2em 0;
    font-size: 0.92em;
}

th, td {
    border: 1px solid #cccccc;
    padding: 0.45em 0.6em;
    text-align: left;
}

th {
    background-color: #f2f2f2;
    font-weight: bold;
}

a {
    color: #1a4b8c;
    text-decoration: underline;
}

hr {
    border: none;
    border-top: 1px solid #cccccc;
    margin: 1.8em auto;
    width: 50%;
}

.title-page {
    text-align: center;
    margin-top: 18%;
}

.title-page h1 {
    font-size: 2em;
    margin-bottom: 0.6em;
}

.title-page .meta {
    font-size: 1em;
    color: #555555;
    text-align: center;
    margin-bottom: 0.5em;
}

.title-page .source {
    font-size: 0.85em;
    color: #666666;
    text-align: center;
    word-break: break-all;
    margin-top: 2em;
}
"""


def fetch_html_requests(url: str, timeout: int = 30) -> Tuple[str, str]:
    """Fetch HTML using requests with browser-like headers. Returns (html, final_url)."""
    resp = requests.get(url, headers=DEFAULT_HEADERS, timeout=timeout)
    resp.raise_for_status()
    if not resp.encoding or resp.encoding.lower() == "iso-8859-1":
        resp.encoding = resp.apparent_encoding or "utf-8"
    return resp.text, resp.url


def fetch_html_playwright(url: str, timeout: int = 45000) -> Tuple[str, str]:
    """Fetch rendered HTML using Playwright (prefers installed Google Chrome)."""
    try:
        from playwright.sync_api import sync_playwright
    except ImportError as exc:
        raise RuntimeError(
            "Playwright is not installed in this virtualenv. "
            "Either capture the HTML via OpenCode's Playwright tool and pass "
            "`--html page.html --base-url <url>`, or install it with: "
            f"{sys.executable} -m pip install playwright"
        ) from exc

    with sync_playwright() as p:
        try:
            browser = p.chromium.launch(channel="chrome", headless=True)
        except Exception:
            browser = p.chromium.launch(headless=True)
        try:
            context = browser.new_context(user_agent=USER_AGENT, viewport={"width": 1280, "height": 900})
            page = context.new_page()
            page.goto(url, wait_until="domcontentloaded", timeout=timeout)
            page.wait_for_timeout(1500)
            # Scroll down gently to trigger lazy-loaded images
            page.evaluate(
                """async () => {
                    for (let y = 0; y < document.body.scrollHeight; y += 600) {
                        window.scrollTo(0, y);
                        await new Promise(r => setTimeout(r, 120));
                    }
                    window.scrollTo(0, 0);
                }"""
            )
            page.wait_for_timeout(1000)
            content = page.content()
            final_url = page.url
        finally:
            browser.close()
    return content, final_url


def extract_metadata(soup: BeautifulSoup, source_url: str) -> Dict[str, str]:
    """Extract article title, author, date, and site name."""
    def meta_content(*selectors: str) -> str:
        for sel in selectors:
            tag = soup.select_one(sel)
            if tag:
                val = tag.get("content") or tag.get_text(" ", strip=True)
                if val and str(val).strip():
                    return str(val).strip()
        return ""

    title = meta_content(
        "meta[property='og:title']",
        "meta[name='twitter:title']",
        "h1.entry-title",
        "h1.article-title",
        "article h1",
        "h1",
        "title",
    ) or "Untitled Article"

    author = meta_content(
        "meta[name='author']",
        "meta[property='article:author']",
        "[rel='author']",
        ".author-name",
        ".byline",
        ".author",
    )
    # Ignore URLs accidentally placed in article:author
    if author.startswith(("http://", "https://")):
        author = ""

    published = meta_content(
        "meta[property='article:published_time']",
        "meta[name='publish-date']",
        "meta[name='date']",
    )
    if not published:
        time_tag = soup.select_one("article time[datetime], time[datetime]")
        if time_tag:
            published = str(time_tag.get("datetime") or time_tag.get_text(" ", strip=True)).strip()

    # Format ISO date cleanly if possible
    if published:
        m = re.match(r"(\d{4}-\d{2}-\d{2})", published)
        if m:
            published = m.group(1)

    site_name = meta_content("meta[property='og:site_name']")
    if not site_name and source_url:
        site_name = urlparse(source_url).netloc

    # Strip redundant trailing " | Site Name" or " - Site Name" suffix from title
    if site_name and title:
        for sep in (" | ", " - ", " – ", " — ", " :: "):
            suffix = f"{sep}{site_name}"
            if title.lower().endswith(suffix.lower()) and len(title) > len(suffix) + 8:
                title = title[: -len(suffix)].strip()
                break

    lang = ""
    html_tag = soup.find("html")
    if html_tag and html_tag.get("lang"):
        lang = str(html_tag["lang"]).strip().split("_")[0]
    if not lang:
        lang = "en"

    return {
        "title": title,
        "author": author or site_name or "Unknown Author",
        "published": published,
        "site_name": site_name,
        "source_url": source_url,
        "lang": lang,
    }


def find_article_container(soup: BeautifulSoup, custom_selector: Optional[str] = None) -> Tag:
    """Locate the main article body container."""
    selectors = ([custom_selector] if custom_selector else []) + ARTICLE_SELECTORS
    for sel in selectors:
        candidates = soup.select(sel)
        if candidates:
            # Pick the candidate with the most text content
            best = max(candidates, key=lambda el: len(el.get_text(" ", strip=True)))
            if len(best.get_text(" ", strip=True)) > 100 or custom_selector == sel:
                return best
    if soup.body:
        return soup.body
    return soup


def pick_best_image_url(img: Tag, base_url: str) -> Optional[str]:
    """Select the highest-quality non-placeholder URL for an <img> tag."""
    def parse_srcset(srcset_val: str) -> Optional[str]:
        best_url = None
        best_score = -1.0
        for part in srcset_val.split(","):
            tokens = part.strip().split()
            if not tokens:
                continue
            url_part = tokens[0]
            if url_part.startswith("data:"):
                continue
            score = 0.0
            if len(tokens) > 1:
                desc = tokens[1].lower()
                if desc.endswith("w"):
                    try:
                        score = float(desc[:-1])
                    except ValueError:
                        pass
                elif desc.endswith("x"):
                    try:
                        score = float(desc[:-1]) * 1000.0
                    except ValueError:
                        pass
            if score >= best_score:
                best_score = score
                best_url = url_part
        return best_url

    candidates: List[str] = []
    # Prefer images already captured in-browser by Playwright MCP (bypasses hotlink/TLS blocks)
    captured = img.get("data-captured-src")
    if captured and isinstance(captured, str) and captured.strip().startswith("data:image/"):
        return captured.strip()

    for attr in ("data-pk-src", "data-src", "data-lazy-src", "data-original", "data-actualsrc"):
        val = img.get(attr)
        if val and isinstance(val, str) and val.strip():
            candidates.append(val.strip())

    for attr in ("data-pk-srcset", "data-srcset", "srcset"):
        val = img.get(attr)
        if val and isinstance(val, str) and val.strip():
            best = parse_srcset(val)
            if best:
                candidates.append(best)

    src = img.get("src")
    if src and isinstance(src, str) and src.strip():
        candidates.append(src.strip())

    for raw in candidates:
        if raw.startswith("data:image/svg+xml"):
            continue  # Skip lazy-load SVG placeholders
        if raw.startswith("data:image/"):
            return raw
        if raw.startswith("data:"):
            continue
        return urljoin(base_url, raw) if base_url else raw
    return None


def detect_image_mime_and_ext(data: bytes, content_type: str, url: str) -> Tuple[str, str]:
    """Detect real image MIME type & extension from magic bytes, header, or URL."""
    if data.startswith(b"\xff\xd8\xff"):
        return "image/jpeg", ".jpg"
    if data.startswith(b"\x89PNG\r\n\x1a\n"):
        return "image/png", ".png"
    if data.startswith((b"GIF87a", b"GIF89a")):
        return "image/gif", ".gif"
    if len(data) >= 12 and data[:4] == b"RIFF" and data[8:12] == b"WEBP":
        return "image/webp", ".webp"
    if len(data) >= 12 and data[4:8] == b"ftyp" and b"avif" in data[8:16]:
        return "image/avif", ".avif"
    stripped = data.lstrip()[:64].lower()
    if stripped.startswith(b"<svg") or (stripped.startswith(b"<?xml") and b"<svg" in data[:512].lower()):
        return "image/svg+xml", ".svg"

    ct = (content_type or "").split(";")[0].strip().lower()
    if ct == "image/jpg":
        ct = "image/jpeg"
    ext_map = {
        "image/jpeg": ".jpg",
        "image/png": ".png",
        "image/gif": ".gif",
        "image/webp": ".webp",
        "image/svg+xml": ".svg",
        "image/avif": ".avif",
    }
    if ct in ext_map:
        return ct, ext_map[ct]

    guessed, _ = mimetypes.guess_type(urlparse(url).path)
    if guessed == "image/jpg":
        guessed = "image/jpeg"
    if guessed in ext_map:
        return guessed, ext_map[guessed]

    return "image/jpeg", ".jpg"


def _is_share_href(href: str) -> bool:
    low = (href or "").strip().lower()
    return any(pat in low for pat in SHARE_URL_SUBSTRINGS)


def _is_ad_href(href: str) -> bool:
    low = (href or "").strip().lower()
    return any(pat in low for pat in AD_LINK_SUBSTRINGS)


def _has_clutter_token(tag: Tag) -> bool:
    if not getattr(tag, "attrs", None):
        return False
    raw_parts: List[str] = []
    for attr in ("class", "id", "role", "aria-label"):
        val = tag.get(attr)
        if isinstance(val, list):
            raw_parts.extend(str(v) for v in val)
        elif val:
            raw_parts.append(str(val))
    if not raw_parts:
        return False
    tokens = set(re.split(r"[^a-z0-9]+", " ".join(raw_parts).lower()))
    return bool(tokens & CLUTTER_CLASS_TOKENS)


def _looks_like_substantial_prose(tag: Tag) -> bool:
    """Safety guard so heuristic clutter rules never remove the main article body."""
    paragraphs = tag.find_all("p")
    long_p = sum(1 for p in paragraphs if len(p.get_text(" ", strip=True)) >= 80)
    return long_p >= 3 or len(tag.get_text(" ", strip=True)) >= 900


def _is_tracking_pixel(img: Tag) -> bool:
    for dim in ("width", "height"):
        val = str(img.get(dim) or "").strip().lower().rstrip("px")
        if val.isdigit() and 0 < int(val) <= 3:
            return True
    return False


def _strip_media_players(root: Tag) -> None:
    """
    Strip audio/video player widgets (e.g. 'Listen 1.0x Seek 0:00 19:53')
    BEFORE individual <button>/<input> controls are decomposed.
    Preserves sibling editorial hero images by skipping containers that hold <img>
    unless the container explicitly holds a <video> tag.
    """
    # Walk deepest-first so we remove the tightest player wrapper without touching sibling hero images
    candidates = list(root.find_all(["div", "section", "aside"]))
    candidates.reverse()
    for el in candidates:
        if el is root or getattr(el, "attrs", None) is None:
            continue
        if _looks_like_substantial_prose(el):
            continue

        has_video = bool(el.find("video"))
        has_img = bool(el.find("img"))
        if has_img and not has_video:
            continue

        text = el.get_text(" ", strip=True)
        if len(text) > 260:
            continue

        low_text = text.lower()
        tokens = set(re.split(r"[^a-z0-9.]+", low_text))
        has_time = bool(PLAYER_TIMESTAMP_RE.search(text))
        has_slider = bool(el.find(attrs={"role": "slider"}) or el.find("input", attrs={"type": "range"}))
        has_audio = bool(el.find("audio"))
        kw_hits = tokens & PLAYER_KEYWORDS

        aria_blob = " ".join(
            str(t.get("aria-label") or "").lower()
            for t in [el] + el.find_all(["button", "input", "div", "span"], attrs={"aria-label": True})
        )
        has_player_aria = any(
            k in aria_blob
            for k in ("seek", "rewind", "decrease speed", "increase speed", "play audio", "play video", "audio player", "video player")
        )

        if (
            has_audio
            or has_video
            or (has_slider and (has_time or kw_hits or has_player_aria))
            or (has_time and len(kw_hits) >= 2)
            or (has_time and has_player_aria)
        ):
            el.decompose()


def _is_related_heading_text(text: str) -> bool:
    norm = re.sub(r"\s+", " ", (text or "").strip()).rstrip(":").lower()
    if not norm or len(norm) > 65:
        return False
    if norm in RELATED_SECTION_HEADINGS:
        return True
    return any(norm.startswith(pref) for pref in RELATED_HEADING_PREFIXES)


def _strip_related_sections(root: Tag) -> None:
    """
    Remove 'Recommended Reading', 'Related Content', 'Explore More Topics',
    'More from ...' blocks even when sites use hashed CSS-module class names.
    """
    heading_tags = ["h2", "h3", "h4", "h5", "h6", "div", "p", "span", "header"]
    for h in list(root.find_all(heading_tags)):
        if h is root or getattr(h, "attrs", None) is None:
            continue
        # Only match leaf-ish heading/label elements (not whole page wrappers)
        if h.find(["p", "ul", "ol", "article", "section", "table"]):
            continue
        htext = h.get_text(" ", strip=True)
        if not _is_related_heading_text(htext):
            continue

        # Climb to the tightest enclosing container (<section>, <aside>, or <div>)
        # that holds this heading + its related links/list without engulfing real article prose
        target = h
        cur = h.parent
        while cur is not None and cur is not root and getattr(cur, "name", None) in ("div", "section", "aside"):
            if _looks_like_substantial_prose(cur):
                break
            # Stop climbing if this container includes paragraphs of real body prose outside lists/cards
            direct_prose = [
                p for p in cur.find_all("p", recursive=False)
                if len(p.get_text(" ", strip=True)) >= 80
            ]
            if direct_prose:
                break
            target = cur
            if cur.name in ("section", "aside"):
                break
            # If this div already wraps the heading plus a list or multiple links, we've found the widget box
            if cur.find(["ul", "ol"]) or len(cur.find_all("a", href=True)) >= 2:
                break
            cur = cur.parent

        if target is not root and getattr(target, "attrs", None) is not None:
            target.decompose()


def _strip_recirc_paragraphs(root: Tag) -> None:
    """
    Strip inline injected recirculation link paragraphs such as:
    - 'Read: NATO's nightmare'
    - 'From the November 2026 issue: The Baltic states prepare for war'
    - 'Related: ...' / 'See also: ...'
    """
    for p in list(root.find_all("p")):
        if getattr(p, "attrs", None) is None:
            continue
        text = p.get_text(" ", strip=True)
        if not text or len(text) > 220:
            continue
        links = p.find_all("a", href=True)
        if not links:
            continue
        if not RECIRC_PARAGRAPH_PREFIX_RE.match(text):
            continue
        # Confirm the paragraph is essentially just the prefix + link(s), not a real prose sentence
        non_link = text
        for a in links:
            non_link = non_link.replace(a.get_text(" ", strip=True), "")
        non_link = re.sub(r"[\s:–—\-|·•]+", " ", non_link).strip()
        if len(non_link) <= 45:
            p.decompose()


def _prune_empty_elements(root: Tag) -> None:
    """Iteratively remove empty layout/wrapper elements left behind after stripping clutter."""
    prunable = {"div", "section", "figure", "p", "ul", "ol", "li", "span", "a", "i", "b", "em", "strong"}
    media_or_void = {"img", "hr", "br", "table"}
    changed = True
    while changed:
        changed = False
        for tag in list(root.find_all(prunable)):
            if not getattr(tag, "name", None) or tag is root:
                continue
            if tag.get_text(" ", strip=True):
                continue
            if tag.find(media_or_void):
                continue
            tag.decompose()
            changed = True


def clean_and_embed_images(
    container: Tag,
    meta: Dict[str, str],
    base_url: str,
    session: requests.Session,
    extra_remove_selectors: Optional[List[str]] = None,
) -> Tuple[List[Dict[str, object]], Tag, List[Tuple[str, str]]]:
    """
    Remove ads, social widgets, promos, and unwanted elements, download/embed
    remaining article images, and sanitize tags/attributes for strict XHTML.
    Returns (images, cleaned_root, toc_entries).
    """
    # Work on a standalone copy so original soup isn't mutated unexpectedly
    frag = BeautifulSoup(f"<div>{container.decode_contents()}</div>", "lxml")
    root = frag.body.find("div") if frag.body else frag

    # 1. Remove HTML comments
    for comment in root.find_all(string=lambda text: isinstance(text, Comment)):
        comment.extract()

    # 1b. Strip audio/video player widgets BEFORE individual buttons/inputs are removed
    _strip_media_players(root)

    # 2. Remove unwanted elements by CSS selector (built-in + optional user overrides)
    all_remove = REMOVE_SELECTORS + (extra_remove_selectors or [])
    for sel in all_remove:
        try:
            for el in root.select(sel):
                if el is not root:
                    el.decompose()
        except Exception:
            pass

    # 2b. Strip related/recommended reading & topic-tag sections and inline recirculation links
    _strip_related_sections(root)
    _strip_recirc_paragraphs(root)

    # 3. Remove elements referencing ad scripts/networks or matching clutter class/id tokens
    for el in list(root.find_all(True)):
        if el is root or not getattr(el, "attrs", None):
            continue
        attr_blob = " ".join(
            " ".join(v) if isinstance(v, list) else str(v)
            for v in el.attrs.values()
        ).lower()
        if "doubleclick" in attr_blob or "gpt.js" in attr_blob or "gpt-ad" in attr_blob or "googlesyndication" in attr_blob:
            el.decompose()
            continue
        if el.name in ("div", "section", "aside", "figure", "ul", "ol", "p", "span") and _has_clutter_token(el):
            if not _looks_like_substantial_prose(el):
                el.decompose()

    # 3b. Detect & strip social share widgets / share-count containers by share-intent URLs
    for container_el in list(root.find_all(["div", "section", "ul", "ol", "p"])):
        if container_el is root or getattr(container_el, "attrs", None) is None:
            continue
        links = container_el.find_all("a", href=True)
        share_links = [a for a in links if _is_share_href(str(a.get("href", "")))]
        if len(share_links) >= 2 and not _looks_like_substantial_prose(container_el):
            # Strip enclosing share/count bar (e.g. "Total 0 Shares / Tweet 0 / Pin it 0")
            non_link_text = container_el.get_text(" ", strip=True)
            for a in links:
                non_link_text = non_link_text.replace(a.get_text(" ", strip=True), "")
            if len(non_link_text.strip()) < 140:
                container_el.decompose()

    # Also remove any remaining standalone share links
    for a in list(root.find_all("a", href=True)):
        if getattr(a, "attrs", None) is None:
            continue
        if _is_share_href(str(a.get("href", ""))):
            a.decompose()

    # 3c. Remove clickable ad/promo banner blocks (e.g. <figure><a href="...?utm_medium=banner"><img/></a></figure>)
    for fig in list(root.find_all(["figure", "div", "p"])):
        if fig is root or getattr(fig, "attrs", None) is None:
            continue
        if fig.get_text(" ", strip=True):
            continue
        links = fig.find_all("a", href=True)
        if links and all(_is_ad_href(str(a.get("href", ""))) or _has_clutter_token(a) for a in links):
            fig.decompose()

    # 4. Unwrap <picture> tags so their inner <img> stands cleanly
    for pic in root.find_all("picture"):
        for src_tag in pic.find_all("source"):
            src_tag.decompose()
        pic.unwrap()

    # 5. Remove inline <svg> UI icons
    for svg in root.find_all("svg"):
        svg.decompose()

    # 6. Download images and rewrite <img> tags (skipping tracking pixels & ad images)
    images: List[Dict[str, object]] = []
    url_to_href: Dict[str, str] = {}
    img_headers = {
        "User-Agent": USER_AGENT,
        "Accept": "image/avif,image/webp,image/apng,image/*,*/*;q=0.8",
    }
    if base_url:
        img_headers["Referer"] = base_url

    for img in list(root.find_all("img")):
        if getattr(img, "attrs", None) is None:
            continue
        if _is_tracking_pixel(img) or _has_clutter_token(img):
            img.decompose()
            continue
        parent_a = img.find_parent("a")
        if parent_a and (_is_ad_href(str(parent_a.get("href", ""))) or _has_clutter_token(parent_a)):
            img.decompose()
            continue

        img_url = pick_best_image_url(img, base_url)
        if not img_url:
            img.decompose()
            continue

        if img_url in url_to_href:
            local_href = url_to_href[img_url]
        else:
            try:
                if img_url.startswith("data:image/") and ";base64," in img_url:
                    header_part, b64_part = img_url.split(";base64,", 1)
                    raw_bytes = base64.b64decode(b64_part)
                    header_ct = header_part[len("data:"):]
                else:
                    resp = session.get(img_url, headers=img_headers, timeout=25)
                    resp.raise_for_status()
                    raw_bytes = resp.content
                    header_ct = resp.headers.get("Content-Type", "")
                if not raw_bytes:
                    raise ValueError("Empty image response")
                mime, ext = detect_image_mime_and_ext(raw_bytes, header_ct, img_url)
                idx = len(images) + 1
                filename = f"image_{idx:03d}{ext}"
                local_href = f"images/{filename}"
                images.append(
                    {
                        "id": f"img_{idx:03d}",
                        "href": local_href,
                        "media_type": mime,
                        "data": raw_bytes,
                    }
                )
                url_to_href[img_url] = local_href
            except Exception as exc:
                print(f"[warn] Failed to download image {img_url[:120]}: {exc}", file=sys.stderr)
                img.decompose()
                continue

        alt_text = str(img.get("alt") or "").strip()
        title_text = str(img.get("title") or "").strip()
        img.attrs.clear()
        img["src"] = local_href
        img["alt"] = alt_text
        if title_text:
            img["title"] = title_text

    # 7. Sanitize tags & attributes for strict XHTML
    seen_ids = set()
    valid_id_re = re.compile(r"^[A-Za-z_][A-Za-z0-9_.:-]*$")

    for tag in list(root.find_all(True)):
        name = tag.name.lower() if tag.name else ""
        if name not in ALLOWED_TAGS:
            tag.unwrap()
            continue

        allowed_for_tag = GLOBAL_ALLOWED_ATTRS | ALLOWED_ATTRS.get(name, set())
        cleaned_attrs: Dict[str, str] = {}

        for attr_name, attr_val in list(tag.attrs.items()):
            attr_lower = attr_name.lower()
            if attr_lower not in allowed_for_tag:
                continue
            val_str = " ".join(attr_val) if isinstance(attr_val, list) else str(attr_val)
            val_str = val_str.strip()
            if not val_str and attr_lower != "alt":
                continue

            if attr_lower == "id":
                if not valid_id_re.match(val_str) or val_str in seen_ids:
                    continue
                seen_ids.add(val_str)
            elif attr_lower == "href":
                if val_str.lower().startswith("javascript:"):
                    continue
                if base_url and not val_str.startswith(("#", "http://", "https://", "mailto:")):
                    val_str = urljoin(base_url, val_str)

            cleaned_attrs[attr_lower] = val_str

        tag.attrs = cleaned_attrs

    # 7b. Drop duplicate top-level <h1> if it repeats the extracted title
    first_h1 = root.find("h1")
    if first_h1:
        h1_low = first_h1.get_text(" ", strip=True).lower()
        title_low = meta["title"].strip().lower()
        if h1_low == title_low or h1_low.startswith(title_low + " |") or h1_low.startswith(title_low + " -") or h1_low.startswith(title_low + " –") or h1_low.startswith(title_low + " —"):
            first_h1.decompose()

    # 7c. Prune empty wrappers / ad placeholders / icon tags left behind
    _prune_empty_elements(root)

    # 8. Add IDs to h2/h3 headings for Table of Contents
    toc_entries: List[Tuple[str, str]] = []
    heading_counter = 0
    for h in root.find_all(["h2", "h3"]):
        heading_text = h.get_text(" ", strip=True)
        if not heading_text:
            continue
        hid = h.get("id")
        if not hid:
            heading_counter += 1
            hid = f"sec-{heading_counter}"
            while hid in seen_ids:
                heading_counter += 1
                hid = f"sec-{heading_counter}"
            seen_ids.add(hid)
            h["id"] = hid
        toc_entries.append((hid, heading_text))

    return images, root, toc_entries


def bs4_to_strict_xhtml_body(root: Tag) -> str:
    """Serialize a cleaned BeautifulSoup fragment to strict XML-valid XHTML markup."""
    # Parse with lxml HTML parser, then serialize inner children as strict XML
    raw_html = f"<div>{root.decode_contents()}</div>"
    doc = etree.HTML(raw_html)
    wrapper = doc.find(".//body/div")
    if wrapper is None:
        return ""
    parts: List[str] = []
    if wrapper.text and wrapper.text.strip():
        parts.append(html.escape(wrapper.text, quote=False))
    for child in wrapper:
        parts.append(etree.tostring(child, method="xml", encoding="unicode"))
    return "\n".join(parts)


def xml_escape(text: str) -> str:
    """Escape text for XML content/attributes."""
    return (
        text.replace("&", "&amp;")
        .replace("<", "&lt;")
        .replace(">", "&gt;")
        .replace('"', "&quot;")
        .replace("'", "&apos;")
    )


def build_title_xhtml(meta: Dict[str, str]) -> str:
    lines = [
        '<?xml version="1.0" encoding="UTF-8"?>',
        "<!DOCTYPE html>",
        f'<html xmlns="http://www.w3.org/1999/xhtml" xmlns:epub="http://www.idpf.org/2007/ops" xml:lang="{xml_escape(meta["lang"])}" lang="{xml_escape(meta["lang"])}">',
        "<head>",
        '  <meta charset="UTF-8"/>',
        f'  <title>{xml_escape(meta["title"])}</title>',
        '  <link rel="stylesheet" type="text/css" href="style.css"/>',
        "</head>",
        "<body>",
        '  <div class="title-page">',
        f'    <h1>{xml_escape(meta["title"])}</h1>',
    ]
    if meta.get("author"):
        lines.append(f'    <p class="meta">{xml_escape(meta["author"])}</p>')
    if meta.get("published"):
        lines.append(f'    <p class="meta">{xml_escape(meta["published"])}</p>')
    if meta.get("source_url"):
        esc_url = xml_escape(meta["source_url"])
        lines.append(f'    <p class="source">Source: <a href="{esc_url}">{esc_url}</a></p>')
    lines.extend(["  </div>", "</body>", "</html>"])
    return "\n".join(lines) + "\n"


def build_chapter_xhtml(meta: Dict[str, str], body_xhtml: str) -> str:
    return (
        '<?xml version="1.0" encoding="UTF-8"?>\n'
        "<!DOCTYPE html>\n"
        f'<html xmlns="http://www.w3.org/1999/xhtml" xmlns:epub="http://www.idpf.org/2007/ops" xml:lang="{xml_escape(meta["lang"])}" lang="{xml_escape(meta["lang"])}">\n'
        "<head>\n"
        '  <meta charset="UTF-8"/>\n'
        f'  <title>{xml_escape(meta["title"])}</title>\n'
        '  <link rel="stylesheet" type="text/css" href="style.css"/>\n'
        "</head>\n"
        "<body>\n"
        f'  <h1>{xml_escape(meta["title"])}</h1>\n'
        f"{body_xhtml}\n"
        "</body>\n"
        "</html>\n"
    )


def build_nav_xhtml(meta: Dict[str, str], toc_entries: List[Tuple[str, str]]) -> str:
    items = [
        '      <li><a href="title.xhtml">Title Page</a></li>',
        f'      <li><a href="chapter.xhtml">{xml_escape(meta["title"])}</a>',
    ]
    if toc_entries:
        items.append("        <ol>")
        for hid, htext in toc_entries:
            items.append(f'          <li><a href="chapter.xhtml#{xml_escape(hid)}">{xml_escape(htext)}</a></li>')
        items.append("        </ol>")
    items.append("      </li>")

    return (
        '<?xml version="1.0" encoding="UTF-8"?>\n'
        "<!DOCTYPE html>\n"
        f'<html xmlns="http://www.w3.org/1999/xhtml" xmlns:epub="http://www.idpf.org/2007/ops" xml:lang="{xml_escape(meta["lang"])}" lang="{xml_escape(meta["lang"])}">\n'
        "<head>\n"
        '  <meta charset="UTF-8"/>\n'
        "  <title>Table of Contents</title>\n"
        '  <link rel="stylesheet" type="text/css" href="style.css"/>\n'
        "</head>\n"
        "<body>\n"
        '  <nav epub:type="toc" id="toc">\n'
        "    <h1>Table of Contents</h1>\n"
        "    <ol>\n"
        + "\n".join(items)
        + "\n    </ol>\n"
        "  </nav>\n"
        "</body>\n"
        "</html>\n"
    )


def build_content_opf(meta: Dict[str, str], images: List[Dict[str, object]]) -> str:
    book_uuid = f"urn:uuid:{uuid.uuid4()}"
    modified = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")

    manifest_items = [
        '    <item id="nav" href="nav.xhtml" media-type="application/xhtml+xml" properties="nav"/>',
        '    <item id="title" href="title.xhtml" media-type="application/xhtml+xml"/>',
        '    <item id="chapter" href="chapter.xhtml" media-type="application/xhtml+xml"/>',
        '    <item id="css" href="style.css" media-type="text/css"/>',
    ]
    for img in images:
        manifest_items.append(
            f'    <item id="{xml_escape(str(img["id"]))}" '
            f'href="{xml_escape(str(img["href"]))}" '
            f'media-type="{xml_escape(str(img["media_type"]))}"/>'
        )

    date_line = (
        f'    <dc:date>{xml_escape(meta["published"])}</dc:date>\n'
        if meta.get("published")
        else ""
    )
    source_line = (
        f'    <dc:source>{xml_escape(meta["source_url"])}</dc:source>\n'
        if meta.get("source_url")
        else ""
    )

    return (
        '<?xml version="1.0" encoding="UTF-8"?>\n'
        '<package xmlns="http://www.idpf.org/2007/opf" version="3.0" unique-identifier="bookid">\n'
        '  <metadata xmlns:dc="http://purl.org/dc/elements/1.1/">\n'
        f'    <dc:identifier id="bookid">{book_uuid}</dc:identifier>\n'
        f'    <dc:title>{xml_escape(meta["title"])}</dc:title>\n'
        f'    <dc:creator>{xml_escape(meta["author"])}</dc:creator>\n'
        f'    <dc:language>{xml_escape(meta["lang"])}</dc:language>\n'
        f"{date_line}"
        f"{source_line}"
        f'    <meta property="dcterms:modified">{modified}</meta>\n'
        "  </metadata>\n"
        "  <manifest>\n"
        + "\n".join(manifest_items)
        + "\n  </manifest>\n"
        "  <spine>\n"
        '    <itemref idref="title"/>\n'
        '    <itemref idref="chapter"/>\n'
        "  </spine>\n"
        "</package>\n"
    )


CONTAINER_XML = """\
<?xml version="1.0" encoding="UTF-8"?>
<container version="1.0" xmlns="urn:oasis:names:tc:opendocument:xmlns:container">
  <rootfiles>
    <rootfile full-path="OEBPS/content.opf" media-type="application/oebps-package+xml"/>
  </rootfiles>
</container>
"""


def write_epub(
    output_path: Path,
    meta: Dict[str, str],
    body_xhtml: str,
    images: List[Dict[str, object]],
    toc_entries: List[Tuple[str, str]],
) -> None:
    """Package all EPUB 3.0 components into a valid ZIP archive."""
    with zipfile.ZipFile(output_path, "w") as zf:
        # 1. mimetype MUST be first and uncompressed, with no trailing newline
        zf.writestr("mimetype", b"application/epub+zip", compress_type=zipfile.ZIP_STORED)

        # 2. Container & package metadata
        zf.writestr("META-INF/container.xml", CONTAINER_XML.encode("utf-8"), compress_type=zipfile.ZIP_DEFLATED)
        zf.writestr("OEBPS/content.opf", build_content_opf(meta, images).encode("utf-8"), compress_type=zipfile.ZIP_DEFLATED)
        zf.writestr("OEBPS/nav.xhtml", build_nav_xhtml(meta, toc_entries).encode("utf-8"), compress_type=zipfile.ZIP_DEFLATED)
        zf.writestr("OEBPS/title.xhtml", build_title_xhtml(meta).encode("utf-8"), compress_type=zipfile.ZIP_DEFLATED)
        zf.writestr("OEBPS/chapter.xhtml", build_chapter_xhtml(meta, body_xhtml).encode("utf-8"), compress_type=zipfile.ZIP_DEFLATED)
        zf.writestr("OEBPS/style.css", STYLE_CSS.encode("utf-8"), compress_type=zipfile.ZIP_DEFLATED)

        # 3. Embedded images
        for img in images:
            zf.writestr(f"OEBPS/{img['href']}", img["data"], compress_type=zipfile.ZIP_DEFLATED)


def validate_epub(epub_path: Path) -> None:
    """Verify EPUB ZIP structure, strict XML parsing, and image integrity."""
    with zipfile.ZipFile(epub_path, "r") as zf:
        infos = zf.infolist()
        if not infos or infos[0].filename != "mimetype":
            raise ValueError("First ZIP entry is not 'mimetype'")
        if infos[0].compress_type != zipfile.ZIP_STORED:
            raise ValueError("'mimetype' entry must be uncompressed (ZIP_STORED)")
        if zf.read("mimetype") != b"application/epub+zip":
            raise ValueError("'mimetype' content must be exact bytes 'application/epub+zip'")

        names = set(zf.namelist())
        for name in names:
            if name.endswith((".xhtml", ".xml", ".opf")):
                try:
                    ET.fromstring(zf.read(name))
                except ET.ParseError as exc:
                    raise ValueError(f"Invalid XML in {name}: {exc}") from exc

        # Confirm every <img src> in chapter.xhtml exists in archive & manifest
        chapter_root = ET.fromstring(zf.read("OEBPS/chapter.xhtml"))
        opf_root = ET.fromstring(zf.read("OEBPS/content.opf"))
        manifest_hrefs = {
            item.attrib.get("href", "")
            for item in opf_root.findall(".//{http://www.idpf.org/2007/opf}item")
        }
        for img_el in chapter_root.findall(".//{http://www.w3.org/1999/xhtml}img"):
            src = img_el.attrib.get("src", "")
            if f"OEBPS/{src}" not in names:
                raise ValueError(f"Referenced image missing from EPUB archive: {src}")
            if src not in manifest_hrefs:
                raise ValueError(f"Referenced image missing from content.opf manifest: {src}")


def slugify(text: str, max_len: int = 80) -> str:
    slug = re.sub(r"[^a-zA-Z0-9]+", "-", text.lower()).strip("-")
    return (slug[:max_len].strip("-")) or "article"


def main() -> int:
    parser = argparse.ArgumentParser(
        description="Convert a web article URL or saved HTML file into a valid EPUB 3.0 file."
    )
    parser.add_argument("url", nargs="?", help="Article URL to fetch and convert.")
    parser.add_argument("--html", dest="html_file", help="Path to a locally saved HTML file (e.g. from Playwright).")
    parser.add_argument("--base-url", help="Original article URL (used to resolve relative links/images with --html).")
    parser.add_argument("--playwright", action="store_true", help="Fetch the URL using Playwright instead of requests.")
    parser.add_argument("--selector", help="Optional CSS selector override for the article container.")
    parser.add_argument(
        "--remove-selector",
        action="append",
        default=[],
        help="Extra CSS selector to strip from the article (repeatable).",
    )
    parser.add_argument("--title", help="Optional title override.")
    parser.add_argument("--author", help="Optional author override.")
    parser.add_argument("-o", "--output", help="Output .epub path (defaults to ./<article-title>.epub).")
    parser.add_argument("--open", dest="open_after", action="store_true", help="Open the generated EPUB on macOS after creating it.")
    parser.add_argument("--no-open", action="store_true", help=argparse.SUPPRESS)
    args = parser.parse_args()

    if not args.url and not args.html_file:
        parser.error("Provide either a URL or --html <file>.")

    source_url = args.base_url or args.url or ""

    if args.html_file:
        raw_html = Path(args.html_file).read_text(encoding="utf-8", errors="replace")
        final_url = source_url
    elif args.playwright:
        raw_html, final_url = fetch_html_playwright(args.url)
    else:
        raw_html, final_url = fetch_html_requests(args.url)

    soup = BeautifulSoup(raw_html, "lxml")
    meta = extract_metadata(soup, final_url)
    if args.title:
        meta["title"] = args.title.strip()
    if args.author:
        meta["author"] = args.author.strip()
    container = find_article_container(soup, custom_selector=args.selector)

    session = requests.Session()
    images, cleaned_root, toc_entries = clean_and_embed_images(
        container,
        meta,
        final_url,
        session,
        extra_remove_selectors=args.remove_selector,
    )
    body_xhtml = bs4_to_strict_xhtml_body(cleaned_root)

    if not body_xhtml.strip():
        print("Error: extracted article body is empty. Try passing --selector or capturing with Playwright.", file=sys.stderr)
        return 1

    plain_text = cleaned_root.get_text(" ", strip=True)
    word_count = len(plain_text.split())
    preview = plain_text[:240] + ("..." if len(plain_text) > 240 else "")
    tail_preview = ("..." if len(plain_text) > 240 else "") + plain_text[-240:]
    img_alts = [str(el.get("alt") or "(no alt)") for el in cleaned_root.find_all("img")]

    output_path = Path(args.output) if args.output else Path.cwd() / f"{slugify(meta['title'])}.epub"
    output_path.parent.mkdir(parents=True, exist_ok=True)
    write_epub(output_path, meta, body_xhtml, images, toc_entries)
    validate_epub(output_path)

    print(f"STATUS: VALID")
    print(f"OUTPUT: {output_path.resolve()}")
    print(f"TITLE: {meta['title']}")
    print(f"AUTHOR: {meta['author']}")
    print(f"WORDS: {word_count}")
    print(f"IMAGES: {len(images)}")
    if img_alts:
        print(f"IMAGE_ALTS: {' | '.join(img_alts[:12])}")
    print(f"PREVIEW: {preview}")
    print(f"TAIL_PREVIEW: {tail_preview}")
    if word_count < 80:
        print(
            "[warn] Extracted word count is very low (<80 words). "
            "Check if the page was blocked or needs a different --selector.",
            file=sys.stderr,
        )

    if args.open_after and not args.no_open and sys.platform == "darwin":
        subprocess.run(["open", str(output_path)], check=False)

    return 0


if __name__ == "__main__":
    raise SystemExit(main())
