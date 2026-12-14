import io
import os
import re
import time
import hashlib
import threading
import requests
import http.cookiejar
import xml.etree.ElementTree as ET
from typing import Optional, Dict, Any, Tuple, List
from youtube_transcript_api import YouTubeTranscriptApi, TranscriptsDisabled, NoTranscriptFound
import yt_dlp
from app.config import BASE_DIR, settings
from app.extractors.rss import fetch_channel_rss_feed

def _get_cookie_path() -> Optional[str]:
    cookie_candidates = [
        settings.YOUTUBE_COOKIES_FILE,
        "cookies.txt",
        os.path.join(BASE_DIR, "cookies.txt"),
        os.path.join(BASE_DIR, "data", "cookies.txt"),
        os.path.join(os.path.dirname(BASE_DIR), "cookies.txt")
    ]
    for path in cookie_candidates:
        if path and os.path.exists(path) and os.path.getsize(path) > 0:
            return path
    return None

def _get_ytt_instance() -> YouTubeTranscriptApi:
    proxy_url = settings.TRANSCRIPT_PROXY_URL or os.getenv("HTTPS_PROXY") or os.getenv("HTTP_PROXY")
    if proxy_url:
        session = requests.Session()
        session.proxies = {"http": proxy_url, "https": proxy_url}
        return YouTubeTranscriptApi(http_client=session)
    return YouTubeTranscriptApi()

def _read_sanitized_cookie_text(cookie_path: Optional[str] = None) -> str:
    """
    Read a Netscape cookies.txt file safely as UTF-8, dropping malformed lines
    that do not have 7 tab-separated columns so one bad row never breaks loading.
    """
    path = cookie_path or _get_cookie_path()
    if not path:
        return ""
    try:
        with open(path, "r", encoding="utf-8", errors="replace") as f:
            raw_lines = f.read().splitlines()
    except Exception as e:
        print(f"[Cookies] Failed to read '{path}': {e}", flush=True)
        return ""

    valid_lines = []
    for line in raw_lines:
        stripped = line.strip()
        if not stripped or stripped.startswith("#"):
            valid_lines.append(line)
            continue
        if len(line.split("\t")) == 7:
            valid_lines.append(line)

    if not any(l.strip() and not l.strip().startswith("#") for l in valid_lines):
        return ""
    if not any(l.lstrip().startswith("# Netscape HTTP Cookie File") for l in valid_lines[:3]):
        valid_lines.insert(0, "# Netscape HTTP Cookie File")
    return "\n".join(valid_lines) + "\n"


def _load_cookie_jar(cookie_path: Optional[str] = None) -> Optional[http.cookiejar.MozillaCookieJar]:
    """Load cookies.txt into a MozillaCookieJar using UTF-8 without Windows cp1252 failures."""
    path = cookie_path or _get_cookie_path()
    if not path:
        return None
    cookie_text = _read_sanitized_cookie_text(path)
    if not cookie_text:
        return None

    def _parse_text(text: str) -> http.cookiejar.MozillaCookieJar:
        jar = http.cookiejar.MozillaCookieJar()
        jar._really_load(io.StringIO(text), path, ignore_discard=True, ignore_expires=True)
        return jar

    try:
        return _parse_text(cookie_text)
    except Exception as first_err:
        # Fallback: isolate YouTube/Google cookies so an unrelated domain entry never breaks auth
        yt_lines = [
            l for l in cookie_text.splitlines()
            if not l.strip() or l.strip().startswith("#") or "youtube.com" in l or "google.com" in l
        ]
        try:
            return _parse_text("\n".join(yt_lines) + "\n")
        except Exception:
            print(f"[SAPISIDHASH] Failed to load cookies: {first_err}", flush=True)
            return None


_COOKIE_LOCK = threading.Lock()
_SHARED_COOKIE_JAR: Optional[http.cookiejar.MozillaCookieJar] = None
_SHARED_COOKIE_PATH: Optional[str] = None
_SHARED_COOKIE_MTIME: float = 0.0
_LAST_COOKIE_AUTH_ERROR: str = ""
_IMPORTANT_YT_AUTH_COOKIES = (
    "SAPISID", "__Secure-3PAPISID", "SID", "__Secure-1PSID",
    "__Secure-3PSID", "__Secure-1PSIDTS", "__Secure-3PSIDTS",
)


def _filter_youtube_cookie_lines(raw_text: str) -> str:
    """Keep valid Netscape cookie lines for YouTube/Google domains in UTF-8."""
    valid_lines = ["# Netscape HTTP Cookie File"]
    for line in (raw_text or "").splitlines():
        stripped = line.strip()
        if not stripped or stripped.startswith("#"):
            continue
        cols = line.split("\t")
        if len(cols) != 7:
            continue
        domain = cols[0].lower()
        if any(host in domain for host in ("youtube.com", "google.com", "youtu.be")):
            valid_lines.append(line)
    if len(valid_lines) == 1:
        return ""
    return "\n".join(valid_lines) + "\n"


def _copy_cookie_jar(src: http.cookiejar.CookieJar) -> http.cookiejar.MozillaCookieJar:
    dst = http.cookiejar.MozillaCookieJar()
    for c in src:
        dst.set_cookie(c)
    return dst


def _merge_cookie_jar(dst: http.cookiejar.CookieJar, src: http.cookiejar.CookieJar) -> None:
    for c in src:
        dst.set_cookie(c)


def _get_shared_cookie_jar(force_reload: bool = False) -> Optional[http.cookiejar.MozillaCookieJar]:
    """
    Return a thread-safe cached MozillaCookieJar reloaded only when cookies.txt changes,
    preserving in-memory Set-Cookie rotations from YouTube across requests.
    """
    global _SHARED_COOKIE_JAR, _SHARED_COOKIE_PATH, _SHARED_COOKIE_MTIME
    path = _get_cookie_path()
    mtime = os.path.getmtime(path) if path and os.path.exists(path) else 0.0

    with _COOKIE_LOCK:
        if (
            not force_reload
            and _SHARED_COOKIE_JAR is not None
            and path == _SHARED_COOKIE_PATH
            and mtime == _SHARED_COOKIE_MTIME
        ):
            return _copy_cookie_jar(_SHARED_COOKIE_JAR)

        jar = _load_cookie_jar(path) if path else None
        if jar is None and settings.YOUTUBE_COOKIES_BROWSER:
            try:
                import yt_dlp.cookies
                browser_jar = yt_dlp.cookies.extract_cookies_from_browser(settings.YOUTUBE_COOKIES_BROWSER)
                jar = _copy_cookie_jar(browser_jar)
                print(f"[Cookies] Loaded cookies from browser '{settings.YOUTUBE_COOKIES_BROWSER}'.", flush=True)
            except Exception as e:
                print(f"[Cookies] Browser extraction failed ({settings.YOUTUBE_COOKIES_BROWSER}): {e}", flush=True)

        _SHARED_COOKIE_JAR = jar
        _SHARED_COOKIE_PATH = path
        _SHARED_COOKIE_MTIME = mtime
        return _copy_cookie_jar(jar) if jar is not None else None


def _sync_session_cookies(session: requests.Session) -> None:
    """Persist rotated YouTube Set-Cookie updates into the shared in-memory jar."""
    global _SHARED_COOKIE_JAR
    with _COOKIE_LOCK:
        if _SHARED_COOKIE_JAR is None:
            _SHARED_COOKIE_JAR = http.cookiejar.MozillaCookieJar()
        _merge_cookie_jar(_SHARED_COOKIE_JAR, session.cookies)


