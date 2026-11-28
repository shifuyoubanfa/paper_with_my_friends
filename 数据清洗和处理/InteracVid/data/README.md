# 输入数据

把发给你的 `shard.parquet` 放在这个目录，或者把它交给 AI 并说明实际路径。

Parquet 默认不提交 Git。这里保存的是回应片段的索引和标注元数据，不是完整视频。

## 必要字段

- `sample_id`：数据集中的唯一标识。
- `video_id`、`video_url`：源视频信息。
- `start_sec`、`end_sec`、`duration`：回应片段的时间范围。
- `query`、`caption_processed`、`source`：文本与来源元数据。

AI 使用视频链接和时间范围在线截帧。`query` 和 `caption_processed` 不能代替真实画面判定。开始处理前，AI 应检查字段、`sample_id` 唯一性、样本总数和文件校验值。
