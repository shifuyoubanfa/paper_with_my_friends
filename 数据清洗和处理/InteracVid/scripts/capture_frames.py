import argparse
import json
import math
import re
import shutil
import time
from collections import defaultdict
from datetime import datetime, timezone
from pathlib import Path

import pyarrow.compute as pc
import pyarrow.parquet as pq
from PIL import Image, ImageDraw, ImageOps
from playwright.sync_api import Error as PlaywrightError
from playwright.sync_api import TimeoutError as PlaywrightTimeoutError
from playwright.sync_api import sync_playwright


BLOCKED_MARKERS = [
    "confirm you're not a bot",
    "confirm you’re not a bot",
    "确认你不是聊天机器人",
    "确认您不是机器人",
    "captcha",
]
UNAVAILABLE_MARKERS = [
    "video unavailable",
    "this video is private",
    "this video has been removed",
    "视频不可用",
    "视频为私密视频",
]


def utc_now():
    return datetime.now(timezone.utc).isoformat()


def safe_id(sample_id):
    return re.sub(r"[^A-Za-z0-9_.-]", "_", sample_id)


def append_jsonl(path, record):
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("a", encoding="utf-8") as handle:
        handle.write(json.dumps(record, ensure_ascii=False) + "\n")
        handle.flush()


def load_completed(path):
    completed = {}
    if not path.exists():
        return completed
    with path.open(encoding="utf-8") as handle:
        for line in handle:
            if line.strip():
                record = json.loads(line)
                completed[record["sample_id"]] = record
    return completed


def status_summary(records):
    counts = defaultdict(int)
    for record in records.values():
        counts[record["status"]] += 1
    return dict(sorted(counts.items()))


def load_error_counts(path):
    counts = defaultdict(int)
    if not path.exists():
        return counts
    with path.open(encoding="utf-8") as handle:
        for line in handle:
            if line.strip():
                record = json.loads(line)
                if record["status"] == "error":
                    counts[record["sample_id"]] += 1
    return counts


def select_samples(shard, sample_ids):
    table = pq.read_table(shard)
    if sample_ids:
        table = table.filter(pc.is_in(table.column("sample_id"), pa_array(sample_ids)))
    rows = table.to_pylist()
    rows.sort(key=lambda row: (row["video_id"], row["start_sec"], row["sample_id"]))
    if sample_ids:
        missing = set(sample_ids) - {row["sample_id"] for row in rows}
        if missing:
            raise ValueError(f"Samples not found in shard: {sorted(missing)}")
    return rows


def pa_array(values):
    import pyarrow as pa

    return pa.array(values, type=pa.string())


def sample_times(start, duration, interval):
    end = start + duration
    if interval is None:
        interval = 1.0 if duration <= 20 else 5.0
    interval = max(interval, 0.2)
    last = max(start, end - 0.12)
    count = max(1, int(math.ceil((last - start) / interval)))
    times = [min(start + index * interval, last) for index in range(count)]
    if not times or last - times[-1] > 0.25:
        times.append(last)
    return sorted(set(round(value, 3) for value in times))


