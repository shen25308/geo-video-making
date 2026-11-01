# 制造业 GEO 案例：原片与三套背景

`source.mp4` 是本次上传的 10 段口播按内容顺序合并后的 53.9 秒源片，统一到 30 fps。原声和全部口播保留，未镜像、未变速、未烧录字幕。`edit-decisions.json` 保存原始片段和合并时间轴的对应关系。

交付固定为四个视频：

| 版本 | 背景 | 字幕 | 倍速 | 镜像 |
|---|---|---|---|---|
| 合并原片 | 原背景 | 无烧录字幕 | 1.00 | 否 |
| 办公室版 | 现代办公室 | 黄红漫画 | 0.97 | 是 |
| 书房版 | 暖色书房 | 气泡 | 0.93 | 是 |
| 绿植版 | 绿植空间 | 青橙 | 0.88 | 是 |

`source.srt` 使用合并原片时间轴。字幕经 small 和 large-v3-turbo 交叉识别并修正常见错字；两处专有词仍不清晰，因此保留完整原声，字幕仅显示可以确认的内容，不猜写术语。具体范围和处理方式见 `subtitle-review.json`。

`production.json` 记录当前阶段。新背景须先生成并展示 8 秒预览；全片需要真实预览反馈以及匹配源片、三张背景图片的校验记录，不能将预览当作完整成片交付。

```bash
.venv/bin/python scripts/render_four.py \
  --source-dir examples/video-08 --output-dir outputs/video08
```

在本批分支的 PR 中，`.github/workflows/cloud-video.yml` 自动运行这套交付流程。成功后到该次 Actions 的 Artifacts 下载 `geo-video-08-four-阶段-运行编号`，解压其中的 `delivery.zip`。预览阶段包含完整合并原片和三段短预览；全片阶段才包含四个完整视频。产物保留 7 天。渲染产物和模型不提交到 Git。
