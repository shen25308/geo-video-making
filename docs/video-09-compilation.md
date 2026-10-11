# 第 9 段：紧凑剪辑与五版交付

## 素材与剪辑

七段原片保存在 `examples/video-09/clips/`，顺序为 **249 → 250 → 251 → 252 → 253 → 256 → 257**。原始总时长约 79.467 秒；按 `clips-tight.json` 的保留帧区间剪去段头、段尾和句中的安静停顿后，基准成片为 **70.267 秒**，共去掉约 **9.2 秒**。统一为 720×1280、30 fps，保留原声，不添加背景音乐。

剪切区间根据原始音频的 10 ms 音量分析确定，静音阈值为 -40 dBFS，句中候选停顿至少 180 ms；剪切点对齐 30 fps 视频帧，在声音两侧留出约 25–60 ms 的余量。249 片尾句子结束后的吸气也已去掉。原片和旧版字幕均保留，可按 `edit-plan.json` 追溯每处剪切。

| 素材 | 去掉段头 | 去掉段尾 | 缩短句中停顿 | 保留时长 |
|---|---:|---:|---:|---:|
| 249 | 0.433 | 0.333 | 0.467 | 8.000 |
| 250 | 0.700 | 0.167 | 0.533 | 7.967 |
| 251 | 0.400 | 0.200 | 0.000 | 3.033 |
| 252 | 0.000 | 0.200 | 0.000 | 1.300 |
| 253 | 0.300 | 0.233 | 1.300 | 14.433 |
| 256 | 0.500 | 0.100 | 1.533 | 20.033 |
| 257 | 0.533 | 0.200 | 1.067 | 15.500 |

表中单位为秒。剪辑为直接切换，衔接处不插入黑帧、静帧或额外停顿。

`source.srt` 保留未精剪的旧时间轴；`source-tight.srt` 将原有 42 条字幕完整映射到精剪时间轴，文字不变。后续变速还需由 `make_video.py` 再按播放速度调整字幕时间。

## 两张资料图

人物持续留在画面中。资料图使用透明 PNG 图层，只在画面下方放置完整截图及小标题，不切到全屏资料页。字幕统一位于画面高度约 0.63 处，原片字幕版为嘴唇下方的白底黑字；三种强调字幕也为下方资料图留出空间。资料图和字幕均保持正常阅读方向。

| 精剪后、变速前时间 | 图片 | 对应内容 |
|---|---|---|
| 13.266–19.000 秒 | `selling-on-meta.jpg` | AI 直接购买，以及 Shopify 接入 Meta |
| 36.510–44.137 秒 | `browser-accessibility.jpg` | 浏览器使用无障碍树，按钮应表达明确意图 |

配置为 `examples/video-09/inserts-tight.json`，布局为 `lower_overlay`。插图与字幕时间在变速版中均除以对应速度。旧的 `inserts.json` 和 `inserts-original-captions.json` 仅保留旧版配置记录，最新任务不再使用。

## 五支成片

一个 ZIP 根目录只放以下五个完整 MP4，五版均使用上述精剪与资料图布局：

| MP4 文件名 | 画面与字幕 | 速度 | 时长约 |
|---|---|---:|---:|
| `01-joined-original.mp4` | 正常方向、原背景，不烧录口播字幕 | 1.00 | 70.3 秒 |
| `02-original-captions-white.mp4` | 正常方向、原背景、嘴唇下方白底黑字 | 1.00 | 70.3 秒 |
| `03-office-comic-093.mp4` | 镜像、办公室、黄红漫画粗体和关键词强调 | 0.93 | 75.6 秒 |
| `04-study-bubble-088.mp4` | 镜像、书房、紫红气泡字幕和关键词强调 | 0.88 | 79.8 秒 |
| `05-plants-electric-096.mp4` | 镜像、绿植、青橙粗体和关键词强调 | 0.96 | 73.2 秒 |

ZIP 不包含字幕文件、报告、图片、预览、原始分段 MOV 或内层 ZIP。

## 制作与下载

使用新目录渲染，不覆盖旧版成片。示例：

```bash
.venv/bin/python scripts/concat_clips.py examples/video-09/clips-tight.json \
  --output outputs/video-09/source.mp4

.venv/bin/python make_video.py outputs/video-09/source.mp4 \
  --srt examples/video-09/source-tight.srt \
  --inserts-json examples/video-09/inserts-tight.json \
  --no-mirror --background none --style plain --speed 1 \
  --style-json examples/video-09/styles/02-original-captions-white.json \
  --mode full --output-dir outputs/video-09/02-original-captions-white-full
```

其余版本使用上表对应的背景、样式 JSON 和倍速；第一版增加 `--no-subtitles`。三个换背景版本先生成前 8 秒预览，检查后用 `--mode full --approve-preview` 导出。五版完成后：

```bash
.venv/bin/python scripts/package_video_group.py video-09 --batch compilation \
  --zip outputs/video-09-tight-overlay-five-videos.zip
```

推送 `codex/video-09-compilation` 自动运行 **视频 09 紧凑剪辑（保留人脸、下方资料图）**。也可在该分支手动 Run workflow，选择 `delivery: compilation-09`，其他单支参数不参与此批次。

[本批 Actions 页面](https://github.com/shen25308/geo-video-making/actions/workflows/cloud-video.yml?query=branch%3Acodex%2Fvideo-09-compilation)

运行成功后，在 Artifacts 下载 `geo-video-09-tight-overlay-five-videos-093-088-096-运行编号`，ZIP 内只有五个 MP4，产物保留 7 天。云端路径本身不表示文件已保存到用户电脑。
