---
name: rvm-background-replace
description: 用 RVM 将真人口播或直播切片抠出人物并换成静态图片背景，保留原声音，支持复用蒙版连续导出多个背景。适用于用户认可 RVM 对比效果、优先人物完整和动作连续、希望不打开剪映直接批处理的场景。
---

# RVM 人物视频换背景

使用本 Skill 的 `scripts/replace_background.py`，交付真实 MP4 和计时 JSON。模型为官方 RVM MobileNetV3 FP32 ONNX，CPU 4线程，长边最多1280，downsample_ratio=0.375。此参数来自用户认可的“RVM · 34.37秒”短片；不要无提示换成 Apple Vision 或 MatAnyone，也不要靠收缩蒙版清除背景而切掉手臂。

## 使用

1. 确定原视频和背景图片路径。优先查看转头、抬手、手指、长发及手持物；不重绘人物、脸或声音。检查已烧录的字幕、桌椅、商品是否需要保留，人物模型不保证保留它们。
2. 先取5–10秒有动作的片段测试，再根据用户反馈处理全片。**人物完整、动作连续优先，其次细发与边缘，最后速度。** 不能只看静态截图就宣称连续播放合格。用户已认可这一素材的短片时可以继续全片，不重复索取确认。
3. 执行（将 SKILL_DIR 替换为本 Skill 所在目录，输出、工作路径由本次任务确定）：

```bash
python3 SKILL_DIR/scripts/replace_background.py INPUT.mov \
  --background BEACH.png --output OUTPUT/test.mp4 \
  --work-dir WORK/matte-test --seconds 8
```

全片：删除 `--seconds 8`，指定新的工作目录与输出文件。输入竖屏或横屏均保持原画幅。图片等比例填充、居中裁剪。

同一素材、同一片段换另一张背景，复用第一次工作目录：

```bash
python3 SKILL_DIR/scripts/replace_background.py INPUT.mov \
  --background ROOM.png --output OUTPUT/room.mp4 \
  --work-dir WORK/matte-test --seconds 8 --reuse-matte
```

复用前校验源文件、模型、设置和蒙版 SHA-256；不要用8秒缓存处理全片。`--matte-only` 只生成或校验 alpha.mkv 与 matte.json，不合成；项目的增强人物合成（`studio/person_composite.py`）用它取得蒙版。不带该参数时行为与认可基准完全相同。多个背景顺序调用并分别计时。保留工作目录中的 alpha.mkv 和 matte.json 才能复用。

## 依赖与模型

需要 Python 3、numpy、onnxruntime、FFmpeg、FFprobe。已验证环境为 ONNX Runtime 1.19.2。先检查依赖，缺失时在任务隔离环境安装，不随意升级系统 Python。

默认模型：`~/.codex/models/rvm/rvm_mobilenetv3_fp32.onnx`；其他位置传 `--model PATH`。模型不包含在 Skill 压缩包里。本机安装时已单独缓存。

缺失时从[官方发布](https://github.com/PeterL1n/RobustVideoMatting/releases/download/v1.0.0/rvm_mobilenetv3_fp32.onnx)下载，完成后核对 SHA-256：
`88d4531297118f595bf2fd60f6f566aec2e559393802d1f436c380f0cbbd2828`。

来源：[作者仓库](https://github.com/PeterL1n/RobustVideoMatting)、[ONNX 推理接口](https://github.com/PeterL1n/RobustVideoMatting/blob/master/documentation/inference.md)。RVM 仓库为 GPL-3.0；分发模型或集成产品时保留并核对上游许可。

## 真实边界

- 输入限定已转正、方形像素、偶数宽高的 SDR 视频，AAC 音轨或无声音。HDR、旋转标记、非零音视频起始时间和其他音频编码会停止，需先显式规范化并检查。
- 为复现认可的流程，视频统一到30fps；可能复制或舍弃帧，但不改变正常语速或片段时长。不要声称逐帧保留原 VFR 时间戳。
- 当前只支持静态图片背景。不能把静态海边描述为动态海浪。多人、快速进出画、手持物、复杂遮挡需额外检查。
- 输出和报告不覆盖。失败可能保留部分输出、未完成的工作目录；检查后换新路径重跑。仅有完成的 matte.json 才视为可复用缓存。
- 计时分别记录检查、抠像、合成、技术校验。复用模式抠像耗时为0，不能将它与首次抠像混称。下载/安装与人工检查不在 processing_seconds 内。
- 解码通过不代表画面合格。用连续播放检查是否缺肢、闪烁、边缘抖动，再看发丝与原背景残留；若无法连续观察，明确只做了抽帧检查。

用户认可记录及质量判断见 [references/accepted-baseline.md](references/accepted-baseline.md)。
