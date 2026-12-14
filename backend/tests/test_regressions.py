import asyncio
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import AsyncMock, MagicMock, patch

BACKEND_DIR = Path(__file__).resolve().parents[1]
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

from fastapi.testclient import TestClient  # noqa: E402

from app.config import Settings, settings  # noqa: E402
from app.db.database import (  # noqa: E402
    get_db_connection,
    init_db,
    refresh_youtube_oauth_token,
    set_setting,
)
from app.db.models import (  # noqa: E402
    delete_video_from_playlist_db,
    get_all_videos,
    get_playlist_by_id,
    get_playlist_videos,
    get_user_profile,
    get_video_by_id,
    save_playlist,
    save_playlist_item,
    save_user_profile,
    save_video,
    upsert_video_metadata,
)
from app.extractors.youtube import (  # noqa: E402
    _format_runtime,
    _parse_iso8601_duration,
    _select_best_transcript_track,
    extract_playlist_id,
    extract_video_id,
    fetch_playlist_data_ytdlp,
    fetch_youtube_metadata_api_key,
    fetch_youtube_metadata_ytdlp,
    get_video_info_and_transcript,
)
from app.llm.client import (  # noqa: E402
    _sample_videos_for_training,
    analyze_video_with_ollama,
    clean_json_response,
    normalize_priority,
    train_profile_from_playlist_videos,
)
from app.main import app  # noqa: E402
from app.api.videos import MAX_WHISPER_DURATION_SEC, process_single_video_pipeline  # noqa: E402
from app.memory.profile_manager import process_user_feedback  # noqa: E402


class IsolatedDbMixin:
    """Sets up a fresh temporary SQLite database per test without touching data/categorizer.db."""

    def setUp(self):
        super().setUp()
        self._tmp_dir = tempfile.TemporaryDirectory()
        self._orig_db_path = settings.DB_PATH
        settings.DB_PATH = Path(self._tmp_dir.name) / "test_categorizer.db"
        init_db()

    def tearDown(self):
        settings.DB_PATH = self._orig_db_path
        self._tmp_dir.cleanup()
        super().tearDown()


