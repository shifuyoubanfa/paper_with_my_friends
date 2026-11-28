import argparse
import json
from collections import Counter
from pathlib import Path

from prediction_rules import FIELDS, load_jsonl, parse_prediction


def latest_by_sample(records):
    latest = {}
    for record in records:
        latest[record["sample_id"]] = record
    return latest


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--results", type=Path, required=True)
    parser.add_argument("--sample-ids-file", type=Path, required=True)
    parser.add_argument(
        "--accept-drop-reasons", nargs="+", default=["no_face"]
    )
    parser.add_argument("--apply", action="store_true")
    args = parser.parse_args()

    captures = latest_by_sample(load_jsonl(args.results / "capture_manifest.jsonl"))
    predictions = latest_by_sample(load_jsonl(args.results / "vlm_predictions.jsonl"))
    decisions = latest_by_sample(load_jsonl(args.results / "decisions.jsonl"))
    sample_ids = [
        line.strip()
        for line in args.sample_ids_file.read_text(encoding="utf-8").splitlines()
        if line.strip()
    ]
    output = []
    counts = Counter()
    for sample_id in sample_ids:
        existing = decisions.get(sample_id)
        if existing and existing.get("decision_source") != "local_vlm":
            counts["skipped_existing_decision"] += 1
            continue
        capture = captures.get(sample_id)
        prediction_record = predictions.get(sample_id)
        if not capture or capture["status"] != "captured" or not prediction_record:
            counts["missing_capture_or_prediction"] += 1
            continue
        if prediction_record["status"] != "success":
            counts["prediction_error"] += 1
            continue
        try:
            prediction = parse_prediction(
                prediction_record["raw_text"],
                capture,
                stage=prediction_record.get("stage", "full"),
            )
        except (ValueError, KeyError, TypeError, json.JSONDecodeError) as error:
            print(f"{sample_id}: invalid prediction: {error}")
            counts["invalid_prediction"] += 1
            continue
        auto_drop = (
            prediction["decision"] == "drop"
            and prediction["confidence"] == "high"
            and prediction["drop_reason"] in args.accept_drop_reasons
        )
        emitted = {
            field: prediction[field]
            for field in ["sample_id", *FIELDS, "content_tags", "notes"]
        }
        emitted.update(
            decision="drop" if auto_drop else "review",
            confidence=prediction["confidence"],
            drop_reason=prediction["drop_reason"] if auto_drop else "",
            transitions=[] if auto_drop else prediction["transitions"],
            decision_source="local_vlm",
            model=prediction_record["model"],
            model_prompt_sha256=prediction_record.get("prompt_sha256", ""),
            model_image_mode=prediction_record.get("image_mode", "sheets"),
            model_stage=prediction_record.get("stage", "full"),
            model_prediction=prediction["decision"],
        )
        if not auto_drop:
            emitted["notes"] = "本地模型结果未满足自动丢弃或自动保留条件，留待复核。" + emitted["notes"]
        output.append(emitted)
        counts["auto_drop" if auto_drop else "review"] += 1

    if args.apply:
        with (args.results / "decisions.jsonl").open("a", encoding="utf-8") as handle:
            for record in output:
                handle.write(json.dumps(record, ensure_ascii=False) + "\n")
                handle.flush()
    print(json.dumps(dict(counts), ensure_ascii=False, indent=2))
    if not args.apply:
        print("Dry run only; pass --apply to append decisions.")


if __name__ == "__main__":
    main()