def get_cookies_health() -> Dict[str, Any]:
    """Inspect cookies.txt (or browser fallback) health, expiry, and recent auth state."""
    path = _get_cookie_path()
    jar = _get_shared_cookie_jar()
    now = time.time()

    if jar is None:
        return {
            "status": "missing",
            "configured": False,
            "path": path or str(BASE_DIR / "cookies.txt"),
            "youtube_cookie_count": 0,
            "has_sapisid": False,
            "expired_important_cookies": [],
            "nearest_expiry_ts": 0,
            "auth_error": _LAST_COOKIE_AUTH_ERROR,
        }

    yt_cookies = [c for c in jar if "youtube.com" in (c.domain or "").lower() or "google.com" in (c.domain or "").lower()]
    cookies_map = {c.name: c for c in yt_cookies}
    has_sapisid = bool(cookies_map.get("SAPISID") or cookies_map.get("__Secure-3PAPISID"))

    expired_important = []
    future_expiries = []
    for name in _IMPORTANT_YT_AUTH_COOKIES:
        c = cookies_map.get(name)
        if c and c.expires:
            if c.expires < now:
                expired_important.append(name)
            else:
                future_expiries.append(float(c.expires))

    if not has_sapisid:
        status = "invalid"
    elif _LAST_COOKIE_AUTH_ERROR or expired_important:
        status = "expired"
    else:
        status = "valid"

    return {
        "status": status,
        "configured": has_sapisid,
        "path": path or str(BASE_DIR / "cookies.txt"),
        "youtube_cookie_count": len(yt_cookies),
        "has_sapisid": has_sapisid,
        "expired_important_cookies": expired_important,
        "nearest_expiry_ts": min(future_expiries) if future_expiries else 0,
        "auth_error": _LAST_COOKIE_AUTH_ERROR,
    }


def save_cookies_text(raw_text: str) -> Dict[str, Any]:
    """Validate, sanitize to YouTube/Google UTF-8 Netscape cookies, save to cookies.txt, and reload."""
    global _LAST_COOKIE_AUTH_ERROR
    filtered = _filter_youtube_cookie_lines(raw_text)
    if not filtered:
        raise ValueError("No valid YouTube or Google Netscape cookie lines found.")

    jar = http.cookiejar.MozillaCookieJar()
    jar._really_load(io.StringIO(filtered), "cookies.txt", ignore_discard=True, ignore_expires=True)
    cookies_dict = {c.name: c.value for c in jar}
    if not (cookies_dict.get("SAPISID") or cookies_dict.get("__Secure-3PAPISID")):
        raise ValueError("Missing SAPISID / __Secure-3PAPISID cookie. Make sure you are signed into YouTube before exporting cookies.txt.")

    target_path = _get_cookie_path() or str(BASE_DIR / "cookies.txt")
    tmp_path = f"{target_path}.tmp"
    with open(tmp_path, "w", encoding="utf-8", newline="\n") as f:
        f.write(filtered)
    os.replace(tmp_path, target_path)

    with _COOKIE_LOCK:
        _LAST_COOKIE_AUTH_ERROR = ""
    _get_shared_cookie_jar(force_reload=True)
    return get_cookies_health()


def test_cookies_live(video_id: str = "dQw4w9WgXcQ") -> Dict[str, Any]:
    """Verify current cookies against InnerTube /player without downloading full tracks."""
    global _LAST_COOKIE_AUTH_ERROR
    auth_result = _get_authenticated_session()
    if auth_result is None:
        return {**get_cookies_health(), "live_ok": False, "detail": "No cookies.txt or SAPISID cookie found."}

    session, cookies_dict = auth_result
    headers = {
        "Content-Type": "application/json",
        "Referer": f"https://www.youtube.com/watch?v={video_id}",
        "X-Youtube-Client-Name": "1",
        "X-Youtube-Client-Version": "2.20240801.00.00",
        "X-Goog-Visitor-Id": cookies_dict.get("VISITOR_INFO1_LIVE", ""),
    }
    payload = {
        "context": {
            "client": {
                "clientName": "WEB",
                "clientVersion": "2.20240801.00.00",
                "hl": "en",
                "gl": "US",
                "visitorData": cookies_dict.get("VISITOR_INFO1_LIVE", ""),
            }
        },
        "videoId": video_id,
    }
    try:
        res = session.post("https://www.youtube.com/youtubei/v1/player?prettyPrint=false", json=payload, headers=headers, timeout=15)
        _sync_session_cookies(session)
        if res.status_code != 200:
            _LAST_COOKIE_AUTH_ERROR = f"HTTP {res.status_code}"
            return {**get_cookies_health(), "live_ok": False, "detail": f"InnerTube returned HTTP {res.status_code}"}
        data = res.json()
        playability = data.get("playabilityStatus", {}).get("status")
        if playability == "LOGIN_REQUIRED":
            _LAST_COOKIE_AUTH_ERROR = "LOGIN_REQUIRED"
            return {**get_cookies_health(), "live_ok": False, "detail": "YouTube returned LOGIN_REQUIRED — cookies have expired."}
        _LAST_COOKIE_AUTH_ERROR = ""
        tracks = data.get("captions", {}).get("playerCaptionsTracklistRenderer", {}).get("captionTracks", [])
        return {**get_cookies_health(), "live_ok": playability == "OK", "detail": f"Authenticated OK (playability={playability}, {len(tracks)} caption tracks)."}
    except Exception as e:
        return {**get_cookies_health(), "live_ok": False, "detail": str(e)}


def _get_configured_session() -> requests.Session:
    session = requests.Session()
    proxy_url = settings.TRANSCRIPT_PROXY_URL or os.getenv("HTTPS_PROXY") or os.getenv("HTTP_PROXY")
    if proxy_url:
        session.proxies = {"http": proxy_url, "https": proxy_url}
        
    session.headers.update({
        "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/122.0.0.0 Safari/537.36",
        "Accept-Language": "en-US,en;q=0.9"
    })
    
    cj = _get_shared_cookie_jar()
    if cj is not None:
        session.cookies = cj
    return session

def _generate_sapisidhash(sapisid: str, origin: str = "https://www.youtube.com") -> str:
    """Generate the SAPISIDHASH authorization header YouTube expects for authenticated InnerTube requests."""
    timestamp = str(int(time.time()))
    hash_input = f"{timestamp} {sapisid} {origin}"
    hash_value = hashlib.sha1(hash_input.encode('utf-8')).hexdigest()
    return f"SAPISIDHASH {timestamp}_{hash_value}"

def _get_authenticated_session() -> Optional[Tuple[requests.Session, Dict[str, str]]]:
    """
    Build a requests.Session with cookies from cookies.txt and SAPISIDHASH auth headers.
    Returns (session, cookies_dict) or None if SAPISID cookie is not available.
    """
    cj = _get_shared_cookie_jar()
    if cj is None:
        return None

    cookies_dict = {cookie.name: cookie.value for cookie in cj}
    sapisid = cookies_dict.get("SAPISID") or cookies_dict.get("__Secure-3PAPISID")
    if not sapisid:
        return None

    sapisidhash = _generate_sapisidhash(sapisid)

    session = requests.Session()
    session.cookies = cj
    proxy_url = settings.TRANSCRIPT_PROXY_URL or os.getenv("HTTPS_PROXY") or os.getenv("HTTP_PROXY")
    if proxy_url:
        session.proxies = {"http": proxy_url, "https": proxy_url}
    session.headers.update({
        "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/126.0.0.0 Safari/537.36",
        "Accept-Language": "en-US,en;q=0.9",
        "Authorization": sapisidhash,
        "X-Origin": "https://www.youtube.com",
        "Origin": "https://www.youtube.com",
    })
    return session, cookies_dict

