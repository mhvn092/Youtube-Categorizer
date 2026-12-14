import asyncio
from fastapi import APIRouter, HTTPException, BackgroundTasks
from typing import List, Optional
from pydantic import BaseModel
from app.db.models import (
    VideoIngestRequest, get_all_videos, get_video_by_id,
    save_video, update_video_status, get_user_profile, is_video_in_trained_playlist
)
from app.extractors.youtube import get_video_info_and_transcript, extract_video_id, fetch_youtube_transcript
from app.extractors.audio import transcribe_audio_with_whisper
from app.llm.client import analyze_video_with_ollama, normalize_priority

router = APIRouter(prefix="/api/videos", tags=["Videos"])

MAX_WHISPER_DURATION_SEC = 1800  # 30 minutes cap so long DJ sets/streams don't stall batch jobs

class BatchVideosRequest(BaseModel):
    video_ids: List[str]

async def process_single_video_pipeline(
    url_or_id: str,
    whisper_lock: Optional[asyncio.Lock] = None,
    force_refresh: bool = False,
    source: Optional[str] = None,
    skip_whisper: bool = False,
) -> dict:
    video_id = extract_video_id(url_or_id)
    if not video_id:
        raise ValueError(f"Invalid YouTube URL or Video ID: {url_or_id}")

    # 1. Check if video already exists in the database
    existing = get_video_by_id(video_id)

    # Check whether existing data has valid metadata and transcript
    has_valid_meta = False
    has_transcript = False
    if existing and not force_refresh:
        title = existing.get("title") or ""
        if title and title != "YouTube Video" and not title.startswith("Video "):
            has_valid_meta = True
        if existing.get("transcript"):
            has_transcript = True

    if has_valid_meta and has_transcript:
        print(f"[Pipeline Cache] Video {video_id} ('{existing.get('title')}') already has metadata & transcript in DB. Skipping web fetch & audio download.", flush=True)
        info = dict(existing)
        if not info.get("url"):
            info["url"] = f"https://www.youtube.com/watch?v={video_id}"
    else:
        if has_valid_meta:
            print(f"[Pipeline] Video {video_id} has metadata in DB, checking for transcript...", flush=True)
            info = dict(existing)
            if not info.get("url"):
                info["url"] = f"https://www.youtube.com/watch?v={video_id}"

            try:
                transcript_text, has_native_sub, avail_options = await asyncio.to_thread(fetch_youtube_transcript, video_id)
                if transcript_text:
                    info["transcript"] = transcript_text
                    info["has_native_transcript"] = has_native_sub
                    info["available_transcripts"] = avail_options
            except Exception as e:
                print(f"[Pipeline Error] Failed fetching transcript for {video_id}: {e}", flush=True)
        else:
            info = await asyncio.to_thread(get_video_info_and_transcript, url_or_id)
            if existing and existing.get("transcript") and not info.get("transcript"):
                info["transcript"] = existing["transcript"]
            if existing and existing.get("available_transcripts") and not info.get("available_transcripts"):
                info["available_transcripts"] = existing["available_transcripts"]

        # Only attempt Tier 5 (Faster-Whisper audio fallback) if transcript is STILL missing and video isn't skipped or a long stream/set
        duration_sec = int(info.get("duration") or 0)
        if not info.get("transcript"):
            if skip_whisper:
                print(f"[Transcript] Skipping Faster-Whisper audio download for {info['id']} (fast mode). Analyzing from available captions/metadata.", flush=True)
            elif duration_sec > MAX_WHISPER_DURATION_SEC:
                print(f"[Transcript] Skipping Faster-Whisper for {info['id']} (duration {duration_sec}s > {MAX_WHISPER_DURATION_SEC}s). Analyzing from title & description.", flush=True)
            else:
                print(f"[Transcript] No text transcript found via caption tiers for {info['id']}. Attempting Faster-Whisper local audio fallback...", flush=True)
                if whisper_lock:
                    async with whisper_lock:
                        whisper_text = await asyncio.to_thread(transcribe_audio_with_whisper, info["url"])
                else:
                    whisper_text = await asyncio.to_thread(transcribe_audio_with_whisper, info["url"])

                if whisper_text:
                    info["transcript"] = whisper_text
                    print(f"[Transcript] Successfully generated transcript via Faster-Whisper for {info['id']}", flush=True)
                else:
                    print(f"[Transcript Warning] All transcript extraction tiers failed for {info['id']}. Proceeding with available metadata.", flush=True)

    # 3. Get user knowledge profile and trained-playlist membership for LLM context
    profile = get_user_profile()
    in_trained_playlist = is_video_in_trained_playlist(info["id"])

    # 4. Analyze video with Ollama
    analysis = await analyze_video_with_ollama(info, profile, from_trained_playlist=in_trained_playlist)

    category = (analysis.get("category") or "Uncategorized").strip() or "Uncategorized"
    status = "categorized" if category != "Uncategorized" else "pending"
    resolved_source = source or (existing.get("source") if existing else None) or "playlist"
    priority = normalize_priority(analysis.get("priority"))
    why_skip = analysis.get("why_should_i_skip_it", "none")
    if in_trained_playlist and priority in ("mid", "low", "skip"):
        priority = "high"
        why_skip = "none"

    # 5. Save into DB
    video_record = {
        "id": info["id"],
        "url": info.get("url", f"https://www.youtube.com/watch?v={info['id']}"),
        "title": info.get("title", ""),
        "channel": info.get("channel", "Unknown Channel"),
        "duration": int(info.get("duration") or 0),
        "runtime_str": info.get("runtime_str", ""),
        "thumbnail": info.get("thumbnail", ""),
        "published_at": info.get("published_at") or (existing.get("published_at", "") if existing else ""),
        "transcript": info.get("transcript", ""),
        "available_transcripts": info.get("available_transcripts", []),
        "category": category,
        "summary": analysis.get("one_line_summary", ""),
        "priority": priority,
        "what_it_gains": analysis.get("what_it_gains_me", ""),
        "why_skip": why_skip,
        "takeaways": analysis.get("main_takeaways", []),
        "status": status,
        "error_message": "",
        "source": resolved_source,
    }

    save_video(video_record)
    return video_record

