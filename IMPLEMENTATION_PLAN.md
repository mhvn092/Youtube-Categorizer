# 🗺️ Feature Implementation Plan & Roadmap

This document outlines the strategic implementation plan for next-generation features in the **YouTube Backlog & Subscription Triage Assistant**. It is organized into 3 prioritized phases based on architectural dependencies and practical impact.

---

## 📋 Baseline Validation Checklist (Testing Phase)

Before implementing additional features, verify that your current baseline setup is functioning smoothly:

- [ ] **Ollama Connection**: Ollama is active with `gemma-4-12B-it-GGUF:Q4_K_M` (indicator green in Navbar).
- [ ] **Playlist Sync**: Public and private playlists load correctly on the Playlists Hub.
- [ ] **Transcript Extraction**: Videos with official captions extract instantly; fallback to `faster-whisper` kicks in when captions are absent.
- [ ] **Adaptive Memory Engine**: Giving skip/watch feedback updates the User Profile and affects subsequent categorization.
- [ ] **Batch Playlist Deletion**: Selecting recommended skips removes videos via OAuth when authenticated.

---

## 🚀 Phase 1: Quick Wins & Friction Reducers (Low Effort, High ROI)

These features build directly on existing database schemas without requiring new services.

### 1.1 ⏱️ Clickable Timestamp Chapters in Key Takeaways
* **Goal**: Enable jumping straight to actionable sections on YouTube, bypassing sponsor segments and intro fluff.
* **Architecture & Changes**:
  - `backend/app/llm/client.py`: Update the prompt to ask the LLM for milestone timestamps where applicable:
    ```json
    "main_takeaways": [
      {"timestamp": "04:15", "seconds": 255, "point": "Benchmark comparison with Redis"}
    ]
    ```
  - `backend/app/db/models.py`: Support string/dict backward compatibility in `main_takeaways`.
  - `frontend/src/components/TakeawayDrawer.jsx`: Render clickable badge pills `[04:15]` linking to `https://youtube.com/watch?v={id}&t={seconds}s`.
* **Complexity**: ⭐ Low (1–2 hours)

---

### 1.2 📓 1-Click Markdown & Obsidian Export
* **Goal**: Export takeaways and executive summaries directly into personal knowledge bases (Obsidian, Logseq, Notion).
* **Architecture & Changes**:
  - `frontend/src/components/TakeawayDrawer.jsx`: Add "Copy Obsidian Markdown" and "Download .md" buttons.
  - Generates YAML frontmatter with tags, priority, video link, channel, and bullet points:
    ```markdown
    ---
    title: "Video Title"
    channel: "Channel Name"
    category: "Software Architecture"
    priority: "High"
    url: "https://youtube.com/watch?v=..."
    date_saved: 2026-09-28
    ---
    ## 💡 Summary
    ...
    ## 📌 Main Takeaways
    - [04:15](https://youtube.com/watch?v=...&t=255s) Point 1
    ```
* **Complexity**: ⭐ Low (1 hour)

---

### 1.3 ⏳ "Time Saved" ROI Metrics & Duration Filter
* **Goal**: Gamify the backlog cleanup experience by measuring productivity gains, and allow filtering by available time.
* **Architecture & Changes**:
  - `backend/app/db/models.py` / `database.py`: Add an aggregation endpoint `GET /api/stats/summary`:
    - Total skipped video duration = `Hours Saved`.
    - Total high-value video duration consumed.
  - `frontend/src/components/Navbar.jsx` / `App.jsx`: Display a persistent pill: `🔥 14.5 Hours Saved`.
  - `frontend/src/components/TriageTable.jsx`: Add a quick duration filter (`< 10 min`, `10-30 min`, `> 30 min`).
* **Complexity**: ⭐ Low (1–2 hours)

---

## 🧠 Phase 2: Interactive Intelligence (Chat & Search)

