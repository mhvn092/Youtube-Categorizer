import httpx
import json
import re
from typing import Dict, Any, Optional, List
from app.config import settings
from app.llm.prompts import (
    SYSTEM_TRIAGE_PROMPT, USER_TRIAGE_PROMPT,
    FEEDBACK_LEARNING_PROMPT, PLAYLIST_PROFILE_TRAINING_PROMPT
)

def clean_json_response(raw_text: str) -> Dict[str, Any]:
    """Cleans markdown syntax or extra output around JSON response."""
    raw_text = (raw_text or "").strip()
    if "```json" in raw_text:
        raw_text = raw_text.split("```json", 1)[1].split("```", 1)[0].strip()
    elif "```" in raw_text:
        raw_text = raw_text.split("```", 1)[1].split("```", 1)[0].strip()

    start_idx = raw_text.find("{")
    if start_idx == -1:
        raise ValueError(f"No JSON object found in LLM output: {raw_text[:200]}")

    decoder = json.JSONDecoder()
    obj, _ = decoder.raw_decode(raw_text, start_idx)
    if not isinstance(obj, dict):
        raise ValueError("LLM output JSON root is not an object")
    return obj

def normalize_priority(raw_priority: Any) -> str:
    p = str(raw_priority or "mid").strip().lower().replace("-", "_").replace(" ", "_")
    if p in ("high", "mid", "low", "life_changing", "skip"):
        return p
    if p == "medium":
        return "mid"
    return "mid"

def _normalize_profile_dict(parsed: Dict[str, Any], fallback: Dict[str, Any]) -> Dict[str, Any]:
    def _as_str_list(val: Any, default: List[str]) -> List[str]:
        if isinstance(val, list):
            return [str(x).strip() for x in val if x is not None and str(x).strip()]
        if isinstance(val, str) and val.strip():
            return [val.strip()]
        return list(default)

    mastered = _as_str_list(
        parsed.get("mastered_no_more", parsed.get("known_topics")),
        fallback.get("mastered_no_more", fallback.get("known_topics", [])),
    )
    learning = _as_str_list(
        parsed.get("learning_need_more", parsed.get("interests")),
        fallback.get("learning_need_more", fallback.get("interests", [])),
    )
    unknown_needed = _as_str_list(
        parsed.get("unknown_needed"),
        fallback.get("unknown_needed", []),
    )
    unknown_not_needed = _as_str_list(
        parsed.get("unknown_not_needed", parsed.get("avoid_topics")),
        fallback.get("unknown_not_needed", fallback.get("avoid_topics", [])),
    )
    entertainment = _as_str_list(
        parsed.get("entertainment_scenes"),
        fallback.get("entertainment_scenes", []),
    )
    return {
        "mastered_no_more": mastered,
        "learning_need_more": learning,
        "unknown_needed": unknown_needed,
        "unknown_not_needed": unknown_not_needed,
        "entertainment_scenes": entertainment,
        "known_topics": mastered,
        "interests": list(dict.fromkeys(learning + entertainment)),
        "avoid_topics": unknown_not_needed,
        "guidance_notes": str(parsed.get("guidance_notes") or fallback.get("guidance_notes") or "").strip(),
    }


def _format_memory_fields(profile: Dict[str, Any]) -> Dict[str, str]:
    return {
        "mastered_no_more": ", ".join(profile.get("mastered_no_more") or profile.get("known_topics") or []),
        "learning_need_more": ", ".join(profile.get("learning_need_more") or profile.get("interests") or []),
        "unknown_needed": ", ".join(profile.get("unknown_needed") or []),
        "unknown_not_needed": ", ".join(profile.get("unknown_not_needed") or profile.get("avoid_topics") or []),
        "entertainment_scenes": ", ".join(profile.get("entertainment_scenes") or []),
        "guidance_notes": profile.get("guidance_notes") or "",
    }

DEFAULT_OLLAMA_NUM_CTX = 8192


