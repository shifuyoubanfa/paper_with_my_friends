import argparse
import hashlib
import json
from collections import defaultdict
from pathlib import Path

import pyarrow as pa
import pyarrow.parquet as pq


def shard_weights(specifications):
    weights = {}
    for specification in specifications:
        name, separator, value = specification.rpartition("=")
        if not separator or not name or name in weights:
            raise ValueError(f"Invalid or duplicate shard specification: {specification}")
        if not name.replace("-", "").replace("_", "").replace(".", "").isalnum():
            raise ValueError(f"Invalid shard name: {name}")
        weight = float(value)
        if weight <= 0:
            raise ValueError(f"Shard weight must be positive: {specification}")
        weights[name] = weight
    if not weights:
        raise ValueError("At least one --shard NAME=WEIGHT is required")
    return weights


def load_index(metadata_dir):
    tables = []
    for path in sorted(metadata_dir.glob("part_*.parquet")):
        table = pq.read_table(path)
        sample_ids = pa.array(
            [f"{path.stem}:{row:07d}" for row in range(len(table))], type=pa.string()
        )
        table = table.add_column(0, "sample_id", sample_ids)
        tables.append(table)
    if not tables:
        raise ValueError(f"No Parquet files found in {metadata_dir}")
    return pa.concat_tables(tables)


def balanced_video_groups(table, shards):
    video_ids = table.column("video_id").to_pylist()
    durations = table.column("duration").to_pylist()
    starts = table.column("start_sec").to_pylist()

    groups = {}
    for row, (video_id, duration, start) in enumerate(zip(video_ids, durations, starts)):
        if video_id not in groups:
            groups[video_id] = {"rows": [], "samples": 0, "seconds": 0.0}
        groups[video_id]["rows"].append((start, row))
        groups[video_id]["samples"] += 1
        groups[video_id]["seconds"] += duration

    total_samples = len(table)
    total_seconds = sum(durations)
    if total_seconds <= 0:
        raise ValueError("All response durations must sum to a positive value")
    total_weight = sum(shards.values())
    names = list(shards)
    targets = {
        name: {
            "samples": total_samples * shards[name] / total_weight,
            "seconds": total_seconds * shards[name] / total_weight,
        }
        for name in names
    }
    assigned = {name: [] for name in names}
    loads = {name: {"samples": 0, "seconds": 0.0} for name in names}

    ordered = sorted(
        groups,
        key=lambda video_id: (
            -groups[video_id]["samples"],
            hashlib.sha256(f"interacvid-screening-v1:{video_id}".encode()).hexdigest(),
        ),
    )
    for video_id in ordered:
        group = groups[video_id]
        name = min(
            names,
            key=lambda candidate: (
                loads[candidate]["samples"] / targets[candidate]["samples"]
                + loads[candidate]["seconds"] / targets[candidate]["seconds"],
                names.index(candidate),
            ),
        )
        assigned[name].append(video_id)
        loads[name]["samples"] += group["samples"]
        loads[name]["seconds"] += group["seconds"]
    return groups, assigned


def pilot_sample_ids(table, count=12):
    by_video = defaultdict(list)
    for row in table.to_pylist():
        if 4 <= row["duration"] <= 45:
            by_video[row["video_id"]].append(row)
    candidates = []
    for video_id in sorted(by_video):
        rows = by_video[video_id]
        best = min(rows, key=lambda row: (abs(row["duration"] - 12), row["start_sec"]))
        candidates.append(best["sample_id"])
    if len(candidates) <= count:
        return candidates
    return [
        candidates[min(len(candidates) - 1, int((index + 0.5) * len(candidates) / count))]
        for index in range(count)
    ]


def write_shards(table, groups, assigned, output_dir, shards):
    output_dir.mkdir(parents=True, exist_ok=True)
    video_urls = [
        f"https://www.youtube.com/watch?v={video_id}"
        for video_id in table.column("video_id").to_pylist()
    ]
    end_seconds = [
        start + duration
        for start, duration in zip(
            table.column("start_sec").to_pylist(), table.column("duration").to_pylist()
        )
    ]
    table = table.add_column(1, "video_url", pa.array(video_urls, type=pa.string()))
    table = table.add_column(
        4, "end_sec", pa.array(end_seconds, type=pa.float64())
    )
    columns = [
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

    total_samples = len(table)
    total_seconds = sum(table.column("duration").to_pylist())
    summary = {"ratio": shards, "total_samples": total_samples, "shards": {}}
    total_weight = sum(shards.values())
    for name, weight in shards.items():
        rows = []
        video_ids = sorted(assigned[name])
        for video_id in video_ids:
            rows.extend(row for _, row in sorted(groups[video_id]["rows"]))
        shard = table.take(pa.array(rows, type=pa.int64())).select(columns)
        shard_dir = output_dir / name
        shard_dir.mkdir(parents=True, exist_ok=True)
        shard_path = shard_dir / "shard.parquet"
        pq.write_table(shard, shard_path, compression="zstd")
        (shard_dir / "video_ids.txt").write_text(
            "\n".join(video_ids) + "\n", encoding="utf-8"
        )
        (shard_dir / "pilot_sample_ids.txt").write_text(
            "\n".join(pilot_sample_ids(shard)) + "\n", encoding="utf-8"
        )
        seconds = sum(shard.column("duration").to_pylist())
        details = {
            "weight": weight,
            "target_percentage": weight / total_weight * 100,
            "sources": len(video_ids),
            "samples": len(shard),
            "sample_percentage": len(shard) / total_samples * 100,
            "response_hours": seconds / 3600,
            "hour_percentage": seconds / total_seconds * 100,
            "parquet_sha256": hashlib.sha256(shard_path.read_bytes()).hexdigest(),
        }
        (shard_dir / "assignment.json").write_text(
            json.dumps(details, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
        )
        summary["shards"][name] = details
    (output_dir / "summary.json").write_text(
        json.dumps(summary, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--metadata", type=Path, default=Path("data/metadata"))
    parser.add_argument("--output", type=Path, default=Path("assignments"))
    parser.add_argument("--shard", action="append", dest="shard_specs", required=True)
    args = parser.parse_args()
    shards = shard_weights(args.shard_specs)
    table = load_index(args.metadata)
    if len(set(table.column("sample_id").to_pylist())) != len(table):
        raise ValueError("sample_id values are not unique")
    groups, assigned = balanced_video_groups(table, shards)
    write_shards(table, groups, assigned, args.output, shards)


if __name__ == "__main__":
    main()
