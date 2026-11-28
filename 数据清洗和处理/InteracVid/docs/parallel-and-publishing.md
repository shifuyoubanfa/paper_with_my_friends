# 分工、并行与结果发布

## 按分片分工，不按 Git 分支分工

四个人可以克隆同一个分支和同一个 commit。代码版本、模型来源、提示词与判定规则保持一致，任务通过 `assignments/worker-x/` 区分。

电脑配置不同不需要建立不同分支。平台依赖、Python 路径和并行参数放在各自的 `configs/worker.local.json`，不要写死到共享脚本。

## 从原始索引生成分片

将 InteracVid 的原始 `part_*.parquet` 放入本机 `data/metadata/`，然后按实测资源分配权重：

```bash
python scripts/split_dataset.py \
  --metadata data/metadata \
  --output assignments \
  --shard worker-a=2 \
  --shard worker-b=2 \
  --shard worker-c=2 \
  --shard worker-d=4
```

权重只表示目标比例。高性能电脑可先测速，再按实际吞吐分配，不必机械使用 2:2:2:4。

分片以完整 `video_id` 为单位分配，尽量避免同一源视频被多人重复打开。每个分片目录包含：

- `shard.parquet`：实际任务输入，默认不提交 Git。
- `assignment.json`：样本数、时长、权重和 SHA-256，可提交。
- `video_ids.txt`：源视频清单，可提交。
- `pilot_sample_ids.txt`：小规模验证样本，可提交。

## 一台电脑内部的双进程

如果一台电脑需要把剩余任务再拆成两个并行工作进程，使用：

```bash
python scripts/prepare_parallel_shards.py \
  --shard assignments/worker-a/shard.parquet \
  --baseline-results results/worker-a \
  --assignments-dir assignments/worker-a-parallel \
  --results-a results/worker-a-parts/a \
  --results-b results/worker-a-parts/b
```

该工具会：

- 排除已经完成的样本，并继承技术错误次数。
- 按完整源视频均衡分配，避免样本和源视频重叠。
- 把原断点复制为两个工作结果的公共前缀。
- 在目标已存在时拒绝覆盖，防止误删并行状态。

为两个分片分别创建本地配置，再启动两个 `run_worker.py` 进程。两个配置使用各自的 `shard`、`results` 和 `stop_file`，模型路径与推理锁路径保持一致。

默认采用两个截帧进程、一个模型推理锁。更高配置只有在实测吞吐提高且资源安全时，才考虑增加模型并发或批量推理。

## 合并结果

```bash
python scripts/merge_parallel_results.py \
  --baseline results/worker-a \
  --worker-a results/worker-a-parts/a \
  --worker-b results/worker-a-parts/b \
  --output results/worker-a-merged
```

合并工具检查：

- 两个工作结果的基线前缀与原断点完全一致。
- 两个工作进程没有产出重叠样本。
- 原始判定与新增判定按记录顺序保留。
- 汇总字段与 CSV 数量一致。

查询进度时先合并，再读取 `results/worker-a-merged/summary.json`。两个工作目录中的 CSV 也应保留，便于排查和断点续跑。

## 结果校验

部分结果校验：

```bash
python scripts/validate_results.py --results results/worker-a-merged
```

完整分片交付校验：

```bash
python scripts/validate_results.py \
  --results results/worker-a-merged \
  --shard assignments/worker-a/shard.parquet \
  --require-complete
```

校验检查样本唯一性、保留证据、候选与复核的关系、统计一致性，以及是否覆盖完整分片。

## 发布到 Git

只发布用户指定的结果，例如：

- `results/worker-a-merged/kept.csv`
- `results/worker-a-merged/candidates.csv`
- `results/worker-a-merged/dropped.csv`
- `results/worker-a-merged/review.csv`
- `results/worker-a-merged/unavailable.csv`
- `results/worker-a-merged/summary.json`
- `results/worker-a-merged/run_metadata.json`

`.gitignore` 默认排除模型、Parquet 分片、截图、临时 JSONL、日志、缓存和虚拟环境。提交前必须检查：

```bash
git status --short
```

不要直接 `git add .` 后不看内容就提交。明确提交路径、检查文件大小，再按团队约定 commit 和 push。未得到用户授权时不要推送，不要覆盖其他工作成员的结果。

## 运行中修改代码

尽量冻结共享代码、模型和提示词。确需修改时：

1. 先在小样本上验证。
2. 记录修改原因和版本。
3. 通知其他成员统一切换。
4. 不要只让某一台电脑悄悄改变筛选标准。
