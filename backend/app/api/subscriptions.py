import asyncio
import json
from datetime import datetime, timezone
from fastapi import APIRouter, HTTPException
from pydantic import BaseModel
from typing import List, Dict, Any, Optional
from app.extractors.rss import fetch_channel_rss_feed
from app.extractors.youtube import resolve_channel_id
from app.db.database import get_db_connection, get_setting, set_setting
from app.db.models import get_all_videos, get_video_by_id, upsert_video_metadata
from app.api.videos import process_single_video_pipeline
from app.config import settings

router = APIRouter(prefix="/api/subscriptions", tags=["Subscriptions"])

SUBSCRIPTION_CHECKPOINT_KEY = "subscription_checkpoint"


class CheckpointRequest(BaseModel):
    video_id: str
    published_at: Optional[str] = None


class ProcessSubscriptionFeedRequest(BaseModel):
    video_ids: Optional[List[str]] = None
    include_seen: bool = False
    skip_whisper: bool = True
    limit: int = 25


def _normalize_timestamp_for_checkpoint(raw_ts: Optional[str]) -> str:
    """Normalizes DB created_at or ISO timestamps into comparable UTC ISO-8601 format."""
    text = (raw_ts or "").strip()
    if not text:
        return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    if " " in text and "T" not in text:
        text = text.replace(" ", "T", 1)
    if len(text) == 19 and text[10] == "T":
        text += "Z"
    return text


def _get_subscription_checkpoint() -> Optional[Dict[str, Any]]:
    raw = get_setting(SUBSCRIPTION_CHECKPOINT_KEY, "")
    if not raw:
        return None
    try:
        parsed = json.loads(raw)
        if isinstance(parsed, dict) and (parsed.get("published_at") or parsed.get("video_id")):
            return parsed
    except Exception:
        pass
    return None


def _save_subscription_checkpoint(video_id: str, published_at: Optional[str] = None) -> Dict[str, Any]:
    video = get_video_by_id(video_id)
    if not video and not published_at:
        raise HTTPException(status_code=404, detail=f"Video '{video_id}' not found for checkpoint.")

    resolved_ts = _normalize_timestamp_for_checkpoint(
        published_at or (video.get("published_at") if video else None) or (video.get("created_at") if video else None)
    )
    checkpoint = {
        "video_id": video_id,
        "published_at": resolved_ts,
        "title": (video.get("title") if video else "") or video_id,
        "channel": (video.get("channel") if video else "") or "",
        "updated_at": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
    }
    set_setting(SUBSCRIPTION_CHECKPOINT_KEY, json.dumps(checkpoint))
    return checkpoint


@router.get("/checkpoint")
def get_subscription_checkpoint():
    """Returns the persisted subscription feed checkpoint, if one is set."""
    return {"checkpoint": _get_subscription_checkpoint()}


@router.post("/checkpoint")
def set_subscription_checkpoint(req: CheckpointRequest):
    """Stores a persistent subscription checkpoint marking everything up to this video as seen."""
    checkpoint = _save_subscription_checkpoint(req.video_id, req.published_at)
    return {"status": "success", "checkpoint": checkpoint}


@router.delete("/checkpoint")
def clear_subscription_checkpoint():
    """Clears the persisted subscription feed checkpoint."""
    set_setting(SUBSCRIPTION_CHECKPOINT_KEY, "")
    return {"status": "success", "checkpoint": None}


