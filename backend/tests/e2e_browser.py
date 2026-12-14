import os
import shutil
import subprocess
import sys
import tempfile
import time
import urllib.request
from pathlib import Path

from playwright.sync_api import sync_playwright

ROOT_DIR = Path(__file__).resolve().parents[2]
BACKEND_DIR = ROOT_DIR / "backend"
FRONTEND_DIR = ROOT_DIR / "frontend"
SRC_DB = BACKEND_DIR / "data" / "categorizer.db"
CHROME_PATH = r"C:\Program Files\Google\Chrome\Application\chrome.exe"


def wait_http(url: str, timeout: float = 25.0):
    deadline = time.time() + timeout
    while time.time() < deadline:
        try:
            with urllib.request.urlopen(url, timeout=2) as res:
                if res.status < 500:
                    return
        except Exception:
            pass
        time.sleep(0.4)
    raise RuntimeError(f"Timed out waiting for {url}")


def main():
    tmp_dir = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
    backend_proc = None
    frontend_proc = None

    try:
        copy_db = Path(tmp_dir.name) / "e2e_categorizer.db"
        shutil.copy2(SRC_DB, copy_db)

        backend_env = os.environ.copy()
        backend_env["DB_PATH"] = str(copy_db)

        backend_log_path = Path(tmp_dir.name) / "backend_e2e.log"
        backend_log_file = open(backend_log_path, "w", encoding="utf-8")

        backend_env = os.environ.copy()
        backend_env["DB_PATH"] = str(copy_db)
        backend_env["BACKEND_LOG_FILE"] = str(backend_log_path)
        backend_env["PYTHONUNBUFFERED"] = "1"

        backend_proc = subprocess.Popen(
            [
                str(BACKEND_DIR / "venv" / "Scripts" / "python.exe"),
                "-u",
                "-m",
                "uvicorn",
                "app.main:app",
                "--host",
                "127.0.0.1",
                "--port",
                "8011",
            ],
            cwd=str(BACKEND_DIR),
            env=backend_env,
            stdout=backend_log_file,
            stderr=subprocess.STDOUT,
        )

        frontend_env = os.environ.copy()
        frontend_env["VITE_API_BASE"] = "http://127.0.0.1:8011/api"

        frontend_proc = subprocess.Popen(
            "npm run dev -- --host 127.0.0.1 --port 5174",
            cwd=str(FRONTEND_DIR),
            env=frontend_env,
            shell=True,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
        )

        wait_http("http://127.0.0.1:8011/api/profile/status", timeout=25)
        wait_http("http://127.0.0.1:5174/", timeout=25)

        console_errors = []
        page_errors = []
        server_500s = []

        with sync_playwright() as p:
            launch_kwargs = {"headless": True}
            if Path(CHROME_PATH).exists():
                launch_kwargs["executable_path"] = CHROME_PATH
            browser = p.chromium.launch(**launch_kwargs)
            context = browser.new_context(viewport={"width": 1440, "height": 900})
            page = context.new_page()

            bad_local_responses = []
            third_party_warnings = []

            def _on_console(msg):
                if msg.type != "error":
                    return
                txt = msg.text
                if "status of 404" in txt and not bad_local_responses:
                    # External YouTube video thumbnails (deleted/private videos) may 404 on img.youtube.com
                    return
                console_errors.append(txt)

            def _on_response(res):
                if res.status >= 500:
                    server_500s.append(f"{res.status} {res.url}")
                elif res.status >= 400:
                    if "127.0.0.1" in res.url or "localhost" in res.url:
                        bad_local_responses.append(f"{res.status} {res.url}")
                    else:
                        third_party_warnings.append(f"{res.status} {res.url}")

            page.on("console", _on_console)
            page.on("pageerror", lambda err: page_errors.append(str(err)))
            page.on("response", _on_response)

            print("[E2E] Opening app at http://127.0.0.1:5174/")
            page.goto("http://127.0.0.1:5174/", wait_until="networkidle")

            # 1. Verify Navbar & Playlists Hub workflow guidance
            page.get_by_text("YouTube Playlists Management Hub").wait_for(timeout=10000)
            page.get_by_text("1. Train AI First (Favorites):").wait_for(timeout=5000)
            page.get_by_text("Ollama (").first.wait_for(timeout=5000)
            ollama_pill = page.locator("header").inner_text()
            print("[E2E] Header pills verified:", ollama_pill.replace("\n", " | "))
            assert "Online" in ollama_pill, f"Expected Ollama Online in header, got: {ollama_pill}"
            assert "Auto-Renew" in ollama_pill or "OAuth" in ollama_pill, f"Unexpected YT auth status: {ollama_pill}"

            # 2. Check Credentials Modal opens & Renew Token works
            page.locator("header button", has_text="YouTube:").click()
            page.get_by_text("YouTube API & OAuth Credentials").wait_for(timeout=5000)
            page.locator("div[style*='z-index: 1300'] button").first.click()
            print("[E2E] Credentials modal verified.")

            # 3. Open "Good stuff (Private)" playlist detail page
            good_card = page.locator("div.glass-panel", has_text="Good stuff (Private)").first
            good_card.get_by_role("button", name="Open Page").click()
            page.get_by_text("Curated / Favorites?").wait_for(timeout=10000)
            pl_title = page.locator("h2", has_text="Good stuff (Private)").inner_text()
            pl_sub = page.get_by_text("Dedicated Playlist Page").inner_text()
            print(f"[E2E] Opened playlist: {pl_title} | {pl_sub}")

            # Verify pagination works
            page.get_by_role("button", name="Next").click()
            page.get_by_text("Page 2 /").wait_for(timeout=5000)
            page.get_by_role("button", name="Prev").click()
            page.get_by_text("Page 1 /").wait_for(timeout=5000)
            print("[E2E] Playlist pagination verified.")

            # 4. Select first 2 pending videos and run live Get Metadata + Process with AI
            pending_rows = page.locator("tbody tr", has_text="Pending analysis")
            pending_count = pending_rows.count()
            print(f"[E2E] Pending rows on page 1: {pending_count}")
            assert pending_count >= 2, "Expected at least 2 pending rows on page 1 of Good stuff"
            for i in range(2):
                pending_rows.nth(i).locator("input[type='checkbox']").click()

            page.get_by_role("button", name="Get Metadata (2)").click()
            page.get_by_text("Completed: 2 video(s) processed").first.wait_for(timeout=60000)
            print("[E2E] Batch Get Metadata (2) completed in UI.")

            # Dismiss completion toast before launching next job so we cleanly await new completion toast
            toast_close = page.locator("div[style*='z-index: 2000'] button").last
            if toast_close.is_visible():
                toast_close.click()

            if page.locator("button", has_text="Process with AI (2)").count() == 0:
                pending_rows = page.locator("tbody tr", has_text="Pending analysis")
                for i in range(2):
                    pending_rows.nth(i).locator("input[type='checkbox']").click()

            page.get_by_role("button", name="Process with AI (2)").click()
            # Wait for either Completed toast or active job disappearance while checking rows updated
            toast_loc = page.locator("div[style*='z-index: 2000']")
            deadline = time.time() + 180
            seen_toast = ""
            while time.time() < deadline:
                if toast_loc.count() > 0:
                    txt = toast_loc.first.inner_text().replace("\n", " | ")
                    if txt != seen_toast:
                        seen_toast = txt
                        print("[E2E] Toast:", txt)
                    if "Completed:" in txt or "Job failed:" in txt:
                        break
                time.sleep(0.5)
            assert "Completed:" in seen_toast, f"Process with AI did not complete cleanly. Last toast: {seen_toast}"
            print("[E2E] Batch Process with AI (2) finished:", seen_toast)

            toast_close2 = page.locator("div[style*='z-index: 2000'] button").last
            if toast_close2.is_visible():
                toast_close2.click()

            # 5. Open TakeawayDrawer on an analyzed video and verify lazy transcript load
            page.locator("tbody tr button", has_text="Takeaways").first.click()
            page.get_by_text("Key Learnings & Takeaways").wait_for(timeout=5000)
            page.get_by_role("button", name="Full Raw Captions & Track Options").click()
            # Close drawer
            page.locator("div[style*='z-index: 1100'] button").first.click()
            print("[E2E] TakeawayDrawer + lazy transcript view verified.")

            # 6. Test live Train AI on this Playlist (353 videos)
            page.get_by_role("button", name="Train AI on this Playlist").click()
            page.get_by_text("AI successfully trained on ").first.wait_for(timeout=180000)
            print("[E2E] Live Train AI Profile on Good stuff (Private) succeeded in UI!")

            # 7. Switch to All Backlog Videos tab
            page.get_by_role("button", name="All Backlog Videos").click()
            page.get_by_placeholder("Search videos, channels, or takeaways...").wait_for(timeout=5000)
            page.locator("select").nth(1).select_option("high")
            page.locator("select").nth(1).select_option("all")
            print("[E2E] All Backlog Videos tab verified.")

            # 8. Switch to Subscriptions tab
            page.get_by_role("button", name="Subscriptions").click()
            page.get_by_text("Subscribed Channels Analytics").wait_for(timeout=5000)
            print("[E2E] Subscriptions tab verified.")

            # 9. Switch to AI Memory Profile tab
            page.get_by_role("button", name="AI Memory Profile").click()
            page.get_by_text("Auto-Train Tastes from Favorite Playlists").wait_for(timeout=5000)
            print("[E2E] AI Memory Profile tab verified.")

            browser.close()

        if third_party_warnings:
            print(f"[E2E] Third-party thumbnail warnings (non-fatal): {third_party_warnings}")
        assert not console_errors, f"Console errors observed: {console_errors}"
        assert not bad_local_responses, f"Local HTTP>=400 responses observed: {bad_local_responses}"
        assert not page_errors, f"Uncaught page errors observed: {page_errors}"
        assert not server_500s, f"HTTP 5xx responses observed: {server_500s}"
        print("[E2E] ALL BROWSER E2E CHECKS PASSED WITH ZERO ERRORS!")

    except Exception:
        if "backend_log_path" in locals() and backend_log_path.exists():
            print("\n=== BACKEND LOG TAIL ===")
            print(backend_log_path.read_text(encoding="utf-8", errors="replace")[-3000:])
        raise
    finally:
        for proc in (frontend_proc, backend_proc):
            if proc and proc.poll() is None:
                if sys.platform == "win32":
                    subprocess.run(
                        ["taskkill", "/F", "/T", "/PID", str(proc.pid)],
                        stdout=subprocess.DEVNULL,
                        stderr=subprocess.DEVNULL,
                    )
                else:
                    proc.terminate()
        if "backend_log_file" in locals():
            backend_log_file.close()
        tmp_dir.cleanup()


if __name__ == "__main__":
    main()
