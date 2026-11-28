import argparse
import json
import re
import shutil
from pathlib import Path


def load_jsonl(path):
    if not path.exists():
        return []
    with path.open(encoding="utf-8") as handle:
        return [json.loads(line) for line in handle if line.strip()]


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--results", type=Path, required=True)
    parser.add_argument("--review-sheets-only", action="store_true")
    args = parser.parse_args()
    captures = {
        record["sample_id"]: record
        for record in load_jsonl(args.results / "capture_manifest.jsonl")
    }
    decisions = {
        record["sample_id"]: record
        for record in load_jsonl(args.results / "decisions.jsonl")
    }
    removed = 0
    for sample_id, decision in decisions.items():
        if decision.get("decision") not in {"keep", "drop"}:
            continue
        if captures.get(sample_id, {}).get("status") != "captured":
            continue
        directory = args.results / "frames" / re.sub(
            r"[^A-Za-z0-9_.-]", "_", sample_id
        )
        if directory.exists():
            shutil.rmtree(directory)
            removed += 1
    review_frames_removed = 0
    if args.review_sheets_only:
        for sample_id, decision in decisions.items():
            if decision.get("decision") != "review" or decision.get("decision_source") != "local_vlm":
                continue
            if captures.get(sample_id, {}).get("status") != "captured":
                continue
            directory = args.results / "frames" / re.sub(
                r"[^A-Za-z0-9_.-]", "_", sample_id
            )
            if not directory.is_dir():
                continue
            for path in directory.glob("frame_*.png"):
                if path.is_file():
                    path.unlink()
                    review_frames_removed += 1
    remaining = sum(
        1 for path in (args.results / "frames").glob("*") if path.is_dir()
    ) if (args.results / "frames").exists() else 0
    print(json.dumps({
        "removed_sample_directories": removed,
        "review_frames_removed": review_frames_removed,
        "remaining": remaining,
    }))


if __name__ == "__main__":
    main()