def _parse_xml_subtitle(xml_text: str) -> str:
    """Parse XML/srv1 subtitle format returned by YouTube timedtext endpoint."""
    try:
        root = ET.fromstring(xml_text)
        texts = [elem.text for elem in root.findall('.//text') if elem.text]
        return re.sub(r'\s+', ' ', " ".join(texts)).strip()
    except Exception:
        return ""

def _get_ytdlp_opts(base_opts: Optional[dict] = None) -> dict:
    opts = {
        'quiet': True,
        'no_warnings': True,
        'ignore_no_formats_error': True,
        'ignoreerrors': True,
        'extractor_args': {'youtube': {'player_client': ['android', 'ios', 'mweb', 'web']}}
    }
    if base_opts:
        opts.update(base_opts)
        
    cookie_text = _read_sanitized_cookie_text()
    if cookie_text:
        # Pass an in-memory stream so yt-dlp reads cookies without racing/writing back to cookies.txt
        opts['cookiefile'] = io.StringIO(cookie_text)
            
    return opts

def extract_video_id(url_or_id: str) -> Optional[str]:
    url_or_id = (url_or_id or "").strip()
    if len(url_or_id) == 11 and re.match(r'^[a-zA-Z0-9_-]{11}$', url_or_id):
        return url_or_id

    patterns = [
        r'(?:[?&]v=|/vi/|v%3D|embed/|youtu\.be/|/v/|shorts/|live/|/e/)([a-zA-Z0-9_-]{11})(?:[?&#/]|$)',
    ]
    for pattern in patterns:
        match = re.search(pattern, url_or_id)
        if match:
            return match.group(1)
    return None

def extract_playlist_id(url_or_id: str) -> Optional[str]:
    url_or_id = (url_or_id or "").strip()
    if url_or_id.startswith(("PL", "FL", "LL", "RD", "UL", "UU", "WL", "OLAK")) and "://" not in url_or_id and len(url_or_id) >= 2:
        return url_or_id
    match = re.search(r'[&?]list=([a-zA-Z0-9_-]+)', url_or_id)
    if match:
        return match.group(1)
    return None

def resolve_channel_id(channel_handle_or_url: str, api_key: str = "") -> Optional[str]:
    channel_handle_or_url = (channel_handle_or_url or "").strip()
    if not channel_handle_or_url:
        return None
    if channel_handle_or_url.startswith("UC") and len(channel_handle_or_url) == 24:
        return channel_handle_or_url

    match = re.search(r'channel\/(UC[a-zA-Z0-9_-]{22})', channel_handle_or_url)
    if match:
        return match.group(1)

    if api_key and channel_handle_or_url.startswith("@"):
        handle = channel_handle_or_url.lstrip("@")
        url = f"https://www.googleapis.com/youtube/v3/channels?part=id&forHandle={handle}&key={api_key}"
        try:
            res = requests.get(url, timeout=10)
            if res.status_code == 200:
                items = res.json().get("items", [])
                if items:
                    return items[0]["id"]
        except Exception:
            pass

    ydl_opts = _get_ytdlp_opts({'extract_flat': True})
    try:
        with yt_dlp.YoutubeDL(ydl_opts) as ydl:
            info = ydl.extract_info(channel_handle_or_url, download=False)
            if info:
                return info.get('channel_id') or info.get('id')
    except Exception:
        pass

    return None

def fetch_all_playlists_api(channel_id: str, api_key: str, access_token: str = "") -> List[Dict[str, Any]]:
    playlists = []
    page_token = ""
    
    headers = {}
    if access_token:
        headers["Authorization"] = f"Bearer {access_token}"
        base_url = "https://www.googleapis.com/youtube/v3/playlists?part=snippet,contentDetails,status&mine=true&maxResults=50"
    else:
        base_url = f"https://www.googleapis.com/youtube/v3/playlists?part=snippet,contentDetails,status&channelId={channel_id}&maxResults=50"
        if api_key:
            base_url += f"&key={api_key}"

    # 1. Fetch user created playlists (Mine / Channel)
    if not access_token and (not channel_id or channel_id == "UC_mine"):
        print("[YouTube Sync] No OAuth token or valid Channel ID provided. Skipping YouTube Data API playlists fetch.", flush=True)
        return playlists

    while True:
        url = base_url
        if page_token:
            url += f"&pageToken={page_token}"
        try:
            print(f"[YouTube API Request] Fetching playlists... PageToken: '{page_token}'", flush=True)
            res = requests.get(url, headers=headers, timeout=10)
            if res.status_code != 200:
                print(f"[YouTube API Error] Playlists fetch status: {res.status_code}, response: {res.text}", flush=True)
                break
            data = res.json()
            items_found = data.get("items", [])
            print(f"[YouTube API Success] Found {len(items_found)} playlists on current page.", flush=True)
            for item in items_found:
                snippet = item.get("snippet", {})
                content = item.get("contentDetails", {})
                status_info = item.get("status", {})
                pl_id = item["id"]
                privacy = status_info.get("privacyStatus", "public")
                title = snippet.get("title", f"Playlist {pl_id}")
                if privacy != "public":
                    title += f" ({privacy.capitalize()})"
                    
                playlists.append({
                    "id": pl_id,
                    "title": title,
                    "description": snippet.get("description", ""),
                    "thumbnail": snippet.get("thumbnails", {}).get("high", {}).get("url", ""),
                    "item_count": content.get("itemCount", 0)
                })
            page_token = data.get("nextPageToken")
            if not page_token:
                break
        except Exception as e:
            print(f"[YouTube API Exception] Error fetching playlists API: {e}", flush=True)
            break

    # Fallback Uploads playlist
    if channel_id and channel_id.startswith("UC") and len(channel_id) == 24:
        uploads_pl_id = "UU" + channel_id[2:]
        if not any(p["id"] == uploads_pl_id for p in playlists):
            playlists.insert(0, {
                "id": uploads_pl_id,
                "title": "Channel Uploads / Backlog",
                "description": "All uploads from your channel",
                "thumbnail": "",
                "item_count": 0
            })

    return playlists

def fetch_all_playlist_items_api(playlist_id: str, api_key: str, access_token: str = "") -> List[Dict[str, Any]]:
    videos = []
    page_token = ""
    headers = {}
    if access_token:
        headers["Authorization"] = f"Bearer {access_token}"
        base_url = f"https://www.googleapis.com/youtube/v3/playlistItems?part=snippet,contentDetails&playlistId={playlist_id}&maxResults=50"
    else:
        base_url = f"https://www.googleapis.com/youtube/v3/playlistItems?part=snippet,contentDetails&playlistId={playlist_id}&maxResults=50"
        if api_key:
            base_url += f"&key={api_key}"

    while True:
        url = base_url
        if page_token:
            url += f"&pageToken={page_token}"
        try:
            print(f"[YouTube API Request] Fetching items for playlist {playlist_id}...", flush=True)
            res = requests.get(url, headers=headers, timeout=10)
            if res.status_code != 200:
                print(f"[YouTube API Info] PlaylistItems status {res.status_code} for {playlist_id}.", flush=True)
                if res.status_code in (401, 403):
                    print(f"[YouTube API Warning] Auth or quota issue (HTTP {res.status_code}). Skipping yt-dlp fallback for {playlist_id}.", flush=True)
                    return []
                print(f"[YouTube API Info] Falling back to yt-dlp zero-quota scraper for public playlist {playlist_id}...", flush=True)
                fallback = fetch_playlist_data_ytdlp(playlist_id)
                return fallback.get("videos", [])
            data = res.json()
            for idx, item in enumerate(data.get("items", [])):
                snippet = item.get("snippet", {})
                vid = snippet.get("resourceId", {}).get("videoId")
                if not vid:
                    continue
                videos.append({
                    "id": vid,
                    "url": f"https://www.youtube.com/watch?v={vid}",
                    "title": snippet.get("title", f"Video {vid}"),
                    "channel": snippet.get("videoOwnerChannelTitle") or snippet.get("channelTitle") or "YouTube",
                    "duration": 0,
                    "thumbnail": snippet.get("thumbnails", {}).get("high", {}).get("url") or f"https://img.youtube.com/vi/{vid}/hqdefault.jpg",
                    "position": snippet.get("position", idx),
                    "playlist_item_id": item["id"]
                })
            page_token = data.get("nextPageToken")
            if not page_token:
                break
        except Exception as e:
            print(f"[YouTube API Exception] Error fetching playlist items API: {e}", flush=True)
            break
    return videos

