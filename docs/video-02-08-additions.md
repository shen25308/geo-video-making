# 第 2–8 段：每段新增两版

用户已确认：每个原片在已有版本之外新增两支，共 7 段 × 2 版 = **14 支完整视频**。

## 制作方案

所有新增成片保留原声音色，人物画面左右镜像，字幕保持正常阅读方向。

| 文件名 | 倍速 | 背景 | 字幕 |
|---|---|---|---|
| `blue-neon-095.mp4` | 0.95 | 蓝调创作室 | 紫色漫画粗体、深紫描边、立体阴影、荧光绿重点词与装饰 |
| `cafe-sticker-090.mp4` | 0.90 | 暖色咖啡厅 | 奶油色气泡贴纸、深绿粗体、橙色阴影及重点词 |

背景图位于 `studio/背景素材/`。每段的样式配置位于 `examples/video-XX/styles/`。新增版使用 `additional.srt`，保留原有字幕的文字和时间轴，仅调整长句换行以适应加粗样式。原片与 `source.srt` 保持原样。

## 预览与完整导出

每组先生成原片前 8 秒预览，检查人物边缘、动作和字幕；完整导出使用相同参数。

以下以第 2 段蓝调版为例；咖啡厅版对应 `暖色咖啡厅.png`、`bubble`、`0.90` 和 `cafe-sticker-090.json`：

```bash
.venv/bin/python make_video.py examples/video-02/source.mp4 \
  --srt examples/video-02/additional.srt \
  --background studio/背景素材/蓝调创作室.png \
  --style electric --speed 0.95 \
  --style-json examples/video-02/styles/blue-neon-095.json \
  --mode preview --output-dir outputs/video-02/blue-neon-095-preview
```

检查后，将最后一行改为 `--mode full --approve-preview --output-dir outputs/video-02/blue-neon-095-full`。每次使用新的输出目录。

## 只交付视频，按原片分包

每个 ZIP 根目录恰好包含：

```text
blue-neon-095.mp4
cafe-sticker-090.mp4
```

不放字幕文件、报告、预览、素材或内层 ZIP。每个原片对应一个 ZIP，共七个。云端本地打包：

```bash
for n in 02 03 04 05 06 07 08; do
  .venv/bin/python scripts/package_video_group.py "video-$n" \
    --batch additional --zip "outputs/video-$n-additional-two-videos.zip"
done
```

`package_video_group.py` 检查两个目录都为成功且可解码的全片，再收集 MP4。预览不能充当完整交付。

## 下载

推送 `codex/video-02-08-extra` 分支自动触发 Actions。运行名是 **视频 02–08 新增 14 版（7 包，每包 2 支）**。每段是独立任务，各自上传一个含两个 MP4 的 artifact，GitHub 下载时自动形成 ZIP。

[打开本批 Actions](https://github.com/shen25308/geo-video-making/actions/workflows/cloud-video.yml?query=branch%3Acodex%2Fvideo-02-08-extra)

成功后下载七个 `geo-video-XX-additional-two-videos-运行编号`（XX 为 02–08）。需要重跑时，也可选择该分支，Run workflow → `delivery: additional-02-08`。单支制作仍选择 `single`。

产物保留 7 天。云端路径不是 Mac 下载链接；GitHub 下载或本机“下载云端成片.command”完成后，文件才会保存在本机。
