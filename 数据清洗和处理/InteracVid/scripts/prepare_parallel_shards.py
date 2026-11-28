import argparse
import json
import shutil
from collections import defaultdict
from datetime import datetime, timezone
from pathlib import Path

import pyarrow as pa
import pyarrow.parquet as pq

from capture_frames import load_completed, load_error_counts


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--shard", type=Path, required=True)
    parser.add_argument("--baseline-results", type=Path, required=True)
    parser.add_argument("--assignments-dir", type=Path, required=True)
    parser.add_argument("--results-a", type=Path, required=True)
    parser.add_argument("--results-b", type=Path, required=True)
    args = parser.parse_args()

    shard_paths = [
        args.assignments_dir / "worker-a" / "shard.parquet",
        args.assignments_dir / "worker-b" / "shard.parquet",
    ]
    targets = [*shard_paths, args.results_a, args.results_b]
    existing = [str(path) for path in targets if path.exists()]
    if existing:
        raise FileExistsError(f"Refusing to overwrite parallel state: {existing}")

    table = pq.read_table(args.shard)
    rows = table.to_pylist()
    if len(rows) != len({row["sample_id"] for row in rows}):
        raise ValueError("sample_id values are not unique in the source shard")
    manifest = args.baseline_results / "capture_manifest.jsonl"
    completed = load_completed(manifest)
    error_counts = load_error_counts(manifest)
    rows = [
        row for row in rows
        if row["sample_id"] not in completed
        or (
            completed[row["sample_id"]]["status"] == "error"
            and error_counts[row["sample_id"]] < 2
        )
    ]
    groups = defaultdict(list)
    for row in rows:
        groups[row["video_id"]].append(row)

    worker_groups = [[], []]
    worker_sizes = [0, 0]
    for video_id in sorted(groups, key=lambda item: (-len(groups[item]), item)):
        worker = 0 if worker_sizes[0] <= worker_sizes[1] else 1
        worker_groups[worker].append(video_id)
        worker_sizes[worker] += len(groups[video_id])

    worker_rows = [[], []]
    for worker in range(2):
        for video_id in worker_groups[worker]:
            worker_rows[worker].extend(groups[video_id])
        worker_rows[worker].sort(
            key=lambda row: (row["video_id"], row["start_sec"], row["sample_id"])
        )
    assigned_sets = [
        {row["sample_id"] for row in selected} for selected in worker_rows
    ]
    if assigned_sets[0] & assigned_sets[1]:
        raise AssertionError("Parallel assignments overlap")
    if len(assigned_sets[0] | assigned_sets[1]) != len(rows):
        raise AssertionError("Parallel assignments do not cover all eligible samples")

    for worker, result_dir in enumerate([args.results_a, args.results_b]):
        shard_paths[worker].parent.mkdir(parents=True, exist_ok=True)
        pq.write_table(
            pa.Table.from_pylist(worker_rows[worker], schema=table.schema),
            shard_paths[worker],
        )
        result_dir.mkdir(parents=True, exist_ok=True)
        for name in ["capture_manifest.jsonl", "decisions.jsonl", "vlm_predictions.jsonl"]:
            source = args.baseline_results / name
            if source.exists():
                shutil.copy2(source, result_dir / name)

    metadata = {
        "created_at": datetime.now(timezone.utc).isoformat(),
        "source_shard": str(args.shard),
        "baseline_results": str(args.baseline_results),
        "baseline_samples": len(completed),
        "eligible_samples": len(rows),
        "retry_samples": sum(row["sample_id"] in completed for row in rows),
        "workers": [
            {
                "name": name,
                "shard": str(path),
                "samples": len(worker_rows[index]),
                "videos": len(worker_groups[index]),
                "results": str(result),
            }
            for index, (name, path, result) in enumerate(
                zip(
                    ["worker-a", "worker-b"],
                    shard_paths,
                    [args.results_a, args.results_b],
                )
            )
        ],
    }
    (args.assignments_dir / "preparation.json").write_text(
        json.dumps(metadata, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )
    print(json.dumps(metadata, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
