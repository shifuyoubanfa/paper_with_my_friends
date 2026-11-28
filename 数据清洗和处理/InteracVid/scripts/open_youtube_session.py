import argparse
import subprocess
import time
import urllib.request
from pathlib import Path

from playwright.sync_api import Error as PlaywrightError
from playwright.sync_api import sync_playwright

from capture_frames import BLOCKED_MARKERS, page_text


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--profile", type=Path, default=Path("work/youtube-official-profile"))
    parser.add_argument("--storage-state", type=Path, default=Path("work/youtube-storage.json"))
    parser.add_argument(
        "--executable-path",
        type=Path,
        default=Path("/Applications/Google Chrome.app/Contents/MacOS/Google Chrome"),
    )
    parser.add_argument(
        "--url",
        default="https://www.youtube.com/watch?v=XD0ZhFzTh_o&t=1096s",
    )
    parser.add_argument("--timeout-seconds", type=int, default=1800)
    parser.add_argument("--debug-port", type=int, default=9222)
    args = parser.parse_args()

    if not args.executable_path.is_file():
        raise FileNotFoundError(args.executable_path)
    args.profile.mkdir(parents=True, exist_ok=True)
    args.storage_state.parent.mkdir(parents=True, exist_ok=True)
    print(f"BROWSER_EXECUTABLE={args.executable_path}", flush=True)
    chrome = subprocess.Popen(
        [
            str(args.executable_path),
            f"--user-data-dir={args.profile.resolve()}",
            f"--remote-debugging-port={args.debug_port}",
            "--no-first-run",
            "--no-default-browser-check",
            "--mute-audio",
            args.url,
        ],
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )

    endpoint = f"http://127.0.0.1:{args.debug_port}"
    for _ in range(60):
        try:
            with urllib.request.urlopen(f"{endpoint}/json/version", timeout=1):
                break
        except OSError:
            if chrome.poll() is not None:
                raise RuntimeError("Official Chrome exited before becoming ready")
            time.sleep(0.5)
    else:
        chrome.terminate()
        raise RuntimeError("Official Chrome debugging endpoint was not ready")

    ready = False
    with sync_playwright() as playwright:
        browser = playwright.chromium.connect_over_cdp(endpoint)
        context = browser.contexts[0]
        page = next(
            (item for item in context.pages if "youtube.com/watch" in item.url),
            context.pages[0] if context.pages else context.new_page(),
        )
        print(
            "已直接启动正式版 Google Chrome。请在窗口中自行登录，"
            "登录成功且视频可播放后会自动保存会话并关闭。",
            flush=True,
        )
        started = time.monotonic()
        while time.monotonic() - started < args.timeout_seconds:
            try:
                if page.is_closed() or chrome.poll() is not None:
                    break
                text = page_text(page).lower()
                blocked = any(marker in text for marker in BLOCKED_MARKERS)
                video_ready = page.evaluate(
                    "() => { const v = document.querySelector('video'); "
                    "return v && v.readyState >= 1; }"
                )
                if video_ready and not blocked:
                    context.storage_state(path=str(args.storage_state))
                    ready = True
                    break
                page.wait_for_timeout(2000)
            except PlaywrightError:
                page.wait_for_timeout(2000)
        browser.close()
    if chrome.poll() is None:
        chrome.terminate()
        chrome.wait(timeout=30)
    if not ready:
        raise RuntimeError("YouTube session was not ready before the timeout")
    print(f"SESSION_READY={args.storage_state}", flush=True)


if __name__ == "__main__":
    main()
