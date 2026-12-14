from pydantic import BaseModel, Field
from typing import List, Optional, Dict, Any
import json
from app.db.database import get_db_connection

class VideoAnalysis(BaseModel):
    category: str
    one_line_summary: str
    priority: str
    what_it_gains_me: str
    why_should_i_skip_it: str
    main_takeaways: List[str]

class VideoIngestRequest(BaseModel):
    url_or_id: str

class PlaylistFetchRequest(BaseModel):
    playlist_url_or_id: str

class BatchDeleteRequest(BaseModel):
    playlist_id: str
    video_ids: List[str]
    access_token: Optional[str] = None

class FeedbackRequest(BaseModel):
    video_id: str
    action: str
    reason: Optional[str] = None

class UserProfileUpdate(BaseModel):
    known_topics: Optional[List[str]] = None
    interests: Optional[List[str]] = None
    avoid_topics: Optional[List[str]] = None
    guidance_notes: Optional[str] = None

class ApiKeyRequest(BaseModel):
    api_key: str

class YouTubeCredentialsRequest(BaseModel):
    api_key: Optional[str] = None
    access_token: Optional[str] = None
    refresh_token: Optional[str] = None
    client_id: Optional[str] = None
    client_secret: Optional[str] = None
    channel_handle: Optional[str] = None

# DB CRUD functions

def save_playlist(pl_data: dict):
    conn = get_db_connection()
    cursor = conn.cursor()
    cursor.execute("""
        INSERT INTO playlists (id, title, description, thumbnail, item_count, processed_count, updated_at)
        VALUES (?, ?, ?, ?, ?, ?, CURRENT_TIMESTAMP)
        ON CONFLICT(id) DO UPDATE SET
            title=excluded.title,
            description=excluded.description,
            thumbnail=excluded.thumbnail,
            item_count=excluded.item_count,
            updated_at=CURRENT_TIMESTAMP
    """, (
        pl_data["id"],
        pl_data.get("title", "Untitled Playlist"),
        pl_data.get("description", ""),
        pl_data.get("thumbnail", ""),
        pl_data.get("item_count", 0),
        pl_data.get("processed_count", 0)
    ))
    conn.commit()
    conn.close()

def save_playlist_item(playlist_id: str, video_id: str, playlist_item_id: str = "", position: int = 0):
    conn = get_db_connection()
    cursor = conn.cursor()
    cursor.execute("""
        INSERT INTO playlist_items (playlist_id, video_id, playlist_item_id, position)
        VALUES (?, ?, ?, ?)
        ON CONFLICT(playlist_id, video_id) DO UPDATE SET
            playlist_item_id=excluded.playlist_item_id,
            position=excluded.position
    """, (playlist_id, video_id, playlist_item_id, position))
    conn.commit()
    conn.close()

def get_all_playlists() -> List[dict]:
    conn = get_db_connection()
    cursor = conn.cursor()
    cursor.execute("SELECT * FROM playlists ORDER BY updated_at DESC")
    rows = cursor.fetchall()
    conn.close()
    return [dict(r) for r in rows]

def get_playlist_by_id(playlist_id: str) -> Optional[dict]:
    conn = get_db_connection()
    cursor = conn.cursor()
    cursor.execute("SELECT * FROM playlists WHERE id = ?", (playlist_id,))
    row = cursor.fetchone()
    conn.close()
    return dict(row) if row else None

def get_playlist_videos(playlist_id: str, include_transcripts: bool = True) -> List[dict]:
    conn = get_db_connection()
    cursor = conn.cursor()
    if include_transcripts:
        cursor.execute("""
            SELECT v.*, pi.playlist_item_id, pi.position
            FROM videos v
            JOIN playlist_items pi ON v.id = pi.video_id
            WHERE pi.playlist_id = ?
            ORDER BY pi.position ASC, v.created_at DESC
        """, (playlist_id,))
    else:
        cursor.execute("""
            SELECT v.id, v.url, v.title, v.channel, v.duration, v.thumbnail,
                   v.category, v.summary, v.priority, v.what_it_gains, v.why_skip,
                   v.takeaways, v.runtime_str, v.status, v.error_message, v.source,
                   v.created_at, pi.playlist_item_id, pi.position,
                   CASE WHEN COALESCE(v.transcript, '') != '' THEN 1 ELSE 0 END AS has_transcript
            FROM videos v
            JOIN playlist_items pi ON v.id = pi.video_id
            WHERE pi.playlist_id = ?
            ORDER BY pi.position ASC, v.created_at DESC
        """, (playlist_id,))
    rows = cursor.fetchall()
    conn.close()

    return [_parse_video_json_fields(dict(r)) for r in rows]