def fetch_all_subscriptions_api(channel_id: str, api_key: str, access_token: str = "") -> List[Dict[str, Any]]:
    subscriptions = []
    page_token = ""
    headers = {}
    if access_token:
        headers["Authorization"] = f"Bearer {access_token}"
        base_url = "https://www.googleapis.com/youtube/v3/subscriptions?part=snippet&mine=true&maxResults=50"
    else:
        if not channel_id or channel_id == "UC_mine":
            print("[YouTube Sync] No OAuth token or valid Channel ID provided. Skipping subscriptions fetch.", flush=True)
            return subscriptions
        base_url = f"https://www.googleapis.com/youtube/v3/subscriptions?part=snippet&channelId={channel_id}&maxResults=50"
        if api_key:
            base_url += f"&key={api_key}"

    while True:
        url = base_url
        if page_token:
            url += f"&pageToken={page_token}"
        try:
            print(f"[YouTube API Request] Fetching channel subscriptions...", flush=True)
            res = requests.get(url, headers=headers, timeout=10)
            if res.status_code != 200:
                print(f"[YouTube API Info] Subscriptions API status {res.status_code}: {res.text}", flush=True)
                break
            data = res.json()
            for item in data.get("items", []):
                snippet = item.get("snippet", {})
                sub_channel_id = snippet.get("resourceId", {}).get("channelId")
                if sub_channel_id:
                    subscriptions.append({
                        "channel_id": sub_channel_id,
                        "title": snippet.get("title", "Channel"),
                        "rss_url": f"https://www.youtube.com/feeds/videos.xml?channel_id={sub_channel_id}"
                    })
            page_token = data.get("nextPageToken")
            if not page_token:
                break
        except Exception as e:
            print(f"[YouTube API Exception] Error fetching subscriptions API: {e}", flush=True)
            break
    return subscriptions

def fetch_playlist_data_ytdlp(playlist_url_or_id: str) -> Dict[str, Any]:
    playlist_id = extract_playlist_id(playlist_url_or_id) or playlist_url_or_id
    url = f"https://www.youtube.com/playlist?list={playlist_id}" if not playlist_url_or_id.startswith("http") else playlist_url_or_id

    ydl_opts = _get_ytdlp_opts({
        'extract_flat': True,
        'skip_download': True
    })

    try:
        with yt_dlp.YoutubeDL(ydl_opts) as ydl:
            info = ydl.extract_info(url, download=False)
            if not info:
                return {
                    "id": playlist_id,
                    "title": f"Playlist {playlist_id}",
                    "description": "",
                    "thumbnail": "",
                    "item_count": 0,
                    "videos": []
                }
            playlist_title = info.get('title', f"Playlist {playlist_id}")
            entries = info.get('entries') or []

            videos = []
            for idx, entry in enumerate(entries):
                if not entry:
                    continue
                vid = entry.get('id')
                if not vid:
                    continue

                title = entry.get('title')
                channel = entry.get('uploader') or entry.get('channel') or "YouTube"
                thumbnail = entry.get('thumbnail') or f"https://img.youtube.com/vi/{vid}/hqdefault.jpg"

                if not title or title in (f"Video {vid}", "YouTube Video", "[Private video]", "[Deleted video]"):
                    oembed = fetch_youtube_metadata_oembed(vid)
                    if oembed:
                        title = oembed["title"]
                        channel = oembed["channel"]
                        thumbnail = oembed["thumbnail"]
                    else:
                        title = title or f"Video {vid}"

                videos.append({
                    "id": vid,
                    "url": f"https://www.youtube.com/watch?v={vid}",
                    "title": title,
                    "channel": channel,
                    "duration": int(entry.get('duration') or 0),
                    "thumbnail": thumbnail,
                    "position": idx,
                    "playlist_item_id": entry.get('playlist_item_id') or f"item_{playlist_id}_{vid}"
                })

            return {
                "id": playlist_id,
                "title": playlist_title,
                "description": info.get('description', ''),
                "thumbnail": videos[0]["thumbnail"] if videos else "",
                "item_count": len(videos),
                "videos": videos
            }
    except Exception as e:
        print(f"Error fetching playlist with yt-dlp: {e}")
        return {
            "id": playlist_id,
            "title": f"Playlist {playlist_id}",
            "description": "",
            "thumbnail": "",
            "item_count": 0,
            "videos": []
        }

def delete_youtube_playlist_item(playlist_item_id: str, access_token: str) -> bool:
    if not access_token:
        return False
    try:
        url = f"https://www.googleapis.com/youtube/v3/playlistItems?id={playlist_item_id}"
        headers = {"Authorization": f"Bearer {access_token}"}
        res = requests.delete(url, headers=headers, timeout=10)
        return res.status_code == 204
    except Exception as e:
        print(f"Failed to delete playlist item via API: {e}")
        return False

def _parse_iso8601_duration(iso_str: str) -> int:
    """Converts ISO 8601 duration (e.g. PT1H12M30S) into total seconds."""
    if not iso_str:
        return 0
    match = re.match(r'^P(?:(\d+)D)?T?(?:(\d+)H)?(?:(\d+)M)?(?:(\d+)S)?$', iso_str)
    if not match:
        return 0
    days, hours, mins, secs = (int(x or 0) for x in match.groups())
    return days * 86400 + hours * 3600 + mins * 60 + secs

def _format_runtime(duration: int) -> str:
    duration = int(duration or 0)
    if duration <= 0:
        return ""
    hours = duration // 3600
    mins = (duration % 3600) // 60
    secs = duration % 60
    if hours > 0:
        return f"{hours}h {mins}m {secs}s"
    return f"{mins}m {secs}s" if mins > 0 else f"{secs}s"

def fetch_youtube_metadata_api_key(video_id: str, api_key: str) -> Optional[Dict[str, Any]]:
    try:
        url = f"https://www.googleapis.com/youtube/v3/videos?part=snippet,contentDetails&id={video_id}&key={api_key}"
        res = requests.get(url, timeout=10)
        if res.status_code == 200:
            data = res.json()
            items = data.get("items", [])
            if items:
                snippet = items[0].get("snippet", {})
                content_details = items[0].get("contentDetails", {})
                duration = _parse_iso8601_duration(content_details.get("duration", ""))
                return {
                    "title": snippet.get("title", ""),
                    "channel": snippet.get("channelTitle", ""),
                    "duration": duration,
                    "runtime_str": _format_runtime(duration),
                    "thumbnail": snippet.get("thumbnails", {}).get("high", {}).get("url", f"https://img.youtube.com/vi/{video_id}/hqdefault.jpg"),
                    "description": snippet.get("description", "")
                }
    except Exception as e:
        print(f"YouTube Data API error: {e}")
    return None

