import asyncio
import time
import uuid
from typing import Dict, List, Any, Optional
from fastapi import APIRouter, HTTPException
from pydantic import BaseModel
from app.db.database import get_db_connection, update_video_error
from app.db.models import update_video_metadata_fields, get_video_by_id
from app.extractors.youtube import get_video_metadata_only

class Job:
    def __init__(self, job_id: str, job_type: str, title: str, total: int):
        self.id = job_id
        self.type = job_type
        self.title = title
        self.total = max(1, total)
        self.completed = 0
        self.failed = 0
        self.status = "running"  # "running", "completed", "failed", "cancelled"
        self.current_video = ""
        self.errors = []
        self.cancel_requested = False
        self.created_at = time.time()
        self.updated_at = time.time()

    def to_dict(self) -> Dict[str, Any]:
        processed_count = self.completed + self.failed
        percentage = min(100, int((processed_count / self.total) * 100)) if self.total > 0 else 0
        return {
            "id": self.id,
            "type": self.type,
            "title": self.title,
            "total": self.total,
            "completed": self.completed,
            "failed": self.failed,
            "status": self.status,
            "current_video": self.current_video,
            "percentage": percentage,
            "errors": self.errors,
            "created_at": self.created_at,
            "updated_at": self.updated_at
        }

class JobManager:
    def __init__(self):
        self.jobs: Dict[str, Job] = {}
        self._tasks: Dict[str, asyncio.Task] = {}

    def create_job(self, job_type: str, title: str, total: int) -> Job:
        job_id = f"job_{int(time.time())}_{uuid.uuid4().hex[:6]}"
        job = Job(job_id, job_type, title, total)
        self.jobs[job_id] = job
        return job

    def start_task(self, job_id: str, coro) -> asyncio.Task:
        task = asyncio.create_task(coro)
        self._tasks[job_id] = task
        task.add_done_callback(lambda _t: self._tasks.pop(job_id, None))
        return task

    def get_job(self, job_id: str) -> Optional[Job]:
        return self.jobs.get(job_id)

    def get_active_jobs(self) -> List[Dict[str, Any]]:
        return [j.to_dict() for j in self.jobs.values() if j.status == "running"]

    def cancel_job(self, job_id: str) -> bool:
        job = self.jobs.get(job_id)
        if job and job.status == "running":
            job.cancel_requested = True
            job.status = "cancelled"
            job.current_video = ""
            job.updated_at = time.time()
            task = self._tasks.get(job_id)
            if task and not task.done():
                task.cancel()
            return True
        return False

job_manager = JobManager()

async def run_batch_video_processing(
    job_id: str,
    video_ids: List[str],
    playlist_id: Optional[str] = None,
    concurrency: int = 2,
    skip_whisper: bool = False,
):
    """
    Executes AI triage pipeline for multiple videos in parallel with a bounded worker semaphore.
    Catches failures per video so one failure never aborts the batch.
    """
    # Import here to avoid circular imports
    from app.api.videos import process_single_video_pipeline

    job = job_manager.get_job(job_id)
    if not job:
        return

    semaphore = asyncio.Semaphore(concurrency)
    whisper_lock = asyncio.Lock()

    async def worker(vid: str):
        if job.cancel_requested:
            return
            
        async with semaphore:
            if job.cancel_requested:
                return

            v_info = get_video_by_id(vid)
            video_title = v_info.get("title", vid) if v_info else vid
            job.current_video = video_title
            job.updated_at = time.time()

            try:
                target_url = v_info.get("url") if v_info else vid
                await process_single_video_pipeline(target_url, whisper_lock=whisper_lock, skip_whisper=skip_whisper)
                job.completed += 1
            except asyncio.CancelledError:
                raise
            except Exception as e:
                err_msg = str(e)
                print(f"[Queue Error] Video {vid} ({video_title}) failed: {err_msg}", flush=True)
                job.failed += 1
                job.errors.append({"video_id": vid, "title": video_title, "error": err_msg})
                update_video_error(vid, err_msg)
            finally:
                job.updated_at = time.time()

    tasks = [worker(vid) for vid in video_ids]
    try:
        await asyncio.gather(*tasks, return_exceptions=True)
    except asyncio.CancelledError:
        pass

    # Recalculate playlist processed count for target playlist (or any playlists touched by batch)
    try:
        conn = get_db_connection()
        cursor = conn.cursor()
        if playlist_id:
            target_pids = [playlist_id]
        elif video_ids:
            placeholders = ",".join("?" for _ in video_ids)
            cursor.execute(
                f"SELECT DISTINCT playlist_id FROM playlist_items WHERE video_id IN ({placeholders})",
                tuple(video_ids),
            )
            target_pids = [row[0] for row in cursor.fetchall()]
        else:
            target_pids = []

        for pid in target_pids:
            cursor.execute("""
                UPDATE playlists
                SET processed_count = (
                    SELECT COUNT(*) FROM videos v
                    JOIN playlist_items pi ON v.id = pi.video_id
                    WHERE pi.playlist_id = ?
                      AND (v.status = 'categorized' OR (v.category IS NOT NULL AND v.category != '' AND v.category != 'Uncategorized'))
                )
                WHERE id = ?
            """, (pid, pid))
        conn.commit()
        conn.close()
    except Exception as pl_err:
        print(f"[Queue Warning] Failed to update playlist counts: {pl_err}", flush=True)

    if not job.cancel_requested:
        job.status = "completed"
    job.current_video = ""
    job.updated_at = time.time()
    print(f"[Queue Job Done] {job.title}: {job.completed} completed, {job.failed} failed.", flush=True)

