import argparse
import csv
import json
from collections import Counter
from pathlib import Path


FIELDS = [
    "video_url",
    "video_id",
    "sample_id",
    "title",
    "duration",
    "response_start_sec",
    "response_end_sec",
    "response_duration_sec",
    "kept",
    "transition_timestamps",
    "content_tags",
    "face_visible",
    "performance_present",
    "seamless_transition",
    "watermark_free",
    "clean_frame",
    "quality_ok",
    "confidence",
    "drop_reason",
    "notes",
    "decision_source",
    "model_stage",
    "model_prediction",
    "model",
]


def load_jsonl(path):
    if not path.exists():
        return []
    with path.open(encoding="utf-8") as handle:
        return [json.loads(line) for line in handle if line.strip()]


def latest_by_sample(records):
    latest = {}
    for record in records:
        latest[record["sample_id"]] = record
    return dict(sorted(latest.items()))


def format_seconds(value):
    if value is None:
        return ""
    milliseconds = round(value * 1000)
    hours, remainder = divmod(milliseconds, 3600000)
    minutes, remainder = divmod(remainder, 60000)
    seconds, milliseconds = divmod(remainder, 1000)
    return f"{hours:02d}:{minutes:02d}:{seconds:02d}.{milliseconds:03d}"


def format_transitions(transitions):
    return ";".join(
        f"{format_seconds(item['start_sec'])}-{format_seconds(item['end_sec'])}"
        for item in transitions
    )


def decision_row(capture, decision):
    kept = decision["decision"] == "keep"
    transitions = decision.get("transitions", [])
    if kept:
        required = [
            "face_visible",
            "performance_present",
            "seamless_transition",
            "watermark_free",
            "clean_frame",
            "quality_ok",
        ]
        if any(decision.get(field) != "yes" for field in required):
            raise ValueError(f"Kept sample lacks required evidence: {capture['sample_id']}")
        if not transitions:
            raise ValueError(f"Kept sample lacks transition timestamps: {capture['sample_id']}")
    if decision["decision"] == "drop" and not decision.get("drop_reason"):
        raise ValueError(f"Dropped sample lacks drop_reason: {capture['sample_id']}")
    return {
        "video_url": capture["video_url"],
        "video_id": capture["video_id"],
        "sample_id": capture["sample_id"],
        "title": capture.get("source_title", ""),
        "duration": format_seconds(capture.get("source_duration")),
        "response_start_sec": capture["start_sec"],
        "response_end_sec": capture["end_sec"],
        "response_duration_sec": capture["duration"],
        "kept": "yes" if kept else "no",
        "transition_timestamps": format_transitions(transitions),
        "content_tags": ";".join(decision.get("content_tags", [])),
        "face_visible": decision.get("face_visible", "unknown"),
        "performance_present": decision.get("performance_present", "unknown"),
        "seamless_transition": decision.get("seamless_transition", "unknown"),
        "watermark_free": decision.get("watermark_free", "unknown"),
        "clean_frame": decision.get("clean_frame", "unknown"),
        "quality_ok": decision.get("quality_ok", "unknown"),
        "confidence": decision.get("confidence", ""),
        "drop_reason": decision.get("drop_reason", ""),
        "notes": decision.get("notes", ""),
        "decision_source": decision.get("decision_source", "human"),
        "model_stage": decision.get("model_stage", ""),
        "model_prediction": decision.get("model_prediction", ""),
        "model": decision.get("model", ""),
    }


def pending_row(capture):
    return decision_row(
        capture,
        {
            "decision": "review",
            "notes": "Frames captured; waiting for visual-language-model judgment",
        },
    )


def access_row(capture):
    return {
        "video_url": capture["video_url"],
        "video_id": capture["video_id"],
        "sample_id": capture["sample_id"],
        "status": capture["status"],
        "reason": capture.get("error", ""),
    }


def write_csv(path, fields, rows):
    with path.open("w", encoding="utf-8-sig", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=fields, extrasaction="ignore")
        writer.writeheader()
        writer.writerows(rows)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--results", type=Path, required=True)
    parser.add_argument("--decisions", type=Path)
    args = parser.parse_args()
    manifest_path = args.results / "capture_manifest.jsonl"
    capture_records = load_jsonl(manifest_path)
    latest_captures = latest_by_sample(capture_records)
    decisions_path = args.decisions or args.results / "decisions.jsonl"
    decisions = {
        record["sample_id"]: record for record in load_jsonl(decisions_path)
    }
    successful_captures = {
        record["sample_id"]: record
        for record in capture_records
        if record["status"] == "captured"
    }
    captures = {}
    for sample_id, latest in latest_captures.items():
        capture = latest
        if latest["status"] != "captured" and sample_id in decisions:
            capture = successful_captures.get(sample_id, latest)
        captures[sample_id] = capture
    unknown = set(decisions) - set(captures)
    if unknown:
        raise ValueError(f"Decisions without captured samples: {sorted(unknown)}")

    kept, dropped, review, unavailable = [], [], [], []
    for sample_id, capture in captures.items():
        if capture["status"] != "captured":
            unavailable.append(access_row(capture))
            continue
        if sample_id not in decisions:
            review.append(pending_row(capture))
            continue
        decision = decisions[sample_id]
        row = decision_row(capture, decision)
        if decision["decision"] == "keep":
            kept.append(row)
        elif decision["decision"] == "drop":
            dropped.append(row)
        elif decision["decision"] == "review":
            review.append(row)
        else:
            raise ValueError(f"Unknown decision for {sample_id}: {decision['decision']}")

    args.results.mkdir(parents=True, exist_ok=True)
    write_csv(args.results / "kept.csv", FIELDS, kept)
    write_csv(args.results / "dropped.csv", FIELDS, dropped)
    write_csv(args.results / "review.csv", FIELDS, review)
    candidates = [
        row for row in review
        if row["model_stage"] == "full"
        and row["seamless_transition"] == "yes"
        and all(
            row[field] == "yes"
            for field in [
                "face_visible",
                "performance_present",
                "watermark_free",
                "clean_frame",
                "quality_ok",
            ]
        )
    ]
    write_csv(args.results / "candidates.csv", FIELDS, candidates)
    write_csv(
        args.results / "unavailable.csv",
        ["video_url", "video_id", "sample_id", "status", "reason"],
        unavailable,
    )
    drop_reasons = Counter(row["drop_reason"] for row in dropped)
    summary = {
        "samples_in_manifest": len(captures),
        "captured": sum(row["status"] == "captured" for row in captures.values()),
        "kept": len(kept),
        "dropped": len(dropped),
        "review": len(review),
        "transition_candidates": len(candidates),
        "unavailable_or_error": len(unavailable),
        "access_status_counts": dict(
            Counter(
                row["status"] for row in captures.values() if row["status"] != "captured"
            )
        ),
        "drop_reason_counts": dict(drop_reasons),
        "judged_samples": len(kept) + len(dropped) + len(review),
        "note": "Access failures are not content drops; pending judgments are not keeps.",
    }
    (args.results / "summary.json").write_text(
        json.dumps(summary, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )
    print(json.dumps(summary, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
