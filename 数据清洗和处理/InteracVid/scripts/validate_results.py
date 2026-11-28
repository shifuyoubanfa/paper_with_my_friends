import argparse
import csv
import json
from pathlib import Path


def read_csv(path):
    if not path.is_file():
        raise FileNotFoundError(path)
    with path.open(encoding="utf-8-sig", newline="") as handle:
        return list(csv.DictReader(handle))


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--results", type=Path, required=True)
    parser.add_argument("--shard", type=Path)
    parser.add_argument("--require-complete", action="store_true")
    args = parser.parse_args()

    root = args.results
    summary = json.loads((root / "summary.json").read_text(encoding="utf-8"))
    categories = {
        name: read_csv(root / f"{name}.csv")
        for name in ["kept", "dropped", "review", "unavailable"]
    }
    candidates = read_csv(root / "candidates.csv")
    seen = {}
    for category, rows in categories.items():
        for row in rows:
            sample_id = row["sample_id"]
            if sample_id in seen:
                raise ValueError(
                    f"Duplicate sample {sample_id}: {seen[sample_id]} and {category}"
                )
            seen[sample_id] = category

    kept = categories["kept"]
    required_yes = [
        "face_visible",
        "performance_present",
        "seamless_transition",
        "watermark_free",
        "clean_frame",
        "quality_ok",
    ]
    for row in kept:
        if row["kept"] != "yes" or any(row[field] != "yes" for field in required_yes):
            raise ValueError(f"Invalid kept evidence: {row['sample_id']}")
        if not row["transition_timestamps"]:
            raise ValueError(f"Kept sample lacks transition timestamps: {row['sample_id']}")
    for row in categories["dropped"]:
        if not row["drop_reason"]:
            raise ValueError(f"Dropped sample lacks a reason: {row['sample_id']}")
    review_ids = {row["sample_id"] for row in categories["review"]}
    if any(row["sample_id"] not in review_ids for row in candidates):
        raise ValueError("Transition candidates must be a subset of review.csv")

    expected = {
        "samples_in_manifest": sum(len(rows) for rows in categories.values()),
        "captured": len(kept) + len(categories["dropped"]) + len(categories["review"]),
        "kept": len(kept),
        "dropped": len(categories["dropped"]),
        "review": len(categories["review"]),
        "transition_candidates": len(candidates),
        "unavailable_or_error": len(categories["unavailable"]),
        "judged_samples": len(kept) + len(categories["dropped"]) + len(categories["review"]),
    }
    for field, value in expected.items():
        if summary.get(field) != value:
            raise ValueError(f"summary.{field}={summary.get(field)} but CSV count is {value}")

    if args.require_complete:
        if not args.shard:
            raise ValueError("--require-complete also needs --shard")
        import pyarrow.parquet as pq

        expected_total = pq.read_metadata(args.shard).num_rows
        if summary["samples_in_manifest"] != expected_total:
            raise ValueError(
                f"Incomplete shard: {summary['samples_in_manifest']} / {expected_total}"
            )
    print(json.dumps({"valid": True, **expected}, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
