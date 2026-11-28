import argparse
import copy
import json
from datetime import datetime, timezone
from pathlib import Path

from capture_frames import validate_frame


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--results", type=Path, required=True)
    parser.add_argument("--sample-id", action="append", required=True)
    args = parser.parse_args()
    manifest_path = args.results / "capture_manifest.jsonl"
    records = [json.loads(line) for line in manifest_path.read_text(encoding="utf-8").splitlines() if line.strip()]
    for sample_id in args.sample_id:
        matching = [record for record in records if record["sample_id"] == sample_id]
        if not matching or matching[-1]["status"] != "error":
            raise ValueError(f"Latest record is not a failed recapture: {sample_id}")
        previous = next(
            (record for record in reversed(matching[:-1]) if record["status"] == "captured"),
            None,
        )
        if previous is None:
            raise ValueError(f"No earlier valid capture found: {sample_id}")
        for path in previous["frames"]:
            validate_frame(Path(path["path"]))
        for path in previous["contact_sheets"]:
            if not Path(path).is_file():
                raise FileNotFoundError(path)
        recovered = copy.deepcopy(previous)
        recovered["recovered_at_utc"] = datetime.now(timezone.utc).isoformat()
        recovered["recovered_from_failed_recapture"] = True
        recovered["recovery_reason"] = matching[-1].get("error", "")
        with manifest_path.open("a", encoding="utf-8") as handle:
            handle.write(json.dumps(recovered, ensure_ascii=False) + "\n")
        records.append(recovered)
        print(f"Recovered earlier valid capture: {sample_id}")


if __name__ == "__main__":
    main()
