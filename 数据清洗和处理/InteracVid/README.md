# InteracVid 数据粗筛工作流

这是一个由 AI 引导配置的数据处理工作区。输入 Parquet 文件由数据负责人线下提供，不包含在 GitHub 仓库中。

目标是从 InteracVid 的回应片段中筛出：真人主播、画面干净、具有连续活动转场的视频候选。系统支持在线截帧、本地视觉模型、断点续跑、结果校验和按硬件条件进行性能优化。

数据源论文：[InteracVid，arXiv:2608.01157](https://arxiv.org/pdf/2608.01157)。

## 最推荐的使用方式

把 `shard.parquet` 和整个 `InteracVid/` 目录交给 Kimi Code 或 Codex，然后发送：

> 这是我的 Parquet 文件。请阅读目录中的 README.md、AGENTS.md 和 docs/decision-rules.md，检查我的电脑和输入文件，向我确认必要的资源预算，完成环境配置和小样本测速。根据实测结果选择运行方式、预估完成时间，然后启动任务。不要逐条消耗对话 Token 看图，不要只给方案不执行。

AI 会根据电脑条件选择安装方式、模型后端和运行参数。已有 `configs/run.local.json` 或断点时，应先复用，不要重新开始。

## 处理流程

1. **输入检查**：确认 Parquet 字段、样本唯一性和文件校验值。
2. **环境探测**：检查操作系统、GPU、内存、磁盘、Python 和网络。
3. **资源确认**：AI 向你确认期望完成时间、可用内存／显存／磁盘和运行时长。
4. **小样本测速**：真实截帧并运行一个批次，记录速度、错误率和内存峰值。
5. **给出预估**：AI 报告实际吞吐、资源占用和完成时间范围，再确定运行方式。
6. **两阶段处理**：
   - 每约 5 秒截帧，判断真人、表演和画面条件。
   - 只对通过者每约 1 秒加密截帧，判断连续活动转场。
7. **保守产出**：明确无真人脸的样本自动丢弃；转场只进入候选，不直接算最终合格。
8. **校验与发布**：验证统计和样本唯一性后，发布指定结果。

## 目录说明

```text
InteracVid/
├── AGENTS.md                  # 给执行 AI 的工作约定
├── README.md                  # 人类入口
├── configs/                   # 模型来源与可编辑运行配置
├── data/                      # 线下提供的 Parquet；默认不入库
├── docs/                      # 判定规则、配置和发布说明
├── prompts/                   # 两阶段视觉提示词
├── requirements/              # 基础依赖与 MLX 参考依赖
├── scripts/                   # 共享处理代码
└── results/                   # 正式结果；大型临时文件不入库
```

## 本地配置与启动

AI 通常会从示例创建本地配置：

```bash
cp configs/run.example.json configs/run.local.json
python scripts/probe_environment.py
python scripts/run_worker.py --config configs/run.local.json --dry-run
```

小规模实测：

```bash
python scripts/run_worker.py --config configs/run.local.json --max-batches 1
```

持续运行：

```bash
python scripts/run_worker.py --config configs/run.local.json
```

`results/run/run_metadata.json` 记录最近一次耗时、处理尝试数和实际吞吐。预计时间应根据实测值计算：

> 预计小时数 = 剩余处理尝试数 ÷ 每小时实际处理尝试数

真人候选比例、网络失败和二次截帧都会影响速度，因此应给出时间范围并随进度修正。

## 模型参考

Apple Silicon 已验证的参考方案：

- 基础模型：[Qwen/Qwen3-VL-8B-Instruct](https://huggingface.co/Qwen/Qwen3-VL-8B-Instruct)
- 4bit MLX：[lmstudio-community/Qwen3-VL-8B-Instruct-MLX-4bit](https://huggingface.co/lmstudio-community/Qwen3-VL-8B-Instruct-MLX-4bit)
- 固定版本见 `configs/model.mlx.json`
- Apache-2.0 许可证

其他硬件可以使用合适的本地后端，但必须由 AI 实际验证，并保持判定规则和输出结构一致。不得未经说明改用云端视觉 API。

## 性能优化

运行方式由实际测速决定。可以评估批量推理、I/O 与推理重叠、合理并行等方式，但不能默认多个模型实例同时运行就会提速。

应同时观察内存／显存、交换内存、GPU 利用率、网络错误和整批吞吐。高配置电脑可以逐步增加有效并行，低配置电脑则应减少资源竞争。不要为了速度跳过真实画面或第二阶段。

YouTube 登录验证、连续封锁停跑和 macOS AppleScript 备用后端见 `docs/youtube-access-and-troubleshooting.md`。AppleScript 每次截帧都会激活 Chrome，**会抢占电脑焦点且速度较慢，只适合备用机或闲置时段，不适合边工作边运行**。

## 结果校验与发布

```bash
python scripts/validate_results.py --results results/run
```

输入文件全部处理完成后，增加覆盖检查：

```bash
python scripts/validate_results.py \
  --results results/run \
  --shard data/shard.parquet \
  --require-complete
```

提交前查看 `git status`，确认没有 Parquet、模型、视频、截图、虚拟环境或临时 JSONL 被加入。详见 `docs/configuration-and-publishing.md`。

## 重要边界

- 不持久下载完整视频，只在线播放和截帧。
- Parquet 保存索引和标注元数据，不包含完整视频。
- `caption_processed` 不能替代真实画面判断。
- `candidates.csv` 是待复核候选，不是最终合格清单。
- 技术失败和内容丢弃严格分开。
- 不让执行 AI 逐张看全部图片；只有少量对照和候选需要复核。
- 运行期间尽量冻结共享代码、模型版本和提示词，确需修改时先验证再统一切换。