class TestConfigAndParsing(unittest.TestCase):
    def test_settings_loads_dotenv_file(self):
        with tempfile.TemporaryDirectory() as tmp:
            env_file = Path(tmp) / ".env"
            env_file.write_text(
                "OLLAMA_MODEL=custom-model:latest\nYOUTUBE_API_KEY=test-api-key\n",
                encoding="utf-8",
            )
            loaded = Settings(_env_file=str(env_file))
            self.assertEqual(loaded.OLLAMA_MODEL, "custom-model:latest")
            self.assertEqual(loaded.YOUTUBE_API_KEY, "test-api-key")

    def test_extract_video_id_variants(self):
        self.assertEqual(extract_video_id("https://www.youtube.com/live/dQw4w9WgXcQ/?feature=share"), "dQw4w9WgXcQ")
        self.assertEqual(extract_video_id("https://youtu.be/dQw4w9WgXcQ?t=10"), "dQw4w9WgXcQ")
        self.assertEqual(extract_video_id("https://www.youtube.com/shorts/abcdefghijk"), "abcdefghijk")
        self.assertEqual(extract_video_id("https://www.youtube.com/watch?v=dQw4w9WgXcQ&list=PL123"), "dQw4w9WgXcQ")
        self.assertEqual(extract_video_id("dQw4w9WgXcQ"), "dQw4w9WgXcQ")

    def test_extract_playlist_id_variants(self):
        self.assertEqual(
            extract_playlist_id("https://www.youtube.com/playlist?list=OLAK5uy_nTestPlaylist123"),
            "OLAK5uy_nTestPlaylist123",
        )
        self.assertEqual(
            extract_playlist_id("PL412QP_k5V9iQwX4MUaJQ_92a5M3T4D63"),
            "PL412QP_k5V9iQwX4MUaJQ_92a5M3T4D63",
        )

    def test_iso8601_duration_parsing_and_formatting(self):
        self.assertEqual(_parse_iso8601_duration("PT1H2M3S"), 3723)
        self.assertEqual(_parse_iso8601_duration("PT15M"), 900)
        self.assertEqual(_parse_iso8601_duration("P1DT2S"), 86402)
        self.assertEqual(_parse_iso8601_duration(""), 0)
        self.assertEqual(_format_runtime(3723), "1h 2m 3s")
        self.assertEqual(_format_runtime(65), "1m 5s")
        self.assertEqual(_format_runtime(45), "45s")
        self.assertEqual(_format_runtime(None), "")

    def test_cookie_loader_handles_utf8_and_malformed_lines(self):
        import io
        from app.extractors.youtube import _get_authenticated_session, _get_ytdlp_opts, _load_cookie_jar

        with tempfile.TemporaryDirectory() as tmp:
            cookie_file = Path(tmp) / "cookies.txt"
            raw = (
                "# Netscape HTTP Cookie File\n"
                ".archive.org\tTRUE\t/\tFALS\n"
                ".example.com\tTRUE\t/\tFALSE\t1893456000\tutf8val\tval_\x81_ok\n"
                ".youtube.com\tTRUE\t/\tTRUE\t1893456000\tSAPISID\ttest_sapisid_val\n"
            ).encode("latin-1")
            cookie_file.write_bytes(raw)

            with patch("app.extractors.youtube._get_cookie_path", return_value=str(cookie_file)):
                cj = _load_cookie_jar()
                self.assertIsNotNone(cj)
                auth = _get_authenticated_session()
                self.assertIsNotNone(auth)
                _, cookies_dict = auth
                self.assertEqual(cookies_dict.get("SAPISID"), "test_sapisid_val")
                opts = _get_ytdlp_opts()
                self.assertIsInstance(opts.get("cookiefile"), io.StringIO)