@router.post("/sync-all-feeds")
async def sync_all_subscriptions_feeds():
    """
    Rapidly fetches all subscribed channel RSS feeds in parallel, filters by the stored
    checkpoint (if any), sorts globally by publish time descending, and upserts metadata
    without blocking on slow AI analysis or Whisper audio downloads.
    """
    conn = get_db_connection()
    cursor = conn.cursor()
    cursor.execute("SELECT channel_id, title, rss_url FROM channels")
    channels = [dict(r) for r in cursor.fetchall()]
    conn.close()

    checkpoint = _get_subscription_checkpoint()
    if not channels:
        return {
            "status": "success",
            "synced_count": 0,
            "new_videos_processed": 0,
            "skipped_before_checkpoint": 0,
            "pending_ai_count": 0,
            "checkpoint": checkpoint,
            "videos": [],
        }

    semaphore = asyncio.Semaphore(8)
    raw_items: Dict[str, dict] = {}

    async def fetch_feed(ch: dict):
        async with semaphore:
            try:
                feed_videos = await asyncio.to_thread(fetch_channel_rss_feed, ch["channel_id"])
                for item in feed_videos[:5]:
                    vid_id = item.get("id")
                    if vid_id and vid_id not in raw_items:
                        raw_items[vid_id] = item
            except Exception as e:
                print(f"Error syncing feed for channel {ch.get('title')}: {e}")

    await asyncio.gather(*(fetch_feed(ch) for ch in channels))

    cutoff_ts = (checkpoint or {}).get("published_at") or ""
    checkpoint_vid = (checkpoint or {}).get("video_id") or ""
    skipped_before_checkpoint = 0
    fresh_items: List[dict] = []

    for item in raw_items.values():
        item_ts = _normalize_timestamp_for_checkpoint(item.get("published_at") or item.get("published"))
        item["published_at"] = item_ts
        if cutoff_ts and (item_ts <= cutoff_ts or item.get("id") == checkpoint_vid):
            skipped_before_checkpoint += 1
            continue
        fresh_items.append(item)

    fresh_items.sort(key=lambda x: x.get("published_at") or "", reverse=True)

    synced_videos: List[dict] = []
    pending_ai_count = 0
    for item in fresh_items:
        upsert_video_metadata({
            "id": item["id"],
            "url": item["url"],
            "title": item.get("title", ""),
            "channel": item.get("channel", ""),
            "thumbnail": item.get("thumbnail", ""),
            "published_at": item.get("published_at", ""),
            "source": "subscription",
        })
        saved = get_video_by_id(item["id"])
        if saved:
            synced_videos.append(saved)
            if saved.get("category") in (None, "", "Uncategorized"):
                pending_ai_count += 1

    return {
        "status": "success",
        "synced_count": len(synced_videos),
        "new_videos_processed": len(synced_videos),
        "skipped_before_checkpoint": skipped_before_checkpoint,
        "pending_ai_count": pending_ai_count,
        "checkpoint": checkpoint,
        "videos": synced_videos,
    }


@router.post("/process")
async def process_subscription_feed_background(req: Optional[ProcessSubscriptionFeedRequest] = None):
    """Starts a non-blocking background AI triage job for pending subscription videos."""
    from app.llm.client import check_ollama_status
    from app.jobs import job_manager, run_batch_video_processing

    req = req or ProcessSubscriptionFeedRequest()
    ollama_status = await check_ollama_status()
    if not ollama_status.get("online"):
        raise HTTPException(
            status_code=503,
            detail=f"Ollama is offline or unreachable at {settings.OLLAMA_BASE_URL}. Please start Ollama before processing feed videos."
        )

    checkpoint = None if req.include_seen else _get_subscription_checkpoint()
    after_ts = (checkpoint or {}).get("published_at")
    feed_videos = get_all_videos(
        include_transcripts=False,
        source_filter="subscription",
        after_published_at=after_ts,
    )

    if req.video_ids:
        wanted = set(req.video_ids)
        target_ids = [v["id"] for v in feed_videos if v["id"] in wanted]
    else:
        target_ids = [
            v["id"] for v in feed_videos
            if (v.get("category") in (None, "", "Uncategorized")) or (v.get("status") == "failed")
        ]

    if req.limit > 0:
        target_ids = target_ids[:req.limit]

    if not target_ids:
        return {
            "status": "noop",
            "total": 0,
            "message": "No pending subscription videos found to analyze."
        }

    job = job_manager.create_job(
        job_type="subscription_process",
        title=f"Analyzing {len(target_ids)} subscription video(s) in background",
        total=len(target_ids),
    )
    job_manager.start_task(
        job.id,
        run_batch_video_processing(job.id, target_ids, concurrency=2, skip_whisper=req.skip_whisper),
    )

    return {
        "status": "started",
        "job_id": job.id,
        "total": len(target_ids),
        "skip_whisper": req.skip_whisper,
        "message": f"Analyzing {len(target_ids)} subscription video(s) in background (voice download skipped={req.skip_whisper}).",
    }