def delete_video_from_playlist_db(playlist_id: str, video_id: str) -> bool:
    conn = get_db_connection()
    cursor = conn.cursor()
    cursor.execute("DELETE FROM playlist_items WHERE playlist_id = ? AND video_id = ?", (playlist_id, video_id))
    deleted = cursor.rowcount > 0
    cursor.execute("""
        UPDATE playlists
        SET item_count = (SELECT COUNT(*) FROM playlist_items WHERE playlist_id = ?),
            processed_count = (
                SELECT COUNT(*) FROM videos v
                JOIN playlist_items pi ON v.id = pi.video_id
                WHERE pi.playlist_id = ?
                  AND (v.status = 'categorized' OR (v.category IS NOT NULL AND v.category != '' AND v.category != 'Uncategorized'))
            ),
            updated_at = CURRENT_TIMESTAMP
        WHERE id = ?
    """, (playlist_id, playlist_id, playlist_id))
    conn.commit()
    conn.close()
    return deleted

def upsert_video_metadata(video_data: dict):
    """
    Inserts a new video or updates only non-destructive metadata fields
    (title, channel, thumbnail, duration, runtime_str, source) without wiping
    existing transcripts, AI categories, summaries, takeaways, or status.
    """
    conn = get_db_connection()
    cursor = conn.cursor()

    duration = int(video_data.get("duration") or 0)
    source = video_data.get("source") or "playlist"
    published_at = video_data.get("published_at") or ""

    cursor.execute("""
        INSERT INTO videos (
            id, url, title, channel, duration, thumbnail, transcript,
            category, summary, priority, what_it_gains, why_skip, takeaways,
            runtime_str, status, available_transcripts, error_message, source, published_at
        )
        VALUES (?, ?, ?, ?, ?, ?, '', 'Uncategorized', '', 'mid', '', 'none', '[]', ?, 'pending', '[]', '', ?, ?)
        ON CONFLICT(id) DO UPDATE SET
            title = CASE
                WHEN excluded.title IS NOT NULL AND excluded.title != '' AND excluded.title != 'YouTube Video' AND excluded.title NOT LIKE 'Video %'
                THEN excluded.title
                ELSE videos.title
            END,
            channel = CASE
                WHEN excluded.channel IS NOT NULL AND excluded.channel != '' AND excluded.channel != 'Channel' AND excluded.channel != 'YouTube' AND excluded.channel != 'Unknown Channel'
                THEN excluded.channel
                ELSE videos.channel
            END,
            duration = CASE WHEN excluded.duration > 0 THEN excluded.duration ELSE videos.duration END,
            runtime_str = CASE WHEN excluded.runtime_str != '' THEN excluded.runtime_str ELSE videos.runtime_str END,
            thumbnail = CASE WHEN excluded.thumbnail != '' THEN excluded.thumbnail ELSE videos.thumbnail END,
            published_at = CASE WHEN excluded.published_at != '' THEN excluded.published_at ELSE videos.published_at END,
            source = CASE
                WHEN videos.source IS NULL OR videos.source = '' THEN excluded.source
                WHEN videos.source != excluded.source AND videos.source != 'both' THEN 'both'
                ELSE videos.source
            END
    """, (
        video_data["id"],
        video_data["url"],
        video_data.get("title", ""),
        video_data.get("channel", ""),
        duration,
        video_data.get("thumbnail", ""),
        video_data.get("runtime_str", ""),
        source,
        published_at,
    ))
    conn.commit()
    conn.close()

