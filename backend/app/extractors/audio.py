import os
import shutil
import tempfile
import threading
from pathlib import Path
from typing import Optional
import yt_dlp
from app.config import BASE_DIR, settings

LOCAL_WHISPER_MODEL = r"D:\Faster Whisper\bin\_models\faster-whisper-large-v3-turbo"
LOCAL_FFMPEG_DIR = r"D:\Faster Whisper\bin"

_whisper_model_cache = None
_whisper_model_lock = threading.Lock()

def _get_whisper_model():
    global _whisper_model_cache
    if _whisper_model_cache is not None:
        return _whisper_model_cache
    with _whisper_model_lock:
        if _whisper_model_cache is None:
            from faster_whisper import WhisperModel
            model_target = LOCAL_WHISPER_MODEL if os.path.exists(LOCAL_WHISPER_MODEL) else settings.WHISPER_MODEL_SIZE
            print(f"Loading faster-whisper model ({model_target})...", flush=True)
            _whisper_model_cache = WhisperModel(model_target, device="cpu", compute_type="int8")
    return _whisper_model_cache

def transcribe_audio_with_whisper(video_url: str) -> Optional[str]:
    """
    Downloads temporary low-bitrate audio with yt-dlp and transcribes using faster-whisper.
    Automatically uses local D:\\Faster Whisper model and ffmpeg binaries.
    """
    try:
        from faster_whisper import WhisperModel  # noqa: F401
    except ImportError:
        print("faster-whisper package not installed or model unavailable.")
        return None

    temp_dir = tempfile.mkdtemp()
    audio_path = os.path.join(temp_dir, "audio.mp3")

    ydl_opts = {
        'format': 'bestaudio/ba/m4a/b/best',
        'outtmpl': os.path.join(temp_dir, 'audio.%(ext)s'),
        'postprocessors': [{
            'key': 'FFmpegExtractAudio',
            'preferredcodec': 'mp3',
            'preferredquality': '96',
        }],
        'quiet': True,
        'no_warnings': True,
        'extractor_args': {'youtube': {'player_client': ['mweb', 'web', 'android', 'ios', 'tv']}},
        'nocheckcertificate': True,
        'socket_timeout': 20,
    }

    if os.path.exists(LOCAL_FFMPEG_DIR):
        ydl_opts['ffmpeg_location'] = LOCAL_FFMPEG_DIR

    # Check for cookies file (pass in-memory sanitized stream to avoid concurrent yt-dlp writes)
    from app.extractors.youtube import _get_cookie_path, _read_sanitized_cookie_text
    cookie_path = _get_cookie_path()
    if cookie_path:
        cookie_text = _read_sanitized_cookie_text(cookie_path)
        if cookie_text:
            import io
            print(f"[Audio Downloader] Using sanitized cookies from: {cookie_path}", flush=True)
            ydl_opts['cookiefile'] = io.StringIO(cookie_text)

    try:
        print(f"Downloading audio for Whisper fallback: {video_url}", flush=True)
        with yt_dlp.YoutubeDL(ydl_opts) as ydl:
            ydl.download([video_url])

        if not os.path.exists(audio_path):
            files = list(Path(temp_dir).glob("audio.*"))
            if files:
                audio_path = str(files[0])
            else:
                return None

        model = _get_whisper_model()
        segments, _info = model.transcribe(audio_path, beam_size=5)
        full_text = " ".join([segment.text for segment in segments]).strip()
        return full_text
    except Exception as e:
        print(f"Faster-whisper fallback transcription failed: {e}", flush=True)
        return None
    finally:
        shutil.rmtree(temp_dir, ignore_errors=True)
