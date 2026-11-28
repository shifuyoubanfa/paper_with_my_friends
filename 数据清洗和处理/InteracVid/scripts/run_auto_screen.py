import argparse
import json
import os
import subprocess
import sys
from datetime import datetime, timezone
from pathlib import Path


def default_python(directory):
    return Path(directory) / ("Scripts/python.exe" if os.name == "nt" else "bin/python")


def run(command, cwd, env=None):
    print("+ " + " ".join(str(part) for part in command), flush=True)
    subprocess.run([str(part) for part in command], cwd=cwd, env=env, check=True)


def read_appended(path, offset):
    if not path.exists():
        return [], offset
    with path.open(encoding="utf-8") as handle:
        handle.seek(offset)
        records = [json.loads(line) for line in handle if line.strip()]
        return records, handle.tell()


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--shard", type=Path, required=True)
    parser.add_argument("--results", type=Path, required=True)
    parser.add_argument("--batch-size", type=int, default=24)
    parser.add_argument("--interval", type=float, default=5.0)
    parser.add_argument("--max-batches", type=int)
    parser.add_argument("--capture-python", type=Path, default=default_python(".venv"))
    parser.add_argument("--vlm-python", type=Path, default=default_python(".venv-vlm"))
    parser.add_argument("--model", type=Path, default=Path("models/Qwen3-VL-8B-Instruct-MLX-4bit"))
    parser.add_argument("--coarse-prompt", type=Path, default=Path("prompts/vlm_coarse.md"))
    parser.add_argument("--transition-prompt", type=Path, default=Path("prompts/vlm_transition.md"))
    parser.add_argument("--accept-drop-reasons", nargs="+", default=["no_face"])
    parser.add_argument("--stop-file", type=Path)
    parser.add_argument("--storage-state", type=Path)
    parser.add_argument("--capture-backend", choices=["playwright", "chrome-applescript"], default="playwright")
    parser.add_argument("--max-blocked-batches", type=int, default=2)
    args = parser.parse_args()
    if args.batch_size < 1 or args.interval <= 0 or args.max_blocked_batches < 1:
        raise ValueError("batch-size, interval and max-blocked-batches must be positive")

    root = Path(__file__).resolve().parent.parent
    shard = args.shard.resolve()
    results = args.results.resolve()
    capture_python = Path(os.path.abspath(args.capture_python))
    vlm_python = Path(os.path.abspath(args.vlm_python))
    manifest = results / "capture_manifest.jsonl"
    snapshots = root / "work" / "auto-batches"
    snapshots.mkdir(parents=True, exist_ok=True)
    results.mkdir(parents=True, exist_ok=True)
    env = os.environ.copy()
    env.update(
        HF_HOME=str(root / ".cache" / "huggingface"),
        HF_HUB_OFFLINE="1",
        TRANSFORMERS_OFFLINE="1",
        HF_HUB_DISABLE_TELEMETRY="1",
    )

    capture_script = (
        "scripts/capture_frames_chrome.py"
        if args.capture_backend == "chrome-applescript"
        else "scripts/capture_frames.py"
    )
    storage_args = (
        ["--storage-state", args.storage_state]
        if args.storage_state and args.capture_backend == "playwright"
        else []
    )
    consecutive_blocked_batches = 0
    for batch_index in range(1, args.max_batches + 1 if args.max_batches else sys.maxsize):
        if args.stop_file and args.stop_file.exists():
            print(f"Stop file found before batch: {args.stop_file}", flush=True)
            break
        offset = manifest.stat().st_size if manifest.exists() else 0
        run(
            [
                capture_python,
                capture_script,
                "--shard", shard,
                "--output", results,
                "--limit", args.batch_size,
                "--interval", args.interval,
                "--max-consecutive-blocked", 3,
                *storage_args,
            ],
            root,
        )
        records, _ = read_appended(manifest, offset)
        if not records:
            print("No unprocessed samples remain.", flush=True)
            break
        if all(record["status"] == "blocked" for record in records):
            consecutive_blocked_batches += 1
        else:
            consecutive_blocked_batches = 0
        if consecutive_blocked_batches >= args.max_blocked_batches:
            print(
                f"Stopping after {consecutive_blocked_batches} consecutive blocked batches; "
                "blocked samples remain eligible for a later authenticated retry.",
                flush=True,
            )
            break
        batch_name = datetime.now(timezone.utc).strftime("batch-%Y%m%dT%H%M%S-%f")
        ids = list(dict.fromkeys(record["sample_id"] for record in records))
        ids_path = snapshots / f"{batch_name}-ids.txt"
        ids_path.write_text("\n".join(ids) + "\n", encoding="utf-8")
        (snapshots / f"{batch_name}.json").write_text(
            json.dumps(records, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
        )
        print(f"{batch_name}: {len(records)} capture attempts, {len(ids)} samples", flush=True)
        run(
            [
                vlm_python,
                "scripts/judge_frames_vlm.py",
                "--results", results,
                "--sample-ids-file", ids_path,
                "--model", args.model,
                "--prompt", args.coarse_prompt,
                "--stage", "coarse",
                "--lock-file", root / "work" / "vlm-inference.lock",
                "--retry-errors",
            ],
            root,
            env,
        )
        run(
            [
                vlm_python,
                "scripts/apply_vlm_predictions.py",
                "--results", results,
                "--sample-ids-file", ids_path,
                "--accept-drop-reasons", *args.accept_drop_reasons,
                "--apply",
            ],
            root,
        )
        latest_decisions = {}
        decisions_path = results / "decisions.jsonl"
        if decisions_path.exists():
            for line in decisions_path.read_text(encoding="utf-8").splitlines():
                if line.strip():
                    record = json.loads(line)
                    latest_decisions[record["sample_id"]] = record
        candidate_ids = [
            sample_id for sample_id in ids
            if latest_decisions.get(sample_id, {}).get("decision") == "review"
            and latest_decisions[sample_id].get("model_stage") == "coarse"
            and all(
                latest_decisions[sample_id].get(field) == "yes"
                for field in [
                    "face_visible",
                    "performance_present",
                    "watermark_free",
                    "clean_frame",
                    "quality_ok",
                ]
            )
        ]
        if candidate_ids:
            candidate_path = snapshots / f"{batch_name}-transition-candidates.txt"
            candidate_path.write_text("\n".join(candidate_ids) + "\n", encoding="utf-8")
            run(
                [
                    capture_python,
                    capture_script,
                    "--shard", shard,
                    "--output", results,
                    "--sample-ids-file", candidate_path,
                    "--overwrite",
                    "--interval", 1,
                    "--max-consecutive-blocked", 3,
                    *storage_args,
                ],
                root,
            )
            latest_captures = {}
            for line in manifest.read_text(encoding="utf-8").splitlines():
                if line.strip():
                    record = json.loads(line)
                    latest_captures[record["sample_id"]] = record
            for sample_id in candidate_ids:
                if latest_captures[sample_id]["status"] == "error":
                    run(
                        [
                            capture_python,
                            "scripts/recover_previous_capture.py",
                            "--results", results,
                            "--sample-id", sample_id,
                        ],
                        root,
                    )
            run(
                [
                    vlm_python,
                    "scripts/judge_frames_vlm.py",
                    "--results", results,
                    "--sample-ids-file", candidate_path,
                    "--model", args.model,
                    "--stage", "full",
                    "--prompt", args.transition_prompt,
                    "--lock-file", root / "work" / "vlm-inference.lock",
                    "--image-mode", "frames",
                    "--force",
                ],
                root,
                env,
            )
            run(
                [
                    vlm_python,
                    "scripts/apply_vlm_predictions.py",
                    "--results", results,
                    "--sample-ids-file", candidate_path,
                    "--accept-drop-reasons", "hard_cut",
                    "--apply",
                ],
                root,
            )
        run([capture_python, "scripts/export_results.py", "--results", results], root)
        run(
            [
                capture_python,
                "scripts/cleanup_frames.py",
                "--results", results,
                "--review-sheets-only",
            ],
            root,
        )
        if args.stop_file and args.stop_file.exists():
            print(f"Stop file found after batch: {args.stop_file}", flush=True)
            break

    run([capture_python, "scripts/export_results.py", "--results", results], root)


if __name__ == "__main__":
    main()
