import argparse
import json
import os
import subprocess
import time
from datetime import datetime, timezone
from pathlib import Path


def default_python(directory):
    return Path(directory) / ("Scripts/python.exe" if os.name == "nt" else "bin/python")


def utc_now():
    return datetime.now(timezone.utc).isoformat()


def manifest_stats(path):
    if not path.exists():
        return {"attempts": 0, "samples": set()}
    attempts = 0
    samples = set()
    with path.open(encoding="utf-8") as handle:
        for line in handle:
            if line.strip():
                record = json.loads(line)
                attempts += 1
                samples.add(record["sample_id"])
    return {"attempts": attempts, "samples": samples}


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--config", type=Path, default=Path("configs/run.local.json"))
    parser.add_argument("--max-batches", type=int)
    parser.add_argument("--dry-run", action="store_true")
    args = parser.parse_args()

    root = Path(__file__).resolve().parent.parent
    config_path = args.config if args.config.is_absolute() else root / args.config
    if not config_path.is_file():
        raise FileNotFoundError(
            f"Create {config_path} from configs/run.example.json before running"
        )
    config = json.loads(config_path.read_text(encoding="utf-8"))

    def absolute(value):
        path = Path(value)
        return path if path.is_absolute() else root / path

    capture_python = absolute(config.get("capture_python", default_python(".venv")))
    vlm_python = absolute(config.get("vlm_python", default_python(".venv-vlm")))
    results = absolute(config["results"])
    stop_file = absolute(config.get("stop_file", "work/worker.stop"))
    command = [
        str(capture_python),
        "scripts/run_auto_screen.py",
        "--shard", str(absolute(config["shard"])),
        "--results", str(results),
        "--capture-python", str(capture_python),
        "--vlm-python", str(vlm_python),
        "--batch-size", str(config.get("batch_size", 24)),
        "--interval", str(config.get("coarse_interval", 5.0)),
        "--stop-file", str(stop_file),
        "--capture-backend", config.get("capture_backend", "playwright"),
        "--max-blocked-batches", str(config.get("max_blocked_batches", 2)),
        "--model", str(absolute(config.get("model", "models/Qwen3-VL-8B-Instruct-MLX-4bit"))),
        "--coarse-prompt", str(absolute(config.get("coarse_prompt", "prompts/vlm_coarse.md"))),
        "--transition-prompt", str(absolute(config.get("transition_prompt", "prompts/vlm_transition.md"))),
        "--accept-drop-reasons", *config.get("accept_drop_reasons", ["no_face"]),
    ]
    if config.get("storage_state"):
        command.extend(["--storage-state", str(absolute(config["storage_state"]))])
    max_batches = args.max_batches if args.max_batches is not None else config.get("max_batches")
    if max_batches is not None:
        command.extend(["--max-batches", str(max_batches)])
    print(json.dumps({"command": command}, ensure_ascii=False, indent=2), flush=True)
    if args.dry_run:
        return

    results.mkdir(parents=True, exist_ok=True)
    manifest = results / "capture_manifest.jsonl"
    before = manifest_stats(manifest)
    started_at = utc_now()
    started = time.monotonic()
    subprocess.run(command, cwd=root, check=True)
    after = manifest_stats(manifest)
    elapsed = time.monotonic() - started
    attempts = after["attempts"] - before["attempts"]
    metadata = {
        "run_id": config.get("run_id", "run"),
        "status": "completed",
        "started_at": started_at,
        "finished_at": utc_now(),
        "elapsed_seconds": round(elapsed, 3),
        "capture_attempts_delta": attempts,
        "unique_samples_delta": len(after["samples"] - before["samples"]),
        "attempts_per_hour": round(attempts * 3600 / elapsed, 2) if elapsed > 0 else None,
        "benchmark_batch": max_batches == 1,
        "config": config,
    }
    (results / "run_metadata.json").write_text(
        json.dumps(metadata, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )
    history = root / "work" / "run-history.jsonl"
    history.parent.mkdir(parents=True, exist_ok=True)
    with history.open("a", encoding="utf-8") as handle:
        handle.write(json.dumps(metadata, ensure_ascii=False) + "\n")
    print("RUN_METADATA " + json.dumps(metadata, ensure_ascii=False), flush=True)


if __name__ == "__main__":
    main()
