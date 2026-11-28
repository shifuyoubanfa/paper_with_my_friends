import argparse
import json
import subprocess
import sys
from pathlib import Path


def load_jsonl(path):
    if not path.exists():
        return []
    with path.open(encoding="utf-8") as handle:
        return [json.loads(line) for line in handle if line.strip()]


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--baseline", type=Path, required=True)
    parser.add_argument("--worker-a", type=Path, required=True)
    parser.add_argument("--worker-b", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()

    args.output.mkdir(parents=True, exist_ok=True)
    new_ids = []
    for name in ["capture_manifest.jsonl", "decisions.jsonl", "vlm_predictions.jsonl"]:
        baseline = load_jsonl(args.baseline / name)
        combined = list(baseline)
        worker_new_ids = []
        for worker in [args.worker_a, args.worker_b]:
            records = load_jsonl(worker / name)
            if records[: len(baseline)] != baseline:
                raise ValueError(f"Worker baseline prefix changed in {worker / name}")
            suffix = records[len(baseline) :]
            combined.extend(suffix)
            worker_new_ids.append(
                {record["sample_id"] for record in suffix}
            )
        if worker_new_ids[0] & worker_new_ids[1]:
            overlap = sorted(worker_new_ids[0] & worker_new_ids[1])
            raise ValueError(f"Workers produced overlapping samples in {name}: {overlap[:10]}")
        if name == "capture_manifest.jsonl":
            new_ids = worker_new_ids
        with (args.output / name).open("w", encoding="utf-8") as handle:
            for record in combined:
                handle.write(json.dumps(record, ensure_ascii=False) + "\n")

    metadata = {}
    baseline_metadata = args.baseline / "run_metadata.json"
    if baseline_metadata.is_file():
        metadata["baseline"] = json.loads(baseline_metadata.read_text(encoding="utf-8"))
    workers_metadata = []
    for name, worker in [("worker-a", args.worker_a), ("worker-b", args.worker_b)]:
        path = worker / "run_metadata.json"
        if path.is_file():
            workers_metadata.append({
                "name": name,
                **json.loads(path.read_text(encoding="utf-8")),
            })
    if workers_metadata:
        metadata["workers"] = workers_metadata
    if metadata:
        (args.output / "run_metadata.json").write_text(
            json.dumps(metadata, ensure_ascii=False, indent=2) + "\n",
            encoding="utf-8",
        )

    print(json.dumps({
        "worker_a_new_samples": len(new_ids[0]) if new_ids else 0,
        "worker_b_new_samples": len(new_ids[1]) if new_ids else 0,
    }))
    root = Path(__file__).resolve().parent.parent
    subprocess.run(
        [sys.executable, "scripts/export_results.py", "--results", str(args.output)],
        cwd=root,
        check=True,
    )


if __name__ == "__main__":
    main()
