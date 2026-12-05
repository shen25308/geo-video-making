# GEO 视频制作

这是从本地“geo视频”文件夹整理的可运行项目，供 Codex / ChatGPT 云端 AI 处理口播视频。

已有能力：中文语音识别、人工校对字幕、人物抠像换静态背景（可选增强人物合成）、漫画字幕、镜像、保持音调的变速、MP4 导出。输入是现有视频；文生视频、换声音和数字人口型生成需要另外接入模型或服务，评估见 [数字人口型生成方案](docs/数字人口型方案.md)。

## 在云端 AI 中使用

1. 在 Codex 中选择 **Work in → Cloud → Create environment**，关联本仓库 `shen25308/geo-video-making`。
2. 告诉设置助手：**“按 AGENTS.md 安装本项目，运行 bash scripts/setup_cloud.sh --with-asr，准备 small 语音模型和 RVM 模型，并验证测试。”**
3. 查看环境设置结果后选择 **Publish**。在这个环境中新开任务，使用下面的指令。

```text
处理 examples/video-05/source.mp4，使用 examples/video-05/source.srt 的校对字幕，
换成现代办公室，保留原声，左右镜像，0.93 倍速，使用漫画字幕。
先输出前 8 秒预览到新的 outputs 目录，不覆盖已有文件。
运行技术检查，将 MP4、字幕和报告打包成 ZIP，提供可下载文件。
如果当前会话不能提供可下载附件，请说明并使用仓库的 Actions 交付方式。
```

背景边缘和动作需要看预览确认；确认后再要求制作全片。AI 识别字幕仍需校对，技术检查通过不代表字幕全部正确或人物边缘全部合格。

详细操作、云端网络要求和下载方法见 [云端操作指南](docs/云端操作指南.md)。界面名称以账号当前可用功能为准；本仓库准备好不等于云端环境已经在账号中创建。

## 本地或云端命令入口

建议 Python 3.12。Ubuntu/Debian 支持自动安装；macOS 需先有 FFmpeg。

```bash
bash scripts/setup_cloud.sh --with-asr
.venv/bin/python make_video.py examples/video-05/source.mp4 \
  --srt examples/video-05/source.srt \
  --background office --style comic --speed 0.93 \
  --mode preview --output-dir outputs/video05-preview
```

查看预览后导出全片：

```bash
.venv/bin/python make_video.py examples/video-05/source.mp4 \
  --srt examples/video-05/source.srt \
  --background office --style comic --speed 0.93 \
  --mode full --approve-preview --output-dir outputs/video05-full
.venv/bin/python scripts/package_result.py outputs/video05-full
```

省略 `--srt` 会用 faster-whisper small 识别完整原片。已有校对字幕时可以只运行 `bash scripts/setup_cloud.sh`，不安装语音识别环境。只识别字幕用 `--mode subtitles`，校对生成的 `source.srt` 后再次传给 `--srt`。

选项：`--background office|study|plants|none` 或自定义图片路径；`--person basic|enhanced` 选择人物合成方式（见下节）；`--style comic|bubble|electric|plain`；`--no-mirror` 取消镜像；`--style-json` 指定字体、字号、关键词颜色等样式。Linux 使用 Noto 中文字体，与 Mac 字体的字形略有差异。

## 人物合成：认可基准与增强版

换背景时默认 `--person basic`，即 2026-10 用户认可的 RVM 合成，逐帧结果与以前相同。`--person enhanced` 使用同一份 RVM 蒙版，只改进人物与新背景的融合：

- 边缘去色溢：头发、肩膀、手臂边缘的半透明像素改用人物颜色，减少原背景墙色残留形成的灰边（blur-fusion 前景色估计）。
- 蒙版整理：去掉 3% 以下的淡雾，平滑小幅边缘闪烁；运动中的手不做平滑，也不腐蚀蒙版，不会切掉手指或手臂。
- 光色匹配：用人物与背景中的近中性色（白 T 恤、墙面）估计白平衡，人物向背景色温轻微靠拢（最多 ±10%，全片固定不闪）。找不到中性色参考时不调色，并写入报告。
- 景深与接触阴影：背景轻微虚化，人物身后加柔和阴影；边缘带一点背景环境光（light wrap）。