def _format_ollama_error(exc: Exception) -> str:
    msg = str(exc).strip()
    return f"{type(exc).__name__}: {msg}" if msg else type(exc).__name__


async def _post_ollama_chat(payload: Dict[str, Any], timeout_sec: float, log_label: str) -> Dict[str, Any]:
    """Send an Ollama /api/chat request with clean timeout/connection error formatting."""
    try:
        async with httpx.AsyncClient(timeout=timeout_sec, trust_env=False) as client:
            res = await client.post(f"{settings.OLLAMA_BASE_URL}/api/chat", json=payload)
    except Exception as e:
        err_detail = _format_ollama_error(e)
        print(f"[Ollama] {log_label} failed: {err_detail}", flush=True)
        raise RuntimeError(
            f"Ollama request failed ({err_detail}). Please ensure Ollama is running at {settings.OLLAMA_BASE_URL}."
        ) from e

    if res.status_code != 200:
        raise RuntimeError(f"Ollama API returned HTTP {res.status_code}: {res.text[:250]}")

    data = res.json()
    content = data.get("message", {}).get("content", "")
    return clean_json_response(content)


async def check_ollama_status() -> Dict[str, Any]:
    """Checks if Ollama service is reachable and lists available models"""
    try:
        async with httpx.AsyncClient(timeout=3.0, trust_env=False) as client:
            res = await client.get(f"{settings.OLLAMA_BASE_URL}/api/tags")
            if res.status_code == 200:
                models_data = res.json()
                models = [m.get("name") for m in models_data.get("models", [])]
                return {"online": True, "models": models}
    except Exception as e:
        print(f"Ollama check failed: {e}")
    return {"online": False, "models": []}

async def analyze_video_with_ollama(
    video_meta: Dict[str, Any],
    user_profile: Dict[str, Any],
    model_override: Optional[str] = None,
    from_trained_playlist: bool = False,
) -> Dict[str, Any]:
    model_name = model_override or settings.OLLAMA_MODEL

    # Format system prompt with user AI memory
    system_prompt = SYSTEM_TRIAGE_PROMPT.format(**_format_memory_fields(user_profile))

    # Truncate transcript to first ~12,000 characters if too long to fit prompt window cleanly
    transcript_sample = video_meta.get("transcript") or ""
    if len(transcript_sample) > 12000:
        transcript_sample = transcript_sample[:12000] + "\n...[Transcript truncated for analysis]..."

    description_sample = (video_meta.get("description") or "")[:500]

    collection_context = (
        "Collection Context: This video is in a playlist the user explicitly trained the AI on as a favorite collection. Rate it 'high' or 'life_changing' with why_should_i_skip_it='none'.\n"
        if from_trained_playlist
        else ""
    )
    user_prompt = USER_TRIAGE_PROMPT.format(
        title=video_meta.get("title") or "",
        channel=video_meta.get("channel") or "",
        runtime_str=video_meta.get("runtime_str") or "",
        collection_context=collection_context,
        description=description_sample,
        transcript=transcript_sample if transcript_sample else "No transcript available. Analyze based on title and description."
    )

    payload = {
        "model": model_name,
        "messages": [
            {"role": "system", "content": system_prompt},
            {"role": "user", "content": user_prompt}
        ],
        "stream": False,
        "think": False,
        "format": "json",
        "options": {
            "temperature": 0.2,
            "num_ctx": DEFAULT_OLLAMA_NUM_CTX
        }
    }

    print(f"[Ollama] Analyzing '{(video_meta.get('title') or '')[:60]}' with {model_name}...", flush=True)
    parsed = await _post_ollama_chat(payload, timeout_sec=240.0, log_label="analyze_video")

    takeaways = parsed.get("main_takeaways")
    if isinstance(takeaways, str):
        takeaways = [takeaways]
    elif not isinstance(takeaways, list):
        takeaways = []
    else:
        takeaways = [str(t) for t in takeaways if t is not None and str(t).strip()]

    category = str(parsed.get("category") or "Uncategorized").strip() or "Uncategorized"
    return {
        "category": category,
        "one_line_summary": str(parsed.get("one_line_summary") or "").strip(),
        "priority": normalize_priority(parsed.get("priority")),
        "what_it_gains_me": str(parsed.get("what_it_gains_me") or "").strip(),
        "why_should_i_skip_it": str(parsed.get("why_should_i_skip_it") or "none").strip() or "none",
        "main_takeaways": takeaways,
    }

