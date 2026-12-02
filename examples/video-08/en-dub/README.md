# video-08 英文口播 + 英文口型（交接说明）

原片 `examples/video-08/source.mp4`（上传时文件名 `GEO_robots.EN.mp4`）：1080×1920、30 fps、18.5 秒，
中文口播，画面里已烧录英文字幕和 robots.txt 代码框。目标：声音换成英文口播，嘴型改为英文。

## 已完成（本目录）

| 文件 | 内容 |
|---|---|
| `english.wav` | 完整英文配音，18.5 秒，48 kHz 单声道，已对齐原片时间轴，可直接替换原声。用 Qwen3-TTS 1.7B Base 克隆说话人音色生成，部分句子加速 1.0–1.31 倍（保持音调），响度对齐原片 -20.5 LUFS |
| `english.srt` | 英文字幕，按英文配音的实际时间排 |
| `timing_plan.json` | 每段英文在时间轴上的位置和加速倍数 |
| `../source.srt` | 中文原文，原片时间轴（自动识别后由 AI 校对，未经本人审核） |

英文文稿就是画面里烧录字幕的原文，所以配音和字幕一致：

```text
Right now, go check this setting on your website: robots.txt.
Check how you've set the rules for AI crawlers, and whether you've locked them out.
I come from a technical background, so I know all too well how crazy powerful Cloudflare is.
It can straight-up turn a lot of crawlers away.
If you've been optimizing forever and still see no results, check whether you've just blocked GPT and Gemini altogether.
```

英文语音识别回读与文稿逐字一致（机器检查，不代表发音自然度已经人工确认）。
之前用 MuseTalk 1.5（CPU）做过一版口型并已交付，下半张脸偏软；这次改用 HeyGen 重做口型。

## 下一步：用 HeyGen Lipsync Precision 重做口型

只让 HeyGen 对口型，**不要用 HeyGen 的视频翻译**：它会自己重新翻译，和烧录字幕对不上。

1. **确认工具**：会话里要有 HeyGen 主 connector（`https://mcp.heygen.com/mcp/v1/`）的
   `create_asset_upload`、`complete_asset_upload`、`create_lipsync`、`get_lipsync`。
   `HyperFrames by HeyGen` 是另一个 connector，不能对口型。额度扣用户的 HeyGen 套餐，按秒计。
2. **先做预览**：截到 7.40 秒（"…locked them out" 后的停顿，不切在词中间）。输出放新的 `outputs/` 目录：

   ```bash
   mkdir -p outputs/video08-heygen-preview-inputs
   ffmpeg -i examples/video-08/source.mp4 -t 7.40 -c:v libx264 -preset slow -crf 14 -pix_fmt yuv420p \
     -c:a aac -b:a 128k -movflags +faststart outputs/video08-heygen-preview-inputs/source_7.4s.mp4
   ffmpeg -i examples/video-08/en-dub/english.wav -t 7.40 -af "afade=t=out:st=7.36:d=0.04" \
     -ar 48000 -ac 1 -c:a pcm_s16le outputs/video08-heygen-preview-inputs/english_7.4s.wav
   ```

3. **上传**：每个文件调用 `create_asset_upload`，按返回的 `upload_url` 和请求头 PUT 文件内容，
   再调用 `complete_asset_upload` 拿到 asset_id。
4. **提交**：`create_lipsync`，video 和 audio 都用 asset_id，`mode: "precision"`，`keep_the_same_format: true`。
5. **等待**：用 `get_lipsync` 每 30–60 秒查一次，完成后下载 `video_url` 到新的 `outputs/` 目录。
6. **检查**：
   - 尺寸、帧率、帧数要和原片一致，否则下一步的脚本会拒绝运行。
   - 嘴型；字幕框。MuseTalk 版在 5.3–6.0 秒下巴盖住过字幕里的 "how"。
   - 运行下面的命令把原片字幕框贴回，报告会列出被改动过字幕的帧：

     ```bash
     python scripts/restore_caption_boxes.py <原片或预览原片> <heygen输出.mp4> <修复后.mp4>
     ```

     需要 `numpy` 和 `opencv-python-headless`。
   - 最后用 `english.wav` 重新封装音轨，保证声音就是这条配音：

     ```bash
     ffmpeg -i <修复后.mp4> -i <english.wav> -map 0:v -map 1:a -c:v copy -c:a aac -b:a 192k \
       -ar 48000 -ac 2 -shortest -movflags +faststart <输出目录>/video.mp4
     ```

7. **把预览给用户看，确认后再做全片**：全片用 `source.mp4` 和 `english.wav`，步骤相同。
8. **交付**：输出目录里放这些文件，再运行 `scripts/package_result.py <目录>`，把 MP4 和 ZIP 作为附件发给用户。
   - `video.mp4`
   - `video.srt`：复制 `english.srt`
   - `transcript.txt`
   - `report.json`：要含 `"status": "completed"` 和 `"preview": true/false`

成片、HeyGen 下载文件和中间文件都放在 `outputs/` 下，不要提交到仓库。