def make_contact_sheets(sample_dir, frame_records):
    paths = []
    for sheet_index in range(0, len(frame_records), 12):
        chunk = frame_records[sheet_index : sheet_index + 12]
        cell_width, image_height, label_height = 384, 216, 30
        rows = math.ceil(len(chunk) / 4)
        sheet = Image.new(
            "RGB", (cell_width * 4, (image_height + label_height) * rows), "#202020"
        )
        draw = ImageDraw.Draw(sheet)
        for index, frame in enumerate(chunk):
            image = Image.open(frame["path"]).convert("RGB")
            image = ImageOps.contain(image, (cell_width, image_height))
            x = (index % 4) * cell_width
            y = (index // 4) * (image_height + label_height)
            canvas = Image.new("RGB", (cell_width, image_height), "black")
            canvas.paste(
                image,
                ((cell_width - image.width) // 2, (image_height - image.height) // 2),
            )
            sheet.paste(canvas, (x, y + label_height))
            draw.text(
                (x + 8, y + 8),
                f"absolute {frame['timestamp']:.3f}s | +{frame['relative']:.3f}s",
                fill="white",
            )
        path = sample_dir / f"sheet_{sheet_index // 12:03d}.jpg"
        sheet.save(path, quality=92)
        paths.append(str(path))
    return paths


class SourceBlocked(Exception):
    pass


class SourceUnavailable(Exception):
    pass


def page_text(page):
    try:
        return page.locator("body").inner_text(timeout=5000)
    except PlaywrightError:
        return ""


def check_access(page):
    text = page_text(page)
    lowered = text.lower()
    if any(marker in lowered for marker in BLOCKED_MARKERS):
        raise SourceBlocked("YouTube requires sign-in or human verification")
    if any(marker in lowered for marker in UNAVAILABLE_MARKERS):
        raise SourceUnavailable("Video unavailable, private, or removed")


def open_source(page, video_id, start):
    url = f"https://www.youtube.com/watch?v={video_id}&t={max(0, int(start))}s"
    try:
        page.goto(url, wait_until="domcontentloaded", timeout=45000)
    except PlaywrightTimeoutError:
        pass
    page.wait_for_timeout(2000)
    check_access(page)
    video = page.locator("video").first
    try:
        video.wait_for(state="visible", timeout=20000)
        page.wait_for_function(
            "() => { const v = document.querySelector('video'); return v && v.readyState >= 1; }",
            timeout=20000,
        )
    except PlaywrightTimeoutError:
        check_access(page)
        raise SourceUnavailable("No playable video element appeared")
    check_access(page)
    metadata = video.evaluate(
        "v => ({duration: v.duration, width: v.videoWidth, height: v.videoHeight})"
    )
    title = page.evaluate(
        "() => document.querySelector('meta[name=\"title\"]')?.content || document.title.replace(/ - YouTube$/, '')"
    )
    page.add_style_tag(
        content=".ytp-chrome-bottom,.ytp-chrome-top,.ytp-gradient-bottom,.ytp-gradient-top,.ytp-popup{display:none!important}"
    )
    page.mouse.move(1, 1)
    return {"title": title, **metadata}


def validate_frame(path):
    with Image.open(path) as source:
        image = source.convert("RGB").resize((64, 36))
    pixels = list(image.getdata())
    white_ratio = sum(1 for pixel in pixels if min(pixel) > 240) / len(pixels)
    if white_ratio > 0.95:
        raise ValueError("Screenshot is an unpainted blank page, not a usable video frame")


def capture_frame(page, timestamp, path):
    video = page.locator("video").first
    page.evaluate(
        """timestamp => {
            const v = document.querySelector('video');
            v.muted = true;
            v.pause();
            v.currentTime = timestamp;
        }""",
        timestamp,
    )
    page.wait_for_function(
        """timestamp => {
            const v = document.querySelector('video');
            return v && Math.abs(v.currentTime - timestamp) < 0.35 && !v.seeking && v.readyState >= 2;
        }""",
        arg=timestamp,
        timeout=30000,
    )
    page.wait_for_timeout(400)
    video.screenshot(path=str(path), type="png", timeout=20000)
    validate_frame(path)


def base_record(sample):
    return {
        key: sample.get(key)
        for key in [
            "sample_id",
            "video_id",
            "video_url",
            "start_sec",
            "end_sec",
            "duration",
            "query",
            "caption_processed",
            "source",
        ]
    }


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--shard", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--sample-id", action="append", default=[])
    parser.add_argument("--sample-ids-file", type=Path)
    parser.add_argument("--limit", type=int)
    parser.add_argument("--interval", type=float)
    parser.add_argument("--headful", action="store_true")
    parser.add_argument("--storage-state", type=Path)
    parser.add_argument("--overwrite", action="store_true")
    parser.add_argument("--max-consecutive-blocked", type=int, default=3)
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
    with sync_playwright() as playwright:
        browser = playwright.chromium.launch(
            headless=not args.headful,
            args=["--autoplay-policy=no-user-gesture-required", "--mute-audio"],
        )
        context = browser.new_context(
            viewport={"width": 1280, "height": 720},
            locale="en-US",
            storage_state=str(args.storage_state) if args.storage_state else None,
        )
        context.set_default_timeout(30000)
        context.set_default_navigation_timeout(45000)
        page = context.new_page()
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
                        source_metadata = open_source(page, video_id, sample["start_sec"])
                    if source_metadata["duration"] + 1 < sample["end_sec"]:
                        raise ValueError("Response interval exceeds source duration")
                    if capture_dir.exists():
                        shutil.rmtree(capture_dir)
                    capture_dir.mkdir(parents=True, exist_ok=True)
                    times = sample_times(
                        sample["start_sec"], sample["duration"], args.interval
                    )
                    frames = []
                    for index, timestamp in enumerate(times):
                        path = capture_dir / f"frame_{index:03d}.png"
                        capture_frame(page, timestamp, path)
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
                    record.update(status="error", error=f"{type(error).__name__}: {error}")
                    shutil.rmtree(capture_dir, ignore_errors=True)
                    source_metadata = None
                    try:
                        page.close()
                    except PlaywrightError:
                        pass
                    page = context.new_page()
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
        context.close()
        browser.close()


if __name__ == "__main__":
    main()