class TestDatabaseRegressions(IsolatedDbMixin, unittest.TestCase):
    def test_upsert_video_metadata_preserves_categorization_and_transcripts(self):
        save_video(
            {
                "id": "vid12345678",
                "title": "Deep Systems Engineering",
                "channel": "Systems Channel",
                "url": "https://www.youtube.com/watch?v=vid12345678",
                "duration": 1200,
                "runtime_str": "20:00",
                "transcript": "Full rich transcript",
                "available_transcripts": [{"id": "en", "label": "English", "text": "Full rich transcript"}],
                "category": "Computer Science",
                "priority": "high",
                "summary": "Great lecture",
                "takeaways": ["Point 1"],
                "status": "categorized",
                "source": "playlist",
            }
        )

        # Simulate playlist sync returning bare metadata
        upsert_video_metadata(
            {
                "id": "vid12345678",
                "title": "Deep Systems Engineering (Updated)",
                "channel": "Systems Channel",
                "url": "https://www.youtube.com/watch?v=vid12345678",
                "duration": 0,
                "runtime_str": "",
                "source": "playlist",
            }
        )

        saved = get_video_by_id("vid12345678")
        self.assertIsNotNone(saved)
        self.assertEqual(saved["title"], "Deep Systems Engineering (Updated)")
        self.assertEqual(saved["category"], "Computer Science")
        self.assertEqual(saved["priority"], "high")
        self.assertEqual(saved["status"], "categorized")
        self.assertEqual(saved["transcript"], "Full rich transcript")
        self.assertEqual(saved["duration"], 1200)
        self.assertEqual(saved["runtime_str"], "20:00")

    def test_delete_video_from_playlist_recalculates_counts(self):
        save_playlist({"id": "PL_TEST", "title": "Good stuff", "item_count": 2, "processed_count": 1})
        save_video({"id": "v1", "url": "https://www.youtube.com/watch?v=v1", "title": "V1", "category": "Tech", "status": "categorized"})
        save_video({"id": "v2", "url": "https://www.youtube.com/watch?v=v2", "title": "V2", "category": "Uncategorized", "status": "pending"})
        save_playlist_item("PL_TEST", "v1", "pi_1", 0)
        save_playlist_item("PL_TEST", "v2", "pi_2", 1)

        deleted = delete_video_from_playlist_db("PL_TEST", "v1")
        self.assertTrue(deleted)
        pl = get_playlist_by_id("PL_TEST")
        self.assertEqual(pl["item_count"], 1)
        self.assertEqual(pl["processed_count"], 0)

    def test_init_db_repairs_legacy_pending_categorized_videos_and_counts(self):
        save_playlist({"id": "PL_HEAL", "title": "Heal", "item_count": 1, "processed_count": 0})
        save_video({"id": "v_heal", "url": "https://www.youtube.com/watch?v=v_heal", "title": "Healed", "category": "Systems", "status": "pending"})
        save_playlist_item("PL_HEAL", "v_heal", "pi_heal", 0)

        init_db()
        repaired = get_video_by_id("v_heal")
        self.assertEqual(repaired["status"], "categorized")
        pl = get_playlist_by_id("PL_HEAL")
        self.assertEqual(pl["processed_count"], 1)

    def test_get_all_videos_and_playlist_videos_include_transcripts_false(self):
        save_playlist({"id": "PL_LIGHT", "title": "Light"})
        save_video(
            {
                "id": "v_light",
                "url": "https://www.youtube.com/watch?v=v_light",
                "title": "Light",
                "transcript": "Very long caption text",
                "available_transcripts": [{"id": "t1", "text": "Very long caption text"}],
                "source": "playlist",
            }
        )
        save_playlist_item("PL_LIGHT", "v_light", "pi", 0)

        light_all = get_all_videos(include_transcripts=False)
        self.assertNotIn("transcript", light_all[0])
        self.assertEqual(light_all[0]["has_transcript"], 1)
        self.assertEqual(light_all[0]["available_transcripts"], [])

        light_pl = get_playlist_videos("PL_LIGHT", include_transcripts=False)
        self.assertNotIn("transcript", light_pl[0])
        self.assertEqual(light_pl[0]["has_transcript"], 1)
        self.assertEqual(light_pl[0]["available_transcripts"], [])

    def test_profile_normalization_string_values(self):
        save_user_profile(
            {
                "known_topics": ["Algorithms"],
                "interests": ["AI", "Music"],
                "avoid_topics": ["Clickbait"],
                "guidance_notes": "Prefer primary sources",
            }
        )
        prof = get_user_profile()
        self.assertEqual(prof["known_topics"], ["Algorithms"])
        self.assertEqual(prof["interests"], ["AI", "Music"])
        self.assertEqual(prof["avoid_topics"], ["Clickbait"])
        self.assertEqual(prof["guidance_notes"], "Prefer primary sources")

    def test_refresh_oauth_token_handles_non_json_error(self):
        set_setting("youtube_client_id", "cid")
        set_setting("youtube_client_secret", "csec")
        set_setting("youtube_refresh_token", "rtok")

        mock_resp = MagicMock()
        mock_resp.status_code = 502
        mock_resp.text = "Bad Gateway"
        mock_resp.json.side_effect = ValueError("No JSON")

        with patch("app.db.database.requests.post", return_value=mock_resp):
            ok, msg, expires = refresh_youtube_oauth_token()

        self.assertFalse(ok)
        self.assertIn("Bad Gateway", msg)
        self.assertIsNone(expires)


