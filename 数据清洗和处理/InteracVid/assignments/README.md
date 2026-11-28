# 任务分片

每个工作成员使用独立目录，例如 `worker-a/`、`worker-b/`。实际输入文件命名为 `shard.parquet`。

## 必要字段

- `sample_id`：全数据集唯一。
- `video_id`
- `video_url`
- `start_sec`
- `end_sec`
- `duration`
- `query`
- `caption_processed`
- `source`

筛选只针对回应片段，不需要前置上下文。`sample_id` 不得重复，分片之间不得交叉。

## Git 管理

`shard.parquet` 默认被 `.gitignore` 排除，避免误提交大文件。`assignment.json`、`video_ids.txt` 和校验信息可以提交。

分片可通过 `scripts/split_dataset.py` 从原始索引生成。若需要跨电脑分发大型分片，使用团队约定的文件存储或 Release，并在 `assignment.json` 中核对 SHA-256，不要强行把大文件塞入普通 Git 历史。