### 2.1 💬 "Chat with Video" (Transcript RAG Drawer)
* **Goal**: Ask specific questions against the video’s transcript instead of watching the entire video.
* **Architecture & Changes**:
  - `backend/app/api/videos.py`: Add endpoint `POST /api/videos/{video_id}/chat` accepting `{ "question": "..." }`.
  - `backend/app/llm/client.py`: Feed the cached transcript from SQLite + user question to Ollama with a focused QA prompt.
  - `frontend/src/components/VideoChatDrawer.jsx`: Create a side-drawer with chat bubbles, code formatting, and source timestamp citations.
* **Complexity**: ⭐⭐ Medium (3–4 hours)

---

### 2.2 🔍 Semantic Backlog Search across Transcripts
* **Goal**: Find concepts across your entire library even when clickbait titles don't mention the topic.
* **Architecture & Changes**:
  - `backend/app/db/database.py`: Enable SQLite Full-Text Search (`FTS5`) table on video titles, summaries, and transcripts.
  - `backend/app/api/videos.py`: Add `GET /api/videos/search?q=...` searching against FTS index.
  - `frontend/src/components/SearchBar.jsx`: Universal search bar with instant snippet highlights.
* **Complexity**: ⭐⭐ Medium (2–3 hours)

---

## ⚡ Phase 3: Automation & Multi-Model Ecosystem

### 3.1 🌐 Hybrid Multi-Model Switcher (Ollama + Cloud API Fallback)
* **Goal**: Provide optional fallback to Gemini Flash, Groq, or OpenAI for ultra-fast processing or long 2+ hour podcast transcripts.
* **Architecture & Changes**:
  - `backend/app/llm/client.py`: Abstract the provider interface (`OllamaProvider`, `GeminiProvider`, `GroqProvider`).
  - `backend/app/config.py`: Add configuration for API keys and preferred provider per task.
  - `frontend/src/components/SettingsModal.jsx`: Dropdown selector to choose active model provider.
* **Complexity**: ⭐⭐ Medium (3–4 hours)

---

### 3.2 ⏰ Automated Background Subscription Poller
* **Goal**: Periodically ingest and triage new subscription uploads so the dashboard is always ready.
* **Architecture & Changes**:
  - `backend/app/jobs.py`: Add an `APScheduler` or `asyncio` background task that runs every $N$ hours.
  - Configurable in settings (e.g., check every 6 hours, triage only top $K$ videos).
  - Optional desktop notifications or webhook notification (Discord/Telegram) when "High" or "Life Changing" priority videos are detected.
* **Complexity**: ⭐⭐ Medium (3–4 hours)

---

### 3.3 🎙️ 5-Minute Audio Briefing (Local TTS)
* **Goal**: Produce an automated audio digest of the day's top video takeaways for listening on the go.
* **Architecture & Changes**:
  - `backend/app/services/tts.py`: Integrate `edge-tts` (fast, free, natural voices).
  - Synthesize bullet points of all `High` priority videos into a single downloadable `.mp3` podcast file.
* **Complexity**: ⭐⭐⭐ High (4–5 hours)

---

## 🛠️ Implementation Priority Matrix

| Feature | Impact | Effort | Prerequisite | Recommended Order |
|---|---|---|---|---|
| **Timestamps in Takeaways** | High | Low | None | **#1** |
| **Obsidian/Markdown Export** | Medium | Low | None | **#2** |
| **Time Saved & Duration Filter** | Medium | Low | None | **#3** |
| **Chat with Video (RAG)** | Very High | Medium | None | **#4** |
| **Full-Text / Semantic Search**| High | Medium | None | **#5** |
| **Hybrid LLM (Gemini/Groq)** | High | Medium | Cloud API Keys | **#6** |
| **Background Auto-Poller** | Medium | Medium | Stable RSS/API | **#7** |
| **Audio Digest (TTS)** | Medium | High | TTS engine | **#8** |