class TestLLMClientRegressions(unittest.TestCase):
    def test_clean_json_response_multiple_objects_and_fences(self):
        raw = 'Here is reasoning {"note": "ignore"} and final:\n```json\n{"category": "Tech", "priority": "High"}\n```'
        parsed = clean_json_response(raw)
        self.assertEqual(parsed["category"], "Tech")
        self.assertEqual(parsed["priority"], "High")

    def test_normalize_priority(self):
        self.assertEqual(normalize_priority("Life Changing"), "life_changing")
        self.assertEqual(normalize_priority("life-changing"), "life_changing")
        self.assertEqual(normalize_priority("HIGH"), "high")
        self.assertEqual(normalize_priority("medium"), "mid")
        self.assertEqual(normalize_priority("something_else"), "mid")

    def test_analyze_video_ollama_error_raises_instead_of_fake_success(self):
        mock_resp = MagicMock()
        mock_resp.status_code = 404
        mock_resp.text = "model not found"

        mock_client = AsyncMock()
        mock_client.post.return_value = mock_resp
        mock_cm = AsyncMock()
        mock_cm.__aenter__.return_value = mock_client

        with patch("app.llm.client.httpx.AsyncClient", return_value=mock_cm):
            with self.assertRaises(RuntimeError) as ctx:
                asyncio.run(
                    analyze_video_with_ollama(
                        {"title": "Test", "channel": "Chan", "description": None, "transcript": None},
                        {"core_interests": ["Tech"]},
                    )
                )
        self.assertIn("404", str(ctx.exception))

    def test_train_profile_sampling_handles_more_than_30_and_none_fields(self):
        videos = [
            {
                "title": f"Video {i}",
                "channel": "Chan",
                "category": "Music" if i % 2 == 0 else "Tech",
                "priority": "high",
                "summary": None if i < 20 else f"Detailed summary {i}",
                "description": None,
                "transcript": None if i < 40 else f"Transcript {i}",
            }
            for i in range(80)
        ]
        sampled = _sample_videos_for_training(videos, max_items=60)
        self.assertEqual(len(sampled), 60)

        mock_resp = MagicMock()
        mock_resp.status_code = 200
        mock_resp.json.return_value = {
            "message": {
                "content": '{"known_topics": ["Basics"], "interests": ["Electronic Music", "Systems"], "avoid_topics": ["Gossip"], "guidance_notes": "Updated"}'
            }
        }
        mock_client = AsyncMock()
        mock_client.post.return_value = mock_resp
        mock_cm = AsyncMock()
        mock_cm.__aenter__.return_value = mock_client

        with patch("app.llm.client.httpx.AsyncClient", return_value=mock_cm):
            profile = asyncio.run(train_profile_from_playlist_videos(videos, {}))

        self.assertEqual(profile["interests"], ["Electronic Music", "Systems"])
        self.assertEqual(profile["known_topics"], ["Basics"])
        self.assertEqual(profile["guidance_notes"], "Updated")


