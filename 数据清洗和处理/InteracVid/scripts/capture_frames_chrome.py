import argparse
import json
import shutil
import subprocess
import time
from collections import defaultdict
from pathlib import Path

from capture_frames import (
    BLOCKED_MARKERS,
    UNAVAILABLE_MARKERS,
    SourceBlocked,
    SourceUnavailable,
    append_jsonl,
    base_record,
    load_completed,
    load_error_counts,
    make_contact_sheets,
    safe_id,
    sample_times,
    select_samples,
    status_summary,
    utc_now,
    validate_frame,
)
from process_lock import FileLock


class ChromeUI:
    def __init__(self):
        self.window_id = None

    def osa(self, script):
        result = subprocess.run(
            ["osascript", "-e", script],
            text=True,
            capture_output=True,
        )
        if result.returncode:
            raise RuntimeError(result.stderr.strip() or "AppleScript failed")
        return result.stdout.strip()

    def js(self, code):
        return self.osa(
            "tell application \"Google Chrome\" to execute active tab of "
            f"window id {self.window_id} javascript {json.dumps(code)}"
        )

    def activate(self):
        self.osa(
            f'tell application "Google Chrome" to set index of window id {self.window_id} to 1'
        )
        self.osa('tell application "Google Chrome" to activate')

    def open_source(self, video_id, start):
        url = f"https://www.youtube.com/watch?v={video_id}&t={max(0, int(start))}s"
        if self.window_id is None:
            self.window_id = int(
                self.osa(
                    f'''tell application "Google Chrome"
 set w to make new window
 set URL of active tab of w to {json.dumps(url)}
 return id of w
end tell'''
                )
            )
        else:
            self.osa(
                'tell application "Google Chrome" to set URL of active tab of '
                f"window id {self.window_id} to {json.dumps(url)}"
            )
        self.activate()
        time.sleep(2)
        self.check_access()
        deadline = time.monotonic() + 45
        while time.monotonic() < deadline:
            if self.js(
                "(()=>{const v=document.querySelector('video');"
                "return v && v.readyState >= 1;})()"
            ):
                break
            time.sleep(0.5)
        else:
            self.check_access()
            raise SourceUnavailable("No playable video element appeared")
        self.check_access()
        self.js(
            "(()=>{const s=document.createElement('style');s.textContent="
            "'.ytp-chrome-bottom,.ytp-chrome-top,.ytp-gradient-bottom,"
            ".ytp-gradient-top,.ytp-popup{display:none!important}';"
            "document.head.appendChild(s);return true;})()"
        )
        metadata = json.loads(
            self.js(
                "JSON.stringify((()=>{const v=document.querySelector('video');"
                "const title=document.querySelector('meta[name=\\\"title\\\"]')?.content "
                "|| document.title.replace(/ - YouTube$/, '');"
                "return {duration:v.duration,width:v.videoWidth,height:v.videoHeight,title};})())"
            )
        )
        return metadata

    def check_access(self):
        text = self.js("document.body ? document.body.innerText.toLowerCase() : ''").lower()
        if any(marker in text for marker in BLOCKED_MARKERS):
            raise SourceBlocked("YouTube requires sign-in or human verification")
        if any(marker in text for marker in UNAVAILABLE_MARKERS):
            raise SourceUnavailable("Video unavailable, private, or removed")

    def capture_frame(self, timestamp, path):
        self.js(
            "(()=>{const v=document.querySelector('video');"
            "v.muted=true;v.pause();"
            f"v.currentTime={timestamp};return true;}})()"
        )
        deadline = time.monotonic() + 30
        while time.monotonic() < deadline:
            ready = self.js(
                "(()=>{const v=document.querySelector('video');"
                f"return v && Math.abs(v.currentTime - {timestamp}) < 0.35 "
                "&& !v.seeking && v.readyState >= 2;})()"
            )
            if ready:
                break
            time.sleep(0.2)
        else:
            raise TimeoutError(f"Timed out seeking to {timestamp}")
        time.sleep(0.4)
        rect = json.loads(
            self.js(
                "JSON.stringify((()=>{const v=document.querySelector('video');"
                "const r=v.getBoundingClientRect();"
                "return {x:r.left,y:r.top,width:r.width,height:r.height,"
                "outerHeight:window.outerHeight,innerHeight:window.innerHeight,"
                "screenX:window.screenX,screenY:window.screenY};})())"
            )
        )
        x = round(rect["screenX"] + rect["x"])
        y = round(
            rect["screenY"]
            + (rect["outerHeight"] - rect["innerHeight"])
            + rect["y"]
        )
        width = round(rect["width"])
        height = round(rect["height"])
        if width < 100 or height < 100:
            raise ValueError(f"Video area is too small: {width}x{height}")
        self.activate()
        time.sleep(0.2)
        subprocess.run(
            ["screencapture", "-x", "-R", f"{x},{y},{width},{height}", str(path)],
            check=True,
        )
        validate_frame(path)

    def close(self):
        if self.window_id is not None:
            try:
                self.osa(f'tell application "Google Chrome" to close window id {self.window_id}')
            except RuntimeError:
                pass
            self.window_id = None


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--shard", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--sample-id", action="append", default=[])
    parser.add_argument("--sample-ids-file", type=Path)
    parser.add_argument("--limit", type=int)
    parser.add_argument("--interval", type=float)
    parser.add_argument("--overwrite", action="store_true")
    parser.add_argument("--max-consecutive-blocked", type=int, default=3)
    parser.add_argument("--lock-file", type=Path, default=Path("work/chrome-ui.lock"))
    args = parser.parse_args()

    sample_ids = list(args.sample_id)
    if args.sample_ids_file:
        sample_ids.extend(
            line.strip()
            for line in args.sample_ids_file.read_text(encoding="utf-8").splitlines()
            if line.strip()
        )
    samples = select_samples(args.shard, sample_ids)
    manifest_path = args.output / "capture_manifest.jsonl"
    completed = load_completed(manifest_path)
    error_counts = load_error_counts(manifest_path)
    if not args.overwrite:
        samples = [
            row
            for row in samples
            if row["sample_id"] not in completed
            or completed[row["sample_id"]]["status"] == "blocked"
            or (
                completed[row["sample_id"]]["status"] == "error"
                and error_counts[row["sample_id"]] < 2
            )
        ]
    if args.limit is not None:
        samples = samples[: args.limit]
    grouped = defaultdict(list)
    for sample in samples:
        grouped[sample["video_id"]].append(sample)

    args.output.mkdir(parents=True, exist_ok=True)
    processed = 0
    with FileLock(args.lock_file):
        chrome = ChromeUI()
        try:
            consecutive_blocked = 0
            stop_after_source = False
            for video_id, video_samples in grouped.items():
                source_metadata = None
                source_error = None
                source_had_blocked = False
                for sample in video_samples:
                    started = time.monotonic()
                    record = base_record(sample)
                    sample_dir = args.output / "frames" / safe_id(sample["sample_id"])
                    capture_dir = sample_dir.with_name(sample_dir.name + ".capturing")
                    try:
                        if source_error:
                            raise source_error
                        if source_metadata is None:
                            source_metadata = chrome.open_source(video_id, sample["start_sec"])
                        if source_metadata["duration"] + 1 < sample["end_sec"]:
                            raise ValueError("Response interval exceeds source duration")
                        if capture_dir.exists():
                            shutil.rmtree(capture_dir)
                        capture_dir.mkdir(parents=True, exist_ok=True)
                        times = sample_times(sample["start_sec"], sample["duration"], args.interval)
                        frames = []
                        for index, timestamp in enumerate(times):
                            path = capture_dir / f"frame_{index:03d}.png"
                            chrome.capture_frame(timestamp, path)
                            frames.append(
                                {
                                    "path": str(path),
                                    "timestamp": timestamp,
                                    "relative": timestamp - sample["start_sec"],
                                }
                            )
                        contact_sheets = make_contact_sheets(capture_dir, frames)
                        if sample_dir.exists():
                            shutil.rmtree(sample_dir)
                        capture_dir.rename(sample_dir)
                        for frame in frames:
                            frame["path"] = str(sample_dir / Path(frame["path"]).name)
                        contact_sheets = [
                            str(sample_dir / Path(path).name) for path in contact_sheets
                        ]
                        record.update(
                            status="captured",
                            captured_at=utc_now(),
                            source_title=source_metadata["title"],
                            source_duration=source_metadata["duration"],
                            source_width=source_metadata["width"],
                            source_height=source_metadata["height"],
                            frames=frames,
                            contact_sheets=contact_sheets,
                        )
                    except (SourceBlocked, SourceUnavailable) as error:
                        source_error = error
                        if isinstance(error, SourceBlocked):
                            if not source_had_blocked:
                                consecutive_blocked += 1
                                source_had_blocked = True
                            if consecutive_blocked >= args.max_consecutive_blocked:
                                stop_after_source = True
                        record.update(
                            status="blocked" if isinstance(error, SourceBlocked) else "unavailable",
                            error=str(error),
                        )
                    except Exception as error:
                        source_metadata = None
                        record.update(status="error", error=f"{type(error).__name__}: {error}")
                        if capture_dir.exists():
                            shutil.rmtree(capture_dir, ignore_errors=True)
                    record["elapsed_seconds"] = round(time.monotonic() - started, 3)
                    if record["status"] == "captured":
                        consecutive_blocked = 0
                    append_jsonl(manifest_path, record)
                    processed += 1
                    print(
                        f"[{processed}/{len(samples)}] {sample['sample_id']} {record['status']}",
                        flush=True,
                    )
                    if processed % 100 == 0:
                        print(
                            json.dumps(
                                status_summary(load_completed(manifest_path)),
                                ensure_ascii=False,
                            ),
                            flush=True,
                        )
                if stop_after_source:
                    print(
                        f"Stopping after {consecutive_blocked} consecutive blocked sources; "
                        "all remaining samples are untouched.",
                        flush=True,
                    )
                    break
        finally:
            chrome.close()


if __name__ == "__main__":
    main()
