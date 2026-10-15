# Data collected 四版补图交付

此变更读取已经交付的四版完整视频，将原速时间轴 14.2666667–23.8666667 秒的表图区间替换为横版 Data collected 表图。其他倍速版本应按各自倍速换算区间。源图为 `data_collected_recreated.png`：按照用户截图重绘，不能称为用户上传原图的字节副本。

原包来自 `shen25308/geo-video-making` 的已有 Git blobs，大小为 36,607,015 字节，SHA-256 为 `78082f588747a9d7b019c1e8c963207835e41779556a121b931c9ac2e9c886f1`。恢复脚本逐块核对大小和 SHA-256，并核对完整包、成员名单及 ZIP CRC。原仓库及原视频不被覆盖。

## 待发布文件

把以下文件添加到现有仓库的新分支 `codex/add-data-collected-20261015`：

- `.github/workflows/add-data-collected-four-versions.yml`
- `scripts/restore_nine_clip_delivery.py`
- `scripts/add_data_collected_to_four_versions.py`
- `assets/data-collected/source-manifest.json`
- `assets/data-collected/data_collected_recreated.png`
- `docs/data-collected-delivery.md`

此目录是供审查和复制的变更集；已有仓库的 `scripts/package_result.py` 由工作流直接复用。禁止将恢复的旧包、MP4、输出目录、缓存或令牌加入提交。

## 运行与下载

1. 完成并本地验证补图脚本，确认以上文件都已准备好。
2. 将变更放到现有仓库的指定分支并推送；推送这些路径自动触发一次制作。无需修改默认分支或创建 Release。工作流仅允许 `shen25308/geo-video-making` 的这个指定分支运行。
3. 打开 https://github.com/shen25308/geo-video-making/actions/workflows/add-data-collected-four-versions.yml ，选择本次运行。
4. 运行成功后点击 Summary 中的下载链接，或在 Artifacts 下载 `geo-data-collected-four-versions-运行编号`。其中包含四版完整 MP4、对应 SRT/JSON、完成报告、说明、`images/data_collected_recreated.png` 和 ZIP SHA-256。

权限仅为 `contents: read`。恢复脚本使用该次 Actions 的临时 `github.token` 读取现有 blobs；不依赖本地 gh 认证，不上传视频至 Git 历史。`upload-artifact` 使用 Actions 自身的 artifact 通道，下载需要有此私有仓库访问权限的 GitHub 登录账号。产物保留 30 天。

手动重跑优先使用运行页面的 Re-run jobs。`workflow_dispatch` 仅能在指定分支上运行；若 GitHub 尚未在默认分支发现此工作流，首次运行使用上述 push 触发即可。

## 本地恢复与渲染

使用项目的 `.venv/bin/python`（Python 3.12 推荐）和 FFmpeg，无需 ASR 或抠像模型：

```bash
.venv/bin/python scripts/restore_nine_clip_delivery.py \
  --manifest assets/data-collected/source-manifest.json \
  --local-archive /absolute/path/nine-clips-four-versions.zip \
  --output-dir inputs/nine-clips
.venv/bin/python scripts/add_data_collected_to_four_versions.py \
  --input-dir inputs/nine-clips/delivery \
  --image assets/data-collected/data_collected_recreated.png \
  --output-dir outputs/data-collected-four-versions
```

如果从 GitHub 恢复而非使用本地包，省略 `--local-archive` 并在运行环境中提供只读 `DELIVERY_TOKEN`。不要把令牌写进文件或命令历史。输出目录必须为新目录。

工作流复用 `scripts/package_result.py` 打包成品，再将 `images/` 内的本次源表图加入 ZIP。只有当补图脚本报告完成、四版 MP4 和四份 SRT 都存在、源表图存在、ZIP 完整性检查通过时才会上传下载产物。