class TestExtractorRegressions(unittest.TestCase):
    def test_ytdlp_none_info_and_none_duration_handled(self):
        mock_ydl_none = MagicMock()
        mock_ydl_none.extract_info.return_value = None
        mock_ydl_cm_none = MagicMock()
        mock_ydl_cm_none.__enter__.return_value = mock_ydl_none

        with patch("app.extractors.youtube.yt_dlp.YoutubeDL", return_value=mock_ydl_cm_none):
            meta = fetch_youtube_metadata_ytdlp("https://www.youtube.com/watch?v=dQw4w9WgXcQ")
            self.assertEqual(meta["duration"], 0)
            self.assertEqual(meta["runtime_str"], "Unknown")
            pl = fetch_playlist_data_ytdlp("PL412QP_k5V9iQwX4MUaJQ_92a5M3T4D63")
            self.assertEqual(pl["videos"], [])

        mock_ydl_dur_none = MagicMock()
        mock_ydl_dur_none.extract_info.return_value = {
            "title": "Live Stream",
            "uploader": "Channel",
            "duration": None,
            "description": None,
        }
        mock_ydl_cm_dur = MagicMock()
        mock_ydl_cm_dur.__enter__.return_value = mock_ydl_dur_none
        with patch("app.extractors.youtube.yt_dlp.YoutubeDL", return_value=mock_ydl_cm_dur):
            meta2 = fetch_youtube_metadata_ytdlp("https://www.youtube.com/watch?v=dQw4w9WgXcQ")
            self.assertEqual(meta2["duration"], 0)
            self.assertEqual(meta2["runtime_str"], "Unknown")
            self.assertEqual(meta2["description"], "")

    def test_youtube_api_key_metadata_parses_duration(self):
        mock_resp = MagicMock()
        mock_resp.status_code = 200
        mock_resp.json.return_value = {
            "items": [
                {
                    "snippet": {
                        "title": "API Video",
                        "channelTitle": "API Chan",
                        "description": "Desc",
                        "thumbnails": {"high": {"url": "https://img/thumb.jpg"}},
                    },
                    "contentDetails": {"duration": "PT42M10S"},
                }
            ]
        }
        with patch("app.extractors.youtube.requests.get", return_value=mock_resp):
            data = fetch_youtube_metadata_api_key("dQw4w9WgXcQ", "fake-key")
        self.assertEqual(data["duration"], 2530)
        self.assertEqual(data["runtime_str"], "42m 10s")

    def test_get_video_info_and_transcript_passes_description_and_api_duration(self):
        with patch("app.extractors.youtube.settings") as mock_settings, \
             patch("app.extractors.youtube.fetch_youtube_metadata_api_key", return_value={
                 "title": "API Title",
                 "channel": "API Chan",
                 "thumbnail_url": "https://img/a.jpg",
                 "description": "Important API description",
                 "duration": 615,
                 "runtime_str": "10:15",
             }), \
             patch("app.extractors.youtube.fetch_youtube_transcript_tiered", return_value=("Caption", "youtube_api", False, [])):
            mock_settings.YOUTUBE_API_KEY = "k123"
            res = get_video_info_and_transcript("dQw4w9WgXcQ")
        self.assertEqual(res["duration"], 615)
        self.assertEqual(res["runtime_str"], "10:15")
        self.assertEqual(res["description"], "Important API description")

    def test_select_best_transcript_track_prefers_english(self):
        tracks = [
            {"id": "ja_auto", "name": "Japanese (Auto)", "language": "ja", "is_generated": True, "word_count": 1156, "text": "ja"},
            {"id": "en_auto", "name": "English (Auto)", "language": "en", "is_generated": True, "word_count": 878, "text": "en"},
        ]
        chosen = _select_best_transcript_track(tracks)
        self.assertEqual(chosen["id"], "en_auto")


