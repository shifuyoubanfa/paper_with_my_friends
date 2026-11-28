# YouTube 访问与排错说明

本文记录本地批处理验证中遇到的真实问题及修复方式。不要把 `blocked` 当作内容丢弃或处理完成。

## 1. “请登录，以便我们确认你不是聊天机器人”

页面仍能显示视频标题和推荐内容，但播放器被登录提示替代。这通常不是视频失效，而是 YouTube 对自动化访问要求验证。

本次问题还表现出以下特征：

- 长时间、高频访问后，`blocked` 数量逐渐增加。
- 两个无登录浏览器进程并行后，问题明显加剧。
- 每批新建无登录浏览器会话，无法利用已有登录状态。

处理原则：

- 使用用户本人合法登录的会话，不自动处理验证码，不绕过验证。
- 不通过不断开启新批次来“碰运气”。
- 连续两批全部为 `blocked` 时停止任务。
- `blocked` 样本保留重试资格，访问恢复后可以重新截帧。
- 恢复前先探测一条，成功后再恢复批处理。

## 2. Google 登录提示“此浏览器或应用可能不安全”

Playwright 自带的 Chromium 可能被 Google 拒绝登录。可改用正式安装的 Chrome，而不是反复在同一个错误页面重试。

`open_youtube_session.py` 使用正式 Chrome 可执行文件启动独立浏览器配置，并通过本地调试连接等待用户手动登录。macOS 默认路径为：

`/Applications/Google Chrome.app/Contents/MacOS/Google Chrome`

示例：

```bash
python scripts/open_youtube_session.py \
  --profile work/youtube-login-profile \
  --storage-state work/youtube-storage.json
```

登录成功且视频可播放后，脚本保存会话并关闭窗口。密码、验证码和 Cookie 不需要也不应该发给 AI。

Playwright 后端复用该会话：

```bash
python scripts/run_auto_screen.py \
  --shard data/shard.parquet \
  --results results/run \
  --storage-state work/youtube-storage.json
```

会话文件和浏览器配置保存在本地 `work/` 或专门的忽略目录中，不提交 Git。如果登录会话仍不能解除限制，应继续停跑或等待，不要制造更多无效请求。

## 3. macOS：使用正常 Chrome 的 AppleScript 后端

如果独立登录配置仍被 Google 拒绝，可以使用用户正常使用的 Chrome 会话。前置条件：

1. 用户已在正常 Chrome 中登录 YouTube，视频能够播放。
2. 在 Chrome 菜单中开启：**显示 → 开发者 → 允许 Apple 事件中的 JavaScript**。
3. 允许终端或执行应用进行屏幕录制。
4. 保持正常 Chrome 的登录状态。

启动方式：

```bash
python scripts/run_auto_screen.py \
  --shard data/shard.parquet \
  --results results/run \
  --capture-backend chrome-applescript
```

`capture_frames_chrome.py` 使用 AppleScript 控制视频和 `screencapture` 截取视频区域，不需要复制 Cookie。

### 重要限制：抢占焦点与速度

这条路径**不适合边工作边运行**：

- 每次截帧都要激活 Chrome，会抢占电脑焦点。
- 运行期间不能随意切换、最小化或关闭处理窗口。
- UI 操作、页面绘制和截图通常比 Playwright 更慢。
- 多进程同时操作浏览器会互相干扰，因此脚本使用 `work/chrome-ui.lock` 串行控制截帧窗口。

它只适合备用电脑、闲置时段或临时排障。需要正常办公时，应优先使用经验证的登录会话 Playwright 后端，或在独立机器上运行。不要把它描述成无干扰方案。

## 4. 连续封锁停跑

`run_auto_screen.py` 默认在连续两批全部为 `blocked` 后停止：

```text
Stopping after 2 consecutive blocked batches; blocked samples remain eligible for a later authenticated retry.
```

可以用 `--max-blocked-batches` 调整。停跑后已有结果和断点仍保留，`blocked` 样本不会被永久排除。

## 5. 模型输出格式兼容

本地模型偶尔把 `yes`、`high` 等值写成不带引号的 JSON 字段值。`prediction_rules.py` 会统一兼容这些常见格式，同时保留原始输出供审计。

这不会改变模型的画面判断，只减少因格式问题造成的无效复核。

## 6. 本次验证结论

- 仅修复脚本、但不处理登录会话，不能解决 YouTube 验证问题。
- 正常使用中的 Chrome 登录会话与 AppleScript 截帧已验证可行。
- 两个试跑批次分别完成 24/24 条真实截帧，随后应用户要求停止，未据此声称全量任务完成。
- 焦点抢占是该 UI 方案的固有限制，不能靠继续增加并行窗口解决。