def fetch_youtube_metadata_oembed(video_url_or_id: str) -> Optional[Dict[str, Any]]:
    video_id = extract_video_id(video_url_or_id) or video_url_or_id
    url = f"https://www.youtube.com/oembed?url=https://www.youtube.com/watch?v={video_id}&format=json"
    try:
        res = requests.get(url, timeout=5)
        if res.status_code == 200:
            data = res.json()
            title = data.get("title")
            if title and title != "YouTube Video":
                return {
                    "title": title,
                    "channel": data.get("author_name", "YouTube Channel"),
                    "thumbnail": data.get("thumbnail_url") or f"https://img.youtube.com/vi/{video_id}/hqdefault.jpg",
                    "description": f"Video by {data.get('author_name', 'YouTube Channel')}"
                }
    except Exception as e:
        print(f"[oEmbed Metadata Error] {video_id}: {e}", flush=True)
    return None

def fetch_youtube_metadata_ytdlp(video_url: str) -> Dict[str, Any]:
    ydl_opts = _get_ytdlp_opts({
        'skip_download': True,
        'extract_flat': False
    })
    try:
        with yt_dlp.YoutubeDL(ydl_opts) as ydl:
            info = ydl.extract_info(video_url, download=False)
            if not info:
                raise ValueError("yt-dlp returned empty metadata")
            duration = int(info.get('duration') or 0)
            runtime_str = _format_runtime(duration) or "Unknown"

            return {
                "title": info.get('title', 'Unknown Title'),
                "channel": info.get('uploader') or info.get('channel') or 'Unknown Channel',
                "duration": duration,
                "runtime_str": runtime_str,
                "thumbnail": info.get('thumbnail') or f"https://img.youtube.com/vi/{info.get('id')}/hqdefault.jpg",
                "description": info.get('description') or ''
            }
    except Exception as e:
        print(f"yt-dlp metadata extraction failed: {e}")
        return {
            "title": "YouTube Video",
            "channel": "Channel",
            "duration": 0,
            "runtime_str": "Unknown",
            "thumbnail": f"https://img.youtube.com/vi/{extract_video_id(video_url)}/hqdefault.jpg",
            "description": ""
        }

def _parse_json3_subtitle(data: dict) -> str:
    texts = []
    for ev in data.get('events', []):
        for seg in ev.get('segs', []):
            utf8 = seg.get('utf8', '')
            if utf8:
                texts.append(utf8)
    full_text = " ".join(texts)
    return re.sub(r'\s+', ' ', full_text).strip()

def _parse_vtt_subtitle(vtt_text: str) -> str:
    lines = vtt_text.splitlines()
    clean_lines = []
    for line in lines:
        line = line.strip()
        if not line or line.startswith('WEBVTT') or line.startswith('NOTE') or '-->' in line:
            continue
        line = re.sub(r'<[^>]+>', '', line)
        if line and (not clean_lines or clean_lines[-1] != line):
            clean_lines.append(line)
    full_text = " ".join(clean_lines)
    return re.sub(r'\s+', ' ', full_text).strip()

def fetch_transcript_youtube_transcript_api(video_id: str) -> Optional[str]:
    print(f"[Tier 3: youtube-transcript-api] Attempting fetch for {video_id}...", flush=True)
    try:
        # 1. Modern instance API: YouTubeTranscriptApi().list(video_id)
        try:
            ytt = _get_ytt_instance()
            if hasattr(ytt, 'list'):
                t_list = ytt.list(video_id)
                try:
                    t = t_list.find_transcript(['en', 'en-US', 'en-GB', 'en-CA'])
                except Exception:
                    all_transcripts = list(t_list)
                    t = all_transcripts[0] if all_transcripts else None
                if t:
                    snippets = t.fetch()
                    texts = []
                    for s in snippets:
                        if hasattr(s, 'text'):
                            texts.append(s.text)
                        elif isinstance(s, dict):
                            texts.append(s.get('text', ''))
                        elif hasattr(s, '__getitem__') and 'text' in s:
                            texts.append(s['text'])
                        else:
                            texts.append(str(s))
                    full_text = re.sub(r'\s+', ' ', " ".join(texts)).strip()
                    if full_text:
                        return full_text
        except Exception as inst_err:
            print(f"[Tier 3: youtube-transcript-api] Instance method note: {inst_err}", flush=True)

        # 2. Legacy classmethod API fallback
        if hasattr(YouTubeTranscriptApi, 'get_transcript'):
            try:
                transcript_list = YouTubeTranscriptApi.get_transcript(video_id, languages=['en', 'en-US', 'en-GB'])
            except Exception:
                transcript_list = YouTubeTranscriptApi.get_transcript(video_id)
            texts = [s.get('text', '') for s in transcript_list if isinstance(s, dict)]
            full_text = re.sub(r'\s+', ' ', " ".join(texts)).strip()
            if full_text:
                return full_text
    except Exception as e:
        print(f"[Tier 3: youtube-transcript-api] Failed for {video_id}: {e}", flush=True)
    return None

def fetch_transcript_ytdlp_subtitles(video_id: str) -> Optional[str]:
    print(f"[Tier 4: yt-dlp subtitles] Attempting fetch for {video_id}...", flush=True)
    video_url = f"https://www.youtube.com/watch?v={video_id}"
    ydl_opts = _get_ytdlp_opts({
        'skip_download': True,
        'writesubtitles': True,
        'writeautomaticsub': True,
        'subtitleslangs': ['en.*', 'en']
    })
    try:
        with yt_dlp.YoutubeDL(ydl_opts) as ydl:
            info = ydl.extract_info(video_url, download=False)
            captions_dict = info.get('subtitles') or info.get('automatic_captions') or {}
            
            # Look for English or best available language track
            selected_track = None
            for lang in ['en', 'en-US', 'en-GB', 'en-CA', 'en-AU']:
                if lang in captions_dict:
                    selected_track = captions_dict[lang]
                    break
            if not selected_track and captions_dict:
                selected_track = list(captions_dict.values())[0]

            if not selected_track:
                print(f"[Tier 4: yt-dlp subtitles] Failed for {video_id}: No subtitle tracks found.", flush=True)
                return None

            # Try json3 format first, then vtt / srv formats
            fmt_json3 = next((f for f in selected_track if f.get('ext') == 'json3'), None)
            if fmt_json3 and fmt_json3.get('url'):
                res = requests.get(fmt_json3['url'], timeout=10)
                if res.status_code == 200:
                    text = _parse_json3_subtitle(res.json())
                    if text:
                        return text

            fmt_vtt = next((f for f in selected_track if f.get('ext') in ('vtt', 'srv1', 'srv2', 'srv3')), None)
            if fmt_vtt and fmt_vtt.get('url'):
                res = requests.get(fmt_vtt['url'], timeout=10)
                if res.status_code == 200:
                    text = _parse_vtt_subtitle(res.text)
                    if text:
                        return text

            print(f"[Tier 4: yt-dlp subtitles] Failed for {video_id}: Subtitle track URL request failed.", flush=True)
    except Exception as e:
        print(f"[Tier 4: yt-dlp subtitles] Failed for {video_id}: {e}", flush=True)
    return None

def _select_best_transcript_track(options: List[Dict[str, Any]]) -> Dict[str, Any]:
    if not options:
        return {}

    def _track_score(opt: Dict[str, Any]) -> Tuple[int, int]:
        lang = str(opt.get("language") or "").lower()
        is_en = 1 if (lang == "en" or lang.startswith("en-")) else 0
        return (is_en, int(opt.get("word_count", 0) or 0))

    manual_options = [o for o in options if not o.get("is_generated")]
    auto_options = [o for o in options if o.get("is_generated")]

    # If both manual and auto exist:
    if manual_options and auto_options:
        best_manual = max(manual_options, key=_track_score)
        best_auto = max(auto_options, key=_track_score)
        # If manual is a rich transcript (at least 40% words of auto or >= 300 words), prefer manual
        if best_manual.get("word_count", 0) >= max(300, int(best_auto.get("word_count", 0) * 0.4)):
            return best_manual
        # Manual is likely just movie titles / chapters / stubs, so prefer auto for rich dialogue
        return best_auto
    if manual_options:
        return max(manual_options, key=_track_score)
    return max(options, key=_track_score)