```bash
.venv/bin/python make_video.py examples/video-05/source.mp4 \
  --srt examples/video-05/source.srt --background office --style comic --speed 0.93 \
  --person enhanced --mode preview --output-dir outputs/video05-enhanced-preview
.venv/bin/python scripts/compare_videos.py \
  outputs/video05-preview/video.mp4 outputs/video05-enhanced-preview/video.mp4 \
  --labels 认可基准 增强合成 --output outputs/video05-compare/对比.mp4
```

参数可用 `--person-json` 覆盖，例如 `{"background_blur": 0, "shadow": 0.1}`；全部参数及范围见 `studio/person_composite.py` 顶部。增强版需要连续播放对比确认，确认前继续以基准版为准。8 秒预览实测增强合成约 70 ms/帧（4 核 CPU）；按此推算一分钟视频约多 2 分钟，全片耗时尚未实测。

## 成片下载到本地

- **云端 AI 直接处理**：要求运行 `scripts/package_result.py`，把 ZIP 或 MP4 作为可下载文件交付。若当前会话没有文件下载能力，使用下一种方式。
- **GitHub 可下载交付**：进入仓库 **Actions → 云端视频制作 → Run workflow**，选择视频与参数。成功后在该次任务的 **Artifacts** 下载 `geo-video-运行编号`，解压得到 MP4、SRT 和报告。当前配置保留 7 天。
- **本机快捷下载**：双击 `下载云端成片.command`，下载最近一次成功的 Actions 视频任务，保存在本项目 `downloads/` 中。需要 GitHub CLI 已登录且有本私有仓库的读取权限。

云端文件不会自动出现在这台 Mac。`git pull` 更新的是仓库里的程序、素材和字幕，Actions 生成的成片要通过上述下载入口获取。

## 文件位置

| 位置 | 内容 |
|---|---|
| `examples/video-01` 至 `video-05` | 5 段原片与原片时间轴的校对字幕，原视频合计约 27 MB |
| `studio/` | 原有字幕、抠像、漫画渲染程序与 3 张背景图 |
| `make_video.py` | macOS / Linux 通用、无窗口的运行入口 |
| `scripts/` | 安装、模型准备、打包和下载工具 |
| `outputs/`、`downloads/` | 新成片与下载结果，不进入 Git |
| 仓库 Releases 的 `folder-backup-20261006` | 原“geo视频”文件夹按目录保存的业务文件备份 |

原目录备份包括原片、成片、字幕、制作脚本、记录和非缓存中间文件；排除虚拟环境、模型权重、缓存、系统元数据。具体清单见 `docs/backup-inventory.json`。原有业务文件不移动、不删除。

`studio/*.command` 和 `studio/workflow.py` 是保留的 Mac 旧入口，依赖原 Mac 的 MLX / 数字人模型环境；云端统一使用根目录 `make_video.py`。旧锁文件仅记录原环境，不要在 Linux 安装。

## 限制与依赖

- 换背景使用 RVM MobileNetV3 ONNX CPU，静态图片背景，输出统一 30 fps。增强合成改善边缘与融合，不会修复 RVM 漏抠或多抠的区域。输入需为已转正、偶数尺寸、方形像素的 SDR 视频，AAC 音轨或无声音。
- 复杂遮挡、头发和快速手势需要预览检查。不会重新生成输入人物或声音。
- 默认使用 CPU，不假定云端环境有 NVIDIA GPU。当前项目不包含文生视频或数字人口型生成环境。
- GitHub Actions 会消耗账号的运行额度及临时产物存储，具体以账号设置为准。仅手动触发，推送不会自动制作视频。
- 模型首次运行需联网下载，安装脚本已提供预下载入口；权重不进 Git。

依赖来源与许可见 [第三方说明](THIRD_PARTY.md)。
