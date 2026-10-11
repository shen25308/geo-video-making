# 第 9 段：七段拼接与五版交付

## 输入与顺序

原片保存在 `examples/video-09/clips/`，按 **249 → 250 → 251 → 252 → 253 → 256 → 257** 拼接，总长约 79.467 秒。保留完整原声与顺序，统一到 720×1280、30 fps；不添加背景音乐。

`clips.json` 记录原始文件顺序和 SHA-256。`source.srt` 使用拼接后、尚未变速的时间轴，共 42 条字幕。根据 ASR 结果和上下文修正了 Muse、GEO、Shopify、无障碍树、退换货规则、订单归因等识别错误；字幕文字未经过用户逐字确认。

## 两张资料截图

截图文字保持原样，作为竖屏资料卡展示，原声继续播放。截图和字幕不随人物画面镜像。

| 原片时间 | 图片 | 对应内容 |
|---|---|---|
| 15.733–22.233 秒 | `selling-on-meta.jpg` | AI 直接购买，以及 Shopify 接入 Meta |
| 42.410–50.570 秒 | `browser-accessibility.jpg` | 浏览器使用无障碍树，按钮应表达明确意图 |

变速版本中，插图和字幕出现时间均除以对应速度。图片配置在 `examples/video-09/inserts.json`。两张截图由用户提供，插入位置用于配合口播，不代表已独立核验口播中的产品能力或官方来源。

## 输出

所有版本均包含对应资料截图。一个 ZIP 根目录只放以下五个完整 MP4：

| MP4 文件名 | 画面与字幕 | 速度 |
|---|---|---|
| `01-joined-original.mp4` | 拼接原片，保留原背景、正常方向，不烧录口播字幕 | 1.00 |
| `02-original-captions-white.mp4` | 原片白底黑字字幕，放在嘴唇下方，保留原背景、正常方向 | 1.00 |
| `03-office-comic-093.mp4` | 镜像、办公室背景、黄红漫画粗体及重点词强调 | 0.93 |
| `04-study-bubble-088.mp4` | 镜像、书房背景、紫红气泡字幕及重点词强调 | 0.88 |
| `05-plants-electric-096.mp4` | 镜像、绿植背景、青橙粗体字幕及重点词强调 | 0.96 |

ZIP 不包含 SRT、报告、截图、预览、原始分段 MOV 或内层 ZIP。

## 制作命令

```bash
.venv/bin/python scripts/concat_clips.py examples/video-09/clips.json \
  --output outputs/video-09/source.mp4

.venv/bin/python make_video.py outputs/video-09/source.mp4 \
  --srt examples/video-09/source.srt \
  --inserts-json examples/video-09/inserts-original-captions.json \
  --no-mirror --background none --style plain --speed 1 \
  --style-json examples/video-09/styles/02-original-captions-white.json \
  --mode full --output-dir outputs/video-09/02-original-captions-white-full
```

原片字幕版的字幕中心设为画面高度的 0.63，白底黑字。该版使用 `inserts-original-captions.json`，保留两张完整截图与标题，省略资料卡附加说明，为上移的字幕留出空间。

第一版使用 `--no-subtitles --no-mirror --background none --speed 1`。三个换背景版本使用各自样式 JSON，先输出前 8 秒预览并检查人物边缘，再用 `--mode full --approve-preview` 导出。每个渲染目录必须是新目录。

五版完成后：

```bash
.venv/bin/python scripts/package_video_group.py video-09 --batch compilation \
  --zip outputs/video-09-five-videos-white-093-088-096.zip
```

## 下载

推送 `codex/video-09-compilation` 自动运行 **视频 09 五版交付（原片白底黑字；镜像 0.93 / 0.88 / 0.96）**。也可在该分支手动 Run workflow，选择 `delivery: compilation-09`；其他单支参数不参与这个批次。

[本批 Actions 页面](https://github.com/shen25308/geo-video-making/actions/workflows/cloud-video.yml?query=branch%3Acodex%2Fvideo-09-compilation)

成功后下载 `geo-video-09-five-videos-white-093-088-096-运行编号`，得到仅含五个 MP4 的 ZIP。产物保留 7 天。云端路径本身不等于已保存到用户电脑；需要实际下载入口或本机下载工具取回。
