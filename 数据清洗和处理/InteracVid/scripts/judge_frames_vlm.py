import argparse
import hashlib
import json
import time
from datetime import datetime, timezone
from pathlib import Path

from mlx_vlm import generate, load
from mlx_vlm.prompt_utils import apply_chat_template
from mlx_vlm.utils import load_config

from process_lock import FileLock
from prediction_rules import load_jsonl, parse_prediction


def latest_by_sample(records):
    latest = {}
    for record in records:
        latest[record["sample_id"]] = record
    return latest


def append_jsonl(path, record):
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("a", encoding="utf-8") as handle:
        handle.write(json.dumps(record, ensure_ascii=False) + "\n")
        handle.flush()


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--results", type=Path, required=True)
    parser.add_argument("--model", type=Path, default=Path("models/Qwen3-VL-8B-Instruct-MLX-4bit"))
    parser.add_argument("--prompt", type=Path)
    parser.add_argument("--stage", choices=["coarse", "full"], default="full")
    parser.add_argument("--sample-ids-file", type=Path)
    parser.add_argument("--limit", type=int)
    parser.add_argument("--max-tokens", type=int, default=600)
    parser.add_argument("--image-mode", choices=["sheets", "frames"], default="sheets")
    parser.add_argument("--retry-errors", action="store_true")
    parser.add_argument("--force", action="store_true")
    parser.add_argument("--lock-file", type=Path)
    args = parser.parse_args()

    captures = latest_by_sample(load_jsonl(args.results / "capture_manifest.jsonl"))
    decisions = {
        record["sample_id"]
        for record in load_jsonl(args.results / "decisions.jsonl")
    }
    output_path = args.results / "vlm_predictions.jsonl"
    previous = latest_by_sample(load_jsonl(output_path))
    if args.sample_ids_file:
        sample_ids = [
            line.strip()
            for line in args.sample_ids_file.read_text(encoding="utf-8").splitlines()
            if line.strip()
        ]
        missing = set(sample_ids) - set(captures)
        if missing:
            raise ValueError(f"Samples not found in manifest: {sorted(missing)}")
    else:
        sample_ids = sorted(set(captures) - decisions)
    samples = []
    for sample_id in sample_ids:
        capture = captures[sample_id]
        if capture["status"] != "captured":
            continue
        prior = previous.get(sample_id)
        if prior and not args.force and (prior["status"] == "success" or not args.retry_errors):
            continue
        input_paths = (
            capture["contact_sheets"]
            if args.image_mode == "sheets"
            else [frame["path"] for frame in capture["frames"]]
        )
        for path in input_paths:
            if not Path(path).is_file():
                raise FileNotFoundError(path)
        samples.append(capture)
    if args.limit is not None:
        samples = samples[: args.limit]
    if not samples:
        print("No captured samples need VLM predictions.")
        return

    model_path = args.model.resolve()
    model_lock = None
    if args.lock_file:
        model_lock = FileLock(args.lock_file)
        print(f"Waiting for model lock: {args.lock_file}", flush=True)
        model_lock.acquire()
        print(f"Acquired model lock: {args.lock_file}", flush=True)
    model, processor = load(str(model_path))
    config = load_config(str(model_path))
    prompt_path = args.prompt or Path(f"prompts/vlm_{args.stage if args.stage == 'coarse' else 'judgment'}.md")
    instructions = prompt_path.read_text(encoding="utf-8")
    prompt_sha256 = hashlib.sha256(instructions.encode("utf-8")).hexdigest()
    for index, sample in enumerate(samples, 1):
        started = time.monotonic()
        result = None
        input_paths = (
            sample["contact_sheets"]
            if args.image_mode == "sheets"
            else [frame["path"] for frame in sample["frames"]]
        )
        layout = (
            "图片按时间先后排列，每张联系表内部按从左到右、从上到下排列。"
            if args.image_mode == "sheets"
            else "每张输入图片是一帧，所有图片按时间先后排列。"
        )
        timestamps = "；".join(
            f"第{index + 1}帧={frame['timestamp']:.3f}秒"
            for index, frame in enumerate(sample["frames"])
        )
        stage_instructions = (
            "先观察主要人物在开头、中间、结尾的动作以及手中物品状态，再比较活动是否变化。"
            "日常动作也算转场，例如交谈转拿取物品、写字转交谈、站立转坐下；不要只找唱歌跳舞。"
            "必须依据实际画面给出转场区间，不能因为提示词没有列出区间就说无法判断。"
            "转场时间必须给出源视频绝对秒数，不要给片段相对秒数。"
            if args.stage == "full"
            else "本阶段不要判断转场，不要因为无法确认转场而把明确的虚拟角色或无真人画面留在 review。"
        )
        prompt = (
            f"{instructions}\n\n"
            f"当前 sample_id 是 {sample['sample_id']}。回应片段源视频绝对时间范围是 "
            f"{sample['start_sec']:.3f} 到 {sample['end_sec']:.3f} 秒。"
            f"{layout}原始帧时间依次为：{timestamps}。"
            f"{stage_instructions}"
            "只输出这个样本的一条 JSON，不要输出 Markdown 代码块。"
        )
        images = [str(Path(path).resolve()) for path in input_paths]
        record = {
            "sample_id": sample["sample_id"],
            "model": str(model_path),
            "prompt_sha256": prompt_sha256,
            "stage": args.stage,
            "image_mode": args.image_mode,
            "input_images": input_paths,
            "created_at": datetime.now(timezone.utc).isoformat(),
        }
        try:
            formatted_prompt = apply_chat_template(
                processor, config, prompt, num_images=len(images)
            )
            result = generate(
                model,
                processor,
                formatted_prompt,
                image=images,
                max_tokens=args.max_tokens,
                temperature=0.0,
                verbose=False,
            )
            record.update(
                status="success",
                raw_text=result.text,
                prediction=parse_prediction(result.text, sample, stage=args.stage),
                prompt_tokens=result.prompt_tokens,
                generation_tokens=result.generation_tokens,
                prompt_tps=result.prompt_tps,
                generation_tps=result.generation_tps,
                peak_memory=result.peak_memory,
                finish_reason=result.finish_reason,
            )
        except Exception as error:
            record.update(status="error", error=f"{type(error).__name__}: {error}")
            if result is not None:
                record["raw_text"] = result.text
        record["elapsed_seconds"] = round(time.monotonic() - started, 3)
        append_jsonl(output_path, record)
        decision = record.get("prediction", {}).get("decision", "error")
        print(
            f"[{index}/{len(samples)}] {sample['sample_id']} {record['status']} "
            f"{decision} {record['elapsed_seconds']:.1f}s",
            flush=True,
        )
    if model_lock:
        model_lock.release()


if __name__ == "__main__":
    main()
