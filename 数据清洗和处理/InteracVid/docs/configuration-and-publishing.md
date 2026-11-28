# 配置与结果发布

## 输入与配置

具体 Parquet 文件由数据负责人线下提供，不放在 GitHub 仓库中。收到文件后：

1. 将文件放到 `data/shard.parquet`，或把实际路径告诉 AI。
2. 从 `configs/run.example.json` 创建 `configs/run.local.json`。
3. 根据本机环境调整模型后端、Python 路径和批量参数。
4. 先进行真实小批次测速，再决定持续运行方式。

本地配置默认不提交 Git。共享脚本中不要写死某台电脑的用户目录。

## 启动与测速

```bash
python scripts/probe_environment.py
python scripts/run_worker.py --config configs/run.local.json --dry-run
python scripts/run_worker.py --config configs/run.local.json --max-batches 1
```

确认真实截帧、模型推理、结果导出和资源占用都正常后，再持续运行：

```bash
python scripts/run_worker.py --config configs/run.local.json
```

`results/run/run_metadata.json` 记录最近一次实际耗时和吞吐。完成时间应根据实测吞吐估算，不要根据硬件型号直接承诺。

## 结果校验

```bash
python scripts/validate_results.py --results results/run
```

完整处理完输入文件后，增加覆盖检查：

```bash
python scripts/validate_results.py \
  --results results/run \
  --shard data/shard.parquet \
  --require-complete
```

校验检查样本唯一性、保留证据、候选与复核的关系、统计一致性，以及是否覆盖全部输入样本。

## 发布结果

根据数据负责人的要求发布以下正式结果：

- `summary.json`
- `kept.csv`
- `candidates.csv`
- `review.csv`
- `dropped.csv`
- `unavailable.csv`
- `run_metadata.json`

`candidates.csv` 和 `review.csv` 不能计入最终合格数据。`unavailable.csv` 是访问或技术问题，不是内容丢弃。

`.gitignore` 默认排除 Parquet、模型、截图、临时 JSONL、日志、缓存和虚拟环境。提交前检查：

```bash
git status --short
```

只暂存明确要求的文件，不要直接提交整个工作目录。未得到授权时不要推送或覆盖别人的结果。

## 修改共享代码

尽量保持模型、提示词和判定规则一致。平台适配或性能优化完成后，先验证小样本，再提交修改，不要悄悄改变筛选标准。
