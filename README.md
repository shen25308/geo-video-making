# GEO 视频制作

本项目把多段口播素材按指定顺序先拼成一条完整母片，再固定制作四个完整视频，最后上传到 GitHub Release。每次发布只上传一个以批次编号命名的 `N.zip`，ZIP 内只包含以下四个 MP4，不附带字幕、报告、预览或中间文件。

从下一批开始，用户为每批提供正整数批次编号 `N`，交付 `N.zip`，其中四版按下表使用 `.1` 至 `.4` 的版本后缀，不附加样式名称。例如批次编号为 8 时，交付 `8.zip`，里面只有 `8.1.mp4`、`8.2.mp4`、`8.3.mp4`、`8.4.mp4`。8 只是示例，不是下一批已指定的编号。批次编号没有默认值，不猜测，也不根据上次结果自动续号。已经完成的旧 `videos.zip` 和成片保留原文件名。

| 文件名 | 背景 | 字幕 | 倍速 | 镜像 |
|---|---|---|---|---|
| `N.1.mp4` | 原背景 | 白底黑字，位于嘴巴下方一点 | 1.00 | 否 |
| `N.2.mp4` | 现代办公室 | 沿用 comic 漫画样式 | 0.88 | 是 |
| `N.3.mp4` | 书房 | 沿用 bubble 气泡样式 | 0.93 | 是 |
| `N.4.mp4` | 绿植 | 沿用 electric 电光样式 | 0.96 | 是 |

四版使用同一条拼接母片、相同内容与剪辑点，保留原声；变速版保持音调，字幕时间同步调整。拼接只删去确认的较长静音，保留说话边缘的余量，避免截断语音。第一版的字幕位置根据人脸估计自动确定，镜像只作用于人物画面，不翻转字幕。

## 固定制作与发布

在 GitHub 打开本仓库 **Actions → 云端四版视频制作 → Run workflow**，选择分支，在 `sources` 输入框中按顺序填写素材路径，每行一条，并在必填的 `start_number` 中填写用户指定的批次编号正整数。`start_number` 没有默认值，表示 ZIP 的批次编号。素材默认顺序是：

```text
examples/video-06/source.mp4
examples/video-07/source.mp4
```

每个视频必须有同目录、同文件名主体的校对字幕，例如 `source.mp4` 对应 `source.srt`。提交后自动完成拼接、四版全片渲染、检查、打包和 Release 上传，不需要再选择预览、背景、样式或倍速。

成功后在仓库 **Releases** 下载本次发布的 `N.zip`。它解压后只有表中四个 MP4。GitHub 页面还会自动显示 Source code 下载链接，这是 GitHub 自带的仓库源码入口，不是工作流上传的交付文件，也不在 `N.zip` 内。

推送代码不会自动制作视频；工作流仅支持手动运行。素材和代码必须已在所选分支中。更完整的操作说明见 [云端操作指南](docs/云端操作指南.md)。

## 本地或云端命令

建议 Python 3.12。Ubuntu/Debian 支持自动安装；macOS 需先有 FFmpeg。固定流程使用已有校对字幕，不需要安装语音识别模型。下面的 `--start-number 8` 表示批次 8，仅作示例，实际运行时替换成用户指定的批次编号：

```bash
bash scripts/setup_cloud.sh
.venv/bin/python make_four_videos.py \
  examples/video-06/source.mp4 examples/video-07/source.mp4 \
  --output-dir outputs/result --start-number 8
```

素材顺序就是命令参数顺序。使用新的输出目录，`outputs/result/` 仅放四个 MP4；母片、字幕和技术报告保存在独立的 `outputs/.result.work/`，不参与交付打包。固定入口不接受倍速、样式、背景或预览模式参数。若特殊画面的人脸估计导致字幕位置不合适，可在本地命令中通过 `--caption-y` 覆盖位置后重新生成；参数是字幕中心距顶部占画面高度的比例，必须介于 0 和 1 之间。

