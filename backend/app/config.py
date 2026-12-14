import os
from pathlib import Path
from pydantic_settings import BaseSettings, SettingsConfigDict

BASE_DIR = Path(__file__).resolve().parent.parent


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=str(BASE_DIR / ".env"),
        env_file_encoding="utf-8",
        extra="ignore",
    )

    APP_TITLE: str = "YouTube Video Categorizer API"
    VERSION: str = "1.0.0"

    # LLM Settings
    OLLAMA_BASE_URL: str = "http://localhost:11434"
    OLLAMA_MODEL: str = "hf.co/bartowski/gemma-4-12B-it-GGUF:Q4_K_M"

    # YouTube API (Optional)
    YOUTUBE_API_KEY: str = ""
    YOUTUBE_OAUTH_TOKEN: str = ""
    YOUTUBE_COOKIES_FILE: str = "cookies.txt"
    YOUTUBE_COOKIES_BROWSER: str = ""

    # Transcript Scraper & API Settings
    TRANSCRIPT_PROXY_URL: str = ""
    SUPADATA_API_KEY: str = ""
    TRANSCRIPT_API_KEY: str = ""
    TRANSCRIPT_API_URL: str = ""

    # Audio Transcription Settings
    WHISPER_MODEL_SIZE: str = "base"

    # Database
    DB_PATH: Path = BASE_DIR / "data" / "categorizer.db"


settings = Settings()
