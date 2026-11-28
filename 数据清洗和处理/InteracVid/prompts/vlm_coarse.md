请观察同一视频片段的真实连续采样图，只回答画面事实，不作保留或丢弃决定，不判断活动转场，不使用 caption。

联系表顶部黑底白字的 absolute / relative 时间戳和空白黑色占位格是截帧工具添加的，不属于原视频。不要把这些工具文字当成视频 UI 或水印。

逐项判断：
- face_visible：真人主播人脸清晰，上半身或全身在主要表演区间可见时为 yes。动漫、VTuber、虚拟数字人不是真人脸，只有这些形象时必须为 no。纯游戏、风景、文章或屏幕内容且无真人时也为 no。不要因为是虚拟角色而填 unknown。
- performance_present：能看到说话、唱歌、跳舞、拿取物品或其他人物表演时为 yes；没有人物表演时为 no；无法确定为 unknown。
- watermark_free：原视频没有明显平台水印、滚动字幕、直播礼物特效时为 yes，明确存在时为 no。
- clean_frame：人物是画面主体，没有大面积 UI、游戏小窗、直播边框或图文遮挡时为 yes，明确存在这些问题时为 no。
- quality_ok：原视频主观清晰度可接受时为 yes，明显模糊或严重压缩失真时为 no。不测量码率、分辨率，不要求精确达到 1080P。
- confidence：你对上述画面事实判断的置信度，取 high、medium、low。虚拟角色很明确时应给 high，不要无原因地给 low。
- notes：用一句简短中文说明实际看到的人物和画面。

只输出一个 JSON 对象，不要输出 Markdown 或额外解释。必须包含这些键：sample_id、face_visible、performance_present、watermark_free、clean_frame、quality_ok、confidence、notes。前六项画面字段的值只能是 yes、no、unknown。不要输出 decision、drop_reason、transitions 或其他键。