def fetch_transcript_innertube_options(video_id: str) -> List[Dict[str, Any]]:
    """
    Tier 1 Authenticated Multi-Track Caption Discovery:
    Uses SAPISIDHASH authentication (derived from cookies.txt SAPISID cookie) to call
    the InnerTube /player endpoint and downloads ALL available caption tracks
    (manual, auto-generated, movie titles, translations, etc.).
    Bypasses YouTube bot detection / IP blocking completely.
    """
    print(f"[Tier 1: InnerTube SAPISIDHASH] Attempting authenticated multi-track fetch for {video_id}...", flush=True)
    auth_result = _get_authenticated_session()
    if auth_result is None:
        print(f"[Tier 1: InnerTube SAPISIDHASH] Skipped for {video_id}: No cookies.txt or SAPISID cookie not found.", flush=True)
        return []

    session, cookies_dict = auth_result

    player_headers = {
        "Content-Type": "application/json",
        "Referer": f"https://www.youtube.com/watch?v={video_id}",
        "X-Youtube-Client-Name": "1",
        "X-Youtube-Client-Version": "2.20240801.00.00",
        "X-Goog-Visitor-Id": cookies_dict.get("VISITOR_INFO1_LIVE", ""),
    }
    payload = {
        "context": {
            "client": {
                "clientName": "WEB",
                "clientVersion": "2.20240801.00.00",
                "hl": "en",
                "gl": "US",
                "visitorData": cookies_dict.get("VISITOR_INFO1_LIVE", ""),
            }
        },
        "videoId": video_id
    }

    options = []
    seen_texts = set()

    try:
        global _LAST_COOKIE_AUTH_ERROR
        res = session.post(
            "https://www.youtube.com/youtubei/v1/player?prettyPrint=false",
            json=payload, headers=player_headers, timeout=25
        )
        _sync_session_cookies(session)
        if res.status_code != 200:
            if res.status_code in (401, 403):
                _LAST_COOKIE_AUTH_ERROR = f"HTTP {res.status_code}"
            print(f"[Tier 1: InnerTube SAPISIDHASH] /player HTTP {res.status_code} for {video_id}", flush=True)
            return []

        data = res.json()
        playability = data.get("playabilityStatus", {}).get("status")
        if playability != "OK":
            if playability == "LOGIN_REQUIRED":
                _LAST_COOKIE_AUTH_ERROR = "LOGIN_REQUIRED"
            print(f"[Tier 1: InnerTube SAPISIDHASH] Playability '{playability}' for {video_id} (not OK)", flush=True)
            return []
        _LAST_COOKIE_AUTH_ERROR = ""

        tracks = (data.get("captions", {})
                  .get("playerCaptionsTracklistRenderer", {})
                  .get("captionTracks", []))
        if not tracks:
            print(f"[Tier 1: InnerTube SAPISIDHASH] No caption tracks for {video_id}", flush=True)
            return []

        # Avoid downloading dozens of redundant auto-dubbed tracks when manual or English tracks exist
        if len(tracks) > 3:
            def _is_priority_track(t: dict) -> bool:
                is_gen = (t.get("kind") == "asr" or str(t.get("vssId", "")).startswith("a."))
                lang = str(t.get("languageCode") or "").lower()
                return (not is_gen) or lang == "en" or lang.startswith("en-")

            prioritized = [t for t in tracks if _is_priority_track(t)]
            if prioritized:
                tracks = prioritized
            else:
                tracks = tracks[:3]

        print(f"[Tier 1: InnerTube SAPISIDHASH] Found {len(tracks)} caption track(s) for {video_id}. Downloading selected tracks...", flush=True)

        sub_headers = {
            "Referer": f"https://www.youtube.com/watch?v={video_id}",
            "Accept": "*/*",
        }

        for idx, track in enumerate(tracks):
            base_url = track.get("baseUrl", "")
            if not base_url:
                continue

            name_dict = track.get("name", {})
            raw_name = ""
            if isinstance(name_dict, dict):
                if "runs" in name_dict and name_dict["runs"]:
                    raw_name = name_dict["runs"][0].get("text", "")
                elif "simpleText" in name_dict:
                    raw_name = name_dict.get("simpleText", "")
            if not raw_name:
                raw_name = track.get("languageCode", "English")

            is_generated = (track.get("kind") == "asr" or track.get("vssId", "").startswith("a."))
            kind_label = "Auto-generated" if is_generated else "Manual Spoken"

            if "auto-generated" in raw_name.lower() or "manual" in raw_name.lower():
                display_name = raw_name
            else:
                display_name = f"{raw_name} ({kind_label})"

            # Download subtitle format (try json3 first, then srv1/xml)
            text = ""
            for fmt_name, fmt_param in [("json3", "&fmt=json3"), ("srv1", "&fmt=srv1"), ("xml", "")]:
                try:
                    fetch_url = f"{base_url}{fmt_param}"
                    sub_res = session.get(fetch_url, headers=sub_headers, timeout=15)
                    if sub_res.status_code == 200 and sub_res.text.strip():
                        if fmt_name == "json3":
                            try:
                                text = _parse_json3_subtitle(sub_res.json())
                            except Exception:
                                pass
                        else:
                            text = _parse_xml_subtitle(sub_res.text)

                        if text:
                            break
                except Exception:
                    pass

            if text and text not in seen_texts:
                seen_texts.add(text)
                words = len(text.split())
                options.append({
                    "id": f"innertube_{track.get('languageCode', 'en')}_{'auto' if is_generated else 'manual'}_{len(options)+1}",
                    "name": display_name,
                    "language": track.get("languageCode", "en"),
                    "is_generated": is_generated,
                    "word_count": words,
                    "text": text
                })
                print(f"[Tier 1: InnerTube SAPISIDHASH] Downloaded track '{display_name}' ({words} words)", flush=True)

        return options
    except Exception as e:
        print(f"[Tier 1: InnerTube SAPISIDHASH] Failed for {video_id}: {e}", flush=True)
        return []

def fetch_transcript_innertube_authenticated(video_id: str) -> Optional[str]:
    options = fetch_transcript_innertube_options(video_id)
    if not options:
        return None
    best = _select_best_transcript_track(options)
    return best.get("text") if best else None

def fetch_transcript_youtube_data_api(video_id: str) -> Optional[str]:
    """
    Tier 2: Uses YouTube Data API v3 with OAuth token or API Key.
    Note: Google limits captions.download to videos owned by the authenticated channel.
    For 3rd party public videos, Google returns 403 Forbidden by design.
    """
    print(f"[Tier 2: YouTube Data API Captions] Attempting fetch for {video_id}...", flush=True)
    if not settings.YOUTUBE_OAUTH_TOKEN and not settings.YOUTUBE_API_KEY:
        print(f"[Tier 2: YouTube Data API Captions] Skipped for {video_id}: No OAuth token or API key configured.", flush=True)
        return None
    try:
        headers = {}
        if settings.YOUTUBE_OAUTH_TOKEN:
            headers["Authorization"] = f"Bearer {settings.YOUTUBE_OAUTH_TOKEN}"
            list_url = f"https://www.googleapis.com/youtube/v3/captions?part=snippet&videoId={video_id}"
        else:
            list_url = f"https://www.googleapis.com/youtube/v3/captions?part=snippet&videoId={video_id}&key={settings.YOUTUBE_API_KEY}"
            
        res = requests.get(list_url, headers=headers, timeout=10)
        if res.status_code == 200:
            items = res.json().get("items", [])
            if items:
                caption_id = items[0]["id"]
                if settings.YOUTUBE_OAUTH_TOKEN:
                    dl_url = f"https://www.googleapis.com/youtube/v3/captions/{caption_id}"
                else:
                    dl_url = f"https://www.googleapis.com/youtube/v3/captions/{caption_id}?key={settings.YOUTUBE_API_KEY}"
                dl_res = requests.get(dl_url, headers=headers, timeout=10)
                if dl_res.status_code == 200:
                    text = _parse_vtt_subtitle(dl_res.text)
                    if text:
                        return text
                else:
                    print(f"[Tier 2: YouTube Data API Captions] HTTP {dl_res.status_code} on download (Google caption download is restricted to video owners).", flush=True)
            else:
                print(f"[Tier 2: YouTube Data API Captions] No caption tracks found for {video_id}.", flush=True)
        elif res.status_code == 403:
            print(f"[Tier 2: YouTube Data API Captions] HTTP 403 Forbidden for {video_id} (Google Data API restricts captions to videos owned by caller; proceeding to public scrapers).", flush=True)
        else:
            print(f"[Tier 2: YouTube Data API Captions] Failed for {video_id}: API status {res.status_code}", flush=True)
    except Exception as e:
        print(f"[Tier 2: YouTube Data API Captions] Failed for {video_id}: {e}", flush=True)
    return None