@router.get("/feed", response_model=List[dict])
def get_subscription_feed_recommendations(include_seen: bool = False):
    """Returns subscription feed videos sorted chronologically by publish time (newest first)."""
    checkpoint = None if include_seen else _get_subscription_checkpoint()
    after_ts = (checkpoint or {}).get("published_at")
    checkpoint_vid = (checkpoint or {}).get("video_id")
    videos = get_all_videos(
        include_transcripts=False,
        source_filter="subscription",
        after_published_at=after_ts,
    )
    if not include_seen and checkpoint_vid:
        videos = [v for v in videos if v.get("id") != checkpoint_vid]
    return videos


@router.post("/scan")
async def scan_channel_feed(channel_url_or_id: dict):
    target = (channel_url_or_id.get("channel") or "").strip()
    if not target:
        raise HTTPException(status_code=400, detail="Missing channel parameter")

    try:
        resolved_id = await asyncio.to_thread(resolve_channel_id, target, settings.YOUTUBE_API_KEY) or target
        videos = await asyncio.to_thread(fetch_channel_rss_feed, resolved_id)
        processed = []
        for vid in videos[:3]:
            try:
                upsert_video_metadata({
                    "id": vid["id"],
                    "url": vid["url"],
                    "title": vid.get("title", ""),
                    "channel": vid.get("channel", ""),
                    "thumbnail": vid.get("thumbnail", ""),
                    "published_at": vid.get("published_at", ""),
                    "source": "subscription",
                })
                res = await process_single_video_pipeline(vid["url"], source="subscription", skip_whisper=True)
                processed.append(res)
            except Exception as e:
                print(f"Skipping video scan error for {vid['id']}: {e}")

        conn = get_db_connection()
        cursor = conn.cursor()
        channel_name = videos[0]["channel"] if videos else target
        cursor.execute("""
            INSERT INTO channels (channel_id, title, rss_url, total_scanned, last_checked)
            VALUES (?, ?, ?, ?, CURRENT_TIMESTAMP)
            ON CONFLICT(channel_id) DO UPDATE SET
                title = COALESCE(NULLIF(excluded.title, ''), channels.title),
                total_scanned = total_scanned + ?,
                last_checked = CURRENT_TIMESTAMP
        """, (resolved_id, channel_name, f"https://www.youtube.com/feeds/videos.xml?channel_id={resolved_id}", len(processed), len(processed)))
        conn.commit()
        conn.close()

        return {"status": "success", "count": len(processed), "videos": processed}
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"Failed to scan channel feed: {str(e)}")

@router.get("/channels", response_model=List[dict])
def get_channels_summary():
    conn = get_db_connection()
    cursor = conn.cursor()

    cursor.execute("""
        SELECT
            c.channel_id,
            COALESCE(NULLIF(c.title, ''), c.channel_id) AS channel,
            COUNT(v.id) AS total_videos,
            COALESCE(SUM(CASE WHEN LOWER(COALESCE(v.priority, '')) IN ('skip', 'low') THEN 1 ELSE 0 END), 0) AS skip_videos
        FROM channels c
        LEFT JOIN videos v ON v.channel = c.title
        GROUP BY c.channel_id, c.title
        ORDER BY total_videos DESC, channel ASC
    """)
    rows = cursor.fetchall()
    conn.close()

    res = []
    for r in rows:
        total = r["total_videos"] or 0
        skips = r["skip_videos"] or 0
        ratio = round((skips / total) * 100, 1) if total > 0 else 0.0
        recommend_unsubscribe = ratio >= 70.0 and total >= 3

        res.append({
            "channel_id": r["channel_id"],
            "channel": r["channel"],
            "total_videos": total,
            "skip_videos": skips,
            "skip_ratio_percent": ratio,
            "recommend_unsubscribe": recommend_unsubscribe
        })
    return res
