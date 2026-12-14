import feedparser
import re
from datetime import datetime, timezone
from email.utils import parsedate_to_datetime
from typing import List, Dict, Any, Optional


def _normalize_published_iso(entry: Any) -> str:
    """Convert feed entry published/updated timestamps to sortable UTC ISO-8601 (YYYY-MM-DDTHH:MM:SSZ)."""
    get_field = (lambda k: entry.get(k)) if isinstance(entry, dict) else (lambda k: getattr(entry, k, None))
    for attr in ("published_parsed", "updated_parsed"):
        parsed = get_field(attr)
        if parsed:
            try:
                dt = datetime(*parsed[:6], tzinfo=timezone.utc)
                return dt.strftime("%Y-%m-%dT%H:%M:%SZ")
            except Exception:
                pass

    raw = get_field("published") or get_field("updated") or ""
    if raw:
        try:
            dt = datetime.fromisoformat(raw.replace("Z", "+00:00"))
            if dt.tzinfo is None:
                dt = dt.replace(tzinfo=timezone.utc)
            return dt.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
        except Exception:
            try:
                dt = parsedate_to_datetime(raw)
                if dt.tzinfo is None:
                    dt = dt.replace(tzinfo=timezone.utc)
                return dt.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
            except Exception:
                pass
    return ""

def get_channel_id_from_url(channel_url: str) -> Optional[str]:
    """Helper to extract or find YouTube channel ID"""
    match = re.search(r'channel\/(UC[a-zA-Z0-9_-]{22})', channel_url)
    if match:
        return match.group(1)
    return None

def fetch_channel_rss_feed(channel_id_or_url: str) -> List[Dict[str, Any]]:
    """
    Fetches public YouTube Channel RSS feed without any API keys!
    URL format: https://www.youtube.com/feeds/videos.xml?channel_id=UC...
    """
    channel_id = get_channel_id_from_url(channel_id_or_url) or channel_id_or_url
    if not channel_id.startswith("UC"):
        # If passed custom handle like @Username or URL, we fallback to yt-dlp to get channel_id
        import yt_dlp
        ydl_opts = {'quiet': True, 'extract_flat': True}
        try:
            with yt_dlp.YoutubeDL(ydl_opts) as ydl:
                info = ydl.extract_info(channel_id_or_url, download=False)
                if info:
                    channel_id = info.get('channel_id') or channel_id
        except Exception:
            pass

    rss_url = f"https://www.youtube.com/feeds/videos.xml?channel_id={channel_id}"
    feed = feedparser.parse(rss_url)
    
    videos = []
    for entry in feed.entries:
        video_id = entry.yt_videoid if hasattr(entry, 'yt_videoid') else entry.id.split(':')[-1]
        published_iso = _normalize_published_iso(entry)
        videos.append({
            "id": video_id,
            "url": entry.link,
            "title": entry.title,
            "channel": entry.author if hasattr(entry, 'author') else "Unknown Channel",
            "published": entry.published if hasattr(entry, 'published') else "",
            "published_at": published_iso,
            "thumbnail": f"https://img.youtube.com/vi/{video_id}/hqdefault.jpg"
        })
    return videos