def save_video(video_data: dict):
    conn = get_db_connection()
    cursor = conn.cursor()

    takeaways_val = video_data.get("takeaways", [])
    takeaways_str = json.dumps(takeaways_val) if isinstance(takeaways_val, list) else (takeaways_val or "[]")
    avail_val = video_data.get("available_transcripts", [])
    avail_str = json.dumps(avail_val) if isinstance(avail_val, list) else (avail_val or "[]")
    error_msg = video_data.get("error_message", "") or ""
    duration = int(video_data.get("duration") or 0)
    source = video_data.get("source") or "playlist"
    published_at = video_data.get("published_at") or ""

    cursor.execute("""
        INSERT INTO videos (
            id, url, title, channel, duration, thumbnail, transcript,
            category, summary, priority, what_it_gains, why_skip, takeaways,
            runtime_str, status, available_transcripts, error_message, source, published_at
        )
        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        ON CONFLICT(id) DO UPDATE SET
            title=excluded.title,
            channel=excluded.channel,
            duration=CASE WHEN excluded.duration > 0 THEN excluded.duration ELSE videos.duration END,
            thumbnail=CASE WHEN excluded.thumbnail != '' THEN excluded.thumbnail ELSE videos.thumbnail END,
            transcript=CASE WHEN excluded.transcript != '' THEN excluded.transcript ELSE videos.transcript END,
            category=excluded.category,
            summary=excluded.summary,
            priority=excluded.priority,
            what_it_gains=excluded.what_it_gains,
            why_skip=excluded.why_skip,
            takeaways=excluded.takeaways,
            runtime_str=CASE WHEN excluded.runtime_str != '' THEN excluded.runtime_str ELSE videos.runtime_str END,
            status=excluded.status,
            available_transcripts=CASE WHEN excluded.available_transcripts != '[]' THEN excluded.available_transcripts ELSE videos.available_transcripts END,
            error_message=excluded.error_message,
            published_at=CASE WHEN excluded.published_at != '' THEN excluded.published_at ELSE videos.published_at END,
            source=CASE
                WHEN videos.source IS NULL OR videos.source = '' THEN excluded.source
                WHEN videos.source != excluded.source AND videos.source != 'both' THEN 'both'
                ELSE videos.source
            END
    """, (
        video_data["id"],
        video_data["url"],
        video_data.get("title", ""),
        video_data.get("channel", ""),
        duration,
        video_data.get("thumbnail", ""),
        video_data.get("transcript", "") or "",
        video_data.get("category", "Uncategorized") or "Uncategorized",
        video_data.get("summary", "") or "",
        video_data.get("priority", "mid") or "mid",
        video_data.get("what_it_gains", "") or "",
        video_data.get("why_skip", "none") or "none",
        takeaways_str,
        video_data.get("runtime_str", "") or "",
        video_data.get("status", "pending") or "pending",
        avail_str,
        error_msg,
        source,
        published_at,
    ))
    conn.commit()
    conn.close()

def update_video_metadata_fields(video_id: str, fields: dict):
    """Updates only metadata fields without overriding existing AI categories/summaries/takeaways."""
    conn = get_db_connection()
    cursor = conn.cursor()
    
    updates = []
    values = []
    
    for k in ["title", "channel", "duration", "runtime_str", "thumbnail", "transcript", "status", "error_message"]:
        if k in fields:
            updates.append(f"{k} = ?")
            values.append(fields[k])
            
    if "available_transcripts" in fields:
        avail = fields["available_transcripts"]
        avail_str = json.dumps(avail) if isinstance(avail, list) else avail
        updates.append("available_transcripts = ?")
        values.append(avail_str)
        
    if updates:
        values.append(video_id)
        sql = f"UPDATE videos SET {', '.join(updates)} WHERE id = ?"
        cursor.execute(sql, tuple(values))
        conn.commit()
    conn.close()

