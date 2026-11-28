import json
import re


FIELDS = [
    "face_visible",
    "performance_present",
    "seamless_transition",
    "watermark_free",
    "clean_frame",
    "quality_ok",
]


def load_jsonl(path):
    if not path.exists():
        return []
    with path.open(encoding="utf-8") as handle:
        return [json.loads(line) for line in handle if line.strip()]


def parse_prediction(text, sample, stage="full"):
    stripped = text.strip()
    if stripped.startswith("```"):
        stripped = stripped.split("\n", 1)[-1].rsplit("```", 1)[0].strip()
    if not stripped.startswith("{"):
        stripped = stripped[stripped.find("{") :]
    if not stripped.endswith("}"):
        stripped = stripped[: stripped.rfind("}") + 1]
    stripped = re.sub(
        r'("(?:face_visible|performance_present|seamless_transition|watermark_free|clean_frame|quality_ok|confidence)"\s*:\s*)(yes|no|unknown|high|medium|low)(\s*[,}\n])',
        lambda match: f'{match.group(1)}"{match.group(2)}"{match.group(3)}',
        stripped,
    )
    prediction = json.loads(stripped)
    if not isinstance(prediction, dict):
        raise ValueError("Prediction is not a JSON object")
    prediction["sample_id"] = sample["sample_id"]
    if stage not in {"coarse", "full"}:
        raise ValueError("Invalid prediction stage")
    raw_decision = prediction.get("decision")
    raw_drop_reason = prediction.get("drop_reason")
    if stage == "coarse":
        prediction["seamless_transition"] = "unknown"
        prediction["transitions"] = []
        prediction.setdefault("content_tags", [])
    for field in FIELDS:
        if isinstance(prediction.get(field), bool):
            prediction[field] = "yes" if prediction[field] else "no"
        if prediction.get(field) not in {"yes", "no", "unknown"}:
            raise ValueError(f"Invalid {field}")
    if prediction.get("confidence") not in {"high", "medium", "low"}:
        raise ValueError("Invalid confidence")
    if not isinstance(prediction.get("content_tags"), list) or not all(
        isinstance(tag, str) for tag in prediction["content_tags"]
    ):
        raise ValueError("content_tags must be a list of strings")
    if not isinstance(prediction.get("notes"), str):
        raise ValueError("notes must be a string")

    prediction["decision"] = "review"
    prediction["drop_reason"] = ""
    for field, reason in [
        ("face_visible", "no_face"),
        ("performance_present", "no_performance"),
        ("watermark_free", "watermark"),
        ("clean_frame", "ui_obstruction"),
        ("quality_ok", "poor_quality"),
    ]:
        if prediction[field] == "no":
            prediction["decision"] = "drop"
            prediction["drop_reason"] = reason
            prediction["transitions"] = []
            return prediction
    if stage == "coarse":
        return prediction

    transitions = prediction.get("transitions")
    if not isinstance(transitions, list):
        raise ValueError("transitions must be a list")
    if prediction["seamless_transition"] == "no":
        prediction["decision"] = "drop"
        prediction["drop_reason"] = (
            raw_drop_reason if raw_drop_reason in {"hard_cut", "no_transition"} else "no_transition"
        )
        prediction["transitions"] = []
        return prediction
    for transition in transitions:
        start = transition["start_sec"]
        end = transition["end_sec"]
        if not isinstance(start, (int, float)) or not isinstance(end, (int, float)):
            raise ValueError("Transition timestamps must be numeric absolute seconds")
        if start < sample["start_sec"] - 1 or end > sample["end_sec"] + 1 or start >= end:
            raise ValueError("Transition interval is outside the response segment")
    if all(prediction[field] == "yes" for field in FIELDS) and transitions:
        prediction["decision"] = "keep"
    elif raw_decision == "keep" or prediction["seamless_transition"] == "yes":
        prediction["confidence"] = (
            "medium" if prediction["confidence"] == "high" else prediction["confidence"]
        )
        prediction["notes"] = "模型未完整提供保留所需的转场证据，已转为候选复核。" + prediction["notes"]
    return prediction