将完成的结果发布到 Release，`--start-number` 必须与本批制作时一致：

```bash
.venv/bin/python scripts/publish_release.py outputs/result \
  --repo shen25308/geo-video-making --start-number 8 \
  --run-id 运行编号 --run-attempt 1 --target 提交SHA
```

发布工具在成片目录外生成 `N.zip`，并发布到 `geo-video-运行编号-尝试次数`；上述示例生成 `8.zip`。发布需要 `gh` 已认证并具备仓库写权限；Actions 会使用自己的工作流令牌。云端环境连接了仓库，不代表终端里的 `gh` 已获得认证。只有上传成功并取得 Release 下载入口，才算完成远程交付。

## 下载到 Mac

在仓库 Releases 下载本批次的 `N.zip`，或在已登录 GitHub CLI 的本机运行：

```bash
python3 scripts/download_results.py
# 下载指定运行：
python3 scripts/download_results.py 运行编号
```

也可双击 `下载云端成片.command`。默认下载最近一次成功的固定视频工作流结果，保存在 `downloads/run-运行编号-时间/N.zip`，校验后保留 ZIP，不自动解压。下载工具兼容已经发布的旧 `videos.zip` 和成片文件名，不会重命名旧成片或 ZIP。云端文件不会自动出现在 Mac；`git pull` 更新程序、素材和字幕，成片要从 Release 下载。

## 可选的单片实验入口

`make_video.py` 保留用于单片预览、字幕识别和参数实验，不是固定四片发布入口。示例：

```bash
.venv/bin/python make_video.py examples/video-05/source.mp4 \
  --srt examples/video-05/source.srt \
  --background office --style comic --speed 0.93 \
  --mode preview --output-dir outputs/video05-preview
```

省略 `--srt` 时需要先用 `bash scripts/setup_cloud.sh --with-asr` 安装 faster-whisper small；识别结果需校对。实验产物不进入固定流程的 ZIP。

## 文件位置

| 位置 | 内容 |
|---|---|
| `examples/video-01` 至 `video-07` | 原片与原片时间轴的校对字幕 |
| `studio/` | 字幕、抠像、渲染程序与已有背景图、固定字幕样式配置 |
| `make_four_videos.py` | 固定拼接、四版全片制作入口 |
| `make_video.py` | 可选的单片制作与字幕实验入口 |
| `scripts/` | 安装、模型准备、打包、Release 发布和下载工具 |
| `outputs/`、`downloads/` | 成片、独立工作文件与下载结果，不进入 Git |
| 仓库 Releases 的 `folder-backup-20261006` | 原“geo视频”文件夹按目录保存的业务文件备份 |

原目录备份包括原片、成片、字幕、制作脚本、记录和非缓存中间文件；排除虚拟环境、模型权重、缓存、系统元数据。具体清单见 `docs/backup-inventory.json`。原有业务文件不移动、不删除。

`studio/*.command` 和 `studio/workflow.py` 是保留的 Mac 旧入口，依赖原 Mac 的 MLX / 数字人模型环境；不要用于云端启动。旧锁文件仅记录原环境，不要在 Linux 安装。

## 依赖与检查

- 换背景使用 RVM MobileNetV3 ONNX CPU 和静态图片背景，拼接母片统一 30 fps，变速版同步调整画面时间戳；不重新生成输入人物或声音。
- 默认使用 CPU，不假定环境有 NVIDIA GPU。模型首次安装需要联网，权重不进入 Git。
- 技术检查验证成片和打包约束，不等于人工确认了字幕文本、每处接点、头发边缘或快速手势。固定流程自动完成制作和发布，仍可下载后检查实际画面。
- GitHub Actions 会消耗账号的运行额度和存储，具体以账号设置为准。

依赖来源与许可见 [第三方说明](THIRD_PARTY.md)。
