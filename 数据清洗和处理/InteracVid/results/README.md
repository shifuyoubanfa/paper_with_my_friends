# 结果目录

每个工作成员使用独立的 `results/worker-x/` 或约定的合并结果目录，不修改其他成员的结果。

## 正式输出

- `summary.json`：样本覆盖、保留、丢弃、复核、候选和技术异常统计。
- `kept.csv`：经过复核的最终合格样本。
- `candidates.csv`：可能存在转场的候选，不能当成合格数据。
- `review.csv`：候选及其他待复核样本。
- `dropped.csv`：因内容不符合要求而丢弃的样本。
- `unavailable.csv`：视频不可用、访问受限或技术错误。
- `run_metadata.json`：单个工作进程或并行工作进程的实际运行耗时和吞吐，供资源评估使用。

## 本地中间状态

`capture_manifest.jsonl`、`decisions.jsonl`、`vlm_predictions.jsonl` 用于断点续跑和审计，但默认不提交 Git。截图、日志和浏览器临时数据也不得提交。

发布前运行：

```bash
python scripts/validate_results.py --results <结果目录>
```

不要直接把模型目录、完整视频、原始截图或工作缓存推送到 GitHub。