@router.get("", response_model=List[dict])
def list_videos(include_transcripts: bool = False):
    return get_all_videos(include_transcripts=include_transcripts)

@router.get("/{video_id}", response_model=dict)
def get_video(video_id: str):
    v = get_video_by_id(video_id)
    if not v:
        raise HTTPException(status_code=404, detail="Video not found")
    return v

@router.post("/ingest")
async def ingest_video(req: VideoIngestRequest):
    video_id = extract_video_id(req.url_or_id)
    if not video_id:
        raise HTTPException(status_code=400, detail="Invalid YouTube URL or Video ID")
    try:
        res = await process_single_video_pipeline(req.url_or_id)
        return {"status": "success", "video": res}
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"Failed to process video: {str(e)}")

@router.post("/{video_id}/reanalyze-transcript")
async def reanalyze_video_with_selected_transcript(video_id: str, payload: dict):
    v = get_video_by_id(video_id)
    if not v:
        raise HTTPException(status_code=404, detail="Video not found")

    selected_text = payload.get("transcript")
    if not selected_text:
        raise HTTPException(status_code=400, detail="Missing transcript text in payload")

    v["transcript"] = selected_text
    profile = get_user_profile()
    try:
        analysis = await analyze_video_with_ollama(v, profile)
    except Exception as e:
        raise HTTPException(status_code=503, detail=str(e))

    category = analysis.get("category", v.get("category", "Uncategorized"))
    v["category"] = category
    v["summary"] = analysis.get("one_line_summary", v.get("summary", ""))
    v["priority"] = normalize_priority(analysis.get("priority", v.get("priority", "mid")))
    v["what_it_gains"] = analysis.get("what_it_gains_me", v.get("what_it_gains", ""))
    v["why_skip"] = analysis.get("why_should_i_skip_it", v.get("why_skip", "none"))
    v["takeaways"] = analysis.get("main_takeaways", v.get("takeaways", []))
    v["status"] = "categorized" if category != "Uncategorized" else "pending"
    v["error_message"] = ""

    save_video(v)
    return {"status": "success", "video": v}