class TestPipelineAndEndpointRegressions(IsolatedDbMixin, unittest.TestCase):
    def setUp(self):
        super().setUp()
        self.client = TestClient(app)

    def test_long_video_skips_whisper_and_saves_categorization(self):
        with patch("app.api.videos.get_video_info_and_transcript", return_value={
            "id": "djset123456",
            "title": "Boiler Room 2 Hour DJ Set",
            "channel": "Boiler Room",
            "url": "https://www.youtube.com/watch?v=djset123456",
            "duration": MAX_WHISPER_DURATION_SEC + 3600,
            "runtime_str": "1:30:00",
            "thumbnail_url": "",
            "description": "Tracklist inside",
            "transcript": "",
            "transcript_source": "none",
            "is_auto_generated": False,
            "available_transcripts": [],
        }), \
        patch("app.api.videos.transcribe_audio_with_whisper") as mock_whisper, \
        patch("app.api.videos.analyze_video_with_ollama", new=AsyncMock(return_value={
            "category": "Music / DJ Sets",
            "priority": "High",
            "summary": "Live set",
            "takeaways": ["Great transitions"],
            "relevance_reasoning": "Matches music interest",
        })):
            res = asyncio.run(process_single_video_pipeline("djset123456", source="playlist"))

        mock_whisper.assert_not_called()
        self.assertEqual(res["priority"], "high")
        self.assertEqual(res["status"], "categorized")
        stored = get_video_by_id("djset123456")
        self.assertEqual(stored["status"], "categorized")
        self.assertEqual(stored["priority"], "high")

    def test_patch_status_404_on_unknown_video(self):
        resp = self.client.patch("/api/videos/nonexistent99/status", json={"status": "watched"})
        self.assertEqual(resp.status_code, 404)

    def test_reanalyze_transcript_503_on_ollama_error_preserves_video(self):
        save_video({"id": "reana123456", "url": "https://www.youtube.com/watch?v=reana123456", "title": "Test", "category": "Tech", "status": "categorized"})
        with patch("app.api.videos.analyze_video_with_ollama", new=AsyncMock(side_effect=RuntimeError("Ollama offline"))):
            resp = self.client.post("/api/videos/reana123456/reanalyze-transcript", json={"transcript": "hello world"})
        self.assertEqual(resp.status_code, 503)
        stored = get_video_by_id("reana123456")
        self.assertEqual(stored["status"], "categorized")
        self.assertEqual(stored["category"], "Tech")

    def test_playlist_fetch_empty_raises_400(self):
        with patch("app.api.playlists.fetch_playlist_data_ytdlp", return_value={"title": "Empty", "videos": []}):
            resp = self.client.post("/api/playlists/fetch", json={"playlist_url_or_id": "PLempty"})
        self.assertEqual(resp.status_code, 400)

    def test_batch_delete_keeps_local_video_when_youtube_api_fails(self):
        save_playlist({"id": "PL_DEL", "title": "DelTest", "item_count": 1, "processed_count": 0})
        save_video({"id": "vid_keep_1", "url": "https://www.youtube.com/watch?v=vid_keep_1", "title": "Keep Me", "status": "pending"})
        save_playlist_item("PL_DEL", "vid_keep_1", "PLI_123", 0)
        set_setting("youtube_access_token", "valid-tok")

        with patch("app.api.playlists.get_valid_youtube_access_token", return_value="valid-tok"), \
             patch("app.api.playlists.delete_youtube_playlist_item", return_value=False):
            resp = self.client.request(
                "DELETE",
                "/api/playlists/PL_DEL/items",
                json={"playlist_id": "PL_DEL", "video_ids": ["vid_keep_1"]},
            )
        self.assertEqual(resp.status_code, 200)
        data = resp.json()
        self.assertEqual(data["status"], "partial")
        self.assertEqual(data["deleted_count"], 0)
        self.assertEqual(data["failed_api_video_ids"], ["vid_keep_1"])
        self.assertEqual(len(get_playlist_videos("PL_DEL")), 1)

    def test_subscriptions_feed_and_channels_isolation(self):
        save_video({"id": "pl_only_v", "url": "https://www.youtube.com/watch?v=pl_only_v", "title": "Playlist Only", "channel": "Playlist Chan", "source": "playlist", "status": "categorized"})
        save_video({"id": "sub_only_v", "url": "https://www.youtube.com/watch?v=sub_only_v", "title": "Sub Only", "channel": "Sub Chan", "source": "subscription", "status": "categorized"})
        conn = get_db_connection()
        try:
            conn.execute(
                "INSERT INTO channels (channel_id, title, rss_url) VALUES (?, ?, ?)",
                ("UC123", "Sub Chan", "https://youtube.com/feeds/videos.xml?channel_id=UC123"),
            )
            conn.commit()
        finally:
            conn.close()

        feed_resp = self.client.get("/api/subscriptions/feed")
        self.assertEqual(feed_resp.status_code, 200)
        feed_ids = [v["id"] for v in feed_resp.json()]
        self.assertEqual(feed_ids, ["sub_only_v"])

        chan_resp = self.client.get("/api/subscriptions/channels")
        self.assertEqual(chan_resp.status_code, 200)
        chan_names = [c["channel"] for c in chan_resp.json()]
        self.assertEqual(chan_names, ["Sub Chan"])

    def test_renew_token_handles_empty_expires_at_and_feedback_empty_reason(self):
        set_setting("youtube_token_expires_at", "")
        with patch("app.api.profile.refresh_youtube_oauth_token", return_value=(False, "Missing refresh", None)):
            resp = self.client.post("/api/profile/youtube-credentials/renew-token")
        self.assertEqual(resp.status_code, 400)

        save_video({"id": "fb_vid_1", "url": "https://www.youtube.com/watch?v=fb_vid_1", "title": "Feedback Vid", "status": "categorized"})
        with patch("app.memory.profile_manager.update_profile_with_feedback", new=AsyncMock()) as mock_upd:
            prof = asyncio.run(process_user_feedback("fb_vid_1", "skip", "   "))
        mock_upd.assert_not_called()
        self.assertIsInstance(prof, dict)

    def test_cookies_health_and_upload_endpoint(self):
        import app.extractors.youtube as yt_mod

        with tempfile.TemporaryDirectory() as tmp:
            cookie_file = Path(tmp) / "cookies.txt"
            sample = (
                "# Netscape HTTP Cookie File\n"
                ".unrelated.ir\tTRUE\t/\tFALSE\t1893456000\tgarbage\tx\n"
                ".youtube.com\tTRUE\t/\tTRUE\t1893456000\tSAPISID\tvalid_sap_123\n"
            )
            with patch.object(yt_mod, "_get_cookie_path", return_value=str(cookie_file)):
                resp = self.client.post("/api/profile/cookies", json={"cookies_text": sample})
                self.assertEqual(resp.status_code, 200)
                data = resp.json()
                self.assertEqual(data["cookies"]["status"], "valid")
                self.assertEqual(data["cookies"]["youtube_cookie_count"], 1)
                saved_text = cookie_file.read_text(encoding="utf-8")
                self.assertIn("SAPISID", saved_text)
                self.assertNotIn("unrelated.ir", saved_text)

                status_resp = self.client.get("/api/profile/cookies-status")
                self.assertEqual(status_resp.status_code, 200)
                self.assertEqual(status_resp.json()["status"], "valid")

                bad_resp = self.client.post("/api/profile/cookies", json={"cookies_text": ".example.com\tTRUE\t/\tFALSE\t1893456000\tfoo\tbar\n"})
                self.assertEqual(bad_resp.status_code, 400)

    def test_subscription_chronological_sync_and_checkpoint(self):
        from app.extractors.rss import _normalize_published_iso

        iso = _normalize_published_iso({"published": "2026-11-15T12:30:00+02:00"})
        self.assertEqual(iso, "2026-11-15T10:30:00Z")

        conn = get_db_connection()
        conn.execute(
            "INSERT INTO channels (channel_id, title, rss_url) VALUES (?, ?, ?), (?, ?, ?)",
            ("UC_A", "Channel A", "https://example.com/a", "UC_B", "Channel B", "https://example.com/b"),
        )
        conn.commit()
        conn.close()

        feeds = {
            "UC_A": [
                {"id": "v_a1", "url": "https://www.youtube.com/watch?v=v_a1", "title": "A New", "channel": "Channel A", "published_at": "2026-11-15T10:00:00Z", "thumbnail": ""},
                {"id": "v_a2", "url": "https://www.youtube.com/watch?v=v_a2", "title": "A Old", "channel": "Channel A", "published_at": "2026-11-15T06:00:00Z", "thumbnail": ""},
            ],
            "UC_B": [
                {"id": "v_b1", "url": "https://www.youtube.com/watch?v=v_b1", "title": "B Newest", "channel": "Channel B", "published_at": "2026-11-15T12:00:00Z", "thumbnail": ""},
                {"id": "v_b2", "url": "https://www.youtube.com/watch?v=v_b2", "title": "B Mid", "channel": "Channel B", "published_at": "2026-11-15T08:00:00Z", "thumbnail": ""},
            ],
        }

        with patch("app.api.subscriptions.fetch_channel_rss_feed", side_effect=lambda cid: feeds.get(cid, [])):
            sync_resp = self.client.post("/api/subscriptions/sync-all-feeds")
        self.assertEqual(sync_resp.status_code, 200)
        synced_ids = [v["id"] for v in sync_resp.json()["videos"]]
        self.assertEqual(synced_ids, ["v_b1", "v_a1", "v_b2", "v_a2"])

        feed_resp = self.client.get("/api/subscriptions/feed")
        self.assertEqual(feed_resp.status_code, 200)
        self.assertEqual([v["id"] for v in feed_resp.json()], ["v_b1", "v_a1", "v_b2", "v_a2"])

        cp_resp = self.client.post("/api/subscriptions/checkpoint", json={"video_id": "v_b2"})
        self.assertEqual(cp_resp.status_code, 200)
        self.assertEqual(cp_resp.json()["checkpoint"]["published_at"], "2026-11-15T08:00:00Z")

        filtered_feed = self.client.get("/api/subscriptions/feed")
        self.assertEqual([v["id"] for v in filtered_feed.json()], ["v_b1", "v_a1"])

        all_seen_feed = self.client.get("/api/subscriptions/feed?include_seen=true")
        self.assertEqual([v["id"] for v in all_seen_feed.json()], ["v_b1", "v_a1", "v_b2", "v_a2"])

        with patch("app.api.subscriptions.fetch_channel_rss_feed", side_effect=lambda cid: feeds.get(cid, [])):
            sync_after_cp = self.client.post("/api/subscriptions/sync-all-feeds")
        self.assertEqual(sync_after_cp.status_code, 200)
        self.assertEqual(sync_after_cp.json()["skipped_before_checkpoint"], 2)
        self.assertEqual([v["id"] for v in sync_after_cp.json()["videos"]], ["v_b1", "v_a1"])

        del_cp = self.client.delete("/api/subscriptions/checkpoint")
        self.assertEqual(del_cp.status_code, 200)
        self.assertIsNone(self.client.get("/api/subscriptions/checkpoint").json()["checkpoint"])

    def test_trained_playlist_video_promoted_to_high_and_skip_whisper(self):
        from app.api.videos import process_single_video_pipeline
        from app.db.models import add_trained_playlist_ids

        save_playlist({"id": "PL_TRAINED", "url": "https://www.youtube.com/playlist?list=PL_TRAINED", "title": "Trained Favs"})
        save_video({"id": "v_trained_1", "url": "https://www.youtube.com/watch?v=v_trained_1", "title": "House Set Live", "status": "pending"})
        save_playlist_item("PL_TRAINED", "v_trained_1", 1)
        add_trained_playlist_ids(["PL_TRAINED"])

        meta = {
            "id": "v_trained_1",
            "url": "https://www.youtube.com/watch?v=v_trained_1",
            "title": "House Set Live",
            "channel": "DJ Scene",
            "duration": 600,
            "runtime_str": "10:00",
            "thumbnail": "",
            "transcript": "",
            "available_transcripts": [],
        }
        fake_analysis = {
            "category": "Music / Live DJ Set",
            "one_line_summary": "Deep melodic house live club set",
            "priority": "mid",
            "what_it_gains_me": "Great groove in user's favorite scene",
            "why_should_i_skip_it": "Familiar vibe",
            "main_takeaways": [],
        }

        with patch("app.api.videos.get_video_info_and_transcript", return_value=meta), \
             patch("app.api.videos.transcribe_audio_with_whisper") as mock_whisper, \
             patch("app.api.videos.analyze_video_with_ollama", new=AsyncMock(return_value=fake_analysis)) as mock_ollama:
            res = asyncio.run(process_single_video_pipeline("v_trained_1", force_refresh=True, skip_whisper=True))

        mock_whisper.assert_not_called()
        self.assertTrue(mock_ollama.call_args.kwargs.get("from_trained_playlist"))
        self.assertEqual(res["priority"], "high")
        self.assertEqual(res["why_skip"], "none")


if __name__ == "__main__":
    unittest.main()