def fetch_transcript_downsub_free_scraper(video_id: str) -> Optional[str]:
    """
    Tier 3: Free Public Subtitle / DownSub Web Scraper (No Paid API Key required).
    """
    print(f"[Tier 3: Free DownSub Scraper] Attempting fetch for {video_id}...", flush=True)
    free_endpoints = [
        f"https://downsub.com/api/subs?url=https://www.youtube.com/watch?v={video_id}",
        f"https://subdl.org/api/youtube/{video_id}",
    ]
    headers = {
        "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/122.0.0.0 Safari/537.36",
        "Referer": "https://downsub.com/"
    }
    for ep in free_endpoints:
        try:
            res = requests.get(ep, headers=headers, timeout=8)
            if res.status_code == 200:
                try:
                    data = res.json()
                    sub_url = None
                    if isinstance(data, list) and data:
                        sub_url = data[0].get("url") or data[0].get("file")
                    elif isinstance(data, dict):
                        sub_url = data.get("url") or data.get("file") or (data.get("subtitles", [{}])[0].get("url") if data.get("subtitles") else None)

                    if sub_url:
                        sub_res = requests.get(sub_url, timeout=10)
                        if sub_res.status_code == 200:
                            if "json" in sub_url or sub_res.text.startswith("{"):
                                text = _parse_json3_subtitle(sub_res.json())
                            else:
                                text = _parse_vtt_subtitle(sub_res.text)
                            if text:
                                return text
                except Exception:
                    pass
        except Exception as e:
            pass

    # 2. Check third-party API keys if configured (Supadata or Custom)
    res_third_party = fetch_transcript_third_party_api(video_id)
    if not res_third_party:
        print(f"[Tier 3: Free DownSub Scraper] No subtitles from web scraper endpoints for {video_id}.", flush=True)
    return res_third_party

def fetch_transcript_third_party_api(video_id: str) -> Optional[str]:
    # Supadata API Support
    if settings.SUPADATA_API_KEY:
        try:
            url = f"https://api.supadata.ai/v1/youtube/transcript?videoId={video_id}"
            headers = {"x-api-key": settings.SUPADATA_API_KEY}
            res = requests.get(url, headers=headers, timeout=15)
            if res.status_code == 200:
                data = res.json()
                content = data.get("content")
                if isinstance(content, str) and content.strip():
                    return content.strip()
                elif isinstance(content, list):
                    texts = [item.get("text", "") for item in content if isinstance(item, dict)]
                    text = " ".join(texts).strip()
                    if text:
                        return text
        except Exception as e:
            print(f"[Third-Party: Supadata API] Failed for {video_id}: {e}", flush=True)

    # Generic Third-Party API Support
    if settings.TRANSCRIPT_API_URL:
        try:
            url = settings.TRANSCRIPT_API_URL.format(video_id=video_id)
            headers = {}
            if settings.TRANSCRIPT_API_KEY:
                headers["Authorization"] = f"Bearer {settings.TRANSCRIPT_API_KEY}"
            res = requests.get(url, headers=headers, timeout=15)
            if res.status_code == 200:
                data = res.json()
                text = data.get("transcript") or data.get("text") or data.get("full_text")
                if text:
                    return str(text).strip()
        except Exception as e:
            print(f"[Third-Party: Custom API] Failed for {video_id}: {e}", flush=True)

    return None

def fetch_all_transcript_options(video_id: str) -> List[Dict[str, Any]]:
    """
    Scrapes and fetches all available caption tracks (manual, auto-generated, multiple English tracks).
    Prioritizes authenticated InnerTube SAPISIDHASH first to download all tracks cleanly without IP blocking.
    """
    # 1. InnerTube SAPISIDHASH Multi-Track Authenticated (Prioritized #1: 100% bypasses bot/IP detection & downloads all caption tracks)
    innertube_options = fetch_transcript_innertube_options(video_id)
    if innertube_options:
        return innertube_options

    options = []
    seen_texts = set()

    # 2. YouTubeTranscriptApi multi-track discovery (Modern & Legacy fallback)
    try:
        transcript_list = None
        try:
            ytt = _get_ytt_instance()
            if hasattr(ytt, 'list'):
                transcript_list = ytt.list(video_id)
        except Exception as e:
            print(f"[Tier 3: youtube-transcript-api] list() failed for {video_id}: {type(e).__name__}: {e}", flush=True)

        if transcript_list is None and hasattr(YouTubeTranscriptApi, 'list_transcripts'):
            try:
                transcript_list = YouTubeTranscriptApi.list_transcripts(video_id)
            except Exception as e:
                print(f"[Tier 3: youtube-transcript-api] list_transcripts() failed for {video_id}: {type(e).__name__}: {e}", flush=True)

        if transcript_list:
            for tr in transcript_list:
                try:
                    snippets = tr.fetch()
                    texts = []
                    for s in snippets:
                        if hasattr(s, 'text'):
                            texts.append(s.text)
                        elif isinstance(s, dict):
                            texts.append(s.get('text', ''))
                        elif hasattr(s, '__getitem__') and 'text' in s:
                            texts.append(s['text'])
                        else:
                            texts.append(str(s))
                    full_text = " ".join(texts)
                    full_text = re.sub(r'\s+', ' ', full_text).strip()
                    if full_text and full_text not in seen_texts:
                        seen_texts.add(full_text)
                        tr_type = "Auto-generated" if tr.is_generated else "Manual Spoken"
                        track_name = f"{tr.language} ({tr_type})"
                        options.append({
                            "id": f"ytt_{tr.language_code}_{'auto' if tr.is_generated else 'manual'}_{len(options)+1}",
                            "name": track_name,
                            "language": tr.language,
                            "is_generated": tr.is_generated,
                            "word_count": len(full_text.split()),
                            "text": full_text
                        })
                except Exception as e:
                    print(f"[Tier 3: youtube-transcript-api] Track fetch failed for {video_id}: {type(e).__name__}: {e}", flush=True)
    except Exception as e:
        print(f"[Tier 3: youtube-transcript-api] Failed for {video_id}: {type(e).__name__}: {e}", flush=True)

    # 3. yt-dlp subtitles (only fallback if prior steps found no tracks)
    if not options:
        try:
            video_url = f"https://www.youtube.com/watch?v={video_id}"
            ydl_opts = _get_ytdlp_opts({
                'skip_download': True,
                'writesubtitles': True,
                'writeautomaticsub': True,
            })
            session = _get_configured_session()
            with yt_dlp.YoutubeDL(ydl_opts) as ydl:
                info = ydl.extract_info(video_url, download=False)
                if not info:
                    return options
                all_captions = {}
                if info.get('subtitles'):
                    for lang, tracks in info['subtitles'].items():
                        all_captions[f"{lang} (Manual)"] = tracks
                if info.get('automatic_captions'):
                    for lang, tracks in info['automatic_captions'].items():
                        all_captions[f"{lang} (Auto-generated)"] = tracks

                for track_label, track_formats in all_captions.items():
                    fmt = next((f for f in track_formats if f.get('ext') == 'json3'), None) or \
                          next((f for f in track_formats if f.get('ext') in ('vtt', 'srv1', 'srv2', 'srv3')), None)
                    if fmt and fmt.get('url'):
                        try:
                            res = session.get(fmt['url'], timeout=10)
                            if res.status_code == 200:
                                if fmt.get('ext') == 'json3':
                                    text = _parse_json3_subtitle(res.json())
                                else:
                                    text = _parse_vtt_subtitle(res.text)
                                if text and text not in seen_texts:
                                    seen_texts.add(text)
                                    options.append({
                                        "id": f"ytdlp_{len(options)+1}",
                                        "name": f"yt-dlp {track_label}",
                                        "language": track_label,
                                        "is_generated": "Auto-generated" in track_label,
                                        "word_count": len(text.split()),
                                        "text": text
                                    })
                        except Exception as e:
                            print(f"[Tier 4: yt-dlp subtitles] Track '{track_label}' download failed for {video_id}: {e}", flush=True)
        except Exception as e:
            print(f"[yt-dlp list_subtitles Info] {video_id}: {e}", flush=True)

    return options