@router.patch("/{video_id}/status")
def change_video_status(video_id: str, payload: dict):
    new_status = payload.get("status")
    if not new_status:
        raise HTTPException(status_code=400, detail="Missing status field")
    updated = update_video_status(video_id, new_status)
    if not updated:
        raise HTTPException(status_code=404, detail="Video not found")
    return {"status": "updated", "video_id": video_id, "new_status": new_status}

@router.post("/{video_id}/retry")
async def retry_single_video(video_id: str):
    v = get_video_by_id(video_id)
    if not v:
        raise HTTPException(status_code=404, detail="Video not found")
    try:
        is_placeholder = (v.get("title") == "YouTube Video" or (v.get("title") or "").startswith("Video "))
        updated = await process_single_video_pipeline(v.get("url") or video_id, force_refresh=is_placeholder)
        return {"status": "success", "video": updated}
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"Failed to retry video: {str(e)}")

@router.post("/retry-placeholders")
async def retry_all_placeholders():
    all_vids = get_all_videos(include_transcripts=False)
    placeholders = [
        v for v in all_vids 
        if v.get("title") == "YouTube Video" 
        or v.get("channel") == "Channel"
        or (v.get("title") or "").startswith("Video ")
        or "placeholder" in (v.get("summary") or "").lower()
        or "no actual video content" in (v.get("summary") or "").lower()
    ]
    reprocessed = []
    errors = []
    for v in placeholders:
        try:
            res = await process_single_video_pipeline(v.get("url") or v.get("id"), force_refresh=True)
            reprocessed.append(res)
        except Exception as e:
            errors.append({"id": v.get("id"), "error": str(e)})
            
    return {"status": "success", "reprocessed_count": len(reprocessed), "errors": errors}

@router.post("/batch-metadata")
async def batch_fetch_metadata(req: BatchVideosRequest):
    if not req.video_ids:
        raise HTTPException(status_code=400, detail="No video IDs provided")

    from app.config import settings
    from app.jobs import job_manager, run_batch_metadata_fetching
    
    job = job_manager.create_job(
        job_type="batch_metadata",
        title=f"Fetching metadata for {len(req.video_ids)} video(s)",
        total=len(req.video_ids)
    )
    
    job_manager.start_task(job.id, run_batch_metadata_fetching(job.id, req.video_ids, concurrency=4))
    
    return {
        "status": "started",
        "job_id": job.id,
        "total": len(req.video_ids),
        "message": f"Fetching metadata for {len(req.video_ids)} video(s) in background..."
    }

@router.post("/batch-process")
async def batch_process_videos(req: BatchVideosRequest):
    if not req.video_ids:
        raise HTTPException(status_code=400, detail="No video IDs provided")

    from app.config import settings
    from app.llm.client import check_ollama_status
    ollama_status = await check_ollama_status()
    if not ollama_status.get("online"):
        raise HTTPException(
            status_code=503,
            detail=f"Ollama is offline or unreachable at {settings.OLLAMA_BASE_URL}. Please start Ollama before processing videos."
        )

    from app.jobs import job_manager, run_batch_video_processing
    
    job = job_manager.create_job(
        job_type="batch_process",
        title=f"AI Triage for {len(req.video_ids)} video(s)",
        total=len(req.video_ids)
    )
    
    job_manager.start_task(job.id, run_batch_video_processing(job.id, req.video_ids, concurrency=2))
    
    return {
        "status": "started",
        "job_id": job.id,
        "total": len(req.video_ids),
        "message": f"Processing {len(req.video_ids)} video(s) with {settings.OLLAMA_MODEL} in background..."
    }
