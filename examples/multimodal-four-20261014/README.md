# 多模态口播四版

本目录保存 8 个用户上传的原始 MP4、SHA-256 校验值、已审查剪辑配方、35 条拼接后时间轴字幕和四款字幕样式。原始文件没有重新编码。它们与 `codex/video-09-compilation` 分支的七个 MOV 素材不同。

拼接顺序为 08、01、02、04、03、06、05、07。归一化为 544×960、30 fps，剪掉首尾空白，在接缝使用两帧交叉淡化；原速母版为 1271 帧、约 42.3667 秒。精确裁切时刻和预期帧数记录在 `recipe.json`。

运行根目录的 `.venv/bin/python scripts/multimodal_four.py validate` 可核对素材与字幕；`prepare --output-dir outputs/新目录` 重建母版。`render` 使用仓库的 `make_video.py` 导出并完整解码成片，四款倍速和样式固定在配方中，全部不镜像。`package` 检查四份成功解码报告，核对时长、音轨、字幕和单调递增的包时间戳，再使用 `scripts/package_result.py` 打包。

专用工作流 `multimodal-four.yml` 只由 `codex/multimodal-four-088-093-095-20261014` 分支触发，先剪辑，再并行制作四版，最后发布到私有 Release。每个运行及重试使用独立标签，不覆盖以前的发布。四款单独产物及总 ZIP 同时作为 30 天 Actions Artifacts 备用下载入口。`outputs/`、模型、蒙版和缓存不进入 Git。