def _parse_video_json_fields(item: dict) -> dict:
    try:
        parsed_takeaways = json.loads(item["takeaways"]) if item.get("takeaways") else []
        item["takeaways"] = parsed_takeaways if isinstance(parsed_takeaways, list) else []
    except Exception:
        item["takeaways"] = []

    if "available_transcripts" in item:
        try:
            parsed_avail = json.loads(item["available_transcripts"]) if item.get("available_transcripts") else []
            item["available_transcripts"] = parsed_avail if isinstance(parsed_avail, list) else []
        except Exception:
            item["available_transcripts"] = []
    else:
        item["available_transcripts"] = []
    return item

def get_all_videos(
    include_transcripts: bool = True,
    source_filter: Optional[str] = None,
    after_published_at: Optional[str] = None,
) -> List[dict]:
    conn = get_db_connection()
    cursor = conn.cursor()
    cols = "*" if include_transcripts else """
        id, url, title, channel, duration, thumbnail,
        category, summary, priority, what_it_gains, why_skip,
        takeaways, runtime_str, status, error_message, source, published_at, created_at,
        CASE WHEN COALESCE(transcript, '') != '' THEN 1 ELSE 0 END AS has_transcript
    """
    order_expr = "COALESCE(NULLIF(published_at, ''), REPLACE(created_at, ' ', 'T') || 'Z')"
    if source_filter == "subscription":
        if after_published_at:
            cursor.execute(
                f"SELECT {cols} FROM videos WHERE source IN ('subscription', 'both') AND {order_expr} > ? ORDER BY {order_expr} DESC",
                (after_published_at,),
            )
        else:
            cursor.execute(f"SELECT {cols} FROM videos WHERE source IN ('subscription', 'both') ORDER BY {order_expr} DESC")
    else:
        cursor.execute(f"SELECT {cols} FROM videos ORDER BY created_at DESC")
    rows = cursor.fetchall()
    conn.close()

    return [_parse_video_json_fields(dict(r)) for r in rows]


def get_trained_playlist_ids() -> List[str]:
    from app.db.database import get_setting
    raw = get_setting("trained_playlist_ids", "[]")
    try:
        parsed = json.loads(raw)
        return [str(x) for x in parsed if x] if isinstance(parsed, list) else []
    except Exception:
        return []


def add_trained_playlist_ids(playlist_ids: List[str]) -> List[str]:
    from app.db.database import set_setting
    existing = get_trained_playlist_ids()
    merged = list(dict.fromkeys(existing + [str(pid) for pid in playlist_ids if pid]))
    set_setting("trained_playlist_ids", json.dumps(merged))
    return merged


def promote_trained_playlist_videos(playlist_ids: List[str]) -> int:
    """Promotes any already-categorized mid/low/skip videos in trained playlists to high."""
    clean_ids = [str(pid) for pid in playlist_ids if pid]
    if not clean_ids:
        return 0
    conn = get_db_connection()
    cursor = conn.cursor()
    placeholders = ",".join("?" for _ in clean_ids)
    cursor.execute(
        f"""
        UPDATE videos
        SET priority = 'high',
            why_skip = 'none'
        WHERE id IN (
            SELECT video_id FROM playlist_items WHERE playlist_id IN ({placeholders})
        )
          AND LOWER(COALESCE(priority, '')) IN ('mid', 'low', 'skip')
        """,
        tuple(clean_ids),
    )
    updated = cursor.rowcount
    conn.commit()
    conn.close()
    return updated


def is_video_in_trained_playlist(video_id: str) -> bool:
    trained_ids = get_trained_playlist_ids()
    if not trained_ids:
        return False
    conn = get_db_connection()
    cursor = conn.cursor()
    placeholders = ",".join("?" for _ in trained_ids)
    cursor.execute(
        f"SELECT 1 FROM playlist_items WHERE video_id = ? AND playlist_id IN ({placeholders}) LIMIT 1",
        (video_id, *trained_ids),
    )
    found = cursor.fetchone() is not None
    conn.close()
    return found