async def run_batch_metadata_fetching(
    job_id: str,
    video_ids: List[str],
    concurrency: int = 4
):
    """
    Rapidly extracts video metadata and discovered caption tracks for selected videos in parallel.
    Bypasses slow Faster-Whisper and Ollama calls.
    """
    job = job_manager.get_job(job_id)
    if not job:
        return

    semaphore = asyncio.Semaphore(concurrency)

    async def worker(vid: str):
        if job.cancel_requested:
            return
            
        async with semaphore:
            if job.cancel_requested:
                return

            v_info = get_video_by_id(vid)
            initial_title = v_info.get("title", vid) if v_info else vid
            job.current_video = initial_title
            job.updated_at = time.time()

            try:
                target = v_info.get("url") if v_info else vid
                meta = await asyncio.to_thread(get_video_metadata_only, target, True)
                
                # Update DB with enriched metadata
                update_video_metadata_fields(vid, {
                    "title": meta.get("title", initial_title),
                    "channel": meta.get("channel", "Unknown Channel"),
                    "duration": meta.get("duration", 0),
                    "runtime_str": meta.get("runtime_str", ""),
                    "thumbnail": meta.get("thumbnail", ""),
                    "transcript": meta.get("transcript", ""),
                    "available_transcripts": meta.get("available_transcripts", []),
                    "error_message": ""
                })
                job.completed += 1
            except Exception as e:
                err_msg = str(e)
                print(f"[Metadata Queue Error] Video {vid} failed: {err_msg}", flush=True)
                job.failed += 1
                job.errors.append({"video_id": vid, "title": initial_title, "error": err_msg})
                update_video_error(vid, err_msg)
            finally:
                job.updated_at = time.time()

    tasks = [worker(vid) for vid in video_ids]
    await asyncio.gather(*tasks, return_exceptions=True)

    if not job.cancel_requested:
        job.status = "completed"
    job.current_video = ""
    job.updated_at = time.time()
    print(f"[Metadata Job Done] {job.title}: {job.completed} completed, {job.failed} failed.", flush=True)

router = APIRouter(prefix="/api/jobs", tags=["Jobs"])

@router.get("/active", response_model=List[dict])
def get_active_jobs():
    return job_manager.get_active_jobs()

@router.get("/{job_id}", response_model=dict)
def get_job_status(job_id: str):
    job = job_manager.get_job(job_id)
    if not job:
        raise HTTPException(status_code=404, detail="Job not found")
    return job.to_dict()

@router.post("/{job_id}/cancel")
def cancel_job(job_id: str):
    success = job_manager.cancel_job(job_id)
    if not success:
        raise HTTPException(status_code=400, detail="Job cannot be cancelled or was not found")
    return {"status": "cancelled", "job_id": job_id}