async def update_profile_with_feedback(video_title: str, action: str, reason: str, current_profile: Dict[str, Any]) -> Dict[str, Any]:
    prompt = FEEDBACK_LEARNING_PROMPT.format(
        **_format_memory_fields(current_profile),
        title=video_title or "Video",
        action=action,
        reason=reason or "User skipped or marked video"
    )

    payload = {
        "model": settings.OLLAMA_MODEL,
        "messages": [{"role": "user", "content": prompt}],
        "stream": False,
        "think": False,
        "format": "json",
        "options": {"temperature": 0.3, "num_ctx": DEFAULT_OLLAMA_NUM_CTX}
    }

    parsed = await _post_ollama_chat(payload, timeout_sec=120.0, log_label="feedback_update")
    return _normalize_profile_dict(parsed, current_profile)

def _sample_videos_for_training(videos_data: List[Dict[str, Any]], max_items: int = 60) -> List[Dict[str, Any]]:
    """Prioritizes videos with summaries/transcripts and evenly samples across the playlist."""
    if len(videos_data) <= max_items:
        return videos_data

    rich = [v for v in videos_data if v.get("summary") or v.get("transcript")]
    others = [v for v in videos_data if not (v.get("summary") or v.get("transcript"))]

    selected: List[Dict[str, Any]] = []
    if len(rich) >= max_items:
        step = len(rich) / max_items
        selected = [rich[int(i * step)] for i in range(max_items)]
    else:
        selected.extend(rich)
        remaining = max_items - len(selected)
        if remaining > 0 and others:
            step = max(1.0, len(others) / remaining)
            idx = 0.0
            while len(selected) < max_items and int(idx) < len(others):
                selected.append(others[int(idx)])
                idx += step
    return selected

async def train_profile_from_playlist_videos(videos_data: List[Dict[str, Any]], current_profile: Dict[str, Any]) -> Dict[str, Any]:
    """
    Analyzes a collection of user favorite/curated videos and extracts an in-depth
    Knowledge & Preference Profile (interests, art/cinema/tech themes, rules).
    """
    sampled = _sample_videos_for_training(videos_data, max_items=60)
    lines = []
    for idx, v in enumerate(sampled):
        title = v.get("title") or ""
        channel = v.get("channel") or ""
        transcript_snippet = (v.get("transcript") or "")[:200]
        desc_snippet = (v.get("description") or "")[:180]
        summary = v.get("summary") or transcript_snippet or desc_snippet
        category = v.get("category") or "Uncategorized"
        lines.append(f"{idx+1}. \"{title}\" by {channel} (Category: {category}) - {summary}")

    videos_summary = "\n".join(lines) if lines else "No video details available."

    prompt = PLAYLIST_PROFILE_TRAINING_PROMPT.format(
        videos_summary=videos_summary,
        **_format_memory_fields(current_profile),
    )

    payload = {
        "model": settings.OLLAMA_MODEL,
        "messages": [{"role": "user", "content": prompt}],
        "stream": False,
        "think": False,
        "format": "json",
        "options": {"temperature": 0.3, "num_ctx": DEFAULT_OLLAMA_NUM_CTX}
    }

    print(f"[Ollama] Training profile on {len(sampled)} sampled videos (of {len(videos_data)} total) using {settings.OLLAMA_MODEL}...", flush=True)
    parsed = await _post_ollama_chat(payload, timeout_sec=420.0, log_label="playlist_profile_training")
    print("[Ollama] Profile training completed cleanly.", flush=True)
    return _normalize_profile_dict(parsed, current_profile)