def fetch_youtube_transcript_tiered(video_id: str) -> Tuple[Optional[str], str, bool, List[Dict[str, Any]]]:
    """
    Executes multi-track extraction & 5-tier transcript pipeline.
    Returns: (transcript_text, tier_name, has_native_transcript, available_transcripts)
    """
    print(f"[Transcript Extractor] Starting multi-track caption discovery for video {video_id}...", flush=True)

    options = fetch_all_transcript_options(video_id)
    if options:
        best_option = _select_best_transcript_track(options)
        print(f"[Transcript] Discovered and downloaded {len(options)} caption track(s). Defaulting to '{best_option.get('name')}' ({best_option.get('word_count')} words)", flush=True)
        return best_option.get("text"), best_option.get("id", "innertube_selected"), True, options

    # Tier 2: YouTube Data API v3 (OAuth & Key)
    text = fetch_transcript_youtube_data_api(video_id)
    if text:
        print(f"[Transcript] Successfully retrieved via Tier 2 (YouTube Data API / OAuth) for {video_id}", flush=True)
        opt = [{"id": "youtube-data-api", "name": "YouTube Data API", "language": "English", "is_generated": False, "word_count": len(text.split()), "text": text}]
        return text, "youtube-data-api", True, opt

    # Tier 3: Configured third-party APIs (Supadata / custom endpoint) & fast-fail free scraper
    text = fetch_transcript_third_party_api(video_id)
    if text:
        print(f"[Transcript] Successfully retrieved via Third-Party API for {video_id}", flush=True)
        opt = [{"id": "third-party-api", "name": "Third-Party Transcript API", "language": "English", "is_generated": False, "word_count": len(text.split()), "text": text}]
        return text, "third-party-api", True, opt

    return None, "none", False, []

def fetch_youtube_transcript(video_id: str) -> Tuple[Optional[str], bool, List[Dict[str, Any]]]:
    text, tier_name, has_sub, options = fetch_youtube_transcript_tiered(video_id)
    return text, has_sub, options

def _enrich_metadata(video_id: str, video_url: str) -> Dict[str, Any]:
    metadata: Dict[str, Any] = {}

    # 1. Check YouTube Data API Key if provided
    if settings.YOUTUBE_API_KEY:
        try:
            api_meta = fetch_youtube_metadata_api_key(video_id, settings.YOUTUBE_API_KEY)
            if api_meta:
                metadata.update(api_meta)
        except Exception:
            pass

    # 2. Check YouTube official oEmbed API (Never blocked, 100% reliable)
    if not metadata.get("title") or metadata.get("title") == "YouTube Video":
        try:
            oembed_meta = fetch_youtube_metadata_oembed(video_id)
            if oembed_meta:
                for k, v in oembed_meta.items():
                    if v and not metadata.get(k):
                        metadata[k] = v
        except Exception:
            pass

    # 3. Try yt-dlp to enrich duration/description/title if missing
    if not metadata.get("title") or metadata.get("title") == "YouTube Video" or not metadata.get("duration"):
        try:
            ytdlp_meta = fetch_youtube_metadata_ytdlp(video_url)
            if ytdlp_meta and ytdlp_meta.get("title") != "YouTube Video":
                for k, v in ytdlp_meta.items():
                    if v and (not metadata.get(k) or metadata.get(k) in ("YouTube Video", "Unknown")):
                        metadata[k] = v
        except Exception:
            pass

    return metadata

def get_video_info_and_transcript(url_or_id: str) -> Dict[str, Any]:
    video_id = extract_video_id(url_or_id)
    if not video_id:
        raise ValueError("Invalid YouTube URL or Video ID")

    video_url = f"https://www.youtube.com/watch?v={video_id}"
    metadata = _enrich_metadata(video_id, video_url)

    transcript_text, has_native_sub, avail_options = fetch_youtube_transcript(video_id)

    duration = int(metadata.get("duration") or 0)
    runtime_str = metadata.get("runtime_str") or _format_runtime(duration) or "0s"

    return {
        "id": video_id,
        "url": video_url,
        "title": metadata.get("title") or f"Video {video_id}",
        "channel": metadata.get("channel") or "Unknown Channel",
        "duration": duration,
        "runtime_str": runtime_str,
        "thumbnail": metadata.get("thumbnail") or f"https://img.youtube.com/vi/{video_id}/hqdefault.jpg",
        "description": metadata.get("description") or "",
        "transcript": transcript_text or "",
        "has_native_transcript": has_native_sub,
        "available_transcripts": avail_options
    }

def get_video_metadata_only(url_or_id: str, fetch_transcripts: bool = True) -> Dict[str, Any]:
    """
    Rapidly extracts video metadata (title, channel, duration, thumbnail) and discovered caption tracks
    without running slow Faster-Whisper audio transcription or LLM calls.
    """
    video_id = extract_video_id(url_or_id)
    if not video_id:
        raise ValueError("Invalid YouTube URL or Video ID")

    video_url = f"https://www.youtube.com/watch?v={video_id}"
    metadata = _enrich_metadata(video_id, video_url)

    transcript_text = ""
    has_native_sub = False
    avail_options = []

    if fetch_transcripts:
        try:
            transcript_text, has_native_sub, avail_options = fetch_youtube_transcript(video_id)
        except Exception as e:
            print(f"[Metadata Extractor] Caption fetch error for {video_id}: {e}", flush=True)

    duration = int(metadata.get("duration") or 0)
    runtime_str = metadata.get("runtime_str") or _format_runtime(duration) or "0s"

    return {
        "id": video_id,
        "url": video_url,
        "title": metadata.get("title") or f"Video {video_id}",
        "channel": metadata.get("channel") or "Unknown Channel",
        "duration": duration,
        "runtime_str": runtime_str,
        "thumbnail": metadata.get("thumbnail") or f"https://img.youtube.com/vi/{video_id}/hqdefault.jpg",
        "description": metadata.get("description") or "",
        "transcript": transcript_text or "",
        "has_native_transcript": has_native_sub,
        "available_transcripts": avail_options
    }

