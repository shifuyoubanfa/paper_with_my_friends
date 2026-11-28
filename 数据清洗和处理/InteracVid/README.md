# InteracVid 数据粗筛工作流

这是一个由 AI 引导配置的数据处理工作区，而不是只适用于某一台电脑的固定脚本。

目标是从 InteracVid 的回应片段中筛出：真人主播、画面干净、具有连续活动转场的视频候选。系统支持在线截帧、本地视觉模型、断点续跑、双进程分工、统一合并和结果校验。

数据源论文：[InteracVid，arXiv:2608.01157](https://arxiv.org/pdf/2608.01157)。

## 最推荐的使用方式

把整个 `InteracVid/` 目录交给 Kimi Code 或 Codex，然后发送：

> 阅读这个目录的 README.md、AGENTS.md 和 docs/decision-rules.md。检查我的电脑和现有分片，向我确认必要的资源预算，完成环境配置和小样本测速。根据实测结果选择运行方式，预估完成时间，然后启动任务。不要逐条消耗对话 Token 看图，不要只给方案不执行。

AI 会根据你的电脑选择安装方式、模型后端和并行度。已有 `configs/worker.local.json`、分片或断点时，应先复用，不要重复询问或重新开始。

## 这个系统怎样工作

1. **环境探测**：检查操作系统、GPU、内存、磁盘、Python 和网络。
2. **资源确认**：AI 向你确认分片、期望完成时间、可用内存／显存／磁盘和运行时长。
3. **小样本测速**：真实截帧并运行一个批次，记录速度、错误率和内存峰值。
4. **给出预估**：AI 报告预计吞吐、资源占用和完成时间范围，再确定并行方式。
5. **两阶段处理**：
   - 每约 5 秒截帧，判断真人、表演和画面条件。
   - 只对通过者每约 1 秒加密截帧，判断连续活动转场。
6. **保守产出**：明确无真人脸的样本自动丢弃；转场只进入候选，不直接算最终合格。
7. **校验与发布**：验证统计和样本唯一性后，把指定结果提交到对应的 `results/worker-x/` 目录。

## 目录说明

```text
InteracVid/
├── AGENTS.md                  # 给执行 AI 的详细工作约定
├── README.md                  # 人类入口
├── configs/                   # 模型来源与可编辑工作配置
├── docs/                      # 判定规则、并行和发布说明
├── prompts/                   # 两阶段视觉提示词
├── requirements/              # 基础依赖与 MLX 参考依赖
├── scripts/                   # 共享处理代码
├── assignments/               # 各人分片；Parquet 默认不入库
└── results/                   # 各人的结果；大型临时文件不入库
```

## 本地配置

AI 通常会从示例创建本地配置：

```bash
cp configs/worker.example.json configs/worker.local.json
python scripts/probe_environment.py
python scripts/run_worker.py --config configs/worker.local.json --dry-run
```

`configs/worker.local.json` 不提交 Git，可以安全记录本机路径、并行参数和停止文件。Windows 的 Python 路径、模型后端等由 AI 适配，不要照抄 macOS 配置。

小规模实测：

```bash
python scripts/run_worker.py --config configs/worker.local.json --max-batches 1
```

持续运行：

```bash
python scripts/run_worker.py --config configs/worker.local.json
```

`results/<worker>/run_metadata.json` 会记录最近一次耗时、处理尝试数和实际吞吐。预计时间应根据这个实测值计算，而不是按理论显存或模型大小猜测：

> 预计小时数 = 剩余处理尝试数 ÷ 每小时实际处理尝试数

真人候选比例、网络失败、二次截帧和并行方式都会影响速度，因此应给出范围并随进度修正。

## 模型参考

Apple Silicon 已验证的参考方案：

- 基础模型：[Qwen/Qwen3-VL-8B-Instruct](https://huggingface.co/Qwen/Qwen3-VL-8B-Instruct)
- 4bit MLX：[lmstudio-community/Qwen3-VL-8B-Instruct-MLX-4bit](https://huggingface.co/lmstudio-community/Qwen3-VL-8B-Instruct-MLX-4bit)
- 固定版本见 `configs/model.mlx.json`
- Apache-2.0 许可证

其他硬件可以使用合适的本地后端，但必须由 AI 实际验证，并保持判定规则和输出结构一致。不得未经说明改用云端视觉 API。

## 并行与结果发布

默认建议是“两个截帧进程 + 一个共享模型推理锁”，不是两个模型同时占用显存。能力更强的电脑可以在小样本实测后增加并行度，但必须观察内存、GPU、网络错误和实际吞吐，不能假设并行数翻倍就提速翻倍。

详见 `docs/parallel-and-publishing.md`。

发布结果前：

```bash
python scripts/validate_results.py --results results/worker-a
```

全部分片完成后，增加 `--shard` 和 `--require-complete` 检查覆盖率。提交前还应查看 `git status`，确认没有模型、视频、截图、虚拟环境或临时 JSONL 被加入。

## 重要边界

- 不持久下载完整视频，只在线播放和截帧。
- `caption_processed` 不能替代真实画面判断。
- `candidates.csv` 是待复核候选，不是最终合格清单。
- 技术失败和内容丢弃严格分开。
- 不让执行 AI 逐张看全部图片；只有少量对照和候选需要复核。
- 运行期间尽量冻结共享代码、模型版本和提示词，确需修改时先验证再统一切换。