def get_video_by_id(video_id: str) -> Optional[dict]:
    conn = get_db_connection()
    cursor = conn.cursor()
    cursor.execute("SELECT * FROM videos WHERE id = ?", (video_id,))
    row = cursor.fetchone()
    conn.close()
    if not row:
        return None
    return _parse_video_json_fields(dict(row))

def update_video_status(video_id: str, status: str) -> bool:
    conn = get_db_connection()
    cursor = conn.cursor()
    cursor.execute("UPDATE videos SET status = ? WHERE id = ?", (status, video_id))
    updated = cursor.rowcount > 0
    conn.commit()
    conn.close()
    return updated

PROFILE_LIST_KEYS = (
    "mastered_no_more",
    "learning_need_more",
    "unknown_needed",
    "unknown_not_needed",
    "entertainment_scenes",
    "known_topics",
    "interests",
    "avoid_topics",
)


def get_user_profile() -> dict:
    conn = get_db_connection()
    cursor = conn.cursor()
    cursor.execute("SELECT key, value FROM user_profile")
    rows = cursor.fetchall()
    conn.close()

    profile = {k: [] for k in PROFILE_LIST_KEYS}
    profile["guidance_notes"] = ""
    for r in rows:
        k, v = r["key"], r["value"]
        if k in PROFILE_LIST_KEYS:
            try:
                parsed = json.loads(v)
                if isinstance(parsed, list):
                    profile[k] = [str(x) for x in parsed if x is not None]
                elif isinstance(parsed, str) and parsed.strip():
                    profile[k] = [parsed.strip()]
            except Exception:
                profile[k] = [v] if isinstance(v, str) and v.strip() else []
        elif k == "guidance_notes":
            profile[k] = v if isinstance(v, str) else str(v)
        else:
            try:
                profile[k] = json.loads(v)
            except Exception:
                profile[k] = v

    # Seamless backward-compatible fallback for legacy profiles
    if not profile["mastered_no_more"] and profile["known_topics"]:
        profile["mastered_no_more"] = list(profile["known_topics"])
    if not profile["learning_need_more"] and profile["interests"]:
        profile["learning_need_more"] = list(profile["interests"])
    if not profile["unknown_not_needed"] and profile["avoid_topics"]:
        profile["unknown_not_needed"] = list(profile["avoid_topics"])
    return profile

def save_user_profile(profile: dict):
    normalized = dict(profile)
    if "mastered_no_more" in normalized and "known_topics" not in normalized:
        normalized["known_topics"] = normalized["mastered_no_more"]
    if "unknown_not_needed" in normalized and "avoid_topics" not in normalized:
        normalized["avoid_topics"] = normalized["unknown_not_needed"]
    if ("learning_need_more" in normalized or "entertainment_scenes" in normalized) and "interests" not in normalized:
        normalized["interests"] = list(dict.fromkeys(
            list(normalized.get("learning_need_more") or []) +
            list(normalized.get("entertainment_scenes") or [])
        ))

    conn = get_db_connection()
    cursor = conn.cursor()
    for k, v in normalized.items():
        if k in PROFILE_LIST_KEYS:
            if isinstance(v, list):
                clean_list = [str(x).strip() for x in v if x is not None and str(x).strip()]
            elif isinstance(v, str) and v.strip():
                clean_list = [v.strip()]
            else:
                clean_list = []
            val_str = json.dumps(clean_list)
        elif k == "guidance_notes":
            val_str = "" if v is None else str(v)
        else:
            val_str = json.dumps(v) if isinstance(v, (list, dict)) else str(v)
        cursor.execute("""
            INSERT INTO user_profile (key, value) VALUES (?, ?)
            ON CONFLICT(key) DO UPDATE SET value=excluded.value, updated_at=CURRENT_TIMESTAMP
        """, (k, val_str))
    conn.commit()
    conn.close()

def record_feedback(video_id: str, action: str, reason: Optional[str]):
    conn = get_db_connection()
    cursor = conn.cursor()
    cursor.execute("INSERT INTO feedback_history (video_id, action, reason) VALUES (?, ?, ?)", (video_id, action, reason or ""))
    conn.commit()
    conn.close()
